"""Bring the Navidrome and Spotify copies of edited playlists up to date, when asked to."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from .models import Playlist, PlaylistNavidromeSync, PlaylistSpotifySync, RadioSchedule

_LOCK = 0x6D636D01  # any constant that no other advisory lock in this database uses


@dataclass
class SyncResult:
    playlist_id: int
    playlist: str
    destination: str
    status: str  # synced or error
    track_count: int = 0
    skipped: int = 0
    error: str | None = None


def sync_status(row: PlaylistNavidromeSync | PlaylistSpotifySync, edited_at: datetime) -> str:
    if not row.enabled:
        return "disabled"
    if row.synced_edit == edited_at:
        return "synced"
    return "error" if row.error else "dirty"


def dirty_playlists(
    session: Session,
    destination: type[PlaylistNavidromeSync] | type[PlaylistSpotifySync],
    only: int | None,
) -> list[int]:
    query = (
        select(Playlist.id)
        .join(destination, destination.playlist_id == Playlist.id)
        .where(
            destination.enabled.is_(True),
            destination.synced_edit.is_distinct_from(Playlist.edited_at),
        )
        .order_by(Playlist.id)
    )
    if only is not None:
        query = query.where(Playlist.id == only)
    return list(session.scalars(query))


class PlaylistSyncService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        destinations: list[Callable[[int | None], list[SyncResult]]],
    ) -> None:
        self._sf = session_factory
        self._destinations = destinations

    def sync_all(self) -> list[SyncResult]:
        return self._run(None)

    def sync_day(self, day: date) -> list[SyncResult] | None:
        with self._sf() as session:
            playlist_id = session.scalar(
                select(RadioSchedule.playlist_id).where(RadioSchedule.schedule_date == day)
            )
        return None if playlist_id is None else self._run(playlist_id)

    def _run(self, only: int | None) -> list[SyncResult]:
        with self._sf() as lock:
            # One run at a time across the API and worker, or two could each create a remote
            # playlist. A second run waits, then finds nothing left to do. Playlist edits do
            # not take this lock. It is released when the session closes.
            lock.execute(select(func.pg_advisory_xact_lock(_LOCK)))
            return [result for sync in self._destinations for result in sync(only)]
