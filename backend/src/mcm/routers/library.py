from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from ..adapters.album_repo import AlbumSummary
from ..adapters.spotify_api import HttpxSpotifyApiClient
from ..library_assist import OwnedAlbum
from ..models import BeetsAlbumCache
from ..ports.spotify import ReauthRequired

router = APIRouter(tags=["library"])


def _spotify(request: Request) -> tuple[HttpxSpotifyApiClient, str]:
    settings = request.app.state.settings
    try:
        token = request.app.state.auth_service.valid_access_token()
    except ReauthRequired as exc:
        raise HTTPException(status_code=401, detail="Reconnect Spotify first.") from exc
    return HttpxSpotifyApiClient(
        settings.spotify_api_url, settings.art_target_px, settings.spotify_market
    ), token


@router.get("/dismissed/spotify-saved")
def dismissed_spotify_saved(request: Request) -> list[str]:
    api, token = _spotify(request)
    return [album.spotify_id for album in api.saved_albums(token)]


class UnsaveRequest(BaseModel):
    album_ids: list[int]


@router.post("/dismissed/spotify-unsave")
def unsave_dismissed(body: UnsaveRequest, request: Request) -> dict[str, list[int]]:
    albums = {a.id: a for a in request.app.state.album_repo.list_albums("dismissed")}
    if not body.album_ids or any(
        i not in albums or not albums[i].spotify_id for i in body.album_ids
    ):
        raise HTTPException(status_code=400, detail="Select dismissed albums with Spotify IDs.")
    api, token = _spotify(request)
    saved = {a.spotify_id for a in api.saved_albums(token)}
    ids = list(dict.fromkeys(i for i in body.album_ids if albums[i].spotify_id in saved))
    completed: list[int] = []
    for start in range(0, len(ids), 50):
        batch = ids[start : start + 50]
        try:
            api.unsave_albums(token, [albums[i].spotify_id for i in batch])
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Spotify unsave failed after {len(completed)} albums. Refresh and retry.",
            ) from exc
        completed.extend(batch)
    return {"unsaved": completed}


@router.get("/albums")
def list_albums(request: Request, state: str | None = None) -> list[AlbumSummary]:
    return request.app.state.album_repo.list_albums(state)  # type: ignore[no-any-return]


@router.get("/owned")
def owned_library(request: Request) -> list[OwnedAlbum]:
    """The Owned view: the full beets library (what you own), enriched with Spotify where it
    matches — not just the Spotify∩beets overlap that the funnel's `owned` state captures."""
    return request.app.state.library_assist_service.owned_library()  # type: ignore[no-any-return]


@router.get("/library/health")
def collection_health(request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        rows = session.execute(
            select(
                BeetsAlbumCache.beets_id,
                BeetsAlbumCache.artist,
                BeetsAlbumCache.title,
                BeetsAlbumCache.health,
                BeetsAlbumCache.refreshed_at,
            ).order_by(BeetsAlbumCache.artist, BeetsAlbumCache.title)
        ).all()
    return {
        "checked_at": rows[0].refreshed_at if rows and rows[0].health is not None else None,
        "albums": len(rows),
        "findings": [
            {"id": r.beets_id, "artist": r.artist, "title": r.title, "issues": r.health}
            for r in rows
            if r.health
        ],
    }
