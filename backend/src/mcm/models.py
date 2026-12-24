from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    LargeBinary,
    UniqueConstraint,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AlbumState(StrEnum):
    """The funnel (SPEC §4). `owned` is derived by reconcile; the rest are set."""

    suggested = "suggested"
    saved = "saved"
    wanted = "wanted"
    owned = "owned"
    dismissed = "dismissed"


class Provenance(StrEnum):
    spotify_save = "spotify_save"
    artist_watch = "artist_watch"
    manual = "manual"


class LinkSource(StrEnum):
    """How an album's ownership link was set (SPEC §4)."""

    auto = "auto"  # derived by reconcile from a release-group match
    manual = "manual"  # a sticky hand-made link to a beets album


class Album(Base):
    __tablename__ = "album"

    id: Mapped[int] = mapped_column(primary_key=True)
    spotify_id: Mapped[str | None] = mapped_column(unique=True, index=True)
    mb_releasegroup_id: Mapped[str | None] = mapped_column(index=True)
    artist: Mapped[str]
    artist_id: Mapped[str | None] = mapped_column(index=True, default=None)  # primary artist (§6b)
    title: Mapped[str]
    upc: Mapped[str | None] = mapped_column(default=None)
    art_url: Mapped[str | None] = mapped_column(default=None)  # source URL; blob in album_art
    # Spotify's album_type: album / single / compilation
    album_type: Mapped[str | None] = mapped_column(default=None)
    # Spotify release year; may be a reissue year, and can be unknown.
    release_year: Mapped[int | None] = mapped_column(default=None)

    # Failed resolution attempts (§5). Resolution runs least-tried-first, so the MB-absent tail
    # sinks below fresh albums instead of clogging the front of the queue and starving them.
    resolution_attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    # When we last got a "no match" from MusicBrainz for this album. Used for exponential
    # backoff: a repeatedly-absent album is re-checked ever less often (see albums_needing_
    # resolution) instead of every hourly reconcile. Null = never attempted, so always due.
    last_resolution_attempt: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    state: Mapped[AlbumState] = mapped_column(SAEnum(AlbumState, name="album_state"))
    provenance: Mapped[Provenance] = mapped_column(SAEnum(Provenance, name="provenance"))

    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    verdict_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    owned_beets_id: Mapped[str | None] = mapped_column(default=None)
    owned_link_source: Mapped[LinkSource | None] = mapped_column(
        SAEnum(LinkSource, name="link_source"), default=None
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AlbumList(Base):
    """Someone's published list of albums, such as a year-end list."""

    __tablename__ = "album_list"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    source_url: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AlbumListItem(Base):
    """One entry on one list. The same album on two lists is two entries, recognised as one when
    read. Verdicts live on `album`, never here."""

    __tablename__ = "album_list_item"

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(
        ForeignKey("album_list.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    artist: Mapped[str]
    title: Mapped[str]
    # The matched Spotify album's details, kept to fill an `album` row if there is a verdict.
    spotify: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), default=None)
    mb_releasegroup_id: Mapped[str | None] = mapped_column(default=None)
    # The closest Spotify artist and title when nothing matched exactly.
    suggestion: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True), default=None)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class PlayHistory(Base):
    """A local scrobble log accumulated by polling recently-played (SPEC §4a)."""

    __tablename__ = "play_history"
    __table_args__ = (UniqueConstraint("spotify_track_id", "played_at", name="uq_play"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    spotify_track_id: Mapped[str] = mapped_column(index=True)
    spotify_album_id: Mapped[str | None] = mapped_column(index=True, default=None)
    played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AlbumArt(Base):
    """Owned cover art as a blob (SPEC §4b)."""

    __tablename__ = "album_art"

    album_id: Mapped[int] = mapped_column(
        ForeignKey("album.id", ondelete="CASCADE"), primary_key=True
    )
    content_type: Mapped[str]
    image: Mapped[bytes] = mapped_column(LargeBinary)
    size: Mapped[int]
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SeenRelease(Base):
    """Every album the artist-watch has already accounted for (SPEC §6b). On an artist's
    FIRST watch the whole catalogue is recorded here (baseline) and nothing is surfaced;
    later runs surface only album ids not yet seen — i.e. genuinely new releases."""

    __tablename__ = "seen_release"

    spotify_album_id: Mapped[str] = mapped_column(primary_key=True)
    artist_id: Mapped[str] = mapped_column(index=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImportState(StrEnum):
    detected = "detected"  # awaiting the operator's Import click
    queued = "queued"  # clicked; awaiting background processing by the worker
    importing = "importing"  # the worker is actively staging/importing this one right now
    imported = "imported"
    skipped = "skipped"  # beets found it already in the library — no second copy kept (§12/§13)
    failed = "failed"
    dismissed = "dismissed"  # operator discarded it; kept so its source-key stays in the ledger


class ImportSource(StrEnum):
    """Which front surfaced this import (SPEC §12/§13). They share the import → beets →
    reconcile tail; only the staging step differs (rsync pull vs. local unpack)."""

    transmission = "transmission"
    watchdir = "watchdir"


class MediaKind(StrEnum):
    music = "music"
    tv = "tv"
    film = "film"
    workspace = "workspace"
    unknown = "unknown"


class ImportTarget(StrEnum):
    beets = "beets"
    tv = "tv"
    film = "film"
    workspace = "workspace"
    review = "review"


class PendingImport(Base):
    """An acquisition awaiting a one-click import into beets, from either front (§12/§13).
    `source_key` is the per-source seen-ledger key (torrent hash / drop path) so a given
    acquisition is only ever processed once."""

    __tablename__ = "pending_import"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[ImportSource] = mapped_column(SAEnum(ImportSource, name="import_source"))
    source_key: Mapped[str] = mapped_column(unique=True, index=True)
    name: Mapped[str]
    download_dir: Mapped[str | None] = mapped_column(default=None)  # §12 transfer source
    files: Mapped[list[str]] = mapped_column(JSON, default=list)  # §12 paths relative to dir
    archive_path: Mapped[str | None] = mapped_column(default=None)  # §13 zip/folder to unpack
    media_kind: Mapped[MediaKind] = mapped_column(
        SAEnum(MediaKind, name="media_kind"), default=MediaKind.music
    )
    import_target: Mapped[ImportTarget] = mapped_column(
        SAEnum(ImportTarget, name="import_target"), default=ImportTarget.beets
    )
    classification_detail: Mapped[str | None] = mapped_column(default=None)
    destination_path: Mapped[str | None] = mapped_column(default=None)
    matched_album_id: Mapped[int | None] = mapped_column(
        ForeignKey("album.id", ondelete="SET NULL"), default=None
    )
    state: Mapped[ImportState] = mapped_column(
        SAEnum(ImportState, name="import_state"), default=ImportState.detected
    )
    # Whether the download contains audio (§12 non-music filter). None = not screened (watch-dir
    # drops, older rows). Kept even for skipped torrents so the Transmission page can show them.
    has_audio: Mapped[bool | None] = mapped_column(default=None)
    # Why the last import attempt failed (exception + stderr + traceback), so the operator can
    # click into a failed row and read the log instead of it dying silently. Cleared on retry.
    before_ids: Mapped[list[str] | None] = mapped_column(JSON, default=None)
    error_detail: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Last state change (Import click, import done/failed, retry). Drives the Tasks view's
    # newest-first order and its "completed in the last N days" window. Null on older rows.
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class JobRun(Base):
    """Per-poller heartbeat (SPEC §16, D18). Each scheduled job records its last run/success/
    error to the DB so `/metrics` (served by the *API* process) can see the *worker* process's
    liveness — in-process counters wouldn't cross the process boundary. Alerts on staleness."""

    __tablename__ = "job_run"

    job: Mapped[str] = mapped_column(primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    runs: Mapped[int] = mapped_column(default=0)
    errors: Mapped[int] = mapped_column(default=0)


class WorkerEvent(Base):
    """Append-only activity log the worker writes as it processes items (resolve, own, import,
    …). The Activity view (served by the *API* process) tails it, so — like job_run — it goes
    through the DB because the worker's in-memory state can't cross the process boundary. Pruned
    to a recent window; `id` is the poll cursor."""

    __tablename__ = "worker_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    job: Mapped[str]  # which poller: resolution, reconcile, ingest, import, watchdir, …
    type: Mapped[str]  # machine tag for the UI: resolved, no_match, owned, imported, error, …
    message: Mapped[str]
    album_id: Mapped[int | None] = mapped_column(
        ForeignKey("album.id", ondelete="SET NULL"), default=None
    )


class YearRanking(Base):
    __tablename__ = "year_ranking"

    year: Mapped[int] = mapped_column(primary_key=True)
    album_ids: Mapped[list[str]] = mapped_column(JSON)
    list_length: Mapped[int]


class BeetsAlbumCache(Base):
    """Cached snapshot of the beets catalogue (§5), refreshed by the worker (each reconcile and
    after an import). The API reads *only* this — it never shells out to `beet` — so page loads
    don't pay a live beets call and don't contend on the library's SQLite lock. Empty until the
    worker's first refresh (a cold start shows no owned figures for a moment, by design)."""

    __tablename__ = "beets_album_cache"

    beets_id: Mapped[str] = mapped_column(primary_key=True)
    artist: Mapped[str]
    title: Mapped[str]
    mb_releasegroup_id: Mapped[str | None] = mapped_column(index=True, default=None)
    # Curation facets (crates §1), cached from beets alongside the rest of the catalogue.
    year: Mapped[int | None] = mapped_column(default=None)
    media: Mapped[str | None] = mapped_column(default=None)
    label: Mapped[str | None] = mapped_column(default=None)
    country: Mapped[str | None] = mapped_column(default=None)
    secondary_types: Mapped[str | None] = mapped_column(default=None)
    genre: Mapped[str | None] = mapped_column(default=None)
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    mb_artist_id: Mapped[str | None] = mapped_column(default=None)
    audio: Mapped[dict[str, list[str]] | None] = mapped_column(JSON, default=None)
    health: Mapped[dict[str, list[str]] | None] = mapped_column(JSON, default=None)
    refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BeetsTrackCache(Base):
    """Worker-refreshed playable tracks, keyed by Beets item id.

    `path` is relative to MPD's configured music directory, never an absolute Beets path.
    """

    __tablename__ = "beets_track_cache"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    beets_id: Mapped[str] = mapped_column(
        ForeignKey("beets_album_cache.beets_id", ondelete="CASCADE"), index=True
    )
    disc: Mapped[int | None] = mapped_column(default=None)
    track: Mapped[int | None] = mapped_column(default=None)
    title: Mapped[str]
    duration_seconds: Mapped[float | None] = mapped_column(default=None)
    path: Mapped[str]


class Playlist(Base):
    """An ordered selection, independent of any date. Uses Beets identifiers, never file paths.

    `name` is also the remote playlist name, which Navidrome sync uses to recover a lost create.
    `edited_at` identifies the latest edit. A destination whose `synced_edit` differs is dirty.
    """

    __tablename__ = "playlist"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    note: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Unlike updated_at, this also changes when only the tracks do.
    edited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RadioSchedule(Base):
    """The playlist chosen for a radio day. Several days may share one playlist."""

    __tablename__ = "radio_schedule"

    id: Mapped[int] = mapped_column(primary_key=True)
    schedule_date: Mapped[date] = mapped_column(Date, unique=True, index=True)
    playlist_id: Mapped[int] = mapped_column(ForeignKey("playlist.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PlaylistNavidromeSync(Base):
    """One independent destination choice per playlist; no row means not selected."""

    __tablename__ = "playlist_navidrome_sync"

    playlist_id: Mapped[int] = mapped_column(
        ForeignKey("playlist.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(default=True)
    remote_playlist_id: Mapped[str | None] = mapped_column(default=None)
    # The playlist's `edited_at` as of the last good sync; null if there is none to rely on.
    synced_edit: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    error: Mapped[str | None] = mapped_column(default=None)
    unmatched_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    track_count: Mapped[int] = mapped_column(default=0)


class PlaylistSpotifySync(Base):
    """A playlist's private Spotify copy; no row means not selected."""

    __tablename__ = "playlist_spotify_sync"

    playlist_id: Mapped[int] = mapped_column(
        ForeignKey("playlist.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(default=True)
    # When a track correction last affected this copy, so a sync can tell it was overtaken.
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    remote_playlist_id: Mapped[str | None] = mapped_column(default=None)
    # The playlist's `edited_at` as of the last good sync; null if there is none to rely on.
    synced_edit: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    error: Mapped[str | None] = mapped_column(default=None)
    track_count: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class SpotifyTrackCorrection(Base):
    """A hand-made answer for one library track. Keyed by Beets item id with no foreign key,
    because the track cache is rebuilt on every refresh."""

    __tablename__ = "spotify_track_correction"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    # Beets can give a deleted item's id to a new one, so a correction needs the title too.
    title: Mapped[str]
    spotify_track_id: Mapped[str | None] = mapped_column(default=None)  # null: always skip
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlaylistSession(Base):
    __tablename__ = "playlist_session"

    id: Mapped[int] = mapped_column(primary_key=True)
    playlist_id: Mapped[int] = mapped_column(
        ForeignKey("playlist.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    kind: Mapped[str]  # track_hour or album_session
    title: Mapped[str]
    starts_at: Mapped[str | None] = mapped_column(default=None)  # local clock label, e.g. 09:00
    note: Mapped[str | None] = mapped_column(default=None)


class PlaylistItem(Base):
    __tablename__ = "playlist_item"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("playlist_session.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    kind: Mapped[str]  # track or album
    beets_id: Mapped[str | None] = mapped_column(default=None)
    item_id: Mapped[str | None] = mapped_column(default=None)


class Box(Base):
    """A crate: a named node in a strict tree over the owned library (crates §2). `parent_id`
    null marks the single root, "Collection". A record lives in exactly one box (see RecordBox)."""

    __tablename__ = "box"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    # NO ACTION (the default), not RESTRICT: integrity is still enforced (can't orphan a child),
    # but the check defers to statement end so a bulk delete of a whole tree works. App-level
    # deletes only ever remove a childless leaf anyway (§2).
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("box.id"), default=None, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RecordBox(Base):
    """Which box an owned record sits in (crates §2). Keyed by beets id — the catalogue's
    identity — so it survives beets_album_cache's delete+insert refresh. A record with NO row
    here is in the root Collection: that is how new imports default in without an import hook,
    and why the seed doesn't need to enumerate the whole library."""

    __tablename__ = "record_box"

    beets_id: Mapped[str] = mapped_column(primary_key=True)
    box_id: Mapped[int] = mapped_column(ForeignKey("box.id"), index=True)


class NotificationState(Base):
    """Single-row dedup flags so alerts (§8d) fire once per episode, not every poll."""

    __tablename__ = "notification_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    reauth_notified: Mapped[bool] = mapped_column(default=False)
    triage_notified: Mapped[bool] = mapped_column(default=False)


class SpotifyAuth(Base):
    """Single-row token store incl. authorized_at for the 6-month re-auth (SPEC §8c)."""

    __tablename__ = "spotify_auth"

    id: Mapped[int] = mapped_column(primary_key=True)
    access_token: Mapped[str | None] = mapped_column(default=None)
    refresh_token: Mapped[str | None] = mapped_column(default=None)
    access_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    scopes: Mapped[str | None] = mapped_column(default=None)


class TelegramWorklistState(Base):
    """The long-poll cursor. One bot token is owned by one worker deployment."""

    __tablename__ = "telegram_worklist_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    update_offset: Mapped[int] = mapped_column(default=0)


class TelegramWorklistOffer(Base):
    """A single actionable Telegram card. Completing the token makes repeats harmless."""

    __tablename__ = "telegram_worklist_offer"

    token: Mapped[str] = mapped_column(primary_key=True)
    chat_id: Mapped[str] = mapped_column(index=True)
    task_type: Mapped[str]
    resource_id: Mapped[str]
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AutofileRun(Base):
    """Durable decision history, independent of the pruned activity feed and beets refreshes."""

    __tablename__ = "autofile_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    beets_id: Mapped[str] = mapped_column(index=True)
    trigger: Mapped[str] = mapped_column(default="manual")
    status: Mapped[str] = mapped_column(default="running", index=True)
    source_box_id: Mapped[int]
    destination_box_id: Mapped[int | None] = mapped_column(default=None)
    prompt_version: Mapped[str]
    model: Mapped[str]
    album: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    request: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    response: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class UpgradeDecision(Base):
    """The worker replaces its entire cache, so decisions must survive outside it."""

    __tablename__ = "upgrade_decision"
    beets_id: Mapped[str] = mapped_column(primary_key=True)
    artist: Mapped[str]
    title: Mapped[str]
    status: Mapped[str]
