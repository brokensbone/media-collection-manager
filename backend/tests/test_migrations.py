"""Integration test (SPEC §14): migrations apply cleanly on a fresh Postgres, and the
real /health check passes against it. Requires Docker (testcontainers)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from testcontainers.postgres import PostgresContainer

from mcm.app import create_app
from mcm.config import Settings

EXPECTED_TABLES = {
    "album",
    "play_history",
    "album_art",
    "spotify_auth",
    "box",
    "record_box",
    "alembic_version",
}


@pytest.fixture(scope="module")
def pg_url() -> Iterator[str]:
    with PostgresContainer("postgres:16", driver="psycopg") as pg:
        url = pg.get_connection_url()
        monkey = pytest.MonkeyPatch()
        monkey.setenv("MCM_DATABASE_URL", url)  # env.py builds its url from Settings
        command.upgrade(Config("alembic.ini"), "head")
        monkey.undo()
        yield url


def test_migrations_create_all_tables(pg_url: str) -> None:
    engine = create_engine(pg_url)
    tables = set(inspect(engine).get_table_names())
    engine.dispose()
    assert EXPECTED_TABLES <= tables


def test_migration_seeds_the_root_collection(pg_url: str) -> None:
    engine = create_engine(pg_url)
    with engine.connect() as conn:
        roots = conn.execute(text("SELECT name FROM box WHERE parent_id IS NULL")).fetchall()
    engine.dispose()
    assert [r[0] for r in roots] == ["Collection"]  # exactly one seeded root


def test_health_ok_against_real_postgres(pg_url: str) -> None:
    client = TestClient(create_app(Settings(database_url=pg_url)))
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["checks"]["postgres"] is True


def test_playlist_split_keeps_radio_days_and_reverses(monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config("alembic.ini")
    old_rows = (
        "SELECT s.schedule_date::text, s.note, p.title, p.starts_at, i.position, i.item_id, "
        "n.playlist_id, n.status FROM radio_schedule s "
        "JOIN radio_schedule_session p ON p.schedule_id = s.id "
        "JOIN radio_schedule_item i ON i.session_id = p.id "
        "LEFT JOIN radio_navidrome_sync n ON n.schedule_id = s.id "
        "ORDER BY s.schedule_date, i.position"
    )
    new_rows = (
        "SELECT s.schedule_date::text, l.note, p.title, p.starts_at, i.position, i.item_id, "
        "n.remote_playlist_id, n.status FROM radio_schedule s "
        "JOIN playlist l ON l.id = s.playlist_id "
        "JOIN playlist_session p ON p.playlist_id = l.id "
        "JOIN playlist_item i ON i.session_id = p.id "
        "LEFT JOIN playlist_navidrome_sync n ON n.playlist_id = l.id "
        "ORDER BY s.schedule_date, i.position"
    )
    with PostgresContainer("postgres:16", driver="psycopg") as pg:
        url = pg.get_connection_url()
        monkeypatch.setenv("MCM_DATABASE_URL", url)
        command.upgrade(config, "ca03_collection_gaps")
        engine = create_engine(url)
        with engine.begin() as conn:
            # Ids run against date order and leave gaps, as after deletes in a real database.
            for statement in (
                "INSERT INTO radio_schedule (id, schedule_date, note) VALUES "
                "(7, '2026-10-21', 'Train'), (3, '2026-10-22', NULL)",
                "SELECT setval('radio_schedule_id_seq', 9)",
                "INSERT INTO radio_schedule_session "
                "(id, schedule_id, position, kind, title, starts_at) VALUES "
                "(1, 7, 0, 'track_hour', 'Out', NULL), (2, 3, 0, 'track_hour', 'Day', '09:00')",
                "INSERT INTO radio_schedule_item (session_id, position, kind, item_id) VALUES "
                "(1, 0, 'track', 'a'), (1, 1, 'track', 'b'), (2, 0, 'track', 'c')",
                "INSERT INTO radio_navidrome_sync (schedule_id, enabled, status, playlist_id, "
                "unmatched_paths, track_count) VALUES (7, true, 'synced', 'nd-1', '[]', 2)",
            ):
                conn.execute(text(statement))
            before = conn.execute(text(old_rows)).fetchall()

        command.upgrade(config, "head")
        with engine.begin() as conn:
            assert conn.execute(text(new_rows)).fetchall() == before
            names = conn.execute(text("SELECT name FROM playlist ORDER BY id")).scalars().all()
            assert names == ["MCM Radio — 2026-10-22", "MCM Radio — 2026-10-21"]
            # New rows get fresh ids, and here the playlist and schedule ids differ.
            new_id = conn.scalar(
                text("INSERT INTO playlist (name) VALUES ('MCM Radio — 2026-10-23') RETURNING id")
            )
            assert new_id == 8
            conn.execute(
                text(
                    "INSERT INTO radio_schedule (schedule_date, playlist_id) "
                    "VALUES ('2026-10-23', 8)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO playlist_session (id, playlist_id, position, kind, title) "
                    "VALUES (3, 8, 0, 'track_hour', 'New')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO playlist_item (session_id, position, kind, item_id) "
                    "VALUES (3, 0, 'track', 'd')"
                )
            )
            after = conn.execute(text(new_rows)).fetchall()
            conn.execute(text("INSERT INTO playlist (name) VALUES ('No date')"))

        with pytest.raises(RuntimeError, match="1 playlists"):
            command.downgrade(config, "ca03_collection_gaps")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM playlist WHERE name = 'No date'"))
        command.downgrade(config, "ca03_collection_gaps")
        with engine.connect() as conn:
            assert conn.execute(text(old_rows)).fetchall() == after
        command.upgrade(config, "head")
        engine.dispose()
