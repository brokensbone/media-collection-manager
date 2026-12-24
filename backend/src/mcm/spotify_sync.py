"""Keep a Spotify playlist in step with an MCM playlist."""

import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from .domain.track_match import MatchStatus
from .models import Playlist, PlaylistSpotifySync, RadioSchedule
from .playlist_sync import SyncResult, dirty_playlists, sync_status
from .ports.spotify import ReauthRequired
from .ports.spotify_api import SpotifyPlaylistWriter
from .spotify_match import SpotifyMatchService

log = logging.getLogger(__name__)

PLAYLIST_SCOPE = "playlist-modify-private"
DESCRIPTION = "Kept in sync by MCM. Changes made here are replaced."


class SpotifySyncError(Exception):
    pass


class SpotifyAuthorization(Protocol):
    def valid_access_token(self) -> str: ...

    def has_scope(self, scope: str) -> bool: ...


@dataclass
class SpotifySyncView:
    enabled: bool = False
    status: str = "disabled"
    playlist_url: str | None = None
    last_synced_at: datetime | None = None
    last_attempt_at: datetime | None = None
    error: str | None = None
    track_count: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)


def _view(row: PlaylistSpotifySync | None, edited_at: datetime) -> SpotifySyncView:
    if row is None:
        return SpotifySyncView()
    return SpotifySyncView(
        row.enabled,
        sync_status(row, edited_at),
        f"https://open.spotify.com/playlist/{row.remote_playlist_id}"
        if row.remote_playlist_id
        else None,
        row.last_synced_at,
        row.last_attempt_at,
        row.error,
        row.track_count,
        row.skipped,
    )


class SpotifyDestinationService:
    """Choose whether a playlist syncs, and read how that went."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def status(self, day: date) -> SpotifySyncView | None:
        with self._sf() as session:
            playlist = session.scalar(
                select(Playlist)
                .join(RadioSchedule, RadioSchedule.playlist_id == Playlist.id)
                .where(RadioSchedule.schedule_date == day)
            )
            if playlist is None:
                return None
            return _view(session.get(PlaylistSpotifySync, playlist.id), playlist.edited_at)

    def select(self, day: date, enabled: bool) -> SpotifySyncView | None:
        with self._sf() as session:
            # Lock the playlist to serialize first-time selection, before any row exists.
            playlist = session.scalar(
                select(Playlist)
                .join(RadioSchedule, RadioSchedule.playlist_id == Playlist.id)
                .where(RadioSchedule.schedule_date == day)
                .with_for_update(of=Playlist)
            )
            if playlist is None:
                return None
            row = session.get(PlaylistSpotifySync, playlist.id, with_for_update=True)
            if row is None:
                row = PlaylistSpotifySync(playlist_id=playlist.id)
                session.add(row)
            row.enabled = enabled
            row.synced_edit = None  # so choosing it again forces a fresh sync
            row.error = None
            session.commit()
            return _view(row, playlist.edited_at)


class SpotifySyncService:
    """Publishes dirty playlists. Edits and corrections are not blocked during the slow Spotify
    calls. One that arrives part-way leaves the playlist dirty for the next run."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        matcher: SpotifyMatchService,
        api: SpotifyPlaylistWriter,
        auth: SpotifyAuthorization,
    ) -> None:
        self._sf = session_factory
        self._matcher = matcher
        self._api = api
        self._auth = auth

    def sync_dirty(self, only: int | None = None) -> list[SyncResult]:
        with self._sf() as session:
            ids = dirty_playlists(session, PlaylistSpotifySync, only)
        results = []
        for playlist_id in ids:
            result = self._sync(playlist_id)
            if result is not None:
                results.append(result)
        return results

    def _sync(self, playlist_id: int) -> SyncResult | None:
        with self._sf() as session:
            playlist = session.get_one(Playlist, playlist_id)
            row = session.get_one(PlaylistSpotifySync, playlist_id, with_for_update=True)
            # Selection may have changed while this playlist waited in the batch.
            if not row.enabled:
                return None
            # Read before the tracks and corrections, to notice either changing from here on.
            name, edit, corrected_at = playlist.name, playlist.edited_at, row.corrected_at
            remote_id = row.remote_playlist_id
            row.last_attempt_at = datetime.now(UTC)
            session.commit()
        found: list[str] = []
        skipped: list[dict[str, Any]] = []
        error = None
        try:
            found, skipped = self._publish(playlist_id, name, remote_id)
        except ReauthRequired:
            error = "Reconnect Spotify"
        except SpotifySyncError as exc:
            error = str(exc)
        except httpx.HTTPStatusError as exc:
            log.warning("Spotify sync failed for playlist %s", playlist_id, exc_info=True)
            error = f"Spotify rejected the request ({exc.response.status_code})"
        except httpx.HTTPError:
            log.warning("Spotify sync failed for playlist %s", playlist_id, exc_info=True)
            error = "Could not reach Spotify"
        except Exception:
            log.exception("Spotify sync failed for playlist %s", playlist_id)
            error = "Unexpected error. Check the MCM log"
        with self._sf() as session:
            # Locked so a correction cannot land between the comparison and the commit.
            row = session.get_one(PlaylistSpotifySync, playlist_id, with_for_update=True)
            row.error = error
            if error is None:
                row.synced_edit = edit if row.corrected_at == corrected_at else None
                row.last_synced_at = datetime.now(UTC)
                row.track_count = len(found)
                row.skipped = skipped
            session.commit()
        if error is not None:
            return SyncResult(playlist_id, name, "spotify", "error", error=error)
        return SyncResult(playlist_id, name, "spotify", "synced", len(found), len(skipped))

    def _publish(
        self, playlist_id: int, name: str, remote_id: str | None
    ) -> tuple[list[str], list[dict[str, Any]]]:
        token = self._auth.valid_access_token()
        if not self._auth.has_scope(PLAYLIST_SCOPE):
            raise SpotifySyncError("Reconnect Spotify to let MCM edit private playlists")
        preview = self._matcher.preview_playlist(playlist_id)
        found = [t.spotify.id for t in preview.tracks if t.spotify]
        skipped = [asdict(t) for t in preview.tracks if t.status is not MatchStatus.matched]
        if not found:
            raise SpotifySyncError("No tracks were found on Spotify. The playlist was not changed")
        if remote_id is None:
            remote_id = self._api.create_private_playlist(token, name, DESCRIPTION)
            # Saved before adding tracks, whatever happens next, so a retry reuses it.
            with self._sf() as session:
                session.execute(
                    update(PlaylistSpotifySync)
                    .where(PlaylistSpotifySync.playlist_id == playlist_id)
                    .values(remote_playlist_id=remote_id)
                )
                session.commit()
        self._api.replace_playlist_tracks(token, remote_id, found)
        return found, skipped
