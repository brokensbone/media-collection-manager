from datetime import UTC, datetime
from uuid import uuid4

import httpx
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mcm.adapters.beets import BeetsAlbum, BeetsTrack
from mcm.adapters.beets_cache import BeetsCatalogCache
from mcm.adapters.event_log import WorkerEventLog
from mcm.app import create_app
from mcm.collection_health import audio_summaries
from mcm.config import Settings
from mcm.models import Album, AlbumState, PlayHistory, Provenance


def client(sf: sessionmaker[Session]) -> TestClient:
    app = create_app(Settings(musicbrainz_url="https://mb.test", musicbrainz_min_interval=0))
    app.state.session_factory = sf
    app.state.event_log = WorkerEventLog(sf)
    return TestClient(app)


@respx.mock
def test_discography_and_wants(clean_album_tables: sessionmaker[Session]) -> None:
    sf = clean_album_tables
    api = client(sf)
    artist = str(uuid4())
    groups = [
        {
            "id": str(uuid4()),
            "title": t,
            "primary-type": "Album",
            "artist-credit": [{"artist": {"name": "A"}}],
        }
        for t in ("Owned", "Dismissed", "Missing")
    ]
    respx.get("https://mb.test/artist").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(
                200, json={"artists": [{"id": artist, "name": "A", "disambiguation": "UK band"}]}
            ),
        ]
    )
    page = respx.get("https://mb.test/release-group").respond(
        200, json={"release-groups": groups, "release-group-count": 5}
    )
    BeetsCatalogCache(sf).replace(
        [
            BeetsAlbum("7", "A", "Owned", groups[0]["id"], mb_artist_id=artist),
            BeetsAlbum("8", "B", "Other", None),
        ]
    )
    with sf.begin() as session:
        session.add(
            Album(
                artist="A",
                title="Dismissed",
                mb_releasegroup_id=groups[1]["id"],
                spotify_id="album",
                state=AlbumState.dismissed,
                provenance=Provenance.spotify_save,
            )
        )
        session.add(
            PlayHistory(spotify_track_id="t", spotify_album_id="album", played_at=datetime.now(UTC))
        )
    assert api.get("/gaps/artists").json()[0] == {
        "name": "A",
        "plays": 1,
        "albums": 1,
        "id": artist,
    }
    assert api.get("/gaps/search?q=A").json()[0]["note"] == "UK band"
    url = f"/gaps/artists/{artist}"
    body = api.get(url).json()
    assert body["next"] == 3
    assert [r["state"] for r in body["groups"]] == ["owned", "dismissed", "missing"]
    assert api.post(f"{url}/{groups[0]['id']}/want").status_code == 409
    for group in groups[1:]:
        action = f"{url}/{group['id']}/want"
        first = api.post(action)
        assert first.status_code == 200 and api.post(action).json() == first.json()
    assert page.call_count == 1
    assert [r["state"] for r in api.get(url).json()["groups"]] == ["owned", "wanted", "wanted"]
    with sf() as session:
        assert len(session.scalars(select(Album)).all()) == 2
    assert len(WorkerEventLog(sf).recent(after=None, limit=10)) == 2


def test_upgrade_decisions_survive_refresh_without_changing_ownership(
    clean_album_tables: sessionmaker[Session],
) -> None:
    sf = clean_album_tables
    api = client(sf)
    cache = BeetsCatalogCache(sf)
    albums = [BeetsAlbum("1", "A", "LP", "rg"), BeetsAlbum("2", "B", "Other", None)]
    tracks = [
        BeetsTrack("1", "a", 1, 1, "A", 10, "a", audio_format="MP3", kbps=128),
        BeetsTrack("1", "b", 1, 2, "B", 10, "b", audio_format="FLAC", kbps=900, bit_depth=16),
        BeetsTrack("2", "c", 1, 1, "C", 10, "c", audio_format="FLAC", kbps=150),
    ]
    audio = audio_summaries(tracks)
    assert audio["2"]["reasons"] == []
    cache.replace(albums, tracks, audio=audio, health={"2": {"Files": ["C"]}})
    url = "/gaps/upgrades"
    items = api.get(url).json()["items"]
    assert items[0]["reasons"] == ["Lossy", "Below 192 kbps", "Mixed quality"]
    assert items[1]["reasons"] == ["Incomplete"]
    for status in ["requested", "dismissed", "review"]:
        assert api.post(f"{url}/1/{status}").json() == {"status": status}
        cache.replace(albums, tracks, audio=audio)
        assert api.get(url).json()["items"][0]["status"] == status
        assert cache.all_albums() == albums
    assert api.post(f"{url}/99/requested").status_code == 404
    with sf() as session:
        assert not session.scalars(select(Album)).all()
