import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session, sessionmaker

from .adapters.album_repo import AlbumRepo
from .adapters.beets import BeetsClient
from .adapters.beets_cache import BeetsCatalogCache
from .adapters.event_log import WorkerEventLog
from .adapters.mpd import MpdClient
from .collection_health import audio_summaries, inspect_library
from .config import Settings
from .db import make_engine, make_session_factory
from .factories import (
    build_album_list_service,
    build_alerts_service,
    build_artist_watch_service,
    build_auth_service,
    build_decide_service,
    build_import_detection_service,
    build_import_runner,
    build_ingest_service,
    build_ownership_reconciler,
    build_play_history_service,
    build_playlist_sync_service,
    build_resolution_service,
    build_telegram_worklist_poller,
    build_watchdir_detection_service,
)
from .radio_schedules import RadioScheduleService

log = logging.getLogger(__name__)


def sync_playlists_once(settings: Settings | None = None) -> None:
    """The daily catch-up for playlists edited since their last sync. The API runs the same
    sync on demand."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    events = WorkerEventLog(session_factory)
    with heartbeat(session_factory, "playlist_sync"):
        for result in build_playlist_sync_service(settings, session_factory).sync_all():
            failed = result.status == "error"
            outcome = f"failed: {result.error}" if failed else f"{result.track_count} tracks"
            events.emit(
                job="playlist_sync",
                type="failed" if failed else "synced",
                message=f"{result.playlist} to {result.destination.title()} · {outcome}",
            )


@contextmanager
def heartbeat(session_factory: sessionmaker[Session], job: str) -> Iterator[None]:
    """Record a poller's heartbeat to `job_run` (SPEC §16): success bumps runs + last_success;
    an unexpected error bumps errors + last_error and re-raises so the scheduler still logs it.
    `/metrics` reads these so a stalled or erroring poller can be alerted on."""
    try:
        yield
    except Exception:
        AlbumRepo(session_factory).record_job_error(job, datetime.now(UTC))
        raise
    AlbumRepo(session_factory).record_job_success(job, datetime.now(UTC))


def _session_factory(settings: Settings) -> sessionmaker[Session]:
    return make_session_factory(make_engine(settings.database_url))


def _refresh_library_cache(settings: Settings, session_factory: sessionmaker[Session]) -> None:
    """Snapshot the beets catalogue into the DB (§5) so the API reads it instead of running beet.
    Worker-only: the live `beet list` happens here, never on a page load."""
    beets = BeetsClient()
    albums = beets.all_albums()
    tracks = beets.all_tracks(
        music_directory=settings.music_dir, legacy_music_directory=settings.legacy_music_dir
    )
    root = Path(settings.music_dir)
    health = inspect_library(albums, tracks, root) if settings.music_dir and root.is_dir() else None
    BeetsCatalogCache(session_factory).replace(
        albums, tracks, health=health, audio=audio_summaries(tracks)
    )


def ingest_once(settings: Settings | None = None) -> None:
    """One saves-ingest + art-fetch pass. CLI form: `python -m mcm.jobs`."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "ingest"):
        service = build_ingest_service(settings, session_factory)
        result = service.ingest_saves()
        backfilled = service.backfill_owned_art()  # find covers for owned albums that lack one
        art = service.fetch_missing_art()
        log.info(
            "ingest: added=%s skipped=%s paused=%s art=%s backfilled=%s",
            result.added,
            result.skipped,
            result.paused,
            art,
            backfilled,
        )


def reconcile_once(settings: Settings | None = None) -> None:
    """Resolve unresolved albums, then re-derive ownership against beets (§5)."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "reconcile"):
        resolution = build_resolution_service(settings, session_factory).resolve_unresolved()
        reconciled = build_ownership_reconciler(settings, session_factory).reconcile()
        build_alerts_service(settings, session_factory).owned(reconciled.newly_owned)
        _refresh_library_cache(settings, session_factory)  # keep the API's catalogue cache current
        # Finish any album lists that MusicBrainz was too busy for.
        build_album_list_service(settings, session_factory).match_pending()
        log.info(
            "reconcile: resolved=%s unresolved=%s paused=%s newly_owned=%s",
            resolution.resolved,
            resolution.unresolved,
            resolution.paused,
            reconciled.newly_owned,
        )


def poll_plays_once(settings: Settings | None = None) -> None:
    """One recently-played poll into the play-history log (§4a)."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "play_history"):
        result = build_play_history_service(settings, session_factory).poll()
        log.info("play-history: added=%s paused=%s", result.added, result.paused)


def watch_artists_once(settings: Settings | None = None) -> None:
    """One artist-watch pass — surface new releases as suggested (§6b)."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "artist_watch"):
        result = build_artist_watch_service(settings, session_factory).poll()
        log.info(
            "artist-watch: artists=%s added=%s paused=%s",
            result.artists,
            result.added,
            result.paused,
        )


def poll_transmission_once(settings: Settings | None = None) -> None:
    """One Transmission poll — detect completed downloads and match them to wants (§12).
    Disabled when no rpc url is configured."""
    settings = settings or Settings()
    if not settings.transmission_rpc_url:
        return
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "transmission"):
        result = build_import_detection_service(settings, session_factory).poll()
        log.info("transmission: detected=%s", result.detected)


def run_imports_once(settings: Settings | None = None) -> None:
    """Process queued imports in the background (§12/§13), so the operator can tick a batch
    on the Import screen and come back — each moves to imported/failed on its own."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "imports"):
        runner = build_import_runner(settings, session_factory)
        processed = runner.run_queued()
        if runner.music_changed:
            # An import may have changed the library.
            _refresh_library_cache(settings, session_factory)
            log.info("imports: processed=%s", processed)


def poll_watchdir_once(settings: Settings | None = None) -> None:
    """One watch-dir scan — detect settled drops and match them to wants (§13). Disabled when
    no watch path is configured."""
    settings = settings or Settings()
    if not settings.watchdir_path:
        return
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "watchdir"):
        result = build_watchdir_detection_service(settings, session_factory).poll()
        log.info("watchdir: detected=%s", result.detected)


def alerts_once(settings: Settings | None = None) -> None:
    """Fire operator alerts for re-auth-due and a triage backlog (§8d)."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    with heartbeat(session_factory, "alerts"):
        reauth_due = build_auth_service(settings, session_factory).status().reauth_due
        decide_count = len(build_decide_service(settings, session_factory).queue())
        build_alerts_service(settings, session_factory).check(
            reauth_due=reauth_due, decide_count=decide_count
        )
        log.info("alerts: reauth_due=%s decide_count=%s", reauth_due, decide_count)


def poll_telegram_worklist_once(settings: Settings | None = None) -> None:
    """Receive explicit /work commands and inline-button callbacks; no proactive messages."""
    settings = settings or Settings()
    session_factory = _session_factory(settings)
    poller = build_telegram_worklist_poller(settings, session_factory)
    if poller is None:
        return
    with heartbeat(session_factory, "telegram_worklist"):
        poller.poll()


def _radio_paths(settings: Settings, session_factory: sessionmaker[Session]) -> list[str] | None:
    today = datetime.now(ZoneInfo(settings.radio_timezone)).date()
    service = RadioScheduleService(session_factory)
    schedule = service.get(today)
    # Plans without a broadcast time are on-demand listening, e.g. a train journey.
    # Navidrome resolves the same selections independently of this MPD-only guard.
    if schedule is None or not any(segment.starts_at for segment in schedule.sessions):
        return None
    return service.playable_paths(today)


def radio_tick(settings: Settings) -> None:
    """Single scheduler job serialises startup recovery with the two weekday handoffs."""
    now = datetime.now(ZoneInfo(settings.radio_timezone))
    if now.weekday() >= 5 or not 7 <= now.hour < 10:
        return
    done = {
        row.job
        for row in AlbumRepo(_session_factory(settings)).job_runs()
        if row.last_success_at and row.last_success_at.astimezone(now.tzinfo).date() == now.date()
    }
    if "radio_play" in done:
        return
    if "radio_load" not in done:
        load_radio_once(settings, recovery=(now.hour, now.minute) != (7, 0))
    if now.hour == 9:
        play_radio_once(settings)


def load_radio_once(settings: Settings | None = None, *, recovery: bool = False) -> None:
    """At 07:00 local time, replace MPD's queue with today's complete plan, paused."""
    settings = settings or Settings()
    if not settings.mpd_host:
        log.info("radio load skipped: MCM_MPD_HOST is not configured")
        return
    session_factory = _session_factory(settings)
    events = WorkerEventLog(session_factory)
    with heartbeat(session_factory, "radio_load"):
        try:
            paths = _radio_paths(settings, session_factory)
            if paths is None:
                events.emit(
                    job="radio_load",
                    type="skipped",
                    message="Radio load skipped. No timed programme today.",
                )
                return
            mpd = MpdClient(settings.mpd_host, settings.mpd_port)
            mpd.refresh_database()
            if recovery and mpd.playlist_paths():
                events.emit(
                    job="radio_load",
                    type="skipped",
                    message="Late radio load skipped. Kept the existing MPD queue.",
                )
                return
            mpd.load(paths)
        except Exception:
            events.emit(
                job="radio_load", type="failed", message="Radio load failed. Check the worker log."
            )
            log.exception("radio load failed")
            raise
        events.emit(job="radio_load", type="loaded", message=f"Radio loaded · {len(paths)} tracks")


def play_radio_once(settings: Settings | None = None) -> None:
    """At 09:00 local time, start only the queue that this morning's plan resolved to."""
    settings = settings or Settings()
    if not settings.mpd_host:
        log.info("radio play skipped: MCM_MPD_HOST is not configured")
        return
    session_factory = _session_factory(settings)
    events = WorkerEventLog(session_factory)
    with heartbeat(session_factory, "radio_play"):
        try:
            paths = _radio_paths(settings, session_factory)
            if paths is None:
                events.emit(
                    job="radio_play",
                    type="skipped",
                    message="Radio play skipped. No timed programme today.",
                )
                return
            mpd = MpdClient(settings.mpd_host, settings.mpd_port)
            if mpd.playlist_paths() != paths:
                events.emit(
                    job="radio_play",
                    type="skipped",
                    message="Radio playback skipped. MPD queue differs from today's plan.",
                )
                return
            mpd.play()
        except Exception:
            events.emit(
                job="radio_play", type="failed", message="Radio play failed. Check the worker log."
            )
            log.exception("radio play failed")
            raise
        events.emit(
            job="radio_play", type="playing", message=f"Radio playing · {len(paths)} tracks"
        )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ingest_once()
    reconcile_once()
    poll_plays_once()
    watch_artists_once()
    poll_transmission_once()
    poll_watchdir_once()
    run_imports_once()
    alerts_once()
