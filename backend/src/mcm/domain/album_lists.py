"""Read a pasted album list, and recognise the same album in different places."""

import re
from collections.abc import Iterable
from difflib import SequenceMatcher

from ..ports.spotify_api import SavedAlbum
from .track_match import _JOINERS, _fold, plain_title, same_artist, same_title

VARIOUS = "Various Artists"
_VARIOUS = frozenset({"va", "v a", "various", "various artists"})
_NUMBER = re.compile(r"#?(\d{1,4})(\s*[.):/]\s+|\s+[-–—]\s+|\s+)(?=\S)")
_DASH = re.compile(r"\s+[-–—]+\s+|\t+|\s*[–—]\s*")
_COLON = re.compile(r":\s+")
_QUOTES = "\"'“”‘’"
# How close a differently spelled title must be to offer it. It is never accepted unasked.
_SUGGESTION_RATIO = 0.5


class UnreadableLines(ValueError):
    def __init__(self, lines: list[str]) -> None:
        super().__init__("Could not find an artist and title in: " + "; ".join(lines))
        self.lines = lines


def album_key(artist: str, title: str) -> str:
    """The same for any spelling, punctuation or joining of one artist credit and title."""
    words = _fold(artist).split()
    return " ".join(sorted(set(words) - _JOINERS or words)) + "|" + _fold(plain_title(title))


def _unnumbered(lines: list[str]) -> list[str]:
    """Drop list positions. A bare number is one only if its neighbour counts on from it, so
    artists such as 2 Chainz keep theirs."""
    found = [_NUMBER.match(line) for line in lines]
    values = [int(m[1]) if m else None for m in found]
    result = []
    for i, (line, match) in enumerate(zip(lines, found, strict=True)):
        value = values[i]
        if match and value is not None:
            near = [values[j] for j in (i - 1, i + 1) if 0 <= j < len(values)]
            if match[2].strip(" \t-–—") or value - 1 in near or value + 1 in near:
                line = line[match.end() :]
        result.append(line)
    return result


def distinct_albums(albums: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """Each album once, in order, with every way of writing "various artists" made the same."""
    found: dict[str, tuple[str, str]] = {}
    for artist, title in albums:
        if _fold(artist) in _VARIOUS:
            artist = VARIOUS
        found.setdefault(album_key(artist, title), (artist, title))
    return list(found.values())


def parse_albums(text: str) -> list[tuple[str, str]]:
    """One `Artist - Title` per line, optionally numbered. `Artist: Title` is read only when no
    line uses a dash. Raises on lines it cannot read instead of leaving albums out."""
    lines = [s for raw in text.splitlines() if (s := raw.strip().lstrip("•*").strip())]
    lines = _unnumbered(lines)
    separator = _DASH if any(_DASH.search(line) for line in lines) else _COLON
    albums = []
    unreadable = []
    for line in lines:
        artist, *rest = (p.strip().strip(_QUOTES).strip() for p in separator.split(line, 1))
        if not artist or not rest or not rest[0]:
            unreadable.append(line)
            continue
        albums.append((artist, rest[0]))
    if unreadable:
        raise UnreadableLines(unreadable)
    return distinct_albums(albums)


def match_album(
    artist: str, title: str, candidates: list[SavedAlbum]
) -> tuple[SavedAlbum | None, SavedAlbum | None]:
    """The candidate that is this album, or else the closest title by the same artist to suggest."""
    named = [c for c in candidates if same_artist(artist, [c.artist, *c.artist.split(", ")])]
    exact = [c for c in named if same_title(title, c.title)]
    if exact:
        # A title track released as a single has the same name as its album.
        return min(exact, key=lambda c: c.album_type == "single"), None
    wanted = _fold(plain_title(title))

    def closeness(candidate: SavedAlbum) -> float:
        found = _fold(plain_title(candidate.title))
        if found.startswith(f"{wanted} ") or wanted.startswith(f"{found} "):
            return 1.0
        return SequenceMatcher(None, wanted, found).ratio()

    best = max(named, key=closeness, default=None)
    return None, best if best and closeness(best) >= _SUGGESTION_RATIO else None
