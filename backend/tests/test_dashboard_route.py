from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from mcm.acquire import AcquireService
from mcm.adapters.album_repo import AlbumRepo
from mcm.adapters.beets import BeetsAlbum
from mcm.app import create_app
from mcm.config import Settings
from mcm.decide import DecideService
from mcm.library_assist import LibraryAssistService
from mcm.models import Album, AlbumState, Provenance

from .fakes import FrozenClock, StubLibraryCatalog

NOW = datetime(2026, 7, 16, tzinfo=UTC)


def _add(
    sf: sessionmaker[Session],
    title: str,
    state: AlbumState,
    *,
    snoozed_until: datetime | None = None,
) -> None:
    with sf() as session:
        session.add(
            Album(
                spotify_id=title,
                artist="A",
                title=title,
                state=state,
                provenance=Provenance.spotify_save,
                saved_at=NOW,
                snoozed_until=snoozed_until,
            )
        )
        session.commit()


def test_dashboard_counts(clean_album_tables: sessionmaker[Session]) -> None:
    sf = clean_album_tables
    _add(sf, "ready", AlbumState.saved)
    _add(sf, "snooze-ended", AlbumState.saved, snoozed_until=NOW)
    _add(sf, "snoozed", AlbumState.saved, snoozed_until=NOW + timedelta(seconds=1))
    _add(sf, "want1", AlbumState.wanted)
    _add(sf, "want2", AlbumState.wanted)
    _add(sf, "have", AlbumState.owned)

    app = create_app(Settings())
    repo = AlbumRepo(sf)
    app.state.album_repo = repo
    app.state.decide_service = DecideService(
        repo=repo,
        clock=FrozenClock(NOW),
        snooze_days=14,
        listened_tracks=4,
        listened_days=3,
    )
    # Owned is now the beets library size, not the DB `owned` state — three albums in beets even
    # though only one DB row is in the `owned` state.
    library = [BeetsAlbum(str(i), "A", f"lib-{i}", None) for i in range(3)]
    catalog = StubLibraryCatalog(library)
    assist = LibraryAssistService(repo=repo, catalog=catalog)
    app.state.library_assist_service = assist
    app.state.acquire_service = AcquireService(repo=repo, assist=assist)

    with (
        patch.object(catalog, "all_albums", wraps=catalog.all_albums) as read_catalog,
        patch.object(repo, "play_stats_by_album", wraps=repo.play_stats_by_album) as play_stats,
    ):
        body = TestClient(app).get("/dashboard").json()
        read_catalog.assert_called_once_with()
        play_stats.assert_not_called()
    assert body == {
        "releases": 0,
        "decide": 2,
        "acquire": 2,
        "import": 0,  # nothing awaiting an Import decision
        "tasks": 0,  # nothing queued/importing/failed
        "owned": 3,
        "dismissed": 0,
        "resolved": 0,  # none of these have a release-group yet
        "unresolved": 6,  # all six non-dismissed albums await resolution
    }

    app.state.library_assist_service = Mock()
    app.state.library_assist_service.owned_count.side_effect = RuntimeError("offline")
    assert TestClient(app).get("/dashboard").json()["owned"] is None
