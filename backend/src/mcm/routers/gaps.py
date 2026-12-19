from collections import Counter, defaultdict
from typing import Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..adapters.mb_resolver import _credit
from ..domain.bandcamp import bandcamp_search_url
from ..models import Album, AlbumState, BeetsAlbumCache, PlayHistory, Provenance, UpgradeDecision

router = APIRouter(prefix="/gaps", tags=["collection gaps"])


@router.get("/artists")
def artists(request: Request) -> list[dict[str, object]]:
    with request.app.state.session_factory() as session:
        counts: Counter[str] = Counter()
        ids: dict[str, set[str]] = defaultdict(set)
        for artist, mbid in session.execute(
            select(BeetsAlbumCache.artist, BeetsAlbumCache.mb_artist_id)
        ):
            counts[artist] += 1
            if mbid:
                try:
                    ids[artist].add(str(UUID(mbid)))
                except ValueError:
                    continue
        plays = dict(
            session.execute(
                select(Album.artist, func.count(PlayHistory.id))
                .join(PlayHistory, Album.spotify_id == PlayHistory.spotify_album_id)
                .group_by(Album.artist)
            ).all()
        )
    names = sorted(
        counts.keys() | plays.keys(), key=lambda a: (-plays.get(a, 0), -counts[a], a.casefold())
    )
    return [
        {
            "name": name,
            "albums": counts[name],
            "plays": plays.get(name, 0),
            "id": next(iter(ids[name])) if len(ids[name]) == 1 else None,
        }
        for name in names
        if name.strip()
    ]


@router.get("/search")
def search(request: Request, q: str = Query(min_length=1, max_length=250)) -> list[dict[str, str]]:
    try:
        results: list[dict[str, str]] = request.app.state.discography.search(q.strip())
        return results
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "MusicBrainz artist search unavailable") from exc


def _page(request: Request, artist: UUID, offset: int) -> tuple[list[dict[str, Any]], int | None]:
    try:
        data = request.app.state.discography.page(artist, offset)
        groups = data["release-groups"]
        end = offset + len(groups)
        return groups, end if groups and end < int(data["release-group-count"]) else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "MusicBrainz discography unavailable") from exc


def _states(session: Session, groups: list[dict[str, Any]]) -> dict[str, tuple[str, int | None]]:
    ids = [g["id"] for g in groups]
    # A title alone cannot establish ownership across artists or editions.
    result: dict[str, tuple[str, int | None]] = {}
    priority = ["missing", "suggested", "saved", "dismissed", "wanted", "owned"]
    for row in session.scalars(select(Album).where(Album.mb_releasegroup_id.in_(ids))):
        key = row.mb_releasegroup_id
        if key and priority.index(row.state.value) > priority.index(
            result.get(key, ("missing", None))[0]
        ):
            result[key] = (row.state.value, row.id)
    for key in session.scalars(
        select(BeetsAlbumCache.mb_releasegroup_id).where(
            BeetsAlbumCache.mb_releasegroup_id.in_(ids)
        )
    ):
        if key:
            result[key] = ("owned", None)
    return result


@router.get("/artists/{artist}")
def discography(request: Request, artist: UUID, offset: int = Query(0, ge=0)) -> dict[str, object]:
    groups, more = _page(request, artist, offset)
    with request.app.state.session_factory() as session:
        states = _states(session, groups)
    return {
        "artist": next(
            (
                c["artist"]["name"]
                for g in groups
                for c in g.get("artist-credit", [])
                if c.get("artist", {}).get("id") == str(artist)
            ),
            None,
        ),
        "next": more,
        "groups": [
            {
                "id": g["id"],
                "title": g["title"],
                "year": (g.get("first-release-date") or "")[:4],
                "primary": g.get("primary-type") or "Other",
                "secondary": g.get("secondary-types") or [],
                "state": states.get(g["id"], ("missing", None))[0],
            }
            for g in groups
        ],
    }


@router.post("/artists/{artist}/{group}/want")
def want(
    request: Request, artist: UUID, group: UUID, offset: int = Query(0, ge=0)
) -> dict[str, int]:
    groups, _ = _page(request, artist, offset)
    release = next((g for g in groups if g["id"] == str(group)), None)
    if not release or not _credit(release):
        raise HTTPException(409, "Refresh the discography before adding this release")
    with request.app.state.session_factory.begin() as session:
        # Serialize clicks even when there is no existing row to lock.
        if session.get_bind().dialect.name == "postgresql":
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": str(group)}
            )
        state, existing = _states(session, [release]).get(str(group), ("missing", None))
        if state == "owned":
            raise HTTPException(409, "Already owned")
        if state == "wanted" and existing:
            return {"id": existing}
        if existing:
            album = session.get_one(Album, existing, with_for_update=True)
            if album.state == AlbumState.owned:
                raise HTTPException(409, "Already owned")
            album.state = AlbumState.wanted
            album.snoozed_until = None
        else:
            album = Album(
                artist=_credit(release),
                title=release["title"],
                mb_releasegroup_id=str(group),
                state=AlbumState.wanted,
                provenance=Provenance.manual,
                album_type=release.get("primary-type"),
            )
            session.add(album)
        session.flush()
        key = album.id
        label = f"{album.artist} — {album.title}"
    request.app.state.event_log.emit(
        job="gaps", type="wanted", message=f"Added to Acquire · {label}", album_id=key
    )
    return {"id": key}


@router.get("/upgrades")
def upgrades(request: Request) -> dict[str, object]:
    items = []
    with request.app.state.session_factory() as session:
        rows = session.execute(
            select(BeetsAlbumCache, UpgradeDecision)
            .outerjoin(UpgradeDecision, UpgradeDecision.beets_id == BeetsAlbumCache.beets_id)
            .order_by(BeetsAlbumCache.artist, BeetsAlbumCache.title)
        )
        scanned = False
        for album, decision in rows:
            scanned |= album.audio is not None
            audio = album.audio or {}
            reasons = list(audio.get("reasons", []))
            if album.health and ("Incomplete" in album.health or "Files" in album.health):
                reasons.append("Incomplete")
            status = "review"
            if decision and (decision.artist, decision.title) == (album.artist, album.title):
                status = decision.status
            if not reasons and status == "review":
                continue
            items.append(
                {
                    "id": album.beets_id,
                    "artist": album.artist,
                    "title": album.title,
                    "reasons": reasons,
                    "details": audio.get("details", []),
                    "status": status,
                    "url": bandcamp_search_url(album.artist, album.title),
                }
            )
    return {"scanned": scanned, "items": items}


@router.post("/upgrades/{key}/{status}")
def decide(
    request: Request, key: str, status: Literal["requested", "dismissed", "review"]
) -> dict[str, str]:
    with request.app.state.session_factory.begin() as session:
        album = session.get(BeetsAlbumCache, key, with_for_update=True)
        if album is None:
            raise HTTPException(404, "Album no longer in catalogue")
        session.merge(
            UpgradeDecision(beets_id=key, artist=album.artist, title=album.title, status=status)
        )
        label = f"{album.artist} — {album.title}"
    request.app.state.event_log.emit(
        job="upgrades", type=status, message=f"Upgrade {status} · {label}"
    )
    return {"status": status}
