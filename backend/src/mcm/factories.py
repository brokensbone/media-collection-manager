import httpx
from sqlalchemy.orm import Session, sessionmaker

from .acquire import AcquireService
from .adapters.album_description import BandcampDescriptions
from .adapters.album_repo import AlbumRepo
from .adapters.art_fetcher import fetch_image
from .adapters.autofile_jev import JevCrateJudge
from .adapters.autofile_repo import AutofileRepo
from .adapters.beets import BeetsClient
from .adapters.beets_cache import BeetsCatalogCache
from .adapters.box_repo import BoxRepo
from .adapters.clock import SystemClock
from .adapters.event_log import WorkerEventLog
from .adapters.mb_resolver import HttpxMusicBrainzResolver
from .adapters.navidrome import NavidromeClient
from .adapters.notifier import WebhookNotifier
from .adapters.rsync import RsyncTransfer
from .adapters.spotify_api import HttpxSpotifyApiClient
from .adapters.spotify_auth import HttpxSpotifyAuthClient
from .adapters.tags import MediaFileTagReader
from .adapters.token_store import TokenStore
from .adapters.transmission import HttpxTransmissionClient
from .adapters.typesafe_judge import TypeSafeAlbumJudge
from .adapters.typesafe_release_group_judge import TypeSafeReleaseGroupJudge
from .album_lists import AlbumListService
from .alerts import AlertsService
from .artist_watch import ArtistWatchService
from .auth_service import AuthService
from .autofile import AutofileService
from .config import Settings
from .crates import CrateService
from .decide import DecideService
from .imports import (
    AlbumMatcher,
    ImportDetectionService,
    ImportRunner,
    ImportsService,
    TransmissionStager,
    VideoLibraryImporter,
    WatchdirDetectionService,
    WatchdirStager,
)
from .ingest import IngestService
from .library_assist import LibraryAssistService
from .models import ImportSource
from .navidrome_sync import NavidromeSyncService
from .play_history import PlayHistoryService
from .playlist_sync import PlaylistSyncService, SyncResult
from .reconcile import OwnershipReconciler
from .releases import ReleasesService
from .resolution import ResolutionService
from .reverse_match import ReverseMatcher
from .spotify_match import SpotifyMatchService
from .spotify_sync import SpotifySyncService
from .telegram_worklist import (
    TelegramClient,
    TelegramWorklistPoller,
    WorklistService,
    WorklistStore,
)
from .torrent_submission_service import TorrentSubmissionService
from .transmission_service import TransmissionService


def build_auth_service(settings: Settings, session_factory: sessionmaker[Session]) -> AuthService:
    client = HttpxSpotifyAuthClient(
        client_id=settings.spotify_client_id,
        client_secret=settings.spotify_client_secret,
        redirect_uri=settings.spotify_redirect_uri,
        scopes=settings.spotify_scopes,
        accounts_url=settings.spotify_accounts_url,
    )
    return AuthService(
        client=client,
        store=TokenStore(session_factory),
        clock=SystemClock(),
        scopes=settings.spotify_scopes,
        lifetime_days=settings.reauth_lifetime_days,
        warn_days=settings.reauth_warn_days,
    )


def build_ingest_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> IngestService:
    return IngestService(
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        repo=AlbumRepo(session_factory),
        tokens=build_auth_service(settings, session_factory),
        fetch_image=fetch_image,
        events=WorkerEventLog(session_factory),
    )


def build_release_group_judge(settings: Settings) -> TypeSafeReleaseGroupJudge | None:
    """None when no key is configured, so resolution keeps its score gate."""
    if not settings.typesafe_api_key:
        return None
    return TypeSafeReleaseGroupJudge(
        api_key=settings.typesafe_api_key, model=settings.typesafe_model or None
    )


def build_musicbrainz_resolver(settings: Settings) -> HttpxMusicBrainzResolver:
    return HttpxMusicBrainzResolver(
        base_url=settings.musicbrainz_url,
        user_agent=settings.musicbrainz_user_agent,
        min_interval=settings.musicbrainz_min_interval,
        text_min_score=settings.musicbrainz_text_min_score,
        judge=build_release_group_judge(settings),
        min_probability=settings.resolution_min_probability,
    )


def build_album_list_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> AlbumListService:
    return AlbumListService(
        session_factory=session_factory,
        repo=AlbumRepo(session_factory),
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        tokens=build_auth_service(settings, session_factory),
        resolver=build_musicbrainz_resolver(settings),
        events=WorkerEventLog(session_factory),
    )


def build_resolution_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> ResolutionService:
    return ResolutionService(
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        resolver=build_musicbrainz_resolver(settings),
        repo=AlbumRepo(session_factory),
        tokens=build_auth_service(settings, session_factory),
        max_per_run=settings.resolution_max_per_run,
        backoff_base_seconds=settings.resolution_backoff_base_seconds,
        backoff_cap_seconds=settings.resolution_backoff_cap_seconds,
        error_circuit_break=settings.resolution_error_circuit_break,
        events=WorkerEventLog(session_factory),
    )


def build_ownership_reconciler(
    settings: Settings, session_factory: sessionmaker[Session]
) -> OwnershipReconciler:
    return OwnershipReconciler(
        beets=BeetsClient(),
        repo=AlbumRepo(session_factory),
        events=WorkerEventLog(session_factory),
    )


def build_play_history_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> PlayHistoryService:
    return PlayHistoryService(
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        repo=AlbumRepo(session_factory),
        tokens=build_auth_service(settings, session_factory),
    )


def build_spotify_match_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> SpotifyMatchService:
    return SpotifyMatchService(
        session_factory=session_factory,
        repo=AlbumRepo(session_factory),
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        tokens=build_auth_service(settings, session_factory),
    )


def build_spotify_sync_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> SpotifySyncService:
    return SpotifySyncService(
        session_factory=session_factory,
        matcher=build_spotify_match_service(settings, session_factory),
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        auth=build_auth_service(settings, session_factory),
    )


def build_playlist_sync_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> PlaylistSyncService:
    navidrome = NavidromeSyncService(session_factory)

    def sync_navidrome(only: int | None) -> list[SyncResult]:
        with httpx.Client(timeout=30) as client:
            return navidrome.sync_dirty(NavidromeClient(settings, client), only)

    spotify = build_spotify_sync_service(settings, session_factory)
    return PlaylistSyncService(session_factory, [sync_navidrome, spotify.sync_dirty])


def build_artist_watch_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> ArtistWatchService:
    return ArtistWatchService(
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        repo=AlbumRepo(session_factory),
        tokens=build_auth_service(settings, session_factory),
        events=WorkerEventLog(session_factory),
    )


def build_decide_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> DecideService:
    return DecideService(
        repo=AlbumRepo(session_factory),
        clock=SystemClock(),
        snooze_days=settings.verdict_snooze_days,
        listened_tracks=settings.verdict_listened_tracks,
        listened_days=settings.verdict_listened_days,
    )


def build_alerts_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> AlertsService:
    return AlertsService(
        notifier=WebhookNotifier(settings.notification_webhook_url),
        repo=AlbumRepo(session_factory),
        triage_threshold=settings.notify_triage_threshold,
    )


def build_album_judge(settings: Settings) -> TypeSafeAlbumJudge | None:
    """None when no key is configured, so detection falls back to the string matcher."""
    if not settings.typesafe_api_key:
        return None
    return TypeSafeAlbumJudge(
        api_key=settings.typesafe_api_key, model=settings.typesafe_model or None
    )


def build_matcher(settings: Settings) -> AlbumMatcher:
    """The shared download-to-album matcher. Both detection fronts and the rematch pass
    use one of these so they cannot drift apart."""
    return AlbumMatcher(
        judge=build_album_judge(settings),
        threshold=settings.import_match_threshold,
        candidates=settings.match_candidates,
        min_confidence=settings.match_min_confidence,
    )


def build_import_detection_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> ImportDetectionService:
    return ImportDetectionService(
        transmission=HttpxTransmissionClient(
            rpc_url=settings.transmission_rpc_url,
            user=settings.transmission_user,
            password=settings.transmission_password,
        ),
        repo=AlbumRepo(session_factory),
        match_threshold=settings.import_match_threshold,
        tv_root=settings.tv_root,
        film_root=settings.film_root,
        workspace_root=settings.workspace_root,
        events=WorkerEventLog(session_factory),
        matcher=build_matcher(settings),
    )


def build_transmission_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> TransmissionService:
    return TransmissionService(
        repo=AlbumRepo(session_factory),
        client=HttpxTransmissionClient(
            rpc_url=settings.transmission_rpc_url,
            user=settings.transmission_user,
            password=settings.transmission_password,
        ),
        transfer=RsyncTransfer(
            host=settings.transmission_ssh_host,
            port=settings.transmission_ssh_port,
            user=settings.transmission_ssh_user,
            ssh_key=settings.transmission_ssh_key,
            transfer_timeout=settings.transmission_transfer_timeout_seconds,
        ),
        api_configured=bool(settings.transmission_rpc_url),
        ssh_configured=bool(settings.transmission_ssh_host),
    )


def build_torrent_submission_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> TorrentSubmissionService:
    return TorrentSubmissionService(
        uploader=HttpxTransmissionClient(
            rpc_url=settings.transmission_rpc_url,
            user=settings.transmission_user,
            password=settings.transmission_password,
        ),
        api_configured=bool(settings.transmission_rpc_url),
        # Submitting a torrent happens in the API process, but the activity feed is one
        # log for the whole application, not a worker diary.
        events=WorkerEventLog(session_factory),
    )


def build_watchdir_detection_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> WatchdirDetectionService:
    return WatchdirDetectionService(
        repo=AlbumRepo(session_factory),
        tags=MediaFileTagReader(),
        clock=SystemClock(),
        watch_dir=settings.watchdir_path,
        archive_subdir=settings.watchdir_archive_subdir,
        settle_seconds=settings.watchdir_settle_seconds,
        match_threshold=settings.import_match_threshold,
        events=WorkerEventLog(session_factory),
        matcher=build_matcher(settings),
    )


def build_import_runner(settings: Settings, session_factory: sessionmaker[Session]) -> ImportRunner:
    transmission = TransmissionStager(
        RsyncTransfer(
            host=settings.transmission_ssh_host,
            port=settings.transmission_ssh_port,
            user=settings.transmission_ssh_user,
            ssh_key=settings.transmission_ssh_key,
            transfer_timeout=settings.transmission_transfer_timeout_seconds,
        )
    )
    watchdir = WatchdirStager(
        watch_dir=settings.watchdir_path,
        disposition=settings.watchdir_disposition,
        archive_subdir=settings.watchdir_archive_subdir,
    )
    beets = BeetsClient(import_directory=settings.beets_directory)
    reverse_matcher = ReverseMatcher(
        repo=AlbumRepo(session_factory),
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        tokens=build_auth_service(settings, session_factory),
    )
    return ImportRunner(
        repo=AlbumRepo(session_factory),
        stagers={
            ImportSource.transmission: transmission,
            ImportSource.watchdir: watchdir,
        },
        beets=beets,
        video=VideoLibraryImporter(),
        inbox=settings.import_inbox_path,
        catalog=beets,
        reverse_matcher=reverse_matcher,
        events=WorkerEventLog(session_factory),
    )


def build_library_assist_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> LibraryAssistService:
    # Reads the DB-cached catalogue, never live beets — this service is API-facing (Owned view,
    # Acquire), and the API must never shell out to `beet` (§5). The worker keeps the cache fresh.
    return LibraryAssistService(
        repo=AlbumRepo(session_factory),
        catalog=BeetsCatalogCache(session_factory),
    )


def build_crate_service(settings: Settings, session_factory: sessionmaker[Session]) -> CrateService:
    return CrateService(
        repo=BoxRepo(session_factory),
        library=build_library_assist_service(settings, session_factory),
        soft_cap=settings.crate_soft_cap,
    )


def build_telegram_worklist_poller(
    settings: Settings, session_factory: sessionmaker[Session]
) -> TelegramWorklistPoller | None:
    """Disabled by default. Polling is deliberately worker-only and needs an explicit chat ACL."""
    chats = {
        chat.strip() for chat in settings.telegram_worklist_chat_ids.split(",") if chat.strip()
    }
    if not settings.telegram_bot_token or not chats:
        return None
    store = WorklistStore(session_factory)
    return TelegramWorklistPoller(
        client=TelegramClient(settings.telegram_bot_token),
        service=WorklistService(
            store=store,
            decide=build_decide_service(settings, session_factory),
            imports=ImportsService(
                repo=AlbumRepo(session_factory), matcher=build_matcher(settings)
            ),
            crates=build_crate_service(settings, session_factory),
        ),
        store=store,
        chats=chats,
    )


def build_acquire_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> AcquireService:
    return AcquireService(
        repo=AlbumRepo(session_factory),
        assist=build_library_assist_service(settings, session_factory),
    )


def build_releases_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> ReleasesService:
    return ReleasesService(
        api=HttpxSpotifyApiClient(
            settings.spotify_api_url, settings.art_target_px, settings.spotify_market
        ),
        repo=AlbumRepo(session_factory),
        tokens=build_auth_service(settings, session_factory),
        clock=SystemClock(),
    )


def build_autofile_service(
    settings: Settings, session_factory: sessionmaker[Session]
) -> AutofileService:
    return AutofileService(
        repo=AutofileRepo(session_factory),
        boxes=BoxRepo(session_factory),
        library=build_library_assist_service(settings, session_factory),
        judge=JevCrateJudge(settings.typesafe_api_key),
        descriptions=BandcampDescriptions(),
        events=WorkerEventLog(session_factory),
        model=settings.autofile_model,
        cap=settings.crate_soft_cap,
    )
