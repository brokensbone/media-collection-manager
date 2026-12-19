from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from mcm.adapters.beets import BeetsAlbum, BeetsTrack
from mcm.adapters.beets_cache import BeetsCatalogCache
from mcm.app import create_app
from mcm.collection_health import inspect_library


def test_report_uses_worker_snapshot_and_never_exposes_paths(
    clean_album_tables: sessionmaker[Session], tmp_path: Path
) -> None:
    app = create_app()
    app.state.session_factory = clean_album_tables
    client = TestClient(app)
    assert client.get("/library/health").json()["checked_at"] is None
    albums = [BeetsAlbum(str(i), "Artist", f"Album {i}", None) for i in range(3)]
    tracks = [
        BeetsTrack("0", "1", 1, 1, "First", 90, "private.flac", 3, "recording", 3),
        BeetsTrack("0", "2", 1, 3, "Third", 90, "other.flac", 3, "recording"),
        BeetsTrack("0", "3", 2, 1, "", 90, "disc2.flac", 1),
        BeetsTrack("1", "4", 1, 1, "Fine", 90, "ok/song.flac", 1),
    ]
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok/song.flac").touch()
    (tmp_path / "ok/Cover.JPG").touch()
    findings = inspect_library(albums, tracks, tmp_path)
    BeetsCatalogCache(clean_album_tables).replace(albums, tracks, health=findings)
    response = client.get("/library/health")
    assert "private.flac" not in response.text
    body = response.json()
    assert body["albums"] == 3 and body["checked_at"]
    assert [f["id"] for f in body["findings"]] == ["0", "2"]
    issues = body["findings"][0]["issues"]
    assert set(issues) == {"Files", "Artwork", "Incomplete", "Tags", "Repeated recordings"}
    assert issues["Incomplete"] == ["Missing discs 3", "Disc 1 · missing numbers 2"]
    assert len(issues["Repeated recordings"]) == 2
