from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import health
from .adapters.album_repo import AlbumRepo
from .adapters.discography import Discography
from .adapters.event_log import WorkerEventLog
from .config import Settings
from .db import make_engine, make_session_factory
from .factories import (
    build_acquire_service,
    build_album_list_service,
    build_auth_service,
    build_autofile_service,
    build_crate_service,
    build_decide_service,
    build_library_assist_service,
    build_matcher,
    build_playlist_sync_service,
    build_releases_service,
    build_spotify_match_service,
    build_torrent_submission_service,
    build_transmission_service,
    build_watchdir_detection_service,
)
from .imports import ImportsService
from .metrics import MetricsService
from .navidrome_sync import NavidromeSyncService
from .radio_catalogue import RadioCatalogueService
from .radio_schedules import RadioScheduleService
from .routers import acquire as acquire_router
from .routers import album_lists as album_lists_router
from .routers import art as art_router
from .routers import auth as auth_router
from .routers import crates as crates_router
from .routers import dashboard as dashboard_router
from .routers import decide as decide_router
from .routers import events as events_router
from .routers import gaps as gaps_router
from .routers import imports as imports_router
from .routers import library as library_router
from .routers import metrics as metrics_router
from .routers import playlist_sync as playlist_sync_router
from .routers import radio as radio_router
from .routers import radio_schedules as radio_schedules_router
from .routers import ranking as ranking_router
from .routers import releases as releases_router
from .routers import spotify_corrections as spotify_corrections_router
from .routers import transmission as transmission_router
from .spotify_sync import SpotifyDestinationService


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)

    app = FastAPI(title="mcm")
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.auth_service = build_auth_service(settings, session_factory)
    app.state.album_repo = AlbumRepo(session_factory)
    app.state.decide_service = build_decide_service(settings, session_factory)
    app.state.acquire_service = build_acquire_service(settings, session_factory)
    app.state.album_list_service = build_album_list_service(settings, session_factory)
    app.state.library_assist_service = build_library_assist_service(settings, session_factory)
    app.state.radio_catalogue_service = RadioCatalogueService(session_factory)
    app.state.radio_schedule_service = RadioScheduleService(session_factory)
    app.state.navidrome_sync_service = NavidromeSyncService(session_factory)
    app.state.spotify_destination_service = SpotifyDestinationService(session_factory)
    app.state.playlist_sync_service = build_playlist_sync_service(settings, session_factory)
    app.state.spotify_match_service = build_spotify_match_service(settings, session_factory)
    app.state.autofile_service = build_autofile_service(settings, session_factory)
    app.state.crate_service = build_crate_service(settings, session_factory)
    app.state.releases_service = build_releases_service(settings, session_factory)
    app.state.imports_service = ImportsService(
        repo=AlbumRepo(session_factory),
        matcher=build_matcher(settings),
    )
    app.state.watchdir_detection_service = build_watchdir_detection_service(
        settings, session_factory
    )
    app.state.transmission_service = build_transmission_service(settings, session_factory)
    app.state.torrent_submission_service = build_torrent_submission_service(
        settings, session_factory
    )
    app.state.metrics_service = MetricsService(
        repo=AlbumRepo(session_factory),
        auth=build_auth_service(settings, session_factory),
    )
    app.state.event_log = WorkerEventLog(session_factory)
    app.state.discography = Discography(settings)
    app.include_router(auth_router.router)
    app.include_router(art_router.router)
    app.include_router(library_router.router)
    app.include_router(album_lists_router.router)
    app.include_router(gaps_router.router)
    app.include_router(radio_router.router)
    app.include_router(ranking_router.router)
    app.include_router(playlist_sync_router.router)
    app.include_router(radio_schedules_router.router)
    app.include_router(spotify_corrections_router.router)
    app.include_router(crates_router.router)
    app.include_router(decide_router.router)
    app.include_router(acquire_router.router)
    app.include_router(dashboard_router.router)
    app.include_router(events_router.router)
    app.include_router(releases_router.router)
    app.include_router(imports_router.router)
    app.include_router(transmission_router.router)
    app.include_router(metrics_router.router)

    @app.get("/health")
    def health_endpoint(request: Request) -> JSONResponse:
        # Postgres only: the API never runs beets (the worker owns it), so beets liveness is
        # surfaced by the poller heartbeats + metrics (§16), not this check.
        postgres = health.check_postgres(request.app.state.engine)
        return JSONResponse(
            status_code=200 if postgres else 503,
            content={
                "status": "ok" if postgres else "degraded",
                "checks": {"postgres": postgres},
            },
        )

    # Serve the built SPA last so it only catches paths the API routers didn't (D10). All
    # frontend calls are same-origin relative paths, so this needs no proxy.
    if settings.static_dir:
        app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="spa")

    return app


app = create_app()
