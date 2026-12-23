from datetime import date

from fastapi import APIRouter, HTTPException, Request

from ..playlist_sync import PlaylistSyncService, SyncResult

router = APIRouter(prefix="/radio", tags=["radio"])


def _service(request: Request) -> PlaylistSyncService:
    return request.app.state.playlist_sync_service  # type: ignore[no-any-return]


@router.post("/playlists/sync")
def sync_dirty_playlists(request: Request) -> list[SyncResult]:
    """Update every copy whose playlist changed since its last sync. Empty if none had."""
    return _service(request).sync_all()


@router.post("/schedules/{schedule_date}/sync")
def sync_programme(schedule_date: date, request: Request) -> list[SyncResult]:
    """The same for one day's playlist."""
    results = _service(request).sync_day(schedule_date)
    if results is None:
        raise HTTPException(status_code=404, detail="No schedule for this date")
    return results
