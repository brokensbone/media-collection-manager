from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from mcm.models import Base, BeetsAlbumCache, YearRanking
from mcm.routers.ranking import router


def test_rankings_persist_independently_and_append_new_albums():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all(
            [
                BeetsAlbumCache(
                    beets_id=str(i),
                    artist="Artist",
                    title=f"Album {i}",
                    year=2026,
                    refreshed_at=datetime.now(UTC),
                )
                for i in (1, 2)
            ]
        )
    app = FastAPI()
    app.state.session_factory = factory
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/rankings/2026").json()["list_length"] == 20
    assert client.get("/rankings/2026").json()["selected_ids"] == []
    with factory.begin() as db:
        db.add(YearRanking(year=2026, album_ids=["2", "1"], list_length=1))
    with factory.begin() as db:
        db.add(
            BeetsAlbumCache(
                beets_id="3",
                artist="Artist",
                title="Album 0",
                year=2026,
                refreshed_at=datetime.now(UTC),
            )
        )
    saved = client.get("/rankings/2026").json()
    assert saved["list_length"] == 1
    assert saved["selected_ids"] == ["2"]
    assert {a["id"] for a in saved["albums"]} == {"1", "2", "3"}
    with factory.begin() as db:
        db.delete(db.get_one(BeetsAlbumCache, "2"))
    assert client.get("/rankings/2026").json()["selected_ids"] == ["2"]
    assert client.put("/rankings/2026", json={"album_ids": ["2"], "list_length": 5}).is_success
    assert client.get("/rankings/2026").json()["selected_ids"] == ["2"]
    assert client.put("/rankings/2026", json={"album_ids": [], "list_length": 5}).is_success
    assert client.get("/rankings/2026").json()["selected_ids"] == []
    assert (
        client.put("/rankings/2026", json={"album_ids": ["2"], "list_length": 5}).status_code == 400
    )
    assert (
        client.put("/rankings/2026", json={"album_ids": ["1", "3"], "list_length": 1}).status_code
        == 400
    )
    assert (
        client.put("/rankings/2025", json={"album_ids": ["1"], "list_length": 1}).status_code == 400
    )
    assert client.get("/rankings/2025").json()["albums"] == []
    assert (
        client.put("/rankings/2026", json={"album_ids": ["2", "2"], "list_length": 1}).status_code
        == 400
    )
    assert (
        client.put("/rankings/2026", json={"album_ids": ["3", "1"], "list_length": 3}).status_code
        == 200
    )
    assert client.get("/rankings/2026").json()["list_length"] == 3
