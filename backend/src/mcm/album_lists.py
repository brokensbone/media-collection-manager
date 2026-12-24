"""Album lists: other people's picks, matched to Spotify, MusicBrainz and the library.

A list never touches the Spotify library. An album only gets an `album` row once there is a
verdict on it, so an undecided list stays out of every worklist, and a verdict given here is the
same one Releases, Decide and Acquire see.
"""

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Any

import httpx
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from .adapters.album_repo import AlbumRepo
from .domain.album_lists import album_key, distinct_albums, match_album, parse_albums
from .models import Album, AlbumList, AlbumListItem, AlbumState, BeetsAlbumCache, Provenance
from .ports.events import EventSink
from .ports.musicbrainz import MusicBrainzResolver
from .ports.spotify import AccessTokenProvider, ReauthRequired
from .ports.spotify_api import SpotifyAlbumLookup

log = logging.getLogger(__name__)

# MusicBrainz calls already retry, so this many failures in a row means it is down.
_MUSICBRAINZ_FAILURES = 3
_PRIORITY = [
    AlbumState.suggested,
    AlbumState.saved,
    AlbumState.dismissed,
    AlbumState.wanted,
    AlbumState.owned,
]


class AlreadyOwned(Exception):
    pass


@dataclass
class ListView:
    id: int
    title: str
    source_url: str | None
    count: int


@dataclass
class EntryView:
    list_id: int
    position: int


@dataclass
class Suggestion:
    artist: str
    title: str


@dataclass
class ListedAlbum:
    """One distinct album, however many lists it is on."""

    item_id: int  # any one of its list entries; names the album in the actions
    artist: str
    title: str
    year: int | None
    art_url: str | None
    spotify_id: str | None
    mb_releasegroup_id: str | None
    state: str  # new, saved, wanted, owned or dismissed
    tracks_played: int
    matched: bool
    suggestion: Suggestion | None
    lists: list[EntryView]


@dataclass
class AlbumLists:
    matching: bool
    error: str | None
    lists: list[ListView]
    albums: list[ListedAlbum]


@dataclass
class _Group:
    items: list[AlbumListItem]
    keys: set[str]
    album: Album | None = None
    in_library: bool = False

    @property
    def owned(self) -> bool:
        return self.in_library or bool(self.album and self.album.state == AlbumState.owned)

    @property
    def spotify(self) -> dict[str, Any] | None:
        return next((i.spotify for i in self.items if i.spotify), None)

    @property
    def release_group(self) -> str | None:
        return next((i.mb_releasegroup_id for i in self.items if i.mb_releasegroup_id), None)


def _keys(artist: str, title: str, spotify_id: str | None, release_group: str | None) -> set[str]:
    """Everything that identifies an album. Two rows sharing any of these are the same album."""
    keys = {f"name:{album_key(artist, title)}"}
    if spotify_id:
        keys.add(f"spotify:{spotify_id}")
    if release_group:
        keys.add(f"mb:{release_group}")
    return keys


def _item_keys(item: AlbumListItem) -> set[str]:
    spotify_id = item.spotify["spotify_id"] if item.spotify else None
    return _keys(item.artist, item.title, spotify_id, item.mb_releasegroup_id)


def _group(items: Iterable[AlbumListItem]) -> list[_Group]:
    by_key: dict[str, _Group] = {}
    groups: dict[int, _Group] = {}
    for item in items:
        group = _Group([item], _item_keys(item))
        # One entry can link groups that looked separate, so fold in every group it touches.
        for other in {id(g): g for k in group.keys if (g := by_key.get(k))}.values():
            group.items = other.items + group.items
            group.keys |= other.keys
            del groups[id(other)]
        groups[id(group)] = group
        by_key.update(dict.fromkeys(group.keys, group))
    return list(groups.values())


def _load_groups(session: Session) -> list[_Group]:
    items = session.scalars(
        select(AlbumListItem).order_by(AlbumListItem.list_id, AlbumListItem.position)
    )
    groups = _group(items)
    if not groups:
        return []
    albums: dict[str, list[Album]] = defaultdict(list)
    for album in session.scalars(select(Album)):
        for key in _keys(album.artist, album.title, album.spotify_id, album.mb_releasegroup_id):
            albums[key].append(album)
    library: set[str] = set()
    for artist, title, release_group in session.execute(
        select(BeetsAlbumCache.artist, BeetsAlbumCache.title, BeetsAlbumCache.mb_releasegroup_id)
    ):
        library |= _keys(artist, title, None, release_group)
    for group in groups:
        found = [a for key in group.keys for a in albums.get(key, [])]
        group.album = max(found, key=lambda a: (_PRIORITY.index(a.state), a.id), default=None)
        group.in_library = not group.keys.isdisjoint(library)
    return groups


def _lock(session: Session) -> None:
    """Serialise verdicts: a double click must not create two album rows."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('album-lists'))"))


def _find(session: Session, item_id: int) -> _Group | None:
    return next((g for g in _load_groups(session) if any(i.id == item_id for i in g.items)), None)


@dataclass
class AlbumListService:
    session_factory: sessionmaker[Session]
    repo: AlbumRepo
    api: SpotifyAlbumLookup
    tokens: AccessTokenProvider
    resolver: MusicBrainzResolver
    events: EventSink
    _matching: Lock = field(default_factory=Lock)
    _error: str | None = None

    def view(self) -> AlbumLists:
        plays = self.repo.play_stats_by_album()
        with self.session_factory() as session:
            counts = dict(
                session.execute(
                    select(AlbumListItem.list_id, func.count()).group_by(AlbumListItem.list_id)
                ).all()
            )
            lists = [
                ListView(row.id, row.title, row.source_url, counts.get(row.id, 0))
                for row in session.scalars(select(AlbumList).order_by(AlbumList.id.desc()))
            ]
            albums = [self._view(group, plays) for group in _load_groups(session)]
        return AlbumLists(self._matching.locked(), self._error, lists, albums)

    @staticmethod
    def _view(group: _Group, plays: dict[str, Any]) -> ListedAlbum:
        first, album = group.items[0], group.album
        spotify = group.spotify or {}
        ids = {i.spotify["spotify_id"] for i in group.items if i.spotify}
        if album and album.spotify_id:
            ids.add(album.spotify_id)
        if group.owned:
            state = "owned"
        elif album is None or album.state == AlbumState.suggested:
            state = "new"
        else:
            state = album.state.value
        near = next((i.suggestion for i in group.items if i.suggestion), None)
        return ListedAlbum(
            item_id=first.id,
            artist=first.artist,
            title=first.title,
            year=spotify.get("release_year"),
            art_url=spotify.get("art_url"),
            spotify_id=spotify.get("spotify_id") or (album.spotify_id if album else None),
            mb_releasegroup_id=group.release_group or (album.mb_releasegroup_id if album else None),
            state=state,
            tracks_played=max((plays[i].distinct_tracks for i in ids if i in plays), default=0),
            matched=all(i.matched_at for i in group.items),
            suggestion=Suggestion(**near) if near and not spotify else None,
            lists=[EntryView(i.list_id, i.position) for i in group.items],
        )

    def add(self, title: str, source_url: str | None, albums: str | list[tuple[str, str]]) -> int:
        """`albums` is pasted text, or artist and title pairs."""
        parsed = parse_albums(albums) if isinstance(albums, str) else distinct_albums(albums)
        if not parsed:
            raise ValueError("Give at least one album")
        with self.session_factory.begin() as session:
            row = AlbumList(title=title, source_url=source_url)
            session.add(row)
            session.flush()
            session.add_all(
                AlbumListItem(list_id=row.id, position=n, artist=artist, title=name)
                for n, (artist, name) in enumerate(parsed, 1)
            )
            list_id = row.id
        self.events.emit(
            job="album_lists", type="added", message=f"Added list · {title} · {len(parsed)} albums"
        )
        return list_id

    def remove(self, list_id: int) -> bool:
        """Forget a list. Verdicts on its albums stay."""
        with self.session_factory.begin() as session:
            row = session.get(AlbumList, list_id)
            if row is None:
                return False
            session.delete(row)
        return True

    # --- verdicts ---

    def want(self, item_id: int) -> bool:
        return self._decide(item_id, AlbumState.wanted)

    def dismiss(self, item_id: int) -> bool:
        return self._decide(item_id, AlbumState.dismissed)

    def _decide(self, item_id: int, state: AlbumState) -> bool:
        with self.session_factory.begin() as session:
            _lock(session)
            group = _find(session, item_id)
            if group is None:
                return False
            if group.owned:
                raise AlreadyOwned
            album = group.album
            if album is not None and album.state == state:
                return True
            if album is None:
                spotify = group.spotify or {}
                album = Album(
                    spotify_id=spotify.get("spotify_id"),
                    mb_releasegroup_id=group.release_group,
                    artist=spotify.get("artist") or group.items[0].artist,
                    artist_id=spotify.get("artist_id"),
                    title=spotify.get("title") or group.items[0].title,
                    upc=spotify.get("upc"),
                    art_url=spotify.get("art_url"),
                    album_type=spotify.get("album_type"),
                    release_year=spotify.get("release_year"),
                    provenance=Provenance.manual,
                )
                session.add(album)
            album.state = state
            album.verdict_at = datetime.now(UTC)
            album.snoozed_until = None
            session.flush()
            album_id, label = album.id, f"{album.artist} — {album.title}"
        verb = "Added to Acquire" if state == AlbumState.wanted else "Not interested"
        self.events.emit(
            job="album_lists", type=state.value, message=f"{verb} · {label}", album_id=album_id
        )
        return True

    def undo(self, item_id: int) -> bool:
        """Take back a verdict, returning the album to where it was before one."""
        with self.session_factory.begin() as session:
            _lock(session)
            group = _find(session, item_id)
            if group is None:
                return False
            if group.owned:
                raise AlreadyOwned
            album = group.album
            if album is None or album.state not in (AlbumState.wanted, AlbumState.dismissed):
                return True
            if album.saved_at is not None or album.provenance == Provenance.spotify_save:
                album.state = AlbumState.saved
            elif album.provenance == Provenance.artist_watch:
                album.state = AlbumState.suggested
            else:  # the row only existed to hold the verdict
                session.delete(album)
                return True
            album.verdict_at = None
        return True

    # --- matching ---

    def correct(self, item_id: int, artist: str, title: str) -> bool:
        """Fix an album's name wherever it is spelled this way, and match it afresh."""
        with self.session_factory.begin() as session:
            item = session.get(AlbumListItem, item_id)
            if item is None:
                return False
            old = album_key(item.artist, item.title)
            for other in session.scalars(select(AlbumListItem)):
                if album_key(other.artist, other.title) == old:
                    other.artist, other.title = artist, title
                    other.spotify = other.mb_releasegroup_id = None
                    other.suggestion = other.matched_at = None
        return True

    def retry(self) -> None:
        """Queue every album still missing a Spotify or MusicBrainz match."""
        with self.session_factory.begin() as session:
            session.execute(
                update(AlbumListItem)
                .where(
                    or_(
                        AlbumListItem.spotify.is_(None),
                        AlbumListItem.mb_releasegroup_id.is_(None),
                    )
                )
                .values(matched_at=None)
            )

    def match_pending(self) -> None:
        """Match everything unmatched. Runs after the response, as MusicBrainz allows one call a
        second. A second caller waits its turn, then picks up whatever is left."""
        with self._matching:
            self._error = None
            tried: set[int] = set()
            failures = 0
            while item := self._next(tried):
                tried.add(item.id)
                try:
                    done = self._match(item)
                except ReauthRequired:
                    self._error = "Spotify needs reconnecting."
                    return
                except httpx.HTTPError:
                    log.warning("album list matching stopped: Spotify unavailable", exc_info=True)
                    self._error = "Spotify is not responding."
                    return
                failures = 0 if done else failures + 1
                if not done:
                    self._error = "MusicBrainz is not responding."
                if failures == _MUSICBRAINZ_FAILURES:
                    return

    def _next(self, tried: set[int]) -> AlbumListItem | None:
        with self.session_factory() as session:
            return session.scalar(
                select(AlbumListItem)
                .where(AlbumListItem.matched_at.is_(None), AlbumListItem.id.not_in(tried))
                .order_by(AlbumListItem.list_id, AlbumListItem.position)
                .limit(1)
            )

    def _match(self, item: AlbumListItem) -> bool:
        """Returns False if MusicBrainz failed, which leaves the item to be retried."""
        key = album_key(item.artist, item.title)
        with self.session_factory() as session:
            for other in session.scalars(
                select(AlbumListItem).where(AlbumListItem.matched_at.is_not(None))
            ):
                if album_key(other.artist, other.title) == key:
                    self._store(
                        item, other.spotify, other.mb_releasegroup_id, other.suggestion, True
                    )
                    return True
        spotify = item.spotify
        suggestion: dict[str, str] | None = None
        if spotify is None:
            token = self.tokens.valid_access_token()
            match, near = match_album(
                item.artist,
                item.title,
                self.api.search_albums(token, f"{item.artist} {item.title}"),
            )
            if match:
                # Search results leave out the barcode, the surest route to MusicBrainz.
                full = asdict(self.api.album(token, match.spotify_id))
                spotify = {k: v for k, v in full.items() if k != "added_at"}
            elif near:
                suggestion = {"artist": near.artist, "title": near.title}
        release_group = item.mb_releasegroup_id
        done = True
        if release_group is None:
            found = spotify or {}
            try:
                release_group = self.resolver.resolve(
                    upc=found.get("upc"),
                    isrcs=[],
                    artist=found.get("artist") or item.artist,
                    title=found.get("title") or item.title,
                )
            except httpx.HTTPError:
                log.warning("album list: MusicBrainz lookup failed", exc_info=True)
                done = False
        self._store(item, spotify, release_group, suggestion, done)
        return done

    def _store(
        self,
        item: AlbumListItem,
        spotify: dict[str, Any] | None,
        release_group: str | None,
        suggestion: dict[str, str] | None,
        done: bool,
    ) -> None:
        with self.session_factory.begin() as session:
            row = session.get(AlbumListItem, item.id, with_for_update=True)
            # Removed or renamed while it was being looked up.
            if row is None or (row.artist, row.title) != (item.artist, item.title):
                return
            row.spotify = spotify
            row.mb_releasegroup_id = release_group
            row.suggestion = suggestion
            row.matched_at = datetime.now(UTC) if done else None
