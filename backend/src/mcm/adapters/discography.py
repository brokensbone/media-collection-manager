"""Explicit, rate-limited MusicBrainz searches and release-group browsing."""

import time
from threading import Lock
from typing import Any
from uuid import UUID

import httpx

from ..config import Settings
from .mb_resolver import _esc


class Discography:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = Lock()
        self._next = 0.0
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _get(self, path: str, **params: str) -> dict[str, Any]:
        url = httpx.URL(
            f"{self.settings.musicbrainz_url.rstrip('/')}/{path}", params={"fmt": "json", **params}
        )
        key = str(url)
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1]
            if self._next - time.monotonic() > 10:
                raise httpx.RequestError("MusicBrainz asked us to wait")
            for attempt in range(3):
                time.sleep(max(0, self._next - time.monotonic()))
                self._next = time.monotonic() + self.settings.musicbrainz_min_interval
                response = httpx.get(
                    url, headers={"User-Agent": self.settings.musicbrainz_user_agent}, timeout=15
                )
                if response.status_code not in (429, 503):
                    break
                retry = response.headers.get("Retry-After", "")
                delay = (
                    float(retry)
                    if retry.isdecimal()
                    else self.settings.musicbrainz_min_interval * 2**attempt
                )
                self._next = max(self._next, time.monotonic() + delay)
                if delay > 10:
                    break
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("Invalid MusicBrainz response")
            if len(self._cache) >= 128:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (time.monotonic() + 3600, data)
            return data

    def search(self, name: str) -> list[dict[str, str]]:
        data = self._get("artist", query=f'artist:"{_esc(name)}"', limit="12")
        return [
            {
                "id": a["id"],
                "name": a["name"],
                "note": a.get("disambiguation") or a.get("country") or "",
            }
            for a in data["artists"]
        ]

    def page(self, artist: UUID, offset: int) -> dict[str, Any]:
        return self._get(
            "release-group",
            artist=str(artist),
            inc="artist-credits",
            limit="100",
            offset=str(offset),
        )
