"""Keep a Navidrome playlist in step with an MCM playlist."""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .adapters.navidrome import NavidromeClient, NavidromeError, relative_path
from .models import Playlist, PlaylistNavidromeSync, RadioSchedule
from .playlist_sync import SyncResult, dirty_playlists, sync_status
from .radio_schedules import ScheduleError, playlist_paths

log = logging.getLogger(__name__)


@dataclass
class NavidromeSyncView:
    enabled: bool = False
    status: str = "disabled"
    playlist_id: str | None = None
    last_synced_at: datetime | None = None
    last_attempt_at: datetime | None = None
    error: str | None = None
    unmatched_paths: list[str] | None = None
    track_count: int = 0


def _view(row: PlaylistNavidromeSync | None, edited_at: datetime) -> NavidromeSyncView:
    if row is None:
        return NavidromeSyncView(unmatched_paths=[])
    return NavidromeSyncView(
        row.enabled,
        sync_status(row, edited_at),
        row.remote_playlist_id,
        row.last_synced_at,
        row.last_attempt_at,
        row.error,
        row.unmatched_paths,
        row.track_count,
    )


class NavidromeSyncService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def status(self, day: date) -> NavidromeSyncView | None:
        with self._sf() as session:
            playlist = session.scalar(
                select(Playlist)
                .join(RadioSchedule, RadioSchedule.playlist_id == Playlist.id)
                .where(RadioSchedule.schedule_date == day)
            )
            if playlist is None:
                return None
            return _view(session.get(PlaylistNavidromeSync, playlist.id), playlist.edited_at)

    def select(self, day: date, enabled: bool) -> NavidromeSyncView | None:
        with self._sf() as session:
            # Lock the playlist, which days can share, to serialize first-time selection too,
            # where no destination row exists yet.
            playlist = session.scalar(
                select(Playlist)
                .join(RadioSchedule, RadioSchedule.playlist_id == Playlist.id)
                .where(RadioSchedule.schedule_date == day)
                .with_for_update(of=Playlist)
            )
            if playlist is None:
                return None
            row = session.scalar(
                select(PlaylistNavidromeSync)
                .where(PlaylistNavidromeSync.playlist_id == playlist.id)
                .with_for_update()
            )
            if row is None:
                row = PlaylistNavidromeSync(playlist_id=playlist.id)
                session.add(row)
            row.enabled = enabled
            row.synced_edit = None  # so choosing it again forces a fresh sync
            row.error = None
            row.unmatched_paths = []
            session.commit()
            return _view(row, playlist.edited_at)

    def sync_dirty(self, client: NavidromeClient, only: int | None = None) -> list[SyncResult]:
        with self._sf() as session:
            ids = dirty_playlists(session, PlaylistNavidromeSync, only)
        if not ids:
            return []
        # One read of the whole library serves every playlist.
        index: dict[str, set[str]] | None = None
        index_error = ""
        try:
            index = client.song_index()
        except NavidromeError as exc:
            index_error = str(exc)
        except Exception:
            log.exception("Could not read Navidrome's songs")
            index_error = "Unexpected error. Check the MCM log"
        results = []
        for playlist_id in ids:
            result = self._sync(client, playlist_id, index, index_error)
            if result is not None:
                results.append(result)
        return results

    def _sync(
        self,
        client: NavidromeClient,
        playlist_id: int,
        index: dict[str, set[str]] | None,
        index_error: str,
    ) -> SyncResult | None:
        with self._sf() as session:
            playlist = session.get_one(Playlist, playlist_id)
            row = session.get_one(PlaylistNavidromeSync, playlist_id, with_for_update=True)
            # Selection may have changed while this playlist waited in the batch.
            if not row.enabled:
                return None
            # Read before the tracks: an edit from here on leaves the playlist dirty.
            name, edit, remote_id = playlist.name, playlist.edited_at, row.remote_playlist_id
            row.last_attempt_at = datetime.now(UTC)
            session.commit()
        unmatched: list[str] = []
        songs: list[str] = []
        error = None
        try:
            with self._sf() as session:
                paths = playlist_paths(session, playlist_id)
            if index is None:
                raise NavidromeError(index_error)
            matches = [index.get(relative_path(p) or "", set()) for p in paths]
            unmatched = [p for p, found in zip(paths, matches, strict=True) if len(found) != 1]
            if unmatched:
                raise NavidromeError("Missing or ambiguous files; playlist was not changed")
            songs = [next(iter(found)) for found in matches]
            remote_id = client.replace_playlist(name, remote_id, songs)
            client.verify_playlist(remote_id, songs)
        except (NavidromeError, ScheduleError) as exc:
            error = str(exc)
        except Exception:
            log.exception("Navidrome sync failed for playlist %s", playlist_id)
            error = "Unexpected error. Check the MCM log"
        with self._sf() as session:
            row = session.get_one(PlaylistNavidromeSync, playlist_id)
            row.remote_playlist_id = remote_id
            row.unmatched_paths = list(dict.fromkeys(unmatched))
            row.error = error
            if error is None:
                row.synced_edit = edit
                row.last_synced_at = datetime.now(UTC)
                row.track_count = len(songs)
            session.commit()
        if error is not None:
            return SyncResult(playlist_id, name, "navidrome", "error", error=error)
        return SyncResult(playlist_id, name, "navidrome", "synced", len(songs))
