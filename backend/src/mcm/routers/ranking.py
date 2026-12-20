from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..adapters.event_log import WorkerEventLog
from ..models import BeetsAlbumCache, YearRanking

router = APIRouter(prefix="/rankings", tags=["rankings"])


class RankingBody(BaseModel):
    album_ids: list[str]
    list_length: int = Field(ge=1, le=10000)


def _selected(saved: YearRanking | None) -> list[str]:
    # Legacy rows contain the whole catalogue, with the old top N first.
    # Slice before checking availability so a missing pick never promotes another album.
    return saved.album_ids[: saved.list_length] if saved else []


@router.get("/{year}")
def get_ranking(year: int, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as db:
        albums = db.execute(
            select(BeetsAlbumCache.beets_id, BeetsAlbumCache.artist, BeetsAlbumCache.title).where(
                BeetsAlbumCache.year == year
            )
        )
        saved = db.get(YearRanking, year)
        return {
            "year": year,
            "list_length": saved.list_length if saved else 20,
            "selected_ids": _selected(saved),
            "albums": [{"id": a.beets_id, "artist": a.artist, "title": a.title} for a in albums],
        }


@router.put("/{year}")
def save_ranking(year: int, body: RankingBody, request: Request) -> dict[str, bool]:
    chosen = set(body.album_ids)
    if year < 1900 or year > 2100 or len(chosen) != len(body.album_ids):
        raise HTTPException(400, "Invalid year or duplicate albums")
    if len(chosen) > body.list_length:
        raise HTTPException(400, "Remove albums before reducing the list size")
    factory = request.app.state.session_factory
    with factory.begin() as db:
        saved = db.get(YearRanking, year)
        # Previously selected IDs may be temporarily absent during a catalogue change.
        additions = chosen.difference(_selected(saved))
        if additions:
            valid = set(
                db.scalars(
                    select(BeetsAlbumCache.beets_id).where(
                        BeetsAlbumCache.year == year, BeetsAlbumCache.beets_id.in_(additions)
                    )
                )
            )
            if additions != valid:
                raise HTTPException(400, "Albums must belong to this year")
        if saved is None:
            saved = YearRanking(year=year)
            db.add(saved)
        saved.album_ids = sorted(chosen)
        saved.list_length = body.list_length
    WorkerEventLog(factory).emit(
        job="best_of",
        type="saved",
        message=f"Best of {year} saved · {len(chosen)} of {body.list_length} chosen",
    )
    return {"saved": True}
