from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ..domain.track_match import SpotifyTrack


@dataclass
class SavedAlbum:
    spotify_id: str
    artist: str
    artist_id: str | None
    title: str
    upc: str | None
    added_at: datetime | None
    art_url: str | None
    album_type: str | None = None
    release_year: int | None = None


@dataclass
class Play:
    spotify_track_id: str
    spotify_album_id: str | None
    played_at: datetime


@dataclass
class SpotifyAlbum:
    artists: list[str]
    tracks: list[SpotifyTrack]


class SpotifyTrackLookup(Protocol):
    """The reads needed to match library tracks to Spotify."""

    def album_tracks(self, access_token: str, album_id: str) -> SpotifyAlbum: ...

    def search_tracks(self, access_token: str, title: str, artist: str) -> list[SpotifyTrack]: ...

    def track(self, access_token: str, track_id: str) -> SpotifyTrack | None: ...


class SpotifyAlbumLookup(Protocol):
    """The reads needed to find a named album on Spotify."""

    def search_albums(self, access_token: str, query: str) -> list[SavedAlbum]: ...

    def album(self, access_token: str, album_id: str) -> SavedAlbum: ...


class SpotifyPlaylistWriter(Protocol):
    def create_private_playlist(self, access_token: str, name: str, description: str) -> str: ...

    def replace_playlist_tracks(
        self, access_token: str, playlist_id: str, track_ids: list[str]
    ) -> None: ...


class SpotifyApiClient(Protocol):
    """Read-only Spotify data we depend on (SPEC §4). Base URL is injected (§14)."""

    def saved_albums(self, access_token: str) -> Iterable[SavedAlbum]: ...

    def search_album(self, access_token: str, query: str) -> SavedAlbum | None: ...

    def album_isrcs(self, access_token: str, album_id: str) -> list[str]: ...

    def recently_played(self, access_token: str) -> list[Play]: ...

    def followed_artist_ids(self, access_token: str) -> list[str]: ...

    def artist_albums(self, access_token: str, artist_id: str) -> list[SavedAlbum]: ...

    def save_album(self, access_token: str, spotify_album_id: str) -> None: ...
