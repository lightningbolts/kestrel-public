"""K-762 batch 5 (decision 0726): the Congress and New Jersey vote pollers.

Every probe is driven by a fake fetcher and a fake clock, never a live call (rule 14). For each
runner the checks are the brief's:

* an unchanged source makes the probe return False: a 304, or the same roll calls under a new
  timestamp;
* a changed source returns True;
* the probe sends the validators it holds on its second call;
* the old one-run path (`main(["votes"])`, `main(["billstatus"])`, and New Jersey's `main([])`)
  is unchanged, and `--hours` is the poll mode;
* no probe error carries a key.

The payloads are recorded fixtures already in the repo: the govinfo feed and roll calls under
`tests/fixtures/k07`, the House Clerk floor summaries under `tests/fixtures/us_house_floor`, and
New Jersey's floor vote zips under `tests/fixtures/nj_njleg`.
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kestrel_ingest.adapters.nj_njleg import live as nj_live
from kestrel_ingest.adapters.nj_njleg.parse import floor_url as nj_floor_url
from kestrel_ingest.adapters.us_house_floor.parse import floor_url as house_floor_url
from kestrel_ingest.congress import live as congress_live
from kestrel_ingest.congress.live import (
    BILLSTATUS_ADAPTER,
    FEED_URL,
    VOTES_ADAPTER,
    BillstatusProbe,
    VotesProbe,
)
from kestrel_ingest.congress.votes import TZ, senate_menu_url
from kestrel_ingest.fast import live as fast
from kestrel_ingest.http import Response, RobotsDisallowed
from kestrel_ingest.lease import LeasedConnection

from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TODAY = date(2026, 11, 19)
NOW = datetime(2026, 11, 19, 16, 0, tzinfo=UTC)  # 11 AM Eastern
US = "ocd-jurisdiction/country:us/government"


def body(*parts: str) -> bytes:
    path = FIXTURES.joinpath(*parts)
    return gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()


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


def second_sent(client: RecordingReplay, url: str) -> tuple[str | None, str | None]:
    calls = [one for one in client.sent if one[0] == url]
    assert len(calls) >= 2, calls
    return calls[1][1], calls[1][2]


class Refusing:
    """A fetcher whose request fails before any response, as robots.txt or a dropped network
    does. The error quotes its URL, as the real client would."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def get(self, url: str, **kw: Any) -> Response:
        raise self.error


# --- Congress bills: the govinfo batch feed -------------------------------------------------------


def test_the_billstatus_probe_reads_the_batch_feed() -> None:
    feed = body("k07", "billstatus", "feed-a.xml")
    client = RecordingReplay({FEED_URL: Recorded(feed, "application/rss+xml", etag='"a"')})
    probe = BillstatusProbe()
    assert probe(client) is False  # the start run just read the feed: a baseline
    assert probe(client) is False  # a 304
    assert second_sent(client, FEED_URL) == ('"a"', None)

    # The same batches under a new lastBuildDate are not a change.
    quiet = re.sub(
        rb"<lastBuildDate>.*?</lastBuildDate>",
        b"<lastBuildDate>Sat, 21 Nov 2026 16:42:00 +0000</lastBuildDate>",
        feed,
        count=1,
    )
    client.routes[FEED_URL] = Recorded(quiet, "application/rss+xml", etag='"b"')
    assert probe(client) is False

    # A new batch is a change.
    client.routes[FEED_URL] = Recorded(
        body("k07", "billstatus", "feed-b.xml"), "application/rss+xml", etag='"c"'
    )
    assert probe(client) is True


# --- Congress votes: the floor runner's cursor and the Senate menu -------------------------------


class FloorCursor:
    """A connection whose one statement answers `named_rolls` with `value` (None: no cursor)."""

    def __init__(self, value: dict[str, Any] | None = None) -> None:
        self.value = value

    def cursor(self) -> FloorCursor:
        return self

    def execute(self, sql: str, args: Any = ()) -> None:
        assert "from ingest.cursors" in sql

    def fetchone(self) -> tuple[Any, ...] | None:
        return None if self.value is None else (self.value,)

    def commit(self) -> None:
        return None

    def release(self) -> None:
        return None


def cursor_value(rolls: dict[int, int]) -> dict[str, Any]:
    return {
        "days": {},
        "rolls": {str(year): number for year, number in rolls.items()},
        "checked_at": NOW.isoformat(),
    }


def votes_routes(day: date = TODAY) -> dict[str, Recorded]:
    return {
        house_floor_url(day): Recorded(
            body("us_house_floor", f"floor-{day:%Y%m%d}.xml.gz"), "text/xml", etag='"h"'
        ),
        senate_menu_url(119, 2): Recorded(
            body("k07", "senate", "vote_menu_119_2.xml"), "application/xml", etag='"s"'
        ),
    }


def test_the_votes_probe_watches_the_floor_runners_cursor() -> None:
    """The House half watches the cursor the run stops at, not the Clerk's summary: a roll call
    the summary has named but the floor runner has not committed is not a change yet (the run
    would stop at the old number and read nothing), and is one once the cursor has it."""
    day = date(2026, 11, 19)
    house = house_floor_url(day)
    client = RecordingReplay(votes_routes(day))
    conn = FloorCursor(cursor_value({2026: 326}))
    probe = VotesProbe(conn, now=lambda: NOW)
    assert probe(client) is False  # baseline: the cursor is at 326
    # The summary already names 327, but the floor runner has not committed it.
    assert probe(client) is False
    assert house not in client.urls  # the probe reads the cursor, not the summary
    conn.value = cursor_value({2026: 327})
    assert probe(client) is True  # the floor runner committed 327


def test_the_votes_probe_falls_back_to_the_house_index_when_the_floor_runner_is_stale() -> None:
    day = date(2026, 11, 18)
    house = house_floor_url(day)
    menu = senate_menu_url(119, 2)
    client = RecordingReplay(votes_routes(day))
    probe = VotesProbe(FloorCursor(), now=lambda: datetime(2026, 11, 18, 16, 0, tzinfo=UTC))
    assert probe(client) is False  # the start run just read both: a baseline
    assert probe(client) is False  # both answer 304
    assert second_sent(client, house) == ('"h"', None)
    assert second_sent(client, menu) == ('"s"', None)

    # The same roll calls under a new floor summary timestamp are not a change.
    quiet = re.sub(
        rb"<pubDate>.*?</pubDate>",
        b"<pubDate>Thu, 19 Nov 2026 16:42:00 EST</pubDate>",
        body("us_house_floor", "floor-20261118.xml.gz"),
        count=1,
    )
    client.routes[house] = Recorded(quiet, "text/xml", etag='"h2"')
    assert probe(client) is False

    # A new House roll call is a change (327 replaces 326).
    client.routes[house] = Recorded(
        body("us_house_floor", "floor-20261119.xml.gz"), "text/xml", etag='"h3"'
    )
    assert probe(client) is True


def test_the_votes_probe_sees_a_new_senate_vote() -> None:
    menu = senate_menu_url(119, 2)
    routes = votes_routes()
    client = RecordingReplay(routes)
    probe = VotesProbe(FloorCursor(), now=lambda: NOW)
    assert probe(client) is False

    newer = routes[menu].body.replace(
        b"</votes>", b"<vote><vote_number>00273</vote_number></vote></votes>"
    )
    client.routes[menu] = Recorded(newer, "application/xml", etag='"s2"')
    assert probe(client) is True
    # The House fallback file did not move, but the probe still reads it each time.
    assert house_floor_url(TODAY) in client.urls


# --- New Jersey votes: the floor vote zips --------------------------------------------------------


def test_the_new_jersey_votes_probe_watches_the_floor_zips() -> None:
    a = nj_floor_url("A", 2026)
    s = nj_floor_url("S", 2026)
    first = "Tue, 25 Nov 2026 06:02:27 GMT"
    client = RecordingReplay(
        {
            a: Recorded(body("nj_njleg", "A2026.zip"), "application/zip", last_modified=first),
            s: Recorded(body("nj_njleg", "S2026.zip"), "application/zip", last_modified=first),
        }
    )
    probe = nj_live.VotesProbe()
    probe.note(a)
    probe.note(s)
    assert probe(client) is False  # the start run just read both: a baseline
    assert probe(client) is False  # both answer 304
    assert second_sent(client, a) == (None, first)
    assert second_sent(client, s) == (None, first)

    # An Assembly file rebuilt with the same days plus one more roll call is a change.
    client.routes[a] = Recorded(
        body("nj_njleg", "A2026.zip") + b"\n",
        "application/zip",
        last_modified="Wed, 26 Nov 2026 06:02:27 GMT",
    )
    assert probe(client) is True


# --- the command line -----------------------------------------------------------------------------


def result() -> SimpleNamespace:
    return SimpleNamespace(run_id=1, status="succeeded", counts={}, errors=[])


class FakeConn:
    def close(self) -> None:
        return None


def test_congress_main_without_hours_takes_the_old_path(monkeypatch: Any) -> None:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(congress_live, "connect", lambda url: FakeConn())
    monkeypatch.setattr(congress_live, "_store", lambda: None)
    monkeypatch.setattr(congress_live, "PoliteClient", lambda *a, **k: object())
    monkeypatch.setattr(congress_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(
        congress_live, "run_votes", lambda *a, **k: calls.append(("votes", a, k)) or result()
    )
    monkeypatch.setattr(
        congress_live,
        "run_billstatus",
        lambda *a, **k: calls.append(("billstatus", a, k)) or result(),
    )

    assert congress_live.main(["votes"]) == 0
    assert calls[-1][0] == "votes"
    assert len(calls[-1][1]) == 4  # connection, House client, Senate client, store
    assert congress_live.main(["billstatus"]) == 0
    assert calls[-1][0] == "billstatus"
    assert len(calls[-1][1]) == 3


def test_congress_main_with_hours_polls_each_subcommand(monkeypatch: Any) -> None:
    seen: list[tuple[list[str], dict[str, Any]]] = []
    served: dict[str, Any] = {}

    def fake_main(argv: list[str], **kw: Any) -> int:
        seen.append((argv, kw))
        return 0

    def fake_serve(conn: Any, client: Any, store: Any, **kw: Any) -> dict[str, int]:
        served.update(kw)
        served.update(conn=conn, client=client, store=store)
        return {"probes": 1, "changes": 0, "runs": 1}

    monkeypatch.setattr(fast, "main", fake_main)
    monkeypatch.setattr(fast, "serve", fake_serve)
    monkeypatch.setattr(congress_live, "connect", lambda url: FakeConn())
    monkeypatch.setattr(congress_live, "_store", lambda: object())
    monkeypatch.setattr(congress_live, "PoliteClient", lambda *a, **k: object())
    monkeypatch.setattr(congress_live, "live_user_agent", lambda: "Kestrel/test")

    assert congress_live.main(["votes", "--hours", "1"]) == 0
    assert served["source"] == VOTES_ADAPTER
    assert served["jurisdiction_id"] == US and served["timezone"] == TZ
    assert served["idle"] == 300.0
    assert served["seconds"] == 3600
    assert isinstance(served["probe"], VotesProbe)
    # The probe closes over the same leased connection the run uses.
    assert served["probe"].conn is served["conn"]
    assert isinstance(served["conn"], LeasedConnection)

    assert congress_live.main(["billstatus", "--hours", "1", "--every", "30"]) == 0
    argv, kw = seen[-1]
    assert argv == ["--hours", "1", "--every", "30"]
    assert kw["source"] == BILLSTATUS_ADAPTER
    assert kw["jurisdiction_id"] == US and kw["timezone"] == TZ
    assert kw["idle"] == 600.0
    assert isinstance(kw["probe"], BillstatusProbe)


def test_congress_votes_backfill_stays_one_manual_run(monkeypatch: Any) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(congress_live, "connect", lambda url: FakeConn())
    monkeypatch.setattr(congress_live, "_store", lambda: None)
    monkeypatch.setattr(congress_live, "PoliteClient", lambda *a, **k: object())
    monkeypatch.setattr(congress_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(
        congress_live,
        "run_votes_backfill",
        lambda *a, **k: calls.append(k) or result(),
    )
    assert congress_live.main(["votes-backfill", "118", "1"]) == 0
    assert calls == [{"congress": 118, "session": 1}]
    # It is not a poll start: --hours is a usage error, as before.
    assert congress_live.main(["votes-backfill", "118", "1", "--hours", "1"]) == 2


def test_new_jersey_main_without_hours_takes_the_old_path(monkeypatch: Any) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(nj_live, "connect", lambda url: FakeConn())
    monkeypatch.setattr(nj_live, "_store", lambda: None)
    monkeypatch.setattr(nj_live, "PoliteClient", lambda *a, **k: object())
    monkeypatch.setattr(nj_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(nj_live, "run_votes", lambda *a, **k: calls.append(k) or [])

    assert nj_live.main([]) == 0
    assert calls == [{"with_hearings": True}]


def test_new_jersey_main_with_hours_polls_with_the_floor_probe(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}
    runs: dict[str, Any] = {}

    def fake_serve(conn: Any, client: Any, store: Any, **kw: Any) -> dict[str, int]:
        seen.update(kw)
        return {"probes": 1, "changes": 0, "runs": 1}

    def fake_run_votes(conn: Any, client: Any, store: Any, **kw: Any) -> list[Any]:
        runs.update(kw)
        return []

    monkeypatch.setattr(nj_live.fast, "serve", fake_serve)
    monkeypatch.setattr(nj_live, "run_votes", fake_run_votes)
    monkeypatch.setattr(nj_live, "connect", lambda url: FakeConn())
    monkeypatch.setattr(nj_live, "_store", lambda: object())
    monkeypatch.setattr(nj_live, "PoliteClient", lambda *a, **k: object())
    monkeypatch.setattr(nj_live, "live_user_agent", lambda: "Kestrel/test")

    assert nj_live.main(["--hours", "1"]) == 0
    assert isinstance(seen["probe"], nj_live.VotesProbe)
    assert seen["source"] == nj_live.ADAPTER
    assert seen["jurisdiction_id"] == nj_live.NJ
    assert seen["seconds"] == 3600
    assert seen["idle"] == 7200.0
    seen["run"](None, None, None)
    assert runs["note"] == seen["probe"].note
    assert runs["with_hearings"] is True


# --- no key in a probe's error --------------------------------------------------------------------


def test_no_probe_error_carries_a_key(monkeypatch: Any) -> None:
    monkeypatch.setenv("CONGRESS_API_KEY", "top-secret")
    nj = nj_live.VotesProbe()
    nj.note(nj_floor_url("A", 2026))
    probes = [BillstatusProbe(), VotesProbe(FloorCursor(), now=lambda: NOW), nj]
    url = "https://www.govinfo.gov/rss/billstatus-batch.xml"
    for probe in probes:
        with pytest.raises(RobotsDisallowed) as err:
            probe(Refusing(RobotsDisallowed(url)))
        assert "top-secret" not in str(err.value)
        assert url in str(err.value)  # the public URL is named, not silently dropped
