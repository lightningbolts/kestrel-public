"""K-762 (decision 0726): sub-minute polling for the first batch of fast adapters.

No real sleeping and no live request: the clock is fake, and every source answer comes from
fixtures recorded once (rule 14). The checks are the brief's:

* no `--hours` is one cron start, as before (`fast.main([])` takes the one-run path, and the
  existing K-106, K-151, K-113 and K-117 tests still drive the runners directly);
* an idle hour probes every 15 seconds in session and runs only the start and the safety sweeps,
  with no R2 put and no `ingest.raw_objects` row;
* a change mid-hour opens exactly one run within a probe interval and writes the events a cron
  start would;
* a cursor-less first run is still a backfill: no events, no deliveries (rule 5);
* out of session there are no fast probes, and a session starting is seen without a restart;
* a probe that fails waits 30, 60, 120, then 300 seconds, and the failure reaches a failed run;
  a run that fails is logged and backs off without ending the poller;
* each probe sends the validators it holds, and a "file not found" page is missing, not a change;
* the probe and the run share one client, and the real `PoliteClient` paces a host at 1 request a
  second under a fake clock;
* the leased connection is released between cycles;
* the crontab and `KC_FREE_RE` list the converted modules as slot-free pollers.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import http
from kestrel_ingest.adapters.nj_njleg import bills_live
from kestrel_ingest.adapters.nj_njleg.bills import text_zip_url
from kestrel_ingest.adapters.us_house_floor import live as house
from kestrel_ingest.adapters.us_house_floor.parse import SOURCE as HOUSE_SOURCE
from kestrel_ingest.adapters.us_house_floor.parse import floor_url as house_url
from kestrel_ingest.adapters.us_schedules import live as schedules
from kestrel_ingest.adapters.us_schedules.parse import SENATE_URL, mondays, week_url
from kestrel_ingest.adapters.us_senate_floor import live as senate
from kestrel_ingest.adapters.us_senate_floor.parse import floor_url as senate_url
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.lease import LeasedConnection
from test_k232_lease import FakeConn
from wa_wslws.conftest import HOST

from fast.kit import Recorded, ReplayHttp, count, run_events
from fast.test_k106_house_floor_db import (
    billstatus,
    cut,
    floor_file,
    hr4464_before_the_vote,
    live_cursor,
)
from fast.test_k113_us_schedules_db import NOW as SCHEDULES_NOW
from fast.test_k113_us_schedules_db import recorded as schedule_routes
from fast.test_k117_nj_bills_db import LAST_MODIFIED, after
from fast.test_k117_nj_bills_db import NOW as NJ_NOW
from fast.test_k151_senate_floor_db import floor_file as senate_floor_file

ROOT = Path(__file__).resolve().parents[4]
NOV19 = datetime(2026, 11, 19, 16, 0, tzinfo=UTC)  # 11 AM Eastern, the House sits
MODULES = (
    "kestrel_ingest.adapters.us_house_floor.live",
    "kestrel_ingest.adapters.us_senate_floor.live",
    "kestrel_ingest.adapters.us_schedules.live",
    "kestrel_ingest.adapters.nj_njleg.bills_live",
)


class Clock:
    """A monotonic clock that moves only when the poller sleeps, as in K-288."""

    def __init__(self) -> None:
        self.t = 0.0
        self.steps: list[tuple[float, Any]] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds
        while self.steps and self.steps[0][0] <= self.t:
            self.steps.pop(0)[1]()


class Wall:
    """The wall clock, moved with the fake monotonic clock."""

    def __init__(self, base: datetime, clock: Clock) -> None:
        self.base = base
        self.clock = clock

    def __call__(self) -> datetime:
        return self.base + timedelta(seconds=self.clock())


class RecordingReplay(ReplayHttp):
    """A replay client that records the validators every conditional GET sent."""

    def __init__(self, routes: dict[str, Recorded]) -> None:
        super().__init__(routes)
        self.sent: list[tuple[str, str | None, str | None]] = []

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        **kw: Any,
    ) -> Any:
        self.sent.append((url, etag, last_modified))
        return super().get(url, etag=etag, last_modified=last_modified, **kw)


class CountingStore:
    """A raw store that counts its puts, so an idle poller can be shown to write none."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.puts = 0

    def put(self, key: str, body: bytes, media_type: str | None) -> None:
        self.puts += 1
        self.inner.put(key, body, media_type)

    def get(self, key: str) -> bytes:
        return self.inner.get(key)  # type: ignore[no-any-return]


def house_route(body: bytes, etag: str = '"floor"') -> dict[str, Recorded]:
    return {house_url(date(2026, 11, 19)): Recorded(body, "text/xml", etag=etag)}


# --- the arguments --------------------------------------------------------------------------------


def test_no_arguments_is_one_cron_start() -> None:
    assert fast.probe_args([]) is None
    assert fast.probe_args(["--hours", "1"]) == (1.0, 10.0)
    assert fast.probe_args(["--hours", "1", "--every", "30"]) == (1.0, 30.0)
    assert fast.probe_args(["--hours", "1", "--every", "5"]) == (1.0, 10.0)  # at least 10
    assert fast.probe_args(["extra"]) is None
    assert fast.probe_args(["--hours"]) is None


def test_main_with_no_arguments_takes_the_one_run_path(
    monkeypatch: Any, tmp_path: Path, capsys: Any
) -> None:
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "example.test")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@example.test")
    monkeypatch.setenv("KESTREL_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    calls: list[Any] = []

    def run(conn: Any, client: Any, store: Any) -> None:
        calls.append((conn, client, store))

    assert (
        fast.main(
            [],
            source="toy-poll",
            module="toy-poll",
            run=run,
            probe=lambda _: False,
            jurisdiction_id=US,
        )
        == 0
    )
    assert len(calls) == 1  # one cron start, not serve()
    assert "not due" in capsys.readouterr().out


def test_hours_without_a_jurisdiction_fails_before_the_agent(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.delenv("KESTREL_BOT_DOMAIN", raising=False)
    monkeypatch.delenv("SCRAPER_CONTACT_EMAIL", raising=False)
    assert (
        fast.main(
            ["--hours", "1"],
            source="toy-poll",
            module="toy-poll",
            run=lambda *_: None,
            probe=lambda _: False,
        )
        == 2
    )
    assert "--hours needs a jurisdiction" in capsys.readouterr().err


def test_the_usage_line_advertises_hours_only_for_a_probe(capsys: Any) -> None:
    assert fast.main(["bad"], source="s", module="toy", run=lambda *_: None) == 2
    assert capsys.readouterr().err.strip() == "usage: python -m toy"
    assert (
        fast.main(["bad"], source="s", module="toy", run=lambda *_: None, probe=lambda _: False)
        == 2
    )
    assert "[--hours H [--every S]]" in capsys.readouterr().err


# --- the probe's memory ---------------------------------------------------------------------------


def test_a_probe_is_a_conditional_get_and_ignores_a_moved_etag() -> None:
    url = "https://clerks.example/floor.xml"
    client = ReplayHttp({url: Recorded(b"a", "text/xml", etag='"1"')})
    probe = fast.SourceProbe()
    assert probe.check(client, url) is False  # the first sight is the baseline
    assert probe.check(client, url) is False  # a 304
    client.routes[url] = Recorded(b"a", "text/xml", etag='"2"')
    assert probe.check(client, url) is False  # a new ETag on the same bytes
    client.routes[url] = Recorded(b"b", "text/xml", etag='"3"')
    assert probe.check(client, url) is True
    assert probe.check(client, url) is False


def test_a_file_that_appears_is_a_change() -> None:
    url = "https://clerks.example/floor.xml"
    client = ReplayHttp({url: Recorded(b"", status=404)})
    probe = fast.SourceProbe()
    assert probe.check(client, url) is False
    client.routes[url] = Recorded(b"<floor/>", "text/xml")
    assert probe.check(client, url) is True


def test_a_probe_raises_when_the_host_refuses() -> None:
    url = "https://clerks.example/floor.xml"
    for status in (429, 503, 500):
        probe = fast.SourceProbe()
        client = ReplayHttp({url: Recorded(b"", status=status)})
        with pytest.raises(fast.FetchFailed, match=str(status)):
            probe.check(client, url)


# --- the four probes, on the recorded fixtures ----------------------------------------------------


def test_the_house_probe_watches_todays_file_and_a_new_day() -> None:
    clock = Clock()
    wall = Wall(NOV19, clock)
    probe = house.FloorProbe(now=wall)
    client = ReplayHttp(house_route(floor_file("20261119")))
    assert probe(client) is False  # baseline after the start run
    assert probe(client) is False  # 304
    client.routes[house_url(date(2026, 11, 19))] = Recorded(
        floor_file("20261119"), "text/xml", etag='"new"'
    )
    assert probe(client) is False  # new ETag, same bytes
    # Midnight Eastern: the next day's file is a change even before it exists.
    client.routes[house_url(date(2026, 11, 20))] = Recorded(b"", status=404)
    clock.t = 13 * 3600  # 2026-11-20 00:00 Eastern (05:00 UTC)
    assert probe(client) is True


def test_the_house_probe_watches_yesterday_until_the_run_calls_it_finished() -> None:
    clock = Clock()
    wall = Wall(NOV19, clock)
    probe = house.FloorProbe(now=wall)
    yesterday = date(2026, 11, 19)
    today = date(2026, 11, 20)
    client = ReplayHttp(
        {
            house_url(yesterday): Recorded(floor_file("20261119"), "text/xml", etag='"y"'),
            house_url(today): Recorded(b"", status=404),
        }
    )
    assert probe(client) is False  # the start run's baseline
    probe.note({"2026-11-19": {"finished": False}})
    clock.t = 13 * 3600  # 2026-11-20 00:00 Eastern: a new day
    assert probe(client) is True
    # A sitting past midnight edits yesterday's file: the next probe sees it.
    client.routes[house_url(yesterday)] = Recorded(
        floor_file("20261119") + b"\n", "text/xml", etag='"y2"'
    )
    assert probe(client) is True
    # Once the run's cursor calls the day finished, the probe stops watching it.
    probe.note({"2026-11-19": {"finished": True}})
    client.urls.clear()
    assert probe(client) is False
    assert house_url(yesterday) not in client.urls


def test_the_senate_probe_watches_the_newest_file() -> None:
    clock = Clock()
    wall = Wall(datetime(2026, 11, 20, 15, 0, tzinfo=UTC), clock)
    probe = senate.FloorProbe(now=wall)
    url = senate_url(date(2026, 11, 19))
    client = ReplayHttp({url: Recorded(senate_floor_file("20261119"), "text/xml", etag='"1"')})
    assert probe(client) is False
    assert len(client.urls) == 1 and client.urls[0] == url
    client.routes[url] = Recorded(senate_floor_file("20261119") + b"\n", "text/xml", etag='"2"')
    assert probe(client) is True


def test_the_schedule_probe_watches_the_house_weeks_and_the_senate_list() -> None:
    clock = Clock()
    wall = Wall(SCHEDULES_NOW, clock)
    probe = schedules.ScheduleProbe(now=wall)
    routes = schedule_routes()
    client = ReplayHttp(routes)
    assert probe(client) is False
    wanted = {week_url(day) for day in mondays(SCHEDULES_NOW.date())} | {SENATE_URL}
    assert set(client.urls) == wanted
    routes[SENATE_URL] = Recorded(b"<hearings/>", "text/xml", etag='"changed"')
    assert probe(client) is True


def test_the_nj_probe_watches_the_open_legislatures_file() -> None:
    clock = Clock()
    wall = Wall(NJ_NOW, clock)
    probe = bills_live.BillsProbe(now=wall)
    url = text_zip_url("222")
    client = ReplayHttp({url: Recorded(after(), "application/zip", last_modified=LAST_MODIFIED)})
    assert probe(client) is False
    assert client.urls == [url]
    rebuilt = "Sat, 28 Nov 2026 06:02:27 GMT"
    client.routes[url] = Recorded(after() + b"\n", "application/zip", last_modified=rebuilt)
    assert probe(client) is True


def test_the_senate_probe_treats_the_file_not_found_page_as_missing() -> None:
    clock = Clock()
    wall = Wall(datetime(2026, 11, 20, 15, 0, tzinfo=UTC), clock)
    probe = senate.FloorProbe(now=wall)
    url = senate_url(date(2026, 11, 19))
    client = ReplayHttp({url: Recorded(b"<html>file not found nonce=1</html>", "text/html")})
    assert probe(client) is False  # the first sight is the baseline
    # The page carries per-request bytes: still not a change.
    client.routes[url] = Recorded(b"<html>file not found nonce=2</html>", "text/html")
    assert probe(client) is False
    # A real file published there is a change.
    client.routes[url] = Recorded(senate_floor_file("20261119"), "text/xml")
    assert probe(client) is True


def test_the_schedule_probe_treats_the_house_file_not_found_page_as_missing() -> None:
    clock = Clock()
    wall = Wall(SCHEDULES_NOW, clock)
    probe = schedules.ScheduleProbe(now=wall)
    routes = schedule_routes()
    this_week, next_week = (week_url(day) for day in mondays(SCHEDULES_NOW.date()))
    real = routes[next_week].body
    routes[this_week] = Recorded(b"<html>File Not Found nonce=1</html>", "text/html")
    client = ReplayHttp(routes)
    assert probe(client) is False  # the first sight is the baseline
    routes[this_week] = Recorded(b"<html>File Not Found nonce=2</html>", "text/html")
    assert probe(client) is False  # per-request bytes are not a change
    routes[this_week] = Recorded(real, "text/xml")
    assert probe(client) is True  # the week posted


def test_every_probe_sends_the_validators_it_holds() -> None:
    clock = Clock()

    def second_sent(client: RecordingReplay, url: str) -> tuple[str | None, str | None]:
        calls = [one for one in client.sent if one[0] == url]
        assert len(calls) >= 2, calls
        return calls[1][1], calls[1][2]

    # The House floor file's ETag.
    wall = Wall(NOV19, clock)
    house_client = RecordingReplay(house_route(floor_file("20261119")))
    house_probe = house.FloorProbe(now=wall)
    assert house_probe(house_client) is False
    assert house_probe(house_client) is False
    assert second_sent(house_client, house_url(date(2026, 11, 19))) == ('"floor"', None)

    # The Senate floor file's ETag.
    wall = Wall(datetime(2026, 11, 20, 15, 0, tzinfo=UTC), clock)
    senate_url_ = senate_url(date(2026, 11, 19))
    senate_client = RecordingReplay(
        {senate_url_: Recorded(senate_floor_file("20261119"), "text/xml", etag='"s"')}
    )
    senate_probe = senate.FloorProbe(now=wall)
    assert senate_probe(senate_client) is False
    assert senate_probe(senate_client) is False
    assert second_sent(senate_client, senate_url_) == ('"s"', None)

    # The schedule probe's Senate list (it has both validators) and a week's ETag.
    wall = Wall(SCHEDULES_NOW, clock)
    routes = schedule_routes()
    week = week_url(mondays(SCHEDULES_NOW.date())[1])  # the posted week in the fixtures
    routes[week] = Recorded(routes[week].body, "text/xml", etag='"w"')
    schedule_client = RecordingReplay(routes)
    schedule_probe = schedules.ScheduleProbe(now=wall)
    assert schedule_probe(schedule_client) is False
    assert schedule_probe(schedule_client) is False
    assert second_sent(schedule_client, week) == ('"w"', None)
    etag, last_modified = second_sent(schedule_client, SENATE_URL)
    assert etag and last_modified

    # New Jersey's text zip has a Last-Modified.
    wall = Wall(NJ_NOW, clock)
    nj_url = text_zip_url("222")
    nj_client = RecordingReplay(
        {nj_url: Recorded(after(), "application/zip", last_modified=LAST_MODIFIED)}
    )
    nj_probe = bills_live.BillsProbe(now=wall)
    assert nj_probe(nj_client) is False
    assert nj_probe(nj_client) is False
    assert second_sent(nj_client, nj_url) == (None, LAST_MODIFIED)


# --- the poll loop --------------------------------------------------------------------------------


def test_an_idle_hour_runs_only_the_start_and_the_sweeps(conn: Any, store: Any) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    live_cursor(conn, NOV19)
    client = ReplayHttp(house_route(floor_file("20261119")))
    counting = CountingStore(store)
    # A cron start first, so the hour begins unchanged: validators and the day's SHA are saved.
    assert house.run_live(conn, client, counting, now=NOV19) is not None
    raws = count(conn, "select count(*) from ingest.raw_objects")
    puts = counting.puts
    runs = count(conn, "select count(*) from ingest.runs where adapter = %s", HOUSE_SOURCE)

    clock = Clock()
    wall = Wall(NOV19, clock)
    lines: list[str] = []
    out = fast.serve(
        conn,
        client,
        counting,
        source=HOUSE_SOURCE,
        jurisdiction_id=US,
        run=lambda c, f, s: house.run_live(c, f, s, now=wall()),
        probe=house.FloorProbe(now=wall),
        seconds=3600,
        clock=clock,
        sleep=clock.sleep,
        now=wall,
        timezone="America/New_York",
        log=lines.append,
    )
    # The start run and the 2-minute safety sweeps (decision 0783), and nothing else.
    assert out["runs"] == 30 and out["sweeps"] == 29
    assert out["changes"] == 0
    assert 320 <= out["probes"] <= 340  # about one every 10 seconds
    assert len(lines) == 30 and all(line.startswith("run ") for line in lines)
    assert counting.puts == puts  # no R2 put
    assert count(conn, "select count(*) from ingest.raw_objects") == raws
    assert count(conn, "select count(*) from ingest.runs where adapter = %s", HOUSE_SOURCE) == (
        runs + 30
    )


def test_a_change_opens_one_run_within_one_probe_interval(conn: Any, store: Any) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    live_cursor(conn, NOV19)
    # Before the vote: the file as it stood at midnight, so the start run has no result yet.
    client = ReplayHttp(house_route(cut(floor_file("20261119"), "20261119T00:00:00"), '"a"'))
    first = house.run_live(conn, client, store, now=NOV19)
    assert first is not None and run_events(conn, first.run_id) == []

    clock = Clock()
    wall = Wall(NOV19, clock)
    results: list[tuple[float, Any]] = []

    def run(conn: Any, fetcher: Any, store_: Any) -> Any:
        result = house.run_live(conn, fetcher, store_, now=wall())
        results.append((clock(), result))
        return result

    def change() -> None:
        client.routes.update(house_route(floor_file("20261119"), '"b"'))

    clock.steps.append((607.0, change))
    out = fast.serve(
        conn,
        client,
        store,
        source=HOUSE_SOURCE,
        jurisdiction_id=US,
        run=run,
        probe=house.FloorProbe(now=wall),
        seconds=900,
        clock=clock,
        sleep=clock.sleep,
        now=wall,
        timezone="America/New_York",
        log=lambda _: None,
    )
    assert out["changes"] == 1
    after_change = [(t, r) for t, r in results if t >= 607.0]
    at, result = after_change[0]
    assert at <= 607.0 + fast.DEFAULT_EVERY  # within one probe interval
    assert run_events(conn, result.run_id) == [("HR 4464", "action.added")]
    # Subsequent 2-minute safety sweeps find nothing new.
    for _, sweep_result in after_change[1:]:
        assert run_events(conn, sweep_result.run_id) == []


def test_the_first_run_with_no_cursor_is_still_a_backfill(
    conn: Any, store: Any, scratch_db: str
) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    client = ReplayHttp(house_route(floor_file("20261119")))
    clock = Clock()
    wall = Wall(NOV19, clock)
    out = fast.serve(
        conn,
        client,
        store,
        source=HOUSE_SOURCE,
        jurisdiction_id=US,
        run=lambda c, f, s: house.run_live(c, f, s, now=wall()),
        probe=house.FloorProbe(now=wall),
        seconds=60,  # no sweep yet
        clock=clock,
        sleep=clock.sleep,
        now=wall,
        timezone="America/New_York",
        log=lambda _: None,
    )
    assert out["runs"] == 1
    (run_id,) = [
        row[0] for row in rows(conn, "select id from ingest.runs where adapter = %s", HOUSE_SOURCE)
    ]
    assert rows(conn, "select kind from ingest.runs where id = %s", run_id) == [("backfill",)]
    assert run_events(conn, run_id) == []
    assert deliveries(scratch_db) == 0
    assert count(conn, "select count(*) from core.early_actions") > 0


def test_out_of_session_does_not_probe_until_the_session_check(conn: Any, store: Any) -> None:
    clock = Clock()
    probes: list[float] = []
    runs: list[float] = []
    on = {"session": False}
    clock.steps.append((1200.0, lambda: on.update(session=True)))

    def probe(client: Any) -> bool:
        probes.append(clock())
        return False

    def run(conn_: Any, client: Any, store_: Any) -> None:
        runs.append(clock())
        return None

    out = fast.serve(
        conn,
        None,
        None,
        source="toy-poll",  # not in the registry: a day between runs
        jurisdiction_id=US,
        run=run,
        probe=probe,
        seconds=1800,
        clock=clock,
        sleep=clock.sleep,
        now=lambda: NOV19,
        session=lambda: on["session"],
        log=lambda _: None,
    )
    assert all(at >= 1200.0 for at in probes) and probes, probes
    assert probes[0] <= 1200.0 + 30.0  # the next session check speeds it up
    assert out["probes"] == len(probes)
    assert [t for t in runs if t < 1200.0] == [0.0]  # just the start run out of session


def test_a_failing_probe_backs_off_and_reports_a_failed_run(conn: Any) -> None:
    clock = Clock()
    calls: list[float] = []

    def probe(client: Any) -> bool:
        calls.append(clock())
        raise fast.FetchFailed("https://clerks.example/floor.xml: HTTP 429")

    def run(conn_: Any, client: Any, store_: Any) -> None:
        return None

    fast.serve(
        conn,
        None,
        None,
        source="toy-poll",
        jurisdiction_id=US,
        run=run,
        probe=probe,
        seconds=2000,
        clock=clock,
        sleep=clock.sleep,
        now=lambda: NOV19,
        session=lambda: True,
        log=lambda _: None,
    )
    waits = [round(b - a) for a, b in zip(calls, calls[1:], strict=False)]
    assert waits[:3] == [30, 60, 120]
    assert waits[3] == 300  # the cap: the failure opens a failed run
    failed = rows(
        conn,
        "select errors from ingest.runs where adapter = 'toy-poll' and status = 'failed'"
        " order by id",
    )
    assert failed
    (errors,) = failed[0]
    assert "429" in json.dumps(errors)


def test_a_failed_run_does_not_end_the_poller(conn: Any) -> None:
    clock = Clock()
    runs: list[float] = []

    def run(conn_: Any, client: Any, store_: Any) -> None:
        runs.append(clock())
        if len(runs) == 2:  # a 429 at the first safety sweep
            raise fast.FetchFailed("https://clerks.example/floor.xml: HTTP 429")
        return None

    out = fast.serve(
        conn,
        None,
        None,
        source="toy-poll",
        jurisdiction_id=US,
        run=run,
        probe=lambda _: False,
        seconds=900,
        clock=clock,
        sleep=clock.sleep,
        now=lambda: NOV19,
        session=lambda: True,
        log=lambda _: None,
    )
    assert out["runs"] == len(runs)
    assert runs[0] == 0.0
    assert runs[1] == 120.0  # the 2-minute sweep (decision 0783)
    assert runs[2] == 150.0  # the 30-second backoff, with no sweep in between
    assert runs[-1] < 900.0  # and it kept polling until its hour was up


def test_a_run_that_keeps_failing_keeps_backing_off(conn: Any) -> None:
    clock = Clock()
    runs: list[float] = []

    def run(conn_: Any, client: Any, store_: Any) -> None:
        runs.append(clock())
        raise fast.FetchFailed("https://clerks.example/floor.xml: HTTP 429")

    fast.serve(
        conn,
        None,
        None,
        source="toy-poll",
        jurisdiction_id=US,
        run=run,
        probe=lambda _: False,  # a probe that always recovers must not reset the run's ladder
        seconds=900,
        clock=clock,
        sleep=clock.sleep,
        now=lambda: NOV19,
        session=lambda: True,
        log=lambda _: None,
    )
    waits = [round(b - a) for a, b in zip(runs, runs[1:], strict=False)]
    assert waits == [30, 60, 120, 300, 300]


def test_the_probe_and_the_run_share_one_client() -> None:
    clock = Clock()
    wall = Wall(NOV19, clock)
    client = ReplayHttp(house_route(floor_file("20261119")))
    seen: list[Any] = []

    def probe(fetcher: Any) -> bool:
        seen.append(fetcher)
        return False

    def run(conn: Any, fetcher: Any, store: Any) -> None:
        seen.append(fetcher)
        fetcher.get(house_url(date(2026, 11, 19)))
        return None

    fast.serve(
        object(),
        client,
        None,
        source="toy-poll",
        jurisdiction_id=US,
        run=run,
        probe=probe,
        seconds=120,
        clock=clock,
        sleep=clock.sleep,
        now=wall,
        session=lambda: True,
        log=lambda _: None,
    )
    assert len(seen) >= 2 and all(one is client for one in seen)


def test_the_real_polite_client_paces_a_host_under_a_fake_clock(monkeypatch: Any) -> None:
    clock = Clock()
    fake_time = SimpleNamespace(monotonic=clock, sleep=clock.sleep, time=lambda: 0.0)
    monkeypatch.setattr(http, "time", fake_time)
    monkeypatch.setattr(http, "_wait_db", lambda *_, **__: False)
    monkeypatch.setattr(http, "_wait_shared", lambda *_, **__: False)
    client = http.PoliteClient("Kestrel/test")
    client._wait("clerks.example")
    first = clock.t
    client._wait("clerks.example")
    assert clock.t - first >= 1.0  # one request a second per host (rule 12)


def test_between_cycles_the_leased_connection_is_released() -> None:
    lease = LeasedConnection(FakeConn)

    def run(conn: Any, client: Any, store: Any) -> None:
        conn.cursor().execute("select 1")
        conn.commit()
        return None

    clock = Clock()
    out = fast.serve(
        lease,
        None,
        None,
        source="toy-poll",
        jurisdiction_id=US,
        run=run,
        probe=lambda _: False,
        seconds=60,
        clock=clock,
        sleep=clock.sleep,
        now=lambda: NOV19,
        session=lambda: True,
        log=lambda _: None,
    )
    assert out["runs"] == 1
    assert lease.connects == 1 and lease.releases >= out["runs"]
    assert not lease.connected


def test_the_idle_pace_comes_from_the_registry() -> None:
    assert idle_every("nj-njleg-bills") == timedelta(hours=1)
    assert idle_every("us-senate-floor") == timedelta(minutes=15)
    assert idle_every("us-schedules") == timedelta(minutes=5)
    assert fast.idle_seconds("nj-njleg-bills") == 3600.0


# --- cron and slots -------------------------------------------------------------------------------


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_first_batch_lines_are_slot_free_pollers() -> None:
    crontab = (ROOT / "infra" / "cron" / "crontab").read_text().splitlines()
    for module in MODULES:
        lines = [
            line for line in crontab if f"python -m {module} " in line and not line.startswith("#")
        ]
        assert len(lines) == 1, (module, lines)
        line = lines[0]
        assert line.startswith("* * * * * flock -n /tmp/kestrel-")
        assert "/infra/worker/run.sh python -m " in line
        assert "slot.sh" not in line
        assert f"python -m {module} --hours 1 >>" in line


def test_kc_free_re_matches_the_converted_modules() -> None:
    slot = (ROOT / "infra" / "worker" / "slot.sh").read_text()
    m = re.search(r'free_re="\$\{KC_FREE_RE:-(\^.*?\$)\}"', slot)
    assert m is not None, "slot.sh has no default KC_FREE_RE"
    free = re.compile(m.group(1))
    for module in MODULES:
        assert free.match(module), module
    assert not free.match("kestrel_ingest.adapters.us_house_floor.parse")


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    found = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return found


def deliveries(scratch_db: str) -> int:
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


def test_sweeps_from_start_keep_the_two_minute_cadence_of_a_long_run(conn: Any) -> None:
    # K-900 (decision 0803): Massachusetts bills runs up to 90 seconds. Timed from the end, its
    # sweeps fall 210 seconds apart; timed from the start, 120, as its */2 cron line ran them.
    for from_start, gap in ((False, 210.0), (True, 120.0)):
        clock = Clock()
        runs: list[float] = []

        def run(
            conn_: Any, client: Any, store_: Any, clock: Clock = clock, runs: list[float] = runs
        ) -> None:
            runs.append(clock())
            clock.t += 90.0
            return None

        fast.serve(
            conn,
            None,
            None,
            source="toy-poll",
            jurisdiction_id=US,
            run=run,
            probe=lambda _: False,
            seconds=600,
            every=30,  # as the crontab runs it
            sweep_from_start=from_start,
            clock=clock,
            sleep=clock.sleep,
            now=lambda: NOV19,
            session=lambda: True,
            log=lambda _: None,
        )
        assert runs[:3] == [0.0, gap, 2 * gap]


def test_a_run_longer_than_the_sweep_still_leaves_a_gap(conn: Any) -> None:
    # K-900: timed start to start, a 130-second run would start the next at once; it waits
    # `every` seconds instead, as the */2 line's skipped start gave the site a rest.
    clock = Clock()
    runs: list[float] = []

    def run(conn_: Any, client: Any, store_: Any) -> None:
        runs.append(clock())
        clock.t += 130.0
        return None

    fast.serve(
        conn,
        None,
        None,
        source="toy-poll",
        jurisdiction_id=US,
        run=run,
        probe=lambda _: False,
        seconds=600,
        every=30,
        sweep_from_start=True,
        clock=clock,
        sleep=clock.sleep,
        now=lambda: NOV19,
        session=lambda: True,
        log=lambda _: None,
    )
    assert runs[:3] == [0.0, 160.0, 320.0]
