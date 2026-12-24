import threading
from collections.abc import Callable
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from mcm import jobs
from mcm.adapters.album_repo import AlbumRepo
from mcm.adapters.event_log import WorkerEventLog
from mcm.adapters.navidrome import NavidromeClient
from mcm.app import create_app
from mcm.config import Settings
from mcm.navidrome_sync import NavidromeSyncService
from mcm.playlist_sync import PlaylistSyncService, SyncResult
from mcm.spotify_sync import SpotifyDestinationService

from .test_navidrome import DAY, Server
from .test_spotify_sync import DAY as SPOTIFY_DAY
from .test_spotify_sync import World, world  # noqa: F401

SYNC_ALL = "/radio/playlists/sync"


class Both:
    """One programme with both destinations, driven through the API."""

    def __init__(self, sf: sessionmaker[Session], spotify: World) -> None:
        self.sf = sf
        self.server = Server()
        self.server.songs = [
            {"id": "a", "path": "/music/11.flac"},
            {"id": "b", "path": "/music/12.flac"},
        ]
        self.spotify = spotify
        self.spotify.programme("11", "12", "11", day=DAY)
        navidrome = NavidromeSyncService(sf)
        app = create_app(Settings())
        app.state.navidrome_sync_service = navidrome
        app.state.spotify_destination_service = SpotifyDestinationService(sf)
        app.state.radio_schedule_service._sf = sf
        self.service = PlaylistSyncService(
            sf,
            [
                lambda only: navidrome.sync_dirty(self.server.client(), only),
                spotify.sync.sync_dirty,
            ],
        )
        app.state.playlist_sync_service = self.service
        self.api = TestClient(app)

    def sync(self, path: str = SYNC_ALL) -> list[tuple[str, str]]:
        response = self.api.post(path)
        assert response.status_code == 200
        return [(r["destination"], r["status"]) for r in response.json()]

    def enable(self, day: date, destination: str) -> None:
        path = f"/radio/schedules/{day}/{destination}"
        assert self.api.put(path, json={"enabled": True}).status_code == 202


@pytest.fixture
def both(clean_album_tables: sessionmaker[Session], world: World) -> Both:  # noqa: F811
    return Both(clean_album_tables, world)


def test_one_action_syncs_both_and_then_has_nothing_to_do(both: Both) -> None:
    assert both.sync() == []
    both.enable(DAY, "navidrome")
    both.enable(DAY, "spotify")
    assert both.server.calls == [] and both.spotify.spotify.creates == []  # nothing until asked
    assert both.sync() == [("navidrome", "synced"), ("spotify", "synced")]
    calls, writes = len(both.server.calls), both.spotify.spotify.writes
    assert both.sync() == []
    assert (len(both.server.calls), both.spotify.spotify.writes) == (calls, writes)

    both.spotify.programme("12", "11", day=DAY)
    assert len(both.server.calls) == calls
    both.server.fail = True
    assert both.sync() == [("navidrome", "error"), ("spotify", "synced")]
    both.server.fail = False
    assert both.sync() == [("navidrome", "synced")]  # only the failure is retried


def test_an_unexpected_failure_does_not_stop_the_other_destination(both: Both) -> None:
    both.enable(DAY, "navidrome")
    both.enable(DAY, "spotify")
    both.server.songs = [{"path": "/music/no-id.flac"}]
    assert both.sync() == [("navidrome", "error"), ("spotify", "synced")]


def test_one_day_can_be_synced_alone(both: Both) -> None:
    other = date(2026, 12, 22)  # made by the Spotify world
    both.enable(DAY, "spotify")
    both.enable(other, "spotify")
    assert both.sync(f"/radio/schedules/{DAY}/sync") == [("spotify", "synced")]
    assert both.spotify.status()["status"] == "dirty"
    assert both.api.post("/radio/schedules/2026-01-01/sync").status_code == 404


def test_navidrome_opt_out_during_library_scan(both: Both, monkeypatch: pytest.MonkeyPatch) -> None:
    path = f"/radio/schedules/{DAY}/navidrome"
    both.enable(DAY, "navidrome")
    song_index = NavidromeClient.song_index

    def scan(client: NavidromeClient) -> dict[str, set[str]]:
        assert both.api.put(path, json={"enabled": False}).status_code == 202
        return song_index(client)

    monkeypatch.setattr(NavidromeClient, "song_index", scan)
    assert both.sync() == []
    assert not both.server.exists
    assert both.api.get(path).json()["last_attempt_at"] is None


def test_spotify_opt_out_while_another_playlist_syncs(both: Both) -> None:
    path = f"/radio/schedules/{DAY}/spotify"
    # The Spotify fixture creates SPOTIFY_DAY first, so its playlist runs first.
    both.enable(SPOTIFY_DAY, "spotify")
    both.enable(DAY, "spotify")

    def disable_queued_playlist() -> None:
        both.spotify.spotify.during_search = lambda: None
        assert both.api.put(path, json={"enabled": False}).status_code == 202

    both.spotify.spotify.during_search = disable_queued_playlist
    assert both.sync() == [("spotify", "synced")]
    assert both.spotify.spotify.writes == 1
    assert both.api.get(path).json()["last_attempt_at"] is None


def test_runs_do_not_overlap(clean_album_tables: sessionmaker[Session]) -> None:
    entered, release = threading.Event(), threading.Event()
    order: list[str] = []

    def service(sync: Callable[[], None]) -> threading.Thread:
        def destination(_: int | None) -> list[SyncResult]:
            sync()
            return []

        run = PlaylistSyncService(clean_album_tables, [destination]).sync_all
        return threading.Thread(target=run)

    def slow() -> None:
        entered.set()
        release.wait(10)
        order.append("first")

    first, second = service(slow), service(lambda: order.append("second"))
    first.start()
    assert entered.wait(10)
    second.start()
    second.join(0.3)
    assert second.is_alive() and order == []
    release.set()
    first.join(10)
    second.join(10)
    assert order == ["first", "second"]


def test_daily_job_reports_each_result(both: Both, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "_session_factory", lambda settings: both.sf)
    monkeypatch.setattr(jobs, "build_playlist_sync_service", lambda settings, sf: both.service)
    both.enable(DAY, "navidrome")
    both.enable(DAY, "spotify")
    both.server.fail = True
    jobs.sync_playlists_once(Settings())
    events = [(e.job, e.type, e.message) for e in WorkerEventLog(both.sf).recent()]
    assert [(job, type) for job, type, _ in events] == [
        ("playlist_sync", "failed"),
        ("playlist_sync", "synced"),
    ]
    assert events[1][2] == "MCM Radio — 2026-10-19 to Spotify · 3 tracks"
    assert [run.job for run in AlbumRepo(both.sf).job_runs()] == ["playlist_sync"]
