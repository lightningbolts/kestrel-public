"""K-116: the Virginia LIS runner on the database (decision 0233).

The four required checks (decision 0149, section 1 rule 7) on fixtures recorded once from LIS,
plus the two Done-when paths that can be proved without the live worker: a hub message reaches
core.bill_events in one cycle, and an event missed while the hub was down is filled from the
CSVs and the history API.

LIS rewrites its CSVs and histories in place and keeps no earlier copy, so each "before" state is
made from a recorded file inside the test (fixtures/va_lis/README.md): SB 842's history without
its referral, SB 847's BILLS.CSV row and history without theirs. Every LegislationID the walk
reads that was not recorded answers as the recorded missing id 102499 did.
"""

from __future__ import annotations

import gzip
import json
import queue
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.va_lis import live
from kestrel_ingest.adapters.va_lis.hub import HubLost
from kestrel_ingest.adapters.va_lis.parse import VA, csv_url, events_url
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from . import kit
from .kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "va_lis"
EASTERN = ZoneInfo("America/New_York")
SESSION = "20271"
BILLS = csv_url(SESSION, "BILLS.CSV")
HISTORY = csv_url(SESSION, "HISTORY.CSV")
FOUND = {102475: "SB842", 102495: "SB847", 102510: "SB854"}


def read(name: str) -> bytes:
    body = (FIXTURES / name).read_bytes()
    return gzip.decompress(body) if name.endswith(".gz") else body


def history(legislation_id: int, drop_last: bool = False) -> bytes:
    doc = json.loads(read(f"events-{legislation_id}-{SESSION}.json.gz"))
    if drop_last:
        doc["LegislationEvents"] = doc["LegislationEvents"][:-1]
    return json.dumps(doc).encode()


def last_row(legislation_id: int) -> dict[str, Any]:
    row: dict[str, Any] = json.loads(read(f"events-{legislation_id}-{SESSION}.json.gz"))[
        "LegislationEvents"
    ][-1]
    return row


def receive_event(rows: list[dict[str, Any]]) -> bytes:
    return json.dumps({"type": 1, "target": "ReceiveEvent", "arguments": [rows]}).encode() + b"\x1e"


SB847_ROW = (
    b'"Human trafficking and ongoing domestic violence; issuance of writs of vacatur for victims,'
    b' sealing.","S0067","Locke","","","","S13","Referred to Committee for Courts of Justice",'
    b'"10/26/2026"'
)


def bills_before() -> bytes:
    """BILLS.CSV as it stood before SB 847 was referred: its last Senate action is empty."""
    body = read("bills-20271.csv.gz")
    edited = body.replace(
        SB847_ROW,
        SB847_ROW.replace(
            b'"S13","Referred to Committee for Courts of Justice","10/26/2026"', b'"","",""'
        ),
    )
    assert edited != body
    return edited


class LisReplay(ReplayHttp):
    """Recorded answers; any other history id answers as the recorded missing id did."""

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Response:
        if url not in self.routes and "GetPublicLegislationEventHistoryListAsync" in url:
            self.urls.append(url)
            return Response(url, 400, "application/json", read("events-102499-20271.json.gz"))
        return super().get(url, etag=etag, last_modified=last_modified)


def routes(*, sb842_before: bool = False, sb847_before: bool = False) -> dict[str, Recorded]:
    out = {
        BILLS: Recorded(
            bills_before() if sb847_before else read("bills-20271.csv.gz"),
            "text/csv",
            etag='"0x8DF4C19624F6D9B-before"' if sb847_before else '"0x8DF4C19624F6D9B"',
        ),
        HISTORY: Recorded(read("history-20271.csv.gz"), "text/csv", etag='"0x8DEEDD5E21C3D79"'),
        events_url(98700, SESSION): Recorded(history(98700)),
    }
    for legislation_id in FOUND:
        drop = (legislation_id == 102475 and sb842_before) or (
            legislation_id == 102495 and sb847_before
        )
        out[events_url(legislation_id, SESSION)] = Recorded(history(legislation_id, drop))
    return out


@pytest.fixture(autouse=True)
def short_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    """The backfill walks from just below the three recorded 2027 prefiles, not from 98400."""
    monkeypatch.setitem(live.SCAN_FROM, SESSION, 102470)


DAY = datetime(2027, 1, 14, 10, 0, tzinfo=EASTERN)  # day 2 of the 2027 session


def runner(conn: Any, http: Any, store: LocalRawStore, at: datetime = DAY) -> live.Runner:
    return live.Runner(conn, http, store, now=lambda: at.astimezone(UTC))


def backfill(conn: Any, http: Any, store: LocalRawStore) -> list[Any]:
    """Cycles until the walk is done: one cycle per 50 ids."""
    r = runner(conn, http, store)
    results = [r.cycle(refresh=True)]
    while not r.state(DAY.date()).scan_done:
        results.append(r.cycle(refresh=False))
        assert len(results) < 5
    return results


def events_of(conn: Any) -> list[tuple[str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, e.type from core.bill_events e"
        " join core.bills b on b.id = e.bill_id order by 1, 2"
    )
    rows = [(str(r[0]), str(r[1])) for r in cur.fetchall()]
    conn.commit()
    return rows


# --- the four required checks -------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    http = LisReplay(routes())
    results = backfill(conn, http, store)
    assert len(results) == 2  # 102470-102519, then 102520-102544 (25 missing in a row)
    for result in results:
        assert kit.run_kind(conn, result.run_id) == "backfill"
        assert kit.run_events(conn, result.run_id) == []
    kit.assert_silent_backfill(conn, results[0])
    assert results[0].counts["changed"] == 3
    cursor = load_cursor(conn, "va-lis", VA).value
    assert cursor["session"] == SESSION and cursor["scan_done"]
    assert {cursor["ids"][n]: n for n in FOUND.values()} == FOUND
    assert cursor["top"] == 102510
    # The bills are the same core rows Open States writes: Virginia's 2026-2027 General Assembly,
    # the numbering session of its two years (K-316, decision 0389).
    assert (
        kit.count(
            conn,
            "select count(*) from core.bills b join core.sessions s on s.id = b.session_id"
            " where s.identifier = '2026-2027' and b.jurisdiction_id = %s",
            VA,
        )
        == 3
    )
    # Raw first (rule 3): both CSVs and every history answer, found or missing.
    assert (
        kit.count(
            conn, "select count(*) from ingest.raw_objects where run_id = %s", results[0].run_id
        )
        == 2 + 50
    )
    # Every bill BILLS.CSV lists that the walk did not find waits for a LegislationID.
    assert len(cursor["pending"]) == 475 - 3


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    http = LisReplay(routes())
    backfill(conn, http, store)
    # The hub names all three bills again with rows already committed.
    body = receive_event([last_row(i) for i in FOUND])
    again = runner(conn, http, store).cycle(bodies=[body], refresh=True)
    kit.assert_idempotent(conn, again)
    assert again.counts["unchanged"] == 3 and again.counts["csv_changed"] == 0
    assert events_of(conn) == []


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    http = LisReplay(routes(sb842_before=True))
    backfill(conn, http, store)
    http.routes = routes()  # LIS entered SB 842's referral
    after = runner(conn, http, store).cycle(
        bodies=[receive_event([last_row(102475)])], refresh=False
    )
    kit.assert_changes(conn, after, [("SB 842", "action.added"), ("SB 842", "stage.changed")])
    assert after.counts["hub_events"] == 1


# --- the Done-when paths ------------------------------------------------------------------------


class FakeHub:
    """A hub connection that delivers `bodies` once, then idles (polls return None)."""

    def __init__(self, bodies: list[bytes], *, lose: bool = False) -> None:
        self.bodies = list(bodies)
        self.lose = lose
        self.requests = 0

    def connect(self) -> None:
        self.requests += 3

    def poll(self) -> bytes | None:
        self.requests += 1
        if self.lose:
            raise HubLost("poll: HTTP 404")
        if self.bodies:
            return self.bodies.pop(0)
        time.sleep(0.05)
        return None


def test_a_hub_event_reaches_bill_events_in_one_cycle(conn: Any, store: LocalRawStore) -> None:
    http = LisReplay(routes(sb842_before=True))
    backfill(conn, http, store)
    http.routes = routes()
    r = runner(conn, http, store)
    heard = time.monotonic()
    done: list[Any] = []
    cycles = live.serve(
        r,
        lambda: FakeHub([receive_event([last_row(102475)])]),  # type: ignore[arg-type,return-value]
        lifetime=timedelta(seconds=2),
        report=lambda result: done.append((time.monotonic(), result)),
    )
    assert cycles >= 1
    first_at, first = done[0]
    assert kit.run_events(conn, first.run_id) == [
        ("SB 842", "action.added"),
        ("SB 842", "stage.changed"),
    ]
    # The cycle starts as soon as the message is read: well inside the 5 minute target.
    assert first_at - heard < 60
    # Only SB 842 was read from the history API after the message.
    reads = [u for u in http.urls[-5:] if "LegislationId=" in u]
    assert reads[-1] == events_url(102475, SESSION)


def test_an_event_missed_while_the_hub_was_down_is_filled_from_the_csvs(
    conn: Any, store: LocalRawStore
) -> None:
    http = LisReplay(routes(sb847_before=True))
    backfill(conn, http, store)
    # LIS entered SB 847's referral while the hub was down: the hourly BILLS.CSV now shows it.
    http.routes = routes()
    later = DAY + timedelta(minutes=50)
    r = runner(conn, http, store, later)
    result = r.cycle(refresh=True)  # the gap fill after the reconnect
    kit.assert_changes(conn, result, [("SB 847", "action.added"), ("SB 847", "stage.changed")])
    assert result.counts["csv_changed"] == 1  # BILLS.CSV; HISTORY.CSV answered 304


def test_a_lost_hub_reconnects_with_backoff(conn: Any, store: LocalRawStore) -> None:
    sleeps: list[float] = []
    inbox: queue.Queue[tuple[str, Any]] = queue.Queue()
    hubs = iter([FakeHub([], lose=True), FakeHub([], lose=True), FakeHub([b"x"])])
    listener = live.Listener(lambda: next(hubs), inbox, sleep=sleeps.append)  # type: ignore[arg-type,return-value]
    listener.start()
    got = [inbox.get(timeout=5) for _ in range(6)]
    listener.stopping.set()
    kinds = [k for k, _ in got]
    assert kinds[:5] == ["connected", "lost", "connected", "lost", "connected"]
    assert got[5] == ("body", b"x")
    assert sleeps == [1, 2]


def test_out_of_session_the_runner_reads_the_csvs_once_a_day(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    http = LisReplay(routes())
    monkeypatch.setattr(live, "Runner", _fixed_runner(datetime(2026, 11, 26, 12, tzinfo=EASTERN)))
    first = live.run(conn, http, store)  # type: ignore[arg-type]
    assert first is not None and kit.run_kind(conn, first.run_id) == "backfill"
    while not load_cursor(conn, "va-lis", VA).value.get("scan_done"):
        assert live.run(conn, http, store) is not None  # type: ignore[arg-type]
    assert live.run(conn, http, store) is None  # type: ignore[arg-type]


def _fixed_runner(at: datetime) -> Any:
    original = live.Runner

    def make(conn: Any, client: Any, store: Any, **kw: Any) -> live.Runner:
        return original(conn, client, store, now=lambda: at.astimezone(UTC))

    return make
