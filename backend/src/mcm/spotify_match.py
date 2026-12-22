"""Find a playlist's tracks on Spotify, using saved corrections first. Never writes there."""

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import httpx
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from .adapters.album_repo import AlbumRepo
from .domain.track_match import (
    LibraryTrack,
    MatchResult,
    MatchStatus,
    SpotifyTrack,
    is_various,
    match_track,
    plain_title,
    same_artist,
)
from .models import (
    BeetsTrackCache,
    PlaylistItem,
    PlaylistSession,
    PlaylistSpotifySync,
    RadioSchedule,
    SpotifyTrackCorrection,
)
from .ports.spotify import AccessTokenProvider
from .ports.spotify_api import SpotifyAlbum, SpotifyTrackLookup
from .radio_schedules import PlaylistTrack, playlist_tracks

_TRACK_REFERENCE = re.compile(
    r"(?:spotify:track:|https://open\.spotify\.com/(?:intl-\w+/)?track/)?([A-Za-z0-9]{22})(?:\?.*)?"
)


class CorrectionError(Exception):
    pass


@dataclass
class SpotifyTrackView:
    id: str
    url: str
    artist: str
    title: str
    album: str
    duration_seconds: float


@dataclass
class TrackPreview:
    position: int
    item_id: str | None
    artist: str | None
    album: str | None
    title: str | None
    duration_seconds: float | None
    status: MatchStatus
    reason: str | None = None
    found_in: str | None = None  # linked_album, search or correction
    spotify: SpotifyTrackView | None = None
    candidates: list[SpotifyTrackView] = field(default_factory=list)


@dataclass
class PlaylistPreview:
    playlist_id: int
    matched: int
    ambiguous: int
    missing: int
    skipped: int
    tracks: list[TrackPreview]


def _track_view(track: SpotifyTrack) -> SpotifyTrackView:
    return SpotifyTrackView(
        track.id,
        f"https://open.spotify.com/track/{track.id}",
        ", ".join(track.artists),
        track.title,
        track.album,
        track.duration_seconds,
    )


class SpotifyMatchService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        repo: AlbumRepo,
        api: SpotifyTrackLookup,
        tokens: AccessTokenProvider,
    ) -> None:
        self._sf = session_factory
        self._repo = repo
        self._api = api
        self._tokens = tokens

    def preview(self, day: date) -> PlaylistPreview | None:
        with self._sf() as session:
            playlist_id = session.scalar(
                select(RadioSchedule.playlist_id).where(RadioSchedule.schedule_date == day)
            )
        return None if playlist_id is None else self.preview_playlist(playlist_id)

    def preview_playlist(self, playlist_id: int) -> PlaylistPreview:
        with self._sf() as session:
            tracks = playlist_tracks(session, playlist_id)
            corrections = {
                c.item_id: c
                for c in session.scalars(
                    select(SpotifyTrackCorrection).where(
                        SpotifyTrackCorrection.item_id.in_([t.item_id for t in tracks if t.item_id])
                    )
                )
            }
        # The database session is closed before the slow Spotify calls.
        links = self._album_links(tracks)
        token = self._tokens.valid_access_token()
        albums: dict[str, SpotifyAlbum | None] = {}
        results: dict[str, tuple[MatchResult, str | None]] = {}
        previews = []
        for position, row in enumerate(tracks):
            if row.track is None or row.item_id is None:
                previews.append(
                    TrackPreview(
                        position,
                        row.item_id,
                        row.artist,
                        row.album,
                        None,
                        None,
                        MatchStatus.missing,
                        "No longer in the MCM library",
                    )
                )
                continue
            if row.item_id not in results:
                correction = corrections.get(row.item_id)
                results[row.item_id] = (
                    self._corrected(token, correction)
                    if correction and correction.title == row.track.title
                    else self._match(token, row.track, links.get(row.beets_id or ""), albums)
                )
            result, found_in = results[row.item_id]
            previews.append(
                TrackPreview(
                    position,
                    row.item_id,
                    row.track.artist,
                    row.track.album,
                    row.track.title,
                    row.track.duration_seconds,
                    result.status,
                    result.reason,
                    found_in,
                    _track_view(result.track) if result.track else None,
                    [_track_view(c) for c in result.candidates],
                )
            )
        count = [p.status for p in previews].count
        return PlaylistPreview(
            playlist_id,
            count(MatchStatus.matched),
            count(MatchStatus.ambiguous),
            count(MatchStatus.missing),
            count(MatchStatus.skipped),
            previews,
        )

    def correct(self, item_id: str, reference: str | None) -> bool:
        """Remember a Spotify track for a library track, or None to always skip it.
        Returns False if the library has no such track."""
        with self._sf() as session:
            local = session.get(BeetsTrackCache, item_id)
            if local is None:
                return False
        track_id = None
        if reference is not None:
            parsed = _TRACK_REFERENCE.fullmatch(reference.strip())
            if parsed is None:
                raise CorrectionError("Not a Spotify track link or ID")
            track_id = parsed[1]
            if self._api.track(self._tokens.valid_access_token(), track_id) is None:
                raise CorrectionError("Spotify has no such track")
        with self._sf() as session:
            session.merge(
                SpotifyTrackCorrection(
                    item_id=item_id, title=local.title, spotify_track_id=track_id
                )
            )
            self._mark_playlists_dirty(session, item_id)
            session.commit()
        return True

    def remove_correction(self, item_id: str) -> bool:
        with self._sf() as session:
            correction = session.get(SpotifyTrackCorrection, item_id)
            if correction is None:
                return False
            session.delete(correction)
            self._mark_playlists_dirty(session, item_id)
            session.commit()
        return True

    @staticmethod
    def _mark_playlists_dirty(session: Session, item_id: str) -> None:
        album = (
            select(BeetsTrackCache.beets_id)
            .where(BeetsTrackCache.item_id == item_id)
            .scalar_subquery()
        )
        session.execute(
            update(PlaylistSpotifySync)
            .where(
                PlaylistSpotifySync.playlist_id.in_(
                    select(PlaylistSession.playlist_id)
                    .join(PlaylistItem, PlaylistItem.session_id == PlaylistSession.id)
                    .where(
                        or_(
                            PlaylistItem.item_id == item_id,
                            (PlaylistItem.kind == "album") & (PlaylistItem.beets_id == album),
                        )
                    )
                )
            )
            .values(synced_edit=None, corrected_at=datetime.now(UTC))
        )

    def _corrected(
        self, token: str, correction: SpotifyTrackCorrection
    ) -> tuple[MatchResult, str | None]:
        if correction.spotify_track_id is None:
            return MatchResult(MatchStatus.skipped, "You chose to skip this track"), "correction"
        track = self._api.track(token, correction.spotify_track_id)
        if track is None:
            return MatchResult(
                MatchStatus.missing, "The corrected track is no longer on Spotify"
            ), "correction"
        return MatchResult(MatchStatus.matched, track=track), "correction"

    def _album_links(self, tracks: list[PlaylistTrack]) -> dict[str, str]:
        """Beets album id to linked Spotify album id, joined the way the Owned view does."""
        by_rgid = self._repo.enrichment_by_release_group()
        by_beets = self._repo.enrichment_by_beets_id()
        links = {}
        for row in tracks:
            if row.beets_id is None:
                continue
            for match in (by_rgid.get(row.release_group_id or ""), by_beets.get(row.beets_id)):
                if match and match.spotify_id:
                    links[row.beets_id] = match.spotify_id
                    break
        return links

    def _match(
        self,
        token: str,
        track: LibraryTrack,
        album_id: str | None,
        albums: dict[str, SpotifyAlbum | None],
    ) -> tuple[MatchResult, str | None]:
        linked: MatchResult | None = None
        if album_id is not None:
            if album_id not in albums:
                albums[album_id] = self._album(token, album_id)
            album = albums[album_id]
            # Some links are an unchecked top search result, so the album can be someone else's.
            if album is not None and same_artist(track.artist, album.artists):
                linked = match_track(track, album.tracks, check_artist=False)
                if linked.status is MatchStatus.matched:
                    return linked, "linked_album"
        if is_various(track.artist):
            # Only the album artist is known, so a search result's artist cannot be checked.
            return linked or MatchResult(
                MatchStatus.missing, "Compilation track with no usable Spotify album link"
            ), "linked_album" if linked else None
        searched = match_track(
            track, self._api.search_tracks(token, plain_title(track.title), track.artist)
        )
        if linked and linked.candidates and searched.status is not MatchStatus.matched:
            return linked, "linked_album"  # the more specific explanation
        return searched, "search" if searched.track or searched.candidates else None

    def _album(self, token: str, album_id: str) -> SpotifyAlbum | None:
        try:
            return self._api.album_tracks(token, album_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None  # withdrawn from Spotify; fall back to search
            raise
