"""Radio schedules expressed only in stable MCM catalogue identifiers."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import ColumnElement, case, delete, distinct, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from .domain.track_match import LibraryTrack
from .models import (
    BeetsAlbumCache,
    BeetsTrackCache,
    Playlist,
    PlaylistItem,
    PlaylistNavidromeSync,
    PlaylistSession,
    PlaylistSpotifySync,
    RadioSchedule,
)


class ScheduleError(Exception):
    pass


@dataclass
class ScheduleItemInput:
    kind: str
    beets_id: str | None
    item_id: str | None


@dataclass
class ScheduleSessionInput:
    kind: str
    title: str
    starts_at: str | None
    note: str | None
    items: list[ScheduleItemInput]


@dataclass
class ScheduleInput:
    note: str | None
    sessions: list[ScheduleSessionInput]


@dataclass
class ScheduleItemView:
    position: int
    kind: str
    beets_id: str | None
    item_id: str | None
    artist: str | None
    title: str
    duration_seconds: float | None
    tracks: list["ScheduleItemView"] | None = None


@dataclass
class ScheduleSessionView:
    position: int
    kind: str
    title: str
    starts_at: str | None
    note: str | None
    duration_seconds: float
    items: list[ScheduleItemView]


@dataclass
class ScheduleView:
    schedule_date: date
    note: str | None
    duration_seconds: float
    sessions: list[ScheduleSessionView]


@dataclass
class ScheduleSummary:
    schedule_date: date
    note: str | None
    session_count: int
    duration_seconds: float


def radio_playlist_name(schedule_date: date) -> str:
    return f"MCM Radio — {schedule_date.isoformat()}"


def queue_spotify_sync(session: Session, which: ColumnElement[bool]) -> None:
    session.execute(
        update(PlaylistSpotifySync)
        .where(which, PlaylistSpotifySync.enabled.is_(True))
        .values(status="pending", error=None, revision=PlaylistSpotifySync.revision + 1)
    )


def playlist_paths(session: Session, playlist_id: int) -> list[str]:
    """Expand a playlist into its playable file paths, in order."""
    sessions = session.scalars(
        select(PlaylistSession)
        .where(PlaylistSession.playlist_id == playlist_id)
        .order_by(PlaylistSession.position)
    ).all()
    paths: list[str] = []
    for segment in sessions:
        selections = session.scalars(
            select(PlaylistItem)
            .where(PlaylistItem.session_id == segment.id)
            .order_by(PlaylistItem.position)
        ).all()
        if not selections:
            raise ScheduleError(f"session {segment.position + 1} has no selections")
        for selection in selections:
            if selection.kind == "track":
                track = session.get(BeetsTrackCache, selection.item_id)
                if track is None or not track.path:
                    raise ScheduleError(f"unavailable playable track {selection.item_id}")
                paths.append(track.path)
            elif selection.kind == "album":
                tracks = session.scalars(
                    select(BeetsTrackCache)
                    .where(BeetsTrackCache.beets_id == selection.beets_id)
                    .order_by(
                        BeetsTrackCache.disc.nulls_last(),
                        BeetsTrackCache.track.nulls_last(),
                    )
                ).all()
                if not tracks:
                    raise ScheduleError(f"unavailable playable album {selection.beets_id}")
                if any(not track.path for track in tracks):
                    raise ScheduleError(f"unavailable playable album {selection.beets_id}")
                paths.extend(track.path for track in tracks)
            else:
                raise ScheduleError(f"unknown schedule selection kind {selection.kind}")
    if not paths:
        raise ScheduleError("schedule has no playable tracks")
    return paths


@dataclass
class PlaylistTrack:
    """One track of an expanded playlist. `track` is None if it has left the library."""

    beets_id: str | None
    item_id: str | None
    release_group_id: str | None = None
    artist: str | None = None
    album: str | None = None
    track: LibraryTrack | None = None


def playlist_tracks(session: Session, playlist_id: int) -> list[PlaylistTrack]:
    """Expand a playlist into its tracks, in order. Unlike `playlist_paths`, which must not
    play a partial programme, this keeps a placeholder for anything no longer in the library."""
    selections = session.scalars(
        select(PlaylistItem)
        .join(PlaylistSession, PlaylistSession.id == PlaylistItem.session_id)
        .where(PlaylistSession.playlist_id == playlist_id)
        .order_by(PlaylistSession.position, PlaylistItem.position)
    ).all()
    expanded: list[PlaylistTrack] = []
    for selection in selections:
        if selection.kind == "track":
            found = session.get(BeetsTrackCache, selection.item_id)
            rows = [found] if found else []
        else:
            rows = list(
                session.scalars(
                    select(BeetsTrackCache)
                    .where(BeetsTrackCache.beets_id == selection.beets_id)
                    .order_by(BeetsTrackCache.disc.nulls_last(), BeetsTrackCache.track.nulls_last())
                )
            )
        if not rows:
            lost = session.get(BeetsAlbumCache, selection.beets_id) if selection.beets_id else None
            expanded.append(
                PlaylistTrack(
                    selection.beets_id,
                    selection.item_id,
                    artist=lost.artist if lost else None,
                    album=lost.title if lost else None,
                )
            )
        for row in rows:
            album = session.get_one(BeetsAlbumCache, row.beets_id)
            expanded.append(
                PlaylistTrack(
                    row.beets_id,
                    row.item_id,
                    album.mb_releasegroup_id,
                    album.artist,
                    album.title,
                    LibraryTrack(
                        album.artist,
                        album.title,
                        row.title,
                        row.duration_seconds,
                        row.disc,
                        row.track,
                    ),
                )
            )
    return expanded


class RadioScheduleService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def list_schedules(self) -> list[ScheduleSummary]:
        with self._sf() as session:
            album_durations = (
                select(
                    BeetsTrackCache.beets_id.label("beets_id"),
                    func.sum(BeetsTrackCache.duration_seconds).label("duration"),
                )
                .group_by(BeetsTrackCache.beets_id)
                .subquery()
            )
            duration = case(
                (PlaylistItem.kind == "track", BeetsTrackCache.duration_seconds),
                (PlaylistItem.kind == "album", album_durations.c.duration),
                else_=None,
            )
            rows = session.execute(
                select(
                    RadioSchedule.schedule_date,
                    Playlist.note,
                    func.count(distinct(PlaylistSession.id)),
                    func.coalesce(func.sum(duration), 0.0),
                )
                .join(Playlist, Playlist.id == RadioSchedule.playlist_id)
                .outerjoin(PlaylistSession, PlaylistSession.playlist_id == Playlist.id)
                .outerjoin(PlaylistItem, PlaylistItem.session_id == PlaylistSession.id)
                .outerjoin(
                    BeetsTrackCache,
                    (PlaylistItem.kind == "track")
                    & (PlaylistItem.item_id == BeetsTrackCache.item_id),
                )
                .outerjoin(
                    album_durations,
                    (PlaylistItem.kind == "album")
                    & (PlaylistItem.beets_id == album_durations.c.beets_id),
                )
                .group_by(RadioSchedule.id, RadioSchedule.schedule_date, Playlist.note)
                .order_by(RadioSchedule.schedule_date.desc())
            ).all()
            return [
                ScheduleSummary(day, note, count, float(seconds))
                for day, note, count, seconds in rows
            ]

    def get(self, schedule_date: date) -> ScheduleView | None:
        with self._sf() as session:
            schedule = session.scalar(
                select(RadioSchedule).where(RadioSchedule.schedule_date == schedule_date)
            )
            return self._view(session, schedule) if schedule else None

    def playable_paths(self, schedule_date: date) -> list[str] | None:
        """Resolve a dated plan immediately before loading it into MPD.

        Paths remain an internal worker concern: the schedule API and its stored selections
        continue to use only catalogue identifiers.
        """
        with self._sf() as session:
            schedule = session.scalar(
                select(RadioSchedule).where(RadioSchedule.schedule_date == schedule_date)
            )
            if schedule is None:
                return None
            return playlist_paths(session, schedule.playlist_id)

    def replace(self, schedule_date: date, input: ScheduleInput) -> ScheduleView:
        """Edit the day's playlist, creating one for a new day. Days sharing it change too."""
        self._validate(input)
        with self._sf() as session:
            schedule = session.scalar(
                select(RadioSchedule).where(RadioSchedule.schedule_date == schedule_date)
            )
            if schedule is None:
                playlist = Playlist(name=radio_playlist_name(schedule_date), note=input.note)
                session.add(playlist)
                session.flush()
                schedule = RadioSchedule(schedule_date=schedule_date, playlist_id=playlist.id)
                session.add(schedule)
            else:
                playlist = session.get_one(Playlist, schedule.playlist_id)
                session.execute(
                    delete(PlaylistSession).where(PlaylistSession.playlist_id == playlist.id)
                )
                playlist.note = input.note

            for session_position, session_input in enumerate(input.sessions):
                row = PlaylistSession(
                    playlist_id=playlist.id,
                    position=session_position,
                    kind=session_input.kind,
                    title=session_input.title.strip(),
                    starts_at=session_input.starts_at,
                    note=session_input.note,
                )
                session.add(row)
                session.flush()
                for item_position, item in enumerate(session_input.items):
                    session.add(
                        PlaylistItem(
                            session_id=row.id,
                            position=item_position,
                            kind=item.kind,
                            beets_id=item.beets_id,
                            item_id=item.item_id,
                        )
                    )
            # This durable queue survives API/worker restarts. Only opted-in playlists are queued.
            session.execute(
                update(PlaylistNavidromeSync)
                .where(
                    PlaylistNavidromeSync.playlist_id == playlist.id,
                    PlaylistNavidromeSync.enabled.is_(True),
                )
                .values(status="pending", error=None, unmatched_paths=[])
            )
            queue_spotify_sync(session, PlaylistSpotifySync.playlist_id == playlist.id)
            session.commit()
            return self._view(session, schedule)

    def _validate(self, input: ScheduleInput) -> None:
        if not input.sessions:
            raise ScheduleError("a schedule needs at least one session")
        with self._sf() as session:
            for segment in input.sessions:
                if segment.kind not in {"track_hour", "album_session"}:
                    raise ScheduleError("session kind must be track_hour or album_session")
                if not segment.title.strip() or not segment.items:
                    raise ScheduleError("every session needs a title and at least one selection")
                expected_item_kind = "track" if segment.kind == "track_hour" else "album"
                for item in segment.items:
                    if item.kind != expected_item_kind:
                        raise ScheduleError(
                            f"{segment.kind} sessions can only contain "
                            f"{expected_item_kind} selections"
                        )
                    if item.kind == "track":
                        if not item.item_id or session.get(BeetsTrackCache, item.item_id) is None:
                            raise ScheduleError(f"unknown playable track {item.item_id}")
                    elif not item.beets_id or session.get(BeetsAlbumCache, item.beets_id) is None:
                        raise ScheduleError(f"unknown playable album {item.beets_id}")

    def _view(self, session: Session, schedule: RadioSchedule) -> ScheduleView:
        playlist = session.get_one(Playlist, schedule.playlist_id)
        sessions = session.scalars(
            select(PlaylistSession)
            .where(PlaylistSession.playlist_id == playlist.id)
            .order_by(PlaylistSession.position)
        ).all()
        segments = [self._session_view(session, row) for row in sessions]
        return ScheduleView(
            schedule_date=schedule.schedule_date,
            note=playlist.note,
            duration_seconds=sum(s.duration_seconds for s in segments),
            sessions=segments,
        )

    def _session_view(self, session: Session, row: PlaylistSession) -> ScheduleSessionView:
        rows = session.scalars(
            select(PlaylistItem)
            .where(PlaylistItem.session_id == row.id)
            .order_by(PlaylistItem.position)
        ).all()
        items = [self._item_view(session, item) for item in rows]
        return ScheduleSessionView(
            position=row.position,
            kind=row.kind,
            title=row.title,
            starts_at=row.starts_at,
            note=row.note,
            duration_seconds=sum(item.duration_seconds or 0 for item in items),
            items=items,
        )

    def _item_view(self, session: Session, item: PlaylistItem) -> ScheduleItemView:
        if item.kind == "track":
            track = session.get(BeetsTrackCache, item.item_id)
            if track is None:
                return ScheduleItemView(
                    item.position, "track", None, item.item_id, None, "Unavailable track", None
                )
            album = session.get(BeetsAlbumCache, track.beets_id)
            return ScheduleItemView(
                item.position,
                "track",
                track.beets_id,
                track.item_id,
                album.artist if album else None,
                track.title,
                track.duration_seconds,
            )
        album = session.get(BeetsAlbumCache, item.beets_id)
        if album is None:
            return ScheduleItemView(
                item.position, "album", item.beets_id, None, None, "Unavailable album", None, []
            )
        tracks = session.scalars(
            select(BeetsTrackCache)
            .where(BeetsTrackCache.beets_id == album.beets_id)
            .order_by(BeetsTrackCache.disc.nulls_last(), BeetsTrackCache.track.nulls_last())
        ).all()
        track_views = [
            ScheduleItemView(
                position,
                "track",
                album.beets_id,
                track.item_id,
                album.artist,
                track.title,
                track.duration_seconds,
            )
            for position, track in enumerate(tracks)
        ]
        return ScheduleItemView(
            item.position,
            "album",
            album.beets_id,
            None,
            album.artist,
            album.title,
            sum(track.duration_seconds or 0 for track in tracks),
            track_views,
        )
