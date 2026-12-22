from datetime import date

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from mcm.adapters.album_repo import AlbumRepo
from mcm.adapters.beets import BeetsAlbum, BeetsTrack
from mcm.adapters.beets_cache import BeetsCatalogCache
from mcm.adapters.spotify_api import HttpxSpotifyApiClient
from mcm.app import create_app
from mcm.config import Settings
from mcm.models import Album, AlbumState, Provenance
from mcm.radio_schedules import (
    RadioScheduleService,
    ScheduleInput,
    ScheduleItemInput,
    ScheduleSessionInput,
)
from mcm.spotify_match import SpotifyMatchService

from .fakes import StubTokens

API = "https://api.test/v1"
DAY = date(2026, 12, 22)
URL = "/radio/schedules/2026-12-22/spotify/preview"


def _track(id: str, name: str, seconds: int, artist: str = "Band", **extra) -> dict:
    return {
        "id": id,
        "name": name,
        "duration_ms": seconds * 1000,
        "artists": [{"name": artist}],
        "is_playable": True,
        **extra,
    }


def _album(artist: str, *tracks: dict, next: str | None = None) -> dict:
    return {
        "name": "Record",
        "artists": [{"name": artist}],
        "tracks": {"items": list(tracks), "next": next},
    }


@pytest.fixture
def client(clean_album_tables: sessionmaker[Session]) -> TestClient:
    """Album 1 is linked by release group, 2 by Beets id to the wrong artist, 3 not at all."""
    sf = clean_album_tables
    cache = BeetsCatalogCache(sf)
    albums = [
        BeetsAlbum("1", "Band", "Record", "rg1"),
        BeetsAlbum("2", "Duo", "Second", None),
        BeetsAlbum("3", "Various Artists", "Comp", None),
    ]
    tracks = [
        BeetsTrack("1", "11", 1, 1, "One", 100, "1/1.flac"),
        BeetsTrack("1", "12", 1, 2, "Two", 200, "1/2.flac"),
        BeetsTrack("2", "21", 1, 1, "Solo", 150, "2/1.flac"),
        BeetsTrack("3", "31", 1, 1, "Comp Song", 90, "3/1.flac"),
        BeetsTrack("1", "99", 1, 3, "Deleted later", 10, "1/3.flac"),
    ]
    cache.replace(albums, tracks)
    with sf() as session:
        for fields in (
            {"spotify_id": "al1", "mb_releasegroup_id": "rg1", "artist": "Band"},
            {"spotify_id": "al2", "owned_beets_id": "2", "artist": "Duo"},
        ):
            session.add(
                Album(title="x", state=AlbumState.owned, provenance=Provenance.manual, **fields)
            )
        session.commit()

    def item(id: str) -> ScheduleItemInput:
        return ScheduleItemInput("track", None, id)

    RadioScheduleService(sf).replace(
        DAY,
        ScheduleInput(
            None,
            [
                ScheduleSessionInput(
                    "track_hour", "A", None, None, [item(i) for i in ("21", "99", "31", "11")]
                ),
                ScheduleSessionInput(
                    "album_session", "B", None, None, [ScheduleItemInput("album", "1", None)]
                ),
            ],
        ),
    )
    cache.replace(albums, tracks[:-1])
    app = create_app(Settings())
    app.state.spotify_match_service = SpotifyMatchService(
        session_factory=sf,
        repo=AlbumRepo(sf),
        api=HttpxSpotifyApiClient(API, 300),
        tokens=StubTokens(),
    )
    return TestClient(app)


@respx.mock
def test_preview_uses_linked_albums_then_search_and_keeps_playlist_order(
    client: TestClient,
) -> None:
    first = respx.get(f"{API}/albums/al1", params={"market": "GB"}).respond(
        json=_album("Band", _track("t1", "One", 101), next=f"{API}/more")
    )
    respx.get(f"{API}/more").respond(
        json={"items": [_track("t2", "Two (Live)", 200)], "next": None}
    )
    # A wrong link, with a track that would otherwise look right.
    respx.get(f"{API}/albums/al2").respond(json=_album("Stranger", _track("no", "Solo", 150)))
    search = respx.get(f"{API}/search").mock(
        side_effect=[
            httpx.Response(
                200, json={"tracks": {"items": [_track("t3", "Solo", 151, artist="Duo")]}}
            ),
            httpx.Response(200, json={"tracks": {"items": []}}),
        ]
    )
    response = client.get(URL)
    assert response.status_code == 200
    body = response.json()
    assert (body["matched"], body["ambiguous"], body["missing"]) == (3, 0, 3)
    rows = [
        (t["position"], t["item_id"], t["status"], t["found_in"], (t["spotify"] or {}).get("id"))
        for t in body["tracks"]
    ]
    assert rows == [
        (0, "21", "matched", "search", "t3"),
        (1, "99", "missing", None, None),
        (2, "31", "missing", None, None),
        (3, "11", "matched", "linked_album", "t1"),
        (4, "11", "matched", "linked_album", "t1"),
        (5, "12", "missing", None, None),
    ]
    assert "No longer in the MCM library" in body["tracks"][1]["reason"]
    assert "Compilation" in body["tracks"][2]["reason"]
    assert body["tracks"][0]["spotify"]["url"] == "https://open.spotify.com/track/t3"
    assert first.call_count == 1  # a repeated track and album cost one lookup
    assert search.calls[0].request.url.params["q"] == 'track:"Solo" artist:"Duo"'
    assert all(call.request.method == "GET" for call in respx.calls)


@respx.mock
def test_length_mismatch_on_the_linked_album_is_reported_with_candidates(
    client: TestClient,
) -> None:
    respx.get(f"{API}/albums/al1").respond(
        json=_album("Band", _track("t1", "One", 100), _track("t2", "Two", 260))
    )
    respx.get(f"{API}/albums/al2").respond(404)  # withdrawn album falls back to search
    respx.get(f"{API}/search").respond(json={"tracks": {"items": []}})
    two = client.get(URL).json()["tracks"][5]
    assert two["status"] == "ambiguous" and "60s longer" in two["reason"]
    assert two["found_in"] == "linked_album" and two["spotify"] is None
    assert [c["id"] for c in two["candidates"]] == ["t2"]


@respx.mock
def test_errors_are_actionable(client: TestClient) -> None:
    assert client.get("/radio/schedules/2026-01-01/spotify/preview").status_code == 404
    respx.get(url__startswith=API).respond(403)
    assert client.get(URL).status_code == 502
    client.app.state.spotify_match_service._tokens = StubTokens(fail=True)  # type: ignore[attr-defined]
    response = client.get(URL)
    assert response.status_code == 401 and "Reconnect" in response.json()["detail"]
