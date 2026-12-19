from datetime import datetime
from zoneinfo import ZoneInfo

from _pytest.monkeypatch import MonkeyPatch
from sqlalchemy.orm import Session, sessionmaker

from mcm.adapters.beets import BeetsAlbum, BeetsTrack
from mcm.adapters.beets_cache import BeetsCatalogCache
from mcm.config import Settings
from mcm.jobs import load_radio_once, play_radio_once
from mcm.radio_schedules import (
    RadioScheduleService,
    ScheduleInput,
    ScheduleItemInput,
    ScheduleSessionInput,
)


def _today_schedule(
    session_factory: sessionmaker[Session], starts_at: str | None = "09:00"
) -> list[str]:
    cache = BeetsCatalogCache(session_factory)
    cache.replace(
        [BeetsAlbum("1", "Artist", "Album", None)],
        [BeetsTrack("1", "11", 1, 1, "One", 100, "artist/album/one.flac")],
    )
    paths = ["artist/album/one.flac"]
    RadioScheduleService(session_factory).replace(
        datetime.now(ZoneInfo("Europe/London")).date(),
        ScheduleInput(
            note=None,
            sessions=[
                ScheduleSessionInput(
                    kind="track_hour",
                    title="Morning",
                    starts_at=starts_at,
                    note=None,
                    items=[ScheduleItemInput(kind="track", beets_id=None, item_id="11")],
                )
            ],
        ),
    )
    return paths


def test_radio_load_then_play_only_when_the_queue_still_matches(
    clean_album_tables: sessionmaker[Session], monkeypatch: MonkeyPatch
) -> None:
    expected = _today_schedule(clean_album_tables)
    calls: list[object] = []

    class FakeMpd:
        queue: list[str] = []

        def __init__(self, host: str, port: int) -> None:
            calls.append((host, port))

        def load(self, paths: list[str]) -> None:
            FakeMpd.queue = paths
            calls.append(("load", paths))

        def refresh_database(self) -> None:
            calls.append("refresh")

        def playlist_paths(self) -> list[str]:
            calls.append("playlistinfo")
            return FakeMpd.queue

        def play(self) -> None:
            calls.append("play")

    monkeypatch.setattr("mcm.jobs._session_factory", lambda _: clean_album_tables)
    monkeypatch.setattr("mcm.jobs.MpdClient", FakeMpd)
    settings = Settings(mpd_host="mpd.example")
    load_radio_once(settings)
    play_radio_once(settings)
    assert calls.index("refresh") < calls.index(("load", expected))
    assert ("load", expected) in calls
    assert calls[-1] == "play"

    FakeMpd.queue = ["something-else.flac"]
    play_radio_once(settings)
    assert calls[-1] == "playlistinfo"
    from mcm.adapters.event_log import WorkerEventLog

    assert [e.type for e in WorkerEventLog(clean_album_tables).recent(after=None, limit=10)] == [
        "loaded",
        "playing",
        "skipped",
    ]


def test_on_demand_schedule_is_playable_but_never_controls_mpd(
    clean_album_tables: sessionmaker[Session], monkeypatch: MonkeyPatch
) -> None:
    expected = _today_schedule(clean_album_tables, starts_at=None)
    today = datetime.now(ZoneInfo("Europe/London")).date()
    # The shared resolver must remain available to Navidrome sync.
    assert RadioScheduleService(clean_album_tables).playable_paths(today) == expected

    def unexpected_mpd(host: str, port: int) -> None:
        raise AssertionError("an on-demand schedule must not connect to MPD")

    monkeypatch.setattr("mcm.jobs._session_factory", lambda _: clean_album_tables)
    monkeypatch.setattr("mcm.jobs.MpdClient", unexpected_mpd)
    settings = Settings(mpd_host="mpd.example")
    load_radio_once(settings)
    play_radio_once(settings)


def test_weekday_restart_recovers_once_and_preserves_changed_queue(
    clean_album_tables: sessionmaker[Session], monkeypatch: MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from mcm import jobs
    from mcm.adapters.event_log import WorkerEventLog

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 6, 1, 9, 12, tzinfo=ZoneInfo("Europe/London")).astimezone(tz)

    monkeypatch.setattr(jobs, "datetime", Clock)
    monkeypatch.setattr(jobs, "_session_factory", lambda _: clean_album_tables)
    monkeypatch.setattr(jobs, "_radio_paths", lambda *_: ["plan"])
    mpd = Mock()
    mpd.playlist_paths.side_effect = [[], ["plan"]]
    monkeypatch.setattr(jobs, "MpdClient", lambda *_: mpd)
    settings = Settings(mpd_host="local")
    jobs.radio_tick(settings)
    jobs.radio_tick(settings)
    mpd.load.assert_called_once_with(["plan"])
    mpd.play.assert_called_once()
    mpd.playlist_paths.side_effect = None
    mpd.playlist_paths.return_value = ["manual"]
    jobs.load_radio_once(settings, recovery=True)
    mpd.load.assert_called_once()
    assert WorkerEventLog(clean_album_tables).recent(after=None, limit=1)[0].type == "skipped"
