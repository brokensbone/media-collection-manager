from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mcm.adapters.beets import BeetsAlbum
from mcm.adapters.beets_cache import BeetsCatalogCache
from mcm.adapters.event_log import WorkerEventLog
from mcm.album_lists import AlbumListService, _group
from mcm.app import create_app
from mcm.config import Settings
from mcm.domain.album_lists import UnreadableLines, album_key, match_album, parse_albums
from mcm.models import Album, AlbumListItem, AlbumState, Provenance
from mcm.ports.spotify_api import SavedAlbum

from .fakes import StubMusicBrainzResolver, StubTokens


def spotify(id: str, artist: str, title: str, kind: str = "album") -> SavedAlbum:
    return SavedAlbum(id, artist, f"{id}-artist", title, None, None, f"http://img/{id}", kind, 2026)


class Catalogue:
    def __init__(self, *albums: SavedAlbum) -> None:
        self.albums = albums
        self.searches: list[str] = []

    def search_albums(self, access_token: str, query: str) -> list[SavedAlbum]:
        self.searches.append(query)
        return list(self.albums)

    def album(self, access_token: str, album_id: str) -> SavedAlbum:
        for album in self.albums:
            if album.spotify_id == album_id:
                return replace(album, upc="123")
        request = httpx.Request("GET", f"http://spotify/albums/{album_id}")
        raise httpx.HTTPStatusError("gone", request=request, response=httpx.Response(404))


def make(
    sf: sessionmaker[Session],
    *albums: SavedAlbum,
    release_groups: dict[str, str] | None = None,
    tokens: StubTokens | None = None,
) -> tuple[TestClient, AlbumListService, Catalogue]:
    api = Catalogue(*albums)
    service = AlbumListService(
        session_factory=sf,
        api=api,
        tokens=tokens or StubTokens(),
        resolver=StubMusicBrainzResolver(release_groups),
        events=WorkerEventLog(sf),
    )
    app = create_app(Settings(database_url=sf.kw["bind"].url.render_as_string(False)))
    app.state.album_list_service = service
    return TestClient(app), service, api


def add(client: TestClient, title: str, albums: str) -> int:
    response = client.post("/album-lists", json={"title": title, "albums": albums})
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


# --- reading a list ---


@pytest.mark.parametrize(
    ("text", "albums"),
    [
        (
            "1 Andy Stott - Late Loop\n2 V A - American Dub Electronics\n3 K-Wata - Give U Space",
            [
                ("Andy Stott", "Late Loop"),
                ("Various Artists", "American Dub Electronics"),
                ("K-Wata", "Give U Space"),
            ],
        ),
        ("1/ Andy Stott - Late Loop\n\n2/ v/a - Dub", None),
        ("50. A – B\n49. C — D", [("A", "B"), ("C", "D")]),
        ("2 Chainz - Pretty Girls\n1000 Gecs - 10,000 Gecs", None),
        ("KMRU: “Kin”\nAX: Vulcanalia", [("KMRU", "Kin"), ("AX", "Vulcanalia")]),
        ("A - B\na – b!", [("A", "B")]),
    ],
)
def test_parse(text: str, albums: list[tuple[str, str]] | None) -> None:
    special = {
        "1/": [("Andy Stott", "Late Loop"), ("Various Artists", "Dub")],
        "2 ": [("2 Chainz", "Pretty Girls"), ("1000 Gecs", "10,000 Gecs")],
    }
    assert parse_albums(text) == (albums or special[text[:2]])


def test_parse_reports_every_line_it_cannot_read() -> None:
    with pytest.raises(UnreadableLines) as caught:
        parse_albums("The Bug: albums of 2026\n1 A - B\nNo title -")
    assert caught.value.lines == ["The Bug: albums of 2026", "No title -"]


def test_album_key_ignores_how_a_credit_is_joined() -> None:
    joined = album_key("Open Mike Eagle & Kenny Segal", "DOOMED!")
    assert joined == album_key("Kenny Segal, Open Mike Eagle", "Doomed")
    assert joined != album_key("Open Mike Eagle", "Doomed")
    assert album_key("The The", "Dusk") != album_key("X", "Dusk")


def test_match_needs_the_artist_and_title_and_otherwise_only_suggests() -> None:
    single = spotify("s", "Godflesh", "Decay", "single")
    album = spotify("a", "Godflesh", "Decay")
    other = spotify("o", "Somebody", "Decay")
    assert match_album("Godflesh", "Decay", [other, single, album]) == (album, None)
    assert match_album("Godflesh", "Decay", [other]) == (None, None)
    longer = spotify("b", "BIG|BRAVE", "in grief or in hope")
    assert match_album("Big Brave", "In Grief", [longer]) == (None, longer)
    unrelated = spotify("c", "BIG|BRAVE", "nature morte")
    assert match_album("Big Brave", "In Grief", [unrelated]) == (None, None)


def test_bridge_preserves_the_original_album_list_entry_order() -> None:
    items = [
        AlbumListItem(id=1, list_id=1, position=1, artist="Sebb Bash", title="Vault"),
        AlbumListItem(
            id=2,
            list_id=2,
            position=1,
            artist="E L U C I D",
            title="Vault",
            spotify={"spotify_id": "vault"},
        ),
        AlbumListItem(id=3, list_id=3, position=2, artist="Sebb Bash", title="Vault"),
        AlbumListItem(
            id=4,
            list_id=3,
            position=3,
            artist="Sebb Bash",
            title="Vault",
            spotify={"spotify_id": "vault"},
        ),
    ]

    (group,) = _group(items)

    assert [item.id for item in group.items] == [1, 2, 3, 4]


# --- lists against real tables ---


def test_same_album_on_two_lists_is_one_album_with_one_verdict(
    clean_album_tables: sessionmaker[Session],
) -> None:
    sf = clean_album_tables
    elucid = spotify("elucid", "E L U C I D, Sebb Bash", "I Guess U Had To Be There")
    client, _, api = make(sf, elucid, spotify("kin", "KMRU", "Kin"))
    bug = add(client, "The Bug", "Sebb Bash - I Guess U Had to Be There\nKMRU - Kin")
    fork = add(client, "Pitchfork", "KMRU - Kin\nE L U C I D - I Guess U Had To Be There")
    # The entries name different artists, and only the Spotify match shows they are one album.
    body = client.get("/album-lists").json()
    assert [(r["id"], r["count"]) for r in body["lists"]] == [(fork, 2), (bug, 2)]
    assert len(body["albums"]) == 2
    for album in body["albums"]:
        assert {e["list_id"] for e in album["lists"]} == {bug, fork}
        assert album["state"] == "undecided" and album["matched"]
    assert len([q for q in api.searches if "KMRU" in q]) == 1

    kin = next(a for a in body["albums"] if a["title"] == "Kin")
    assert client.post(f"/album-lists/albums/{kin['item_id']}/dismiss").status_code == 204
    assert client.delete(f"/album-lists/{bug}").status_code == 204
    states = {a["title"]: a["state"] for a in client.get("/album-lists").json()["albums"]}
    assert states == {"Kin": "dismissed", "I Guess U Had To Be There": "undecided"}


def test_undecided_albums_stay_out_of_mcm_and_verdicts_can_be_undone(
    clean_album_tables: sessionmaker[Session],
) -> None:
    sf = clean_album_tables
    client, _, _ = make(sf, spotify("kin", "KMRU", "Kin"), release_groups={"Kin": "rg-kin"})
    add(client, "The Bug", "KMRU - Kin")
    (album,) = client.get("/album-lists").json()["albums"]
    assert (album["spotify_id"], album["mb_releasegroup_id"]) == ("kin", "rg-kin")
    url = f"/album-lists/albums/{album['item_id']}"

    def rows() -> list[Album]:
        with sf() as session:
            return list(session.scalars(select(Album)))

    assert rows() == []
    for _ in range(2):
        assert client.post(f"{url}/want").status_code == 204
    (row,) = rows()
    assert (row.state, row.spotify_id, row.upc) == (AlbumState.wanted, "kin", "123")
    assert row.saved_at is None
    assert [a["title"] for a in client.get("/acquire").json()] == ["Kin"]
    assert client.post(f"{url}/dismiss").status_code == 204
    assert [r.state for r in rows()] == [AlbumState.dismissed]
    assert client.post(f"{url}/undo").status_code == 204
    assert rows() == []
    assert client.post("/album-lists/albums/0/want").status_code == 404


def test_known_albums_show_their_state_and_undo_returns_them_to_it(
    clean_album_tables: sessionmaker[Session],
) -> None:
    sf = clean_album_tables
    with sf.begin() as session:
        for artist, state, source in (
            ("Saved", AlbumState.saved, Provenance.spotify_save),
            ("Suggested", AlbumState.suggested, Provenance.artist_watch),
        ):
            session.add(
                Album(artist=artist, title="LP", spotify_id=artist, state=state, provenance=source)
            )
    BeetsCatalogCache(sf).replace([BeetsAlbum("1", "Owned", "LP", None)])
    client, _, _ = make(sf)
    add(client, "List", "Saved - LP\nSuggested - LP\nOwned - LP")

    def states() -> dict[str, str]:
        return {a["artist"]: a["state"] for a in client.get("/album-lists").json()["albums"]}

    before = {"Saved": "saved", "Suggested": "undecided", "Owned": "owned"}
    assert states() == before
    albums = {a["artist"]: a for a in client.get("/album-lists").json()["albums"]}
    for artist in ("Saved", "Suggested"):
        url = f"/album-lists/albums/{albums[artist]['item_id']}"
        assert client.post(f"{url}/dismiss").status_code == 204
        assert states()[artist] == "dismissed"
        assert client.post(f"{url}/undo").status_code == 204
    assert states() == before
    owned = f"/album-lists/albums/{albums['Owned']['item_id']}"
    assert client.post(f"{owned}/want").status_code == 409
    assert [r["artist"] for r in client.get("/releases").json()] == ["Suggested"]


def test_suggestion_is_offered_then_applied_on_every_list(
    clean_album_tables: sessionmaker[Session],
) -> None:
    client, _, _ = make(
        clean_album_tables, spotify("doomed", "Open Mike Eagle, Kenny Segal", "DOOMED!")
    )
    for title in ("One", "Two"):
        add(client, title, "Open Mike Eagle Kenny Segal - Doome")
    (album,) = client.get("/album-lists").json()["albums"]
    near = {"artist": "Open Mike Eagle, Kenny Segal", "title": "DOOMED!"}
    assert album["spotify_id"] is None and album["suggestion"] == near
    assert client.put(f"/album-lists/albums/{album['item_id']}", json=near).status_code == 202
    (album,) = client.get("/album-lists").json()["albums"]
    assert album["spotify_id"] == "doomed" and album["suggestion"] is None
    assert len(album["lists"]) == 2


def test_matching_failures_are_reported_and_retried(
    clean_album_tables: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    sf = clean_album_tables
    client, service, _ = make(sf, tokens=StubTokens(fail=True))
    add(client, "List", "KMRU - Kin")
    body = client.get("/album-lists").json()
    assert body["error"] == "Spotify needs reconnecting." and not body["matching"]
    assert not body["albums"][0]["matched"]

    service.tokens = StubTokens()
    service.api = Catalogue(spotify("kin", "KMRU", "Kin"))

    def down(**_: object) -> None:
        raise httpx.ConnectError("down")

    with monkeypatch.context() as patch:
        patch.setattr(service.resolver, "resolve", down)
        assert client.post("/album-lists/match").status_code == 202
    body = client.get("/album-lists").json()
    assert body["error"] == "MusicBrainz is not responding."
    assert body["albums"][0]["spotify_id"] == "kin" and not body["albums"][0]["matched"]
    client.post("/album-lists/match")
    body = client.get("/album-lists").json()
    assert body["error"] is None and body["albums"][0]["matched"]


def test_bad_lists_are_refused_with_a_reason(clean_album_tables: sessionmaker[Session]) -> None:
    client, _, _ = make(clean_album_tables)
    url = "/album-lists"
    bad = client.post(url, json={"title": "L", "albums": "A - B\nnonsense"})
    assert bad.status_code == 422 and "nonsense" in bad.json()["detail"]
    assert client.post(url, json={"title": "L", "albums": " "}).status_code == 422
    link = {"title": "L", "albums": "A - B", "source_url": "javascript:alert(1)"}
    assert client.post(url, json=link).status_code == 422
    assert client.get(url).json()["lists"] == []


def test_pairs_are_stored_as_given(clean_album_tables: sessionmaker[Session]) -> None:
    client, _, _ = make(clean_album_tables)
    # Every one of these would be misread, or refused, as pasted text.
    pairs = [("1 - 800", "A - B"), ("Miles: Live", "Vault"), ("V/A", "Dub"), ("va", "DUB")]
    albums = [{"artist": artist, "title": title} for artist, title in pairs]
    assert client.post("/album-lists", json={"title": "L", "albums": albums}).status_code == 201
    listed = client.get("/album-lists").json()["albums"]
    assert [(a["artist"], a["title"]) for a in listed] == [*pairs[:2], ("Various Artists", "Dub")]
    for bad in ([], [{"artist": " ", "title": "B"}]):
        assert client.post("/album-lists", json={"title": "L", "albums": bad}).status_code == 422


def test_known_albums_reuse_mcms_match_and_musicbrainz_holds_up_nothing_else(
    clean_album_tables: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    sf = clean_album_tables
    with sf.begin() as session:
        for artist, linked in (("Kim Gordon", "play-me"), ("Helen", "wrong")):
            session.add(
                Album(
                    artist=artist,
                    title="LP",
                    spotify_id=linked,
                    mb_releasegroup_id=f"rg-{artist}",
                    state=AlbumState.saved,
                    provenance=Provenance.spotify_save,
                )
            )
    BeetsCatalogCache(sf).replace([BeetsAlbum("1", "Owned", "LP", "rg-owned")])
    names = ["Kim Gordon", "Helen", "Owned", "A", "B", "C", "D"]
    client, service, api = make(
        sf,
        spotify("play-me", "Kim Gordon", "LP"),
        spotify("wrong", "Somebody", "Else"),
        *(spotify(f"id-{n}", n, "LP") for n in names[1:]),
    )
    asked: list[str] = []

    def down(*, artist: str, **_: object) -> None:
        asked.append(artist)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(service.resolver, "resolve", down)
    add(client, "List", "\n".join(f"{n} - LP" for n in names))
    body = client.get("/album-lists").json()
    albums = {a["artist"]: a for a in body["albums"]}
    assert body["error"] == "MusicBrainz is not responding."
    assert asked == ["A", "B", "C"]
    assert [n for n in names if albums[n]["matched"]] == ["Kim Gordon", "Helen", "Owned"]
    assert all(albums[n]["spotify_id"] for n in names)
    assert albums["Helen"]["spotify_id"] == "id-Helen"  # not the wrong album MCM had linked
    assert albums["Owned"]["mb_releasegroup_id"] == "rg-owned"
    assert not [q for q in api.searches if "Kim" in q]
