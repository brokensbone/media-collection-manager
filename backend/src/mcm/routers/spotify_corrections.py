import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..ports.spotify import ReauthRequired
from ..spotify_match import CorrectionError, SpotifyMatchService

router = APIRouter(prefix="/radio/spotify/corrections", tags=["radio"])


class CorrectionBody(BaseModel):
    """Either a Spotify track (link, URI or id) to use, or `skip` to always leave it out."""

    track: str | None = None
    skip: bool = False


def _service(request: Request) -> SpotifyMatchService:
    return request.app.state.spotify_match_service  # type: ignore[no-any-return]


@router.put("/{item_id}", status_code=204)
def correct(item_id: str, body: CorrectionBody, request: Request) -> None:
    if (body.track is None) != body.skip:
        raise HTTPException(status_code=400, detail="Give either a track or skip, not both")
    try:
        known = _service(request).correct(item_id, body.track)
    except CorrectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ReauthRequired as exc:
        raise HTTPException(status_code=401, detail="Reconnect Spotify first.") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Spotify lookup failed. Try again.") from exc
    if not known:
        raise HTTPException(status_code=404, detail="No such track in the library")


@router.delete("/{item_id}", status_code=204)
def remove_correction(item_id: str, request: Request) -> None:
    if not _service(request).remove_correction(item_id):
        raise HTTPException(status_code=404, detail="No correction for this track")
