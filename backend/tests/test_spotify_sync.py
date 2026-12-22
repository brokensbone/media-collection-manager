import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mcm.adapters.album_repo import AlbumRepo
from mcm.adapters.beets import BeetsAlbum, BeetsTrack
from mcm.adapters.beets_cache import BeetsCatalogCache
from mcm.adapters.spotify_api import HttpxSpotifyApiClient
from mcm.app import create_app
from mcm.config import Settings
from mcm.models import PlaylistSpotifySync
from mcm.radio_schedules import (
    RadioScheduleService,
    ScheduleInput,
    ScheduleItemInput,
    ScheduleSessionInput,
)
from mcm.spotify_match import SpotifyMatchService
from mcm.spotify_sync import SpotifySyncService

from .fakes import StubTokens

API = "https://api.test/v1"
DAY = date(2026, 12, 22)
ROOT = "/radio/schedules/2026-12-22/spotify"
CORRECTION = "/radio/spotify/corrections/"
FIXED = "F" * 22


class Auth(StubTokens):
    scopes = "user-library-read playlist-modify-private"

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes.split()


class Spotify:
    """A fake Spotify with a searchable catalogue and one possible playlist."""

    def __init__(self) -> None:
        self.catalogue = {"One": "one", "Two": "two"}
        self.playlist: list[str] | None = None
        self.creates: list[dict] = []
        self.writes = 0
        self.fail_write: int | None = None
        self.during_search = lambda: None

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        if path == "/search":
            self.during_search()
            title = request.url.params["q"].split('"')[1]
            found = [self._track(self.catalogue[title], title)] if title in self.catalogue else []
            return httpx.Response(200, json={"tracks": {"items": found}})
        if path == f"/tracks/{FIXED}":
            return httpx.Response(200, json=self._track(FIXED, "Another name"))
        if path.startswith("/tracks/"):
            return httpx.Response(404)
        body = json.loads(request.content)
        if (request.method, path) == ("POST", "/me/playlists"):
            self.creates.append(body)
            self.playlist = []
            return httpx.Response(201, json={"id": "p1"})
        assert path == "/playlists/p1/items"
        self.writes += 1
        if self.writes == self.fail_write:
            return httpx.Response(500)
        assert len(body["uris"]) <= 100
        ids = [uri.removeprefix("spotify:track:") for uri in body["uris"]]
        self.playlist = ids if request.method == "PUT" else [*(self.playlist or []), *ids]
        return httpx.Response(200, json={"snapshot_id": "s"})

    @staticmethod
    def _track(id: str, name: str) -> dict:
        return {"id": id, "name": name, "duration_ms": 100_000, "artists": [{"name": "Band"}]}


class World:
    def __init__(self, sf: sessionmaker[Session]) -> None:
        self.sf = sf
        self.spotify = Spotify()
        self.auth = Auth()
        self.refresh_library()
        self.programme("11", "12", "13", "11")
        api = HttpxSpotifyApiClient(API, 300)
        matcher = SpotifyMatchService(
            session_factory=sf, repo=AlbumRepo(sf), api=api, tokens=self.auth
        )
        self.worker = SpotifySyncService(
            session_factory=sf, matcher=matcher, api=api, auth=self.auth
        )
        app = create_app(Settings())
        app.state.spotify_match_service = matcher
        app.state.spotify_destination_service._sf = sf
        self.api = TestClient(app)

    def refresh_library(self, third: str = "Three") -> None:
        titles = {"11": "One", "12": "Two", "13": third}
        BeetsCatalogCache(self.sf).replace(
            [BeetsAlbum("1", "Band", "Record", None)],
            [
                BeetsTrack("1", id, 1, n, title, 100, f"{id}.flac")
                for n, (id, title) in enumerate(titles.items(), 1)
            ],
        )

    def programme(self, *items: str, day: date = DAY) -> None:
        RadioScheduleService(self.sf).replace(
            day,
            ScheduleInput(
                None,
                [
                    ScheduleSessionInput(
                        "track_hour",
                        "A",
                        None,
                        None,
                        [ScheduleItemInput("track", None, i) for i in items],
                    )
                ],
            ),
        )

    def enable(self) -> None:
        assert self.api.put(ROOT, json={"enabled": True}).status_code == 202

    def status(self) -> dict:
        return self.api.get(ROOT).json()

    def age_last_attempt(self) -> None:
        with self.sf() as session:
            row = session.scalars(select(PlaylistSpotifySync)).one()
            row.last_attempt_at = datetime.now(UTC) - timedelta(minutes=16)
            session.commit()


@pytest.fixture
def world(clean_album_tables: sessionmaker[Session]):
    world = World(clean_album_tables)
    with respx.mock:
        respx.route(url__startswith=API).mock(side_effect=world.spotify.handle)
        yield world


def test_sync_creates_one_private_playlist_and_follows_edits(world: World) -> None:
    world.worker.sync_pending()
    assert world.status()["enabled"] is False and world.spotify.creates == []
    world.enable()
    assert world.status()["status"] == "pending"
    world.worker.sync_pending()
    assert world.spotify.playlist == ["one", "two", "one"]  # order and deliberate repeat kept
    assert world.spotify.creates[0]["public"] is False
    assert world.spotify.creates[0]["name"] == "MCM Radio — 2026-12-22"
    status = world.status()
    assert status["status"] == "synced" and status["track_count"] == 3
    assert status["playlist_url"] == "https://open.spotify.com/playlist/p1"
    assert [(t["title"], t["status"]) for t in status["skipped"]] == [("Three", "missing")]

    writes = world.spotify.writes
    world.worker.sync_pending()
    assert world.spotify.writes == writes  # nothing to do

    world.programme("12", "11")
    assert world.status()["status"] == "pending"
    world.worker.sync_pending()
    assert world.spotify.playlist == ["two", "one"] and len(world.spotify.creates) == 1

    world.api.put(ROOT, json={"enabled": False})
    world.programme("11")
    world.worker.sync_pending()
    assert world.spotify.playlist == ["two", "one"]
    world.enable()
    world.worker.sync_pending()
    assert world.spotify.playlist == ["one"] and len(world.spotify.creates) == 1


def test_long_playlists_are_written_in_hundreds_and_recover_from_a_partial_write(
    world: World,
) -> None:
    world.programme(*["11", "12"] * 125)
    world.enable()
    world.spotify.fail_write = 2
    world.worker.sync_pending()
    status = world.status()
    assert status["status"] == "error" and "500" in status["error"]
    assert status["playlist_url"]  # remembered, so the retry does not create another
    world.worker.sync_pending()
    assert world.spotify.writes == 2  # waits before retrying
    world.age_last_attempt()
    world.worker.sync_pending()
    assert world.spotify.playlist == ["one", "two"] * 125
    assert world.status()["status"] == "synced" and len(world.spotify.creates) == 1


def test_an_edit_during_a_sync_is_not_lost(world: World) -> None:
    world.enable()

    def edit() -> None:
        world.spotify.during_search = lambda: None
        world.programme("12")

    world.spotify.during_search = edit
    world.worker.sync_pending()
    assert world.status()["status"] == "pending"
    world.worker.sync_pending()
    assert world.spotify.playlist == ["two"] and len(world.spotify.creates) == 1


def test_nothing_is_written_without_matches_or_permission(world: World) -> None:
    world.enable()
    world.auth.scopes = "user-library-read"
    world.worker.sync_pending()
    assert "Reconnect Spotify" in world.status()["error"]
    world.auth.scopes = Auth.scopes
    world.enable()  # asking again retries at once
    world.worker.sync_pending()
    assert world.spotify.playlist == ["one", "two", "one"]
    world.spotify.catalogue = {}
    world.enable()
    world.worker.sync_pending()
    assert "No tracks were found" in world.status()["error"]
    assert world.spotify.playlist == ["one", "two", "one"]
    assert RadioScheduleService(world.sf).playable_paths(DAY)  # MCM's own copy is untouched


def test_corrections_resync_and_survive_a_library_refresh(world: World) -> None:
    world.enable()
    world.worker.sync_pending()
    link = f"https://open.spotify.com/intl-de/track/{FIXED}?si=x"
    assert world.api.put(CORRECTION + "13", json={"track": link}).status_code == 204
    assert world.status()["status"] == "pending"
    world.refresh_library()
    world.worker.sync_pending()
    assert world.spotify.playlist == ["one", "two", FIXED, "one"]
    assert world.status()["skipped"] == []

    assert world.api.put(CORRECTION + "11", json={"skip": True}).status_code == 204
    world.worker.sync_pending()
    assert world.spotify.playlist == ["two", FIXED]
    assert {t["status"] for t in world.status()["skipped"]} == {"skipped"}
    assert world.api.get(ROOT + "/preview").json()["skipped"] == 2

    assert world.api.delete(CORRECTION + "11").status_code == 204
    world.refresh_library(third="A different song")  # Beets reused the id
    world.worker.sync_pending()
    assert world.spotify.playlist == ["one", "two", "one"]


def test_bad_corrections_are_refused(world: World) -> None:
    def put(item: str, body: dict) -> int:
        return world.api.put(CORRECTION + item, json=body).status_code

    assert put("13", {}) == 400
    assert put("13", {"track": FIXED, "skip": True}) == 400
    assert put("13", {"track": "https://open.spotify.com/album/" + FIXED}) == 400
    assert put("13", {"track": "G" * 22}) == 400
    assert put("missing", {"track": FIXED}) == 404
    assert world.api.delete(CORRECTION + "13").status_code == 404
    assert world.api.put("/radio/schedules/2026-01-01/spotify", json={}).status_code == 404
    assert world.api.get("/radio/schedules/2026-01-01/spotify").status_code == 404
