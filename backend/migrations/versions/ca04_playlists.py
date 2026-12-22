"""split playlists out of radio schedules

Each radio day gets its own playlist, which takes over the day's sessions, items, note and
Navidrome destination. The day keeps only its date and a pointer to the playlist.
"""

import sqlalchemy as sa
from alembic import op

revision = "ca04_playlists"
down_revision = "ca03_collection_gaps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "playlist",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    # Reuse schedule ids so the child tables' existing keys already point at the right playlist.
    # The name must match the one already used in Navidrome.
    op.execute(
        """
        INSERT INTO playlist (id, name, note, created_at, updated_at)
        SELECT id, 'MCM Radio — ' || to_char(schedule_date, 'YYYY-MM-DD'), note,
               coalesce(created_at, now()), coalesce(updated_at, now())
        FROM radio_schedule
        """
    )
    op.execute(
        "SELECT setval(pg_get_serial_sequence('playlist', 'id'), max(id)) "
        "FROM playlist HAVING max(id) IS NOT NULL"
    )

    op.add_column("radio_schedule", sa.Column("playlist_id", sa.Integer(), nullable=True))
    op.execute("UPDATE radio_schedule SET playlist_id = id")
    op.alter_column("radio_schedule", "playlist_id", nullable=False)
    op.create_foreign_key(
        "radio_schedule_playlist_id_fkey", "radio_schedule", "playlist", ["playlist_id"], ["id"]
    )
    op.create_index("ix_radio_schedule_playlist_id", "radio_schedule", ["playlist_id"])
    op.drop_column("radio_schedule", "note")

    op.drop_constraint(
        "radio_schedule_session_schedule_id_fkey", "radio_schedule_session", type_="foreignkey"
    )
    op.rename_table("radio_schedule_session", "playlist_session")
    op.alter_column("playlist_session", "schedule_id", new_column_name="playlist_id")
    op.execute(
        "ALTER INDEX ix_radio_schedule_session_schedule_id "
        "RENAME TO ix_playlist_session_playlist_id"
    )
    op.create_foreign_key(
        "playlist_session_playlist_id_fkey",
        "playlist_session",
        "playlist",
        ["playlist_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.rename_table("radio_schedule_item", "playlist_item")
    op.execute("ALTER INDEX ix_radio_schedule_item_session_id RENAME TO ix_playlist_item_session_id")

    op.drop_constraint(
        "radio_navidrome_sync_schedule_id_fkey", "radio_navidrome_sync", type_="foreignkey"
    )
    op.rename_table("radio_navidrome_sync", "playlist_navidrome_sync")
    op.alter_column(
        "playlist_navidrome_sync", "playlist_id", new_column_name="remote_playlist_id"
    )
    op.alter_column("playlist_navidrome_sync", "schedule_id", new_column_name="playlist_id")
    op.create_foreign_key(
        "playlist_navidrome_sync_playlist_id_fkey",
        "playlist_navidrome_sync",
        "playlist",
        ["playlist_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # The old schema cannot hold a playlist with no date or with several. Stop, don't lose data.
    unsupported = op.get_bind().scalar(
        sa.text(
            """
            SELECT count(*) FROM playlist
            WHERE (SELECT count(*) FROM radio_schedule WHERE playlist_id = playlist.id) <> 1
            """
        )
    )
    if unsupported:
        raise RuntimeError(f"{unsupported} playlists are not used by exactly one radio day")

    # Schedule and playlist ids can differ by now. Give each schedule its playlist's id, so the
    # child tables' keys are right again without rewriting them.
    op.drop_constraint(
        "playlist_navidrome_sync_playlist_id_fkey", "playlist_navidrome_sync", type_="foreignkey"
    )
    op.alter_column("playlist_navidrome_sync", "playlist_id", new_column_name="schedule_id")
    op.alter_column(
        "playlist_navidrome_sync", "remote_playlist_id", new_column_name="playlist_id"
    )
    op.rename_table("playlist_navidrome_sync", "radio_navidrome_sync")

    op.execute("ALTER INDEX ix_playlist_item_session_id RENAME TO ix_radio_schedule_item_session_id")
    op.rename_table("playlist_item", "radio_schedule_item")

    op.drop_constraint("playlist_session_playlist_id_fkey", "playlist_session", type_="foreignkey")
    op.execute(
        "ALTER INDEX ix_playlist_session_playlist_id "
        "RENAME TO ix_radio_schedule_session_schedule_id"
    )
    op.alter_column("playlist_session", "playlist_id", new_column_name="schedule_id")
    op.rename_table("playlist_session", "radio_schedule_session")

    op.add_column("radio_schedule", sa.Column("note", sa.String(), nullable=True))
    op.execute(
        "UPDATE radio_schedule SET note = playlist.note FROM playlist "
        "WHERE playlist.id = radio_schedule.playlist_id"
    )
    # Two steps through negative ids, because uniqueness is checked row by row.
    op.execute("UPDATE radio_schedule SET id = -playlist_id")
    op.execute("UPDATE radio_schedule SET id = -id")
    op.execute(
        "SELECT setval(pg_get_serial_sequence('radio_schedule', 'id'), max(id)) "
        "FROM radio_schedule HAVING max(id) IS NOT NULL"
    )
    op.drop_index("ix_radio_schedule_playlist_id", table_name="radio_schedule")
    op.drop_constraint("radio_schedule_playlist_id_fkey", "radio_schedule", type_="foreignkey")
    op.drop_column("radio_schedule", "playlist_id")
    op.drop_table("playlist")

    for table in ("radio_schedule_session", "radio_navidrome_sync"):
        op.create_foreign_key(
            f"{table}_schedule_id_fkey",
            table,
            "radio_schedule",
            ["schedule_id"],
            ["id"],
            ondelete="CASCADE",
        )
