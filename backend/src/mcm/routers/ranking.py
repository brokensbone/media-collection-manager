from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..models import BeetsAlbumCache, YearRanking

router = APIRouter(prefix="/rankings", tags=["rankings"])


class RankingBody(BaseModel):
    album_ids: list[str]
    list_length: int = Field(ge=1, le=10000)


@router.get("/{year}")
def get_ranking(year: int, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as db:
        albums = db.scalars(select(BeetsAlbumCache).where(BeetsAlbumCache.year == year)).all()
        saved = db.get(YearRanking, year)
        ordered = saved.album_ids if saved else []
        order = {key: n for n, key in enumerate(ordered)}
        albums.sort(
            key=lambda a: (
                order.get(a.beets_id, len(order)),
                a.artist.casefold(),
                a.title.casefold(),
                a.beets_id,
            )
        )
        return {
            "year": year,
            "list_length": saved.list_length if saved else 20,
            "albums": [{"id": a.beets_id, "artist": a.artist, "title": a.title} for a in albums],
        }


@router.put("/{year}")
def save_ranking(year: int, body: RankingBody, request: Request) -> dict[str, bool]:
    if year < 1900 or year > 2100 or len(set(body.album_ids)) != len(body.album_ids):
        raise HTTPException(400, "Invalid year or duplicate albums")
    with request.app.state.session_factory.begin() as db:
        valid = set(
            db.scalars(select(BeetsAlbumCache.beets_id).where(BeetsAlbumCache.year == year)).all()
        )
        if not set(body.album_ids).issubset(valid):
            raise HTTPException(400, "Albums must belong to this year")
        saved = db.get(YearRanking, year)
        if saved is None:
            saved = YearRanking(year=year, album_ids=body.album_ids, list_length=body.list_length)
            db.add(saved)
        else:
            # Preserve entries temporarily absent from the refreshed cache.
            saved.album_ids = body.album_ids + [
                album_id for album_id in saved.album_ids if album_id not in valid
            ]
            saved.list_length = body.list_length
    return {"saved": True}
