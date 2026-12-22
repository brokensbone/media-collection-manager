"""Keep a private Spotify playlist in step with an MCM playlist."""

import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from .domain.track_match import MatchStatus
from .models import Playlist, PlaylistSpotifySync, RadioSchedule
from .ports.spotify import ReauthRequired
from .ports.spotify_api import SpotifyPlaylistWriter
from .spotify_match import SpotifyMatchService

log = logging.getLogger(__name__)

PLAYLIST_SCOPE = "playlist-modify-private"
DESCRIPTION = "Kept in sync by MCM. Changes made here are replaced."
# Matching costs about one request per album, so failures wait rather than retry every poll.
RETRY_AFTER = timedelta(minutes=15)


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


def _view(row: PlaylistSpotifySync | None) -> SpotifySyncView:
    if row is None:
        return SpotifySyncView()
    return SpotifySyncView(
        row.enabled,
        row.status,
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
    """The API's side: choose whether a playlist syncs, and read how that went."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def status(self, day: date) -> SpotifySyncView | None:
        with self._sf() as session:
            playlist_id = session.scalar(
                select(RadioSchedule.playlist_id).where(RadioSchedule.schedule_date == day)
            )
            if playlist_id is None:
                return None
            return _view(session.get(PlaylistSpotifySync, playlist_id))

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
                row = PlaylistSpotifySync(playlist_id=playlist.id, revision=0)
                session.add(row)
            row.enabled = enabled
            row.status = "pending" if enabled else "disabled"
            row.revision += 1
            row.error = None
            session.commit()
            return _view(row)


class SpotifySyncService:
    """The worker's side. No database lock is held during the slow Spotify calls: `revision`
    changes with every edit, so a sync overtaken by one leaves the playlist pending."""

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

    def sync_pending(self) -> None:
        with self._sf() as session:
            due = session.scalars(
                select(PlaylistSpotifySync.playlist_id)
                .where(
                    PlaylistSpotifySync.enabled.is_(True),
                    or_(
                        PlaylistSpotifySync.status == "pending",
                        and_(
                            PlaylistSpotifySync.status == "error",
                            PlaylistSpotifySync.last_attempt_at < datetime.now(UTC) - RETRY_AFTER,
                        ),
                    ),
                )
                .order_by(PlaylistSpotifySync.playlist_id)
            ).all()
        for playlist_id in due:
            self._sync(playlist_id)

    def _sync(self, playlist_id: int) -> None:
        with self._sf() as session:
            row = session.get(PlaylistSpotifySync, playlist_id)
            if row is None or not row.enabled:
                return
            revision, remote_id = row.revision, row.remote_playlist_id
            name = session.get_one(Playlist, playlist_id).name
            row.last_attempt_at = datetime.now(UTC)
            session.commit()
        try:
            result = self._publish(playlist_id, name, remote_id)
        except ReauthRequired:
            result = {"status": "error", "error": "Reconnect Spotify"}
        except SpotifySyncError as exc:
            result = {"status": "error", "error": str(exc)}
        except httpx.HTTPStatusError as exc:
            log.warning("Spotify sync failed for playlist %s", playlist_id, exc_info=True)
            code = exc.response.status_code
            result = {"status": "error", "error": f"Spotify rejected the request ({code})"}
        except httpx.HTTPError:
            log.warning("Spotify sync failed for playlist %s", playlist_id, exc_info=True)
            result = {"status": "error", "error": "Could not reach Spotify"}
        with self._sf() as session:
            session.execute(
                update(PlaylistSpotifySync)
                .where(
                    PlaylistSpotifySync.playlist_id == playlist_id,
                    PlaylistSpotifySync.revision == revision,
                )
                .values(**result)
            )
            session.commit()

    def _publish(self, playlist_id: int, name: str, remote_id: str | None) -> dict[str, Any]:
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
        return {
            "status": "synced",
            "error": None,
            "last_synced_at": datetime.now(UTC),
            "track_count": len(found),
            "skipped": skipped,
        }
