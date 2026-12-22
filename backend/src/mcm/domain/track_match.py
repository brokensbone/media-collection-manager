"""Decide whether a Spotify track is the same recording as a track in the library.

Strict on purpose: a track that is not clearly the same is reported, never substituted.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import StrEnum

# Rips and Spotify masters of one recording differ by a second or two of silence.
DURATION_TOLERANCE_SECONDS = 5
# How close a differently spelled title must be to suggest it, on an album already known to match.
SUGGESTION_TOLERANCE_SECONDS = 2
SUGGESTION_TITLE_RATIO = 0.8

_VARIOUS = frozenset({"various", "various artists"})
_JOINERS = frozenset({"the", "and", "x"})
_FEATURING = re.compile(r"\s*[(\[](?:feat|ft|featuring)\b[^)\]]*[)\]]|\s+(?:feat|ft)\. .*$", re.I)
# The same recording remastered. Live, edit, remix and demo labels are different recordings.
_REMASTER = re.compile(
    r"\s*(?:[(\[](?:\d{4} )?remaster(?:ed)?(?: \d{4})?[)\]]"
    r"|\s[-–] (?:\d{4} )?remaster(?:ed)?(?: \d{4})?$)",
    re.I,
)
# A label some shops add to the ordinary version.
_ORIGINAL_MIX = re.compile(r"\s*[(\[]original mix[)\]]$|\s[-–] original mix$", re.I)


@dataclass
class LibraryTrack:
    artist: str  # the album artist; the library cache has no track artist
    album: str
    title: str
    duration_seconds: float | None
    disc: int | None = None
    number: int | None = None


@dataclass
class SpotifyTrack:
    id: str
    title: str
    artists: list[str]
    album: str
    duration_seconds: float
    disc: int | None = None
    number: int | None = None
    playable: bool = True
    isrc: str | None = None


class MatchStatus(StrEnum):
    matched = "matched"
    ambiguous = "ambiguous"
    missing = "missing"
    skipped = "skipped"  # left out by a saved correction


@dataclass
class MatchResult:
    status: MatchStatus
    reason: str | None = None
    track: SpotifyTrack | None = None
    candidates: list[SpotifyTrack] = field(default_factory=list)


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    words = re.sub(r"[\W_]+", " ", re.sub(r"['’‘`]", "", folded)).strip()
    # A name made only of symbols, such as "!!!", still has to equal itself and nothing else.
    return words or folded.strip()


def plain_title(title: str) -> str:
    """The title without a featured-artist credit, or a remaster or "original mix" label."""
    for label in (_FEATURING, _REMASTER, _ORIGINAL_MIX):
        title = label.sub("", title).strip() or title
    return title


def same_title(a: str, b: str) -> bool:
    return _fold(plain_title(a)) == _fold(plain_title(b))


def is_various(artist: str) -> bool:
    return _fold(artist) in _VARIOUS


def same_artist(library_artist: str, credited: list[str]) -> bool:
    """Whether a credited artist is named in the library's artist, which may join several."""
    if _fold(library_artist) in {_fold(name) for name in credited}:
        return True
    words = set(_fold(library_artist).split()) - _JOINERS
    return any(
        bool(names := set(_fold(name).split()) - _JOINERS) and names <= words for name in credited
    )


def _pick(track: LibraryTrack, found: list[SpotifyTrack]) -> SpotifyTrack | None:
    """The one right answer among tracks that all agree on artist, title and length."""
    on_album = [c for c in found if same_title(c.album, track.album)]
    in_position = [c for c in on_album if (c.disc, c.number) == (track.disc or 1, track.number)]
    for narrowed in (found, on_album, in_position):
        if len(narrowed) == 1:
            return narrowed[0]
        # One recording released on several albums carries the same ISRC on each.
        if narrowed and narrowed[0].isrc and len({c.isrc for c in narrowed}) == 1:
            return narrowed[0]
    return None


def _similar(track: LibraryTrack, candidates: list[SpotifyTrack]) -> list[SpotifyTrack]:
    """Likely spelling differences, to suggest and never to accept."""
    if track.duration_seconds is None:
        return []
    title = _fold(plain_title(track.title))
    return [
        c
        for c in candidates
        if c.playable
        and abs(c.duration_seconds - track.duration_seconds) <= SUGGESTION_TOLERANCE_SECONDS
        and SequenceMatcher(None, title, _fold(plain_title(c.title))).ratio()
        >= SUGGESTION_TITLE_RATIO
    ]


def match_track(
    track: LibraryTrack, candidates: list[SpotifyTrack], *, check_artist: bool = True
) -> MatchResult:
    """`check_artist=False` is for tracks on an album whose own artist was already checked."""
    named = [
        c
        for c in candidates
        if same_title(track.title, c.title)
        and (not check_artist or same_artist(track.artist, c.artists))
    ]
    if not named and not check_artist and (similar := _similar(track, candidates)):
        return MatchResult(
            MatchStatus.ambiguous,
            "The linked album has a similar title of the same length",
            candidates=similar,
        )
    if not named:
        return MatchResult(MatchStatus.missing, "No Spotify track has this artist and title")
    playable = [c for c in named if c.playable]
    if not playable:
        return MatchResult(
            MatchStatus.missing, "On Spotify, but not playable in your country", candidates=named
        )
    if track.duration_seconds is None:
        return MatchResult(
            MatchStatus.ambiguous, "MCM does not know this track's length", candidates=playable
        )
    length = track.duration_seconds
    close = [c for c in playable if abs(c.duration_seconds - length) <= DURATION_TOLERANCE_SECONDS]
    if not close:
        nearest = min(playable, key=lambda c: abs(c.duration_seconds - length))
        difference = round(nearest.duration_seconds - length)
        return MatchResult(
            MatchStatus.ambiguous,
            f"Same artist and title, but Spotify's is {abs(difference)}s "
            f"{'longer' if difference > 0 else 'shorter'}",
            candidates=playable,
        )
    if chosen := _pick(track, close):
        return MatchResult(MatchStatus.matched, track=chosen)
    return MatchResult(
        MatchStatus.ambiguous, f"{len(close)} Spotify tracks fit equally well", candidates=close
    )
