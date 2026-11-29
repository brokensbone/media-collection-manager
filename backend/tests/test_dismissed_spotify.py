from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from mcm.routers import library


def test_unsave_only_dismissed_current_saves(monkeypatch):
    albums = [SimpleNamespace(id=1, spotify_id="one"), SimpleNamespace(id=2, spotify_id="two")]
    repo = Mock()
    repo.list_albums.return_value = albums
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(album_repo=repo)))
    api = Mock()
    api.saved_albums.return_value = [SimpleNamespace(spotify_id="one")]
    monkeypatch.setattr(library, "_spotify", lambda _: (api, "token"))
    assert library.unsave_dismissed(library.UnsaveRequest(album_ids=[1, 2]), request) == {
        "unsaved": [1]
    }
    api.unsave_albums.assert_called_once_with("token", ["one"])
    with pytest.raises(HTTPException):
        library.unsave_dismissed(library.UnsaveRequest(album_ids=[3]), request)
