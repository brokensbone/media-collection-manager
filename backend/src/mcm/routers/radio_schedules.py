from datetime import date

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..navidrome_sync import NavidromeSyncService, NavidromeSyncView
from ..ports.spotify import ReauthRequired
from ..radio_schedules import (
    RadioScheduleService,
    ScheduleError,
    ScheduleInput,
    ScheduleItemInput,
    ScheduleSessionInput,
    ScheduleSummary,
    ScheduleView,
)
from ..spotify_match import PlaylistPreview, SpotifyMatchService
from ..spotify_sync import SpotifyDestinationService, SpotifySyncView

router = APIRouter(prefix="/radio/schedules", tags=["radio"])


class DestinationBody(BaseModel):
    enabled: bool = True


@router.get("/{schedule_date}/navidrome")
def navidrome_status(schedule_date: date, request: Request) -> NavidromeSyncView:
    service: NavidromeSyncService = request.app.state.navidrome_sync_service
    result = service.status(schedule_date)
    if result is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return result


@router.put("/{schedule_date}/navidrome", status_code=202)
def select_navidrome(
    schedule_date: date, body: DestinationBody, request: Request
) -> NavidromeSyncView:
    service: NavidromeSyncService = request.app.state.navidrome_sync_service
    result = service.select(schedule_date, body.enabled)
    if result is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return result


@router.get("/{schedule_date}/spotify")
def spotify_status(schedule_date: date, request: Request) -> SpotifySyncView:
    service: SpotifyDestinationService = request.app.state.spotify_destination_service
    result = service.status(schedule_date)
    if result is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return result


@router.put("/{schedule_date}/spotify", status_code=202)
def select_spotify(schedule_date: date, body: DestinationBody, request: Request) -> SpotifySyncView:
    service: SpotifyDestinationService = request.app.state.spotify_destination_service
    result = service.select(schedule_date, body.enabled)
    if result is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return result


@router.get("/{schedule_date}/spotify/preview")
def preview_spotify(schedule_date: date, request: Request) -> PlaylistPreview:
    """Which tracks would be found on Spotify. Changes nothing there or here."""
    service: SpotifyMatchService = request.app.state.spotify_match_service
    try:
        result = service.preview(schedule_date)
    except ReauthRequired as exc:
        raise HTTPException(status_code=401, detail="Reconnect Spotify first.") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Spotify lookup failed. Try again.") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return result


class ScheduleItemBody(BaseModel):
    kind: str
    beets_id: str | None = None
    item_id: str | None = None


class ScheduleSessionBody(BaseModel):
    kind: str
    title: str
    starts_at: str | None = None
    note: str | None = None
    items: list[ScheduleItemBody]


class ScheduleBody(BaseModel):
    note: str | None = None
    sessions: list[ScheduleSessionBody]


def _service(request: Request) -> RadioScheduleService:
    return request.app.state.radio_schedule_service  # type: ignore[no-any-return]


def _input(body: ScheduleBody) -> ScheduleInput:
    return ScheduleInput(
        note=body.note,
        sessions=[
            ScheduleSessionInput(
                kind=session.kind,
                title=session.title,
                starts_at=session.starts_at,
                note=session.note,
                items=[
                    ScheduleItemInput(kind=item.kind, beets_id=item.beets_id, item_id=item.item_id)
                    for item in session.items
                ],
            )
            for session in body.sessions
        ],
    )


@router.get("")
def schedules(request: Request) -> list[ScheduleSummary]:
    return _service(request).list_schedules()


@router.get("/{schedule_date}")
def schedule(schedule_date: date, request: Request) -> ScheduleView:
    result = _service(request).get(schedule_date)
    if result is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return result


@router.put("/{schedule_date}")
def replace_schedule(schedule_date: date, body: ScheduleBody, request: Request) -> ScheduleView:
    try:
        return _service(request).replace(schedule_date, _input(body))
    except ScheduleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
