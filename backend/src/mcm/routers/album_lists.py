from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from ..album_lists import AlbumLists, AlbumListService, AlreadyOwned

router = APIRouter(prefix="/album-lists", tags=["album lists"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


def _web_link(value: str | None) -> str | None:
    value = (value or "").strip()
    if value and not value.startswith(("https://", "http://")):
        raise ValueError("The source must be a web link")
    return value or None


class AlbumName(BaseModel):
    artist: Name
    title: Name


class NewList(BaseModel):
    title: Name
    source_url: Annotated[str | None, AfterValidator(_web_link)] = None
    # Pasted text, one `Artist - Title` per line, or ready-made pairs.
    albums: Annotated[str, Field(max_length=200_000)] | list[AlbumName]


def _service(request: Request) -> AlbumListService:
    return request.app.state.album_list_service  # type: ignore[no-any-return]


def _found(found: bool) -> None:
    if not found:
        raise HTTPException(404, "No longer on a list")


def _decide(action: Callable[[int], bool], item_id: int) -> None:
    try:
        _found(action(item_id))
    except AlreadyOwned as exc:
        raise HTTPException(409, "Already owned") from exc


@router.get("")
def album_lists(request: Request) -> AlbumLists:
    return _service(request).view()


@router.post("", status_code=201)
def add(body: NewList, request: Request, background: BackgroundTasks) -> dict[str, int]:
    service = _service(request)
    albums = (
        body.albums if isinstance(body.albums, str) else [(a.artist, a.title) for a in body.albums]
    )
    try:
        list_id = service.add(body.title, body.source_url, albums)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    background.add_task(service.match_pending)
    return {"id": list_id}


@router.post("/match", status_code=202)
def match(request: Request, background: BackgroundTasks) -> None:
    service = _service(request)
    service.retry()
    background.add_task(service.match_pending)


@router.delete("/{list_id}", status_code=204)
def remove(list_id: int, request: Request) -> None:
    _found(_service(request).remove(list_id))


@router.put("/albums/{item_id}", status_code=202)
def correct(item_id: int, body: AlbumName, request: Request, background: BackgroundTasks) -> None:
    service = _service(request)
    _found(service.correct(item_id, body.artist, body.title))
    background.add_task(service.match_pending)


@router.post("/albums/{item_id}/want", status_code=204)
def want(item_id: int, request: Request) -> None:
    _decide(_service(request).want, item_id)


@router.post("/albums/{item_id}/dismiss", status_code=204)
def dismiss(item_id: int, request: Request) -> None:
    _decide(_service(request).dismiss, item_id)


@router.post("/albums/{item_id}/undo", status_code=204)
def undo(item_id: int, request: Request) -> None:
    _decide(_service(request).undo, item_id)
