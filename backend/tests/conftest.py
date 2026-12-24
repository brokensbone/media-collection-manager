import os
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker
from testcontainers.postgres import PostgresContainer

from mcm.db import make_session_factory
from mcm.models import (
    Album,
    AlbumArt,
    AlbumList,
    AlbumListItem,
    AutofileRun,
    Base,
    BeetsAlbumCache,
    BeetsTrackCache,
    Box,
    JobRun,
    PendingImport,
    PlayHistory,
    Playlist,
    PlaylistItem,
    PlaylistNavidromeSync,
    PlaylistSession,
    PlaylistSpotifySync,
    RadioSchedule,
    RecordBox,
    SeenRelease,
    SpotifyTrackCorrection,
    TelegramWorklistOffer,
    TelegramWorklistState,
    UpgradeDecision,
    WorkerEvent,
)

# testcontainers' ryuk reaper bind-mounts the docker socket, which colima rejects; our
# containers are context-managed (`with ...`), so the reaper is just a safety net.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")


@pytest.fixture(scope="session")
def pg_session_factory() -> Iterator[sessionmaker[Session]]:
    """A session factory backed by a real Postgres (schema via metadata.create_all)."""
    with PostgresContainer("postgres:16", driver="psycopg") as pg:
        engine = create_engine(pg.get_connection_url())
        Base.metadata.create_all(engine)
        yield make_session_factory(engine)
        engine.dispose()


@pytest.fixture
def clean_album_tables(pg_session_factory: sessionmaker[Session]) -> sessionmaker[Session]:
    """A session factory with the album tables emptied first (shared container is reused)."""
    with pg_session_factory() as session:
        session.execute(delete(AutofileRun))
        session.execute(delete(AlbumListItem))
        session.execute(delete(AlbumList))
        session.execute(delete(TelegramWorklistOffer))
        session.execute(delete(TelegramWorklistState))
        session.execute(delete(PlaylistNavidromeSync))
        session.execute(delete(PlaylistSpotifySync))
        session.execute(delete(SpotifyTrackCorrection))
        session.execute(delete(PlaylistItem))
        session.execute(delete(PlaylistSession))
        session.execute(delete(RadioSchedule))
        session.execute(delete(Playlist))
        session.execute(delete(UpgradeDecision))
        session.execute(delete(WorkerEvent))
        session.execute(delete(BeetsTrackCache))
        session.execute(delete(RecordBox))
        session.execute(delete(Box))
        session.execute(delete(BeetsAlbumCache))
        session.execute(delete(AlbumArt))
        session.execute(delete(PlayHistory))
        session.execute(delete(SeenRelease))
        session.execute(delete(PendingImport))
        session.execute(delete(JobRun))
        session.execute(delete(Album))
        session.commit()
    return pg_session_factory
