import pytest

from mcm.domain.track_match import (
    LibraryTrack,
    MatchStatus,
    SpotifyTrack,
    match_track,
    same_artist,
    same_title,
)


def _library(title: str = "Song", seconds: float | None = 200, number: int = 1) -> LibraryTrack:
    return LibraryTrack("Artist", "Album", title, seconds, 1, number)


def _spotify(id: str = "s1", title: str = "Song", seconds: float = 200, **extra) -> SpotifyTrack:
    return SpotifyTrack(id, title, extra.pop("artists", ["Artist"]), "Album", seconds, **extra)


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("I Can’t Die Like That", "I Can't Die Like That", True),
        ("Café", "Cafe", True),
        ("Gem Lingo (ovr now) (feat. Ruthven)", "Gem Lingo (ovr now)", True),
        ("Song feat. Someone", "Song", True),
        ("Song", "Song - 2011 Remaster", True),
        ("Song", "Song (Remastered 2009)", True),
        ("Soma (Original Mix)", "Soma", True),
        ("Soma (Original Mix)", "Soma (Dub Mix)", False),
        ("Song", "Song - Live", False),
        ("Song", "Song (Radio Edit)", False),
        ("Gem Lingo", "Gem Lingo (ovr now)", False),
        ("Ambient 1", "Ambient 2", False),
        ("!!!", "???", False),
    ],
)
def test_titles_match_through_punctuation_but_not_across_versions(a, b, same) -> None:
    assert same_title(a, b) is same


@pytest.mark.parametrize(
    ("library", "credited", "same"),
    [
        ("Aesop Rock × Blockhead", ["Aesop Rock", "Blockhead"], True),
        ("Lone Ark & The 18th Parallel", ["Lone Ark", "The 18th Parallel"], True),
        ("The Orielles", ["Orielles"], True),
        ("Helen", ["Helen Love"], False),
        ("!!!", ["!!!"], True),
        ("!!!", ["Artist"], False),
        ("The The", ["The Band"], False),
        ("Artist", [], False),
    ],
)
def test_artists_match_when_a_credited_name_is_in_the_library_artist(
    library, credited, same
) -> None:
    assert same_artist(library, credited) is same


@pytest.mark.parametrize(
    ("library", "candidates", "status", "reason"),
    [
        (_library(), [_spotify(seconds=203)], MatchStatus.matched, None),
        (_library(), [_spotify(title="Other")], MatchStatus.missing, "this artist and title"),
        (_library(), [_spotify(artists=["Cover Band"])], MatchStatus.missing, "artist and title"),
        (_library(), [_spotify(playable=False)], MatchStatus.missing, "not playable"),
        (_library(), [_spotify(seconds=230)], MatchStatus.ambiguous, "30s longer"),
        (_library(), [_spotify(seconds=150)], MatchStatus.ambiguous, "50s shorter"),
        (_library(seconds=None), [_spotify()], MatchStatus.ambiguous, "length"),
        (_library(), [_spotify("a"), _spotify("b")], MatchStatus.ambiguous, "2 Spotify tracks"),
    ],
)
def test_only_a_clear_match_is_accepted(library, candidates, status, reason) -> None:
    result = match_track(library, candidates)
    assert result.status is status
    assert (result.track is not None) == (status is MatchStatus.matched)
    if reason:
        assert reason in (result.reason or "")


def test_equal_candidates_are_settled_by_isrc_album_or_position() -> None:
    def chosen(*candidates: SpotifyTrack, number: int = 1) -> str | None:
        result = match_track(_library(number=number), list(candidates))
        return result.track.id if result.track else None

    single = _spotify("single", isrc="X")
    single.album = "Song"
    assert chosen(single, _spotify("album", isrc="X")) == "single"  # the same recording
    assert chosen(single, _spotify("album", isrc="Y")) == "album"
    first, reprise = _spotify("a", disc=1, number=1), _spotify("b", disc=1, number=9)
    assert chosen(first, reprise, number=9) == "b"
    # A track number on some other album proves nothing.
    first.album = reprise.album = "Elsewhere"
    assert chosen(first, reprise, number=9) is None


@pytest.mark.parametrize(
    ("title", "seconds", "suggested"),
    [("Lot's Daughters", 249.4, True), ("Lot's Daughters", 260, False), ("The Sea", 249, False)],
)
def test_a_near_title_on_the_linked_album_is_suggested_not_accepted(
    title, seconds, suggested
) -> None:
    library, spotify = _library("Lot's Daughter", 249), _spotify(title=title, seconds=seconds)
    result = match_track(library, [spotify], check_artist=False)
    assert result.track is None
    assert result.status is (MatchStatus.ambiguous if suggested else MatchStatus.missing)
    assert result.candidates == ([spotify] if suggested else [])
    # Search results have not been tied to the album, so a near title there proves too little.
    assert match_track(library, [spotify]).status is MatchStatus.missing
