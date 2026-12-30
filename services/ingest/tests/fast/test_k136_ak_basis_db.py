"""K-136 Alaska BASIS runner against a scratch database (decision 0240).

Every payload was recorded once from the API (tests/fixtures/ak_basis). The API keeps no
history, so the "before" side of the change-detection pair is made inside the test: the
recorded HB 10 payload with its actions and roll calls after August 8, 2026 taken out. The
listing and the change list are the recorded ones, cut down to the recorded bills. No test calls
the API (rule 14).

Checked here: a first run is a silent backfill; the same payloads again write nothing; a
before-and-after pair writes exactly the expected events; stored roll calls add up; the session
dates become dated child sessions; and out of session a run is due once a day.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ak_basis import basis
from kestrel_ingest.adapters.ak_basis.live import run_live
from kestrel_ingest.adapters.ak_basis.parse import AK, SOURCE
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import (
    Unrecorded,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ak_basis"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())
BILLS = ["HB1", "HB10", "HB57", "HB110", "HB1001", "HCR7", "HR1", "HSCR1", "SB183", "SB201"]
AUG8 = datetime(2026, 8, 9, 0, 0, tzinfo=UTC)  # 4 PM August 8 in Juneau (AKDT)
OCT1 = datetime(2026, 10, 2, 0, 0, tzinfo=UTC)  # 4 PM October 1 in Juneau
CUT = "2026-08-08"
CHANGES = "Actions;startdate="
RECORDED_SINCE = "2026-08-01"


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def only_recorded(payload: bytes) -> bytes:
    """A listing or change list cut down to the recorded bills."""
    data = json.loads(payload)
    keep = {"".join(b.split()) for b in BILLS}
    data["Basis"]["Bills"] = [
        b for b in data["Basis"]["Bills"] if "".join(b["BillNumber"].split()) in keep
    ]
    return json.dumps(data).encode()


def before(payload: bytes, through: str) -> bytes:
    """The bill as it stood on `through`: later actions and roll calls taken out."""
    data = json.loads(payload)
    for b in data["Basis"]["Bills"]:
        b["Actions"] = [a for a in b["Actions"] if a["JrnDate"][:10] <= through]
        b["Votes"] = [v for v in b["Votes"] if v["VoteDate"][:10] <= through]
    return json.dumps(data).encode()


class BasisReplay:
    """Recorded payloads by stored URL (the query is the fragment, as `basis.request` stores
    it). An unrecorded request fails the test."""

    def __init__(self, routes: dict[str, bytes]) -> None:
        self.routes = routes
        self.asked: list[str] = []

    def get(self, url: str, *, headers: dict[str, str] | None = None, **_: Any) -> Response:
        headers = headers or {}
        assert headers.get(basis.VERSION_HEADER) == basis.VERSION
        query = headers.get(basis.QUERY_HEADER)
        key = f"{url}#{query}" if query else url
        self.asked.append(key)
        if key not in self.routes and query and query.startswith(CHANGES):
            since = query.removeprefix(CHANGES)
            if since >= RECORDED_SINCE:
                return Response(url, 200, "application/json", self.later(url, since))
        if key not in self.routes:
            raise Unrecorded(f"no recorded response for {key} (rule 14: never the live source)")
        return Response(url, 200, "application/json", self.routes[key])

    def later(self, url: str, since: str) -> bytes:
        """The recorded change list as the API answers a later start date: only the bills
        with an action on or after it, with only those actions."""
        data = json.loads(self.routes[f"{url}#{CHANGES}{RECORDED_SINCE}"])
        kept = []
        for b in data["Basis"]["Bills"]:
            b["Actions"] = [a for a in b["Actions"] if a["JrnDate"][:10] >= since]
            if b["Actions"]:
                kept.append(b)
        data["Basis"]["Bills"] = kept
        return json.dumps(data).encode()


def routes(**override: bytes) -> dict[str, bytes]:
    out = {}
    for name, url in MANIFEST.items():
        payload = body(name)
        if name.startswith(("listing-", "changes-")):
            payload = only_recorded(payload)
        out[url] = payload
    for name, payload in override.items():
        out[MANIFEST[f"{name}.json.gz"]] = payload
    return out


def backfill(conn: Any, store: LocalRawStore, **override: bytes) -> Any:
    result = run_live(conn, BasisReplay(routes(**override)), store, now=AUG8)
    assert_silent_backfill(conn, result)
    return result


def test_a_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert result.counts["changed"] == len(BILLS)
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", AK) == 10
    # Every payload went to the raw store first (rule 3): the listing, the session dates, and
    # one per bill.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 12
    state = load_cursor(conn, SOURCE, AK).value
    assert state["session"] == 34 and state["through"] == CUT and "backfill" not in state
    hb57 = count(
        conn,
        "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.identifier = 'HB 57'",
    )
    assert hb57 == 25


def test_the_session_dates_say_when_alaska_sits(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    cur = conn.cursor()
    cur.execute(
        "select c.identifier, c.kind, c.start_date::text, c.end_date::text from core.sessions c"
        " join core.sessions p on p.id = c.parent_id where p.jurisdiction_id = %s"
        " and p.identifier = '34' order by c.start_date",
        (AK,),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    assert rows[0] == ("34-1st-regular", "regular", "2025-01-21", "2025-05-20")
    assert rows[-1] == ("34-4th-special", "special", "2026-07-27", "2026-08-25")
    assert len(rows) == 6


def test_the_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    client = BasisReplay(routes())
    result = run_live(conn, client, store, now=OCT1)
    assert_idempotent(conn, result)
    assert result is not None
    # Of the recorded bills, the change list names HB 10 and HB 110; the cursor holds no
    # digests yet, so both are read again, and neither changed.
    assert result.counts["bills_with_new_lines"] == 2
    assert result.counts["unchanged"] == 2 and result.counts["changed"] == 0
    # A second day: nothing new in the change list, so only it is read.
    again = BasisReplay(routes())
    result = run_live(conn, again, store, now=OCT1.replace(day=3))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["bills_with_new_lines"] == 0
    assert [k.split("#")[1] for k in again.asked if "#" in k] == ["Actions;startdate=2026-09-24"]


def test_a_veto_writes_exactly_its_events(conn: Any, store: LocalRawStore) -> None:
    """HB 10 as of August 8 (passed both houses), then as recorded: transmitted to the
    governor on August 14 and vetoed (journal of September 30)."""
    backfill(conn, store, **{"bill-HB10": before(body("bill-HB10.json.gz"), CUT)})
    result = run_live(conn, BasisReplay(routes()), store, now=OCT1)
    assert_changes(
        conn,
        result,
        [
            ("HB 10", "action.added"),
            ("HB 10", "action.added"),
            ("HB 10", "bill.vetoed"),
            ("HB 10", "stage.changed"),
            ("HB 10", "stage.changed"),
        ],
    )
    cur = conn.cursor()
    cur.execute(
        "select stage, last_action_on::text from core.bills where identifier = 'HB 10'"
        " and jurisdiction_id = %s",
        (AK,),
    )
    assert tuple(cur.fetchone()) == ("vetoed", "2026-09-30")
    conn.commit()
    # The same day again: the digests are committed, so nothing is fetched or written.
    result = run_live(conn, BasisReplay(routes()), store, now=OCT1.replace(day=3))
    assert_idempotent(conn, result)


def test_a_new_roll_call_is_one_event(conn: Any, store: LocalRawStore) -> None:
    """HB 10's Senate passage roll call taken out of the backfill, then posted."""
    hb10 = json.loads(body("bill-HB10.json.gz"))
    hb10["Basis"]["Bills"][0]["Votes"] = [
        v for v in hb10["Basis"]["Bills"][0]["Votes"] if v["VoteNum"] != "S0397"
    ]
    backfill(conn, store, **{"bill-HB10": json.dumps(hb10).encode()})
    result = run_live(conn, BasisReplay(routes()), store, now=OCT1)
    assert result is not None and result.status == "succeeded"
    events = run_events(conn, result.run_id)
    assert events == [("HB 10", "vote.recorded")]


def test_stored_roll_calls_add_up(conn: Any, store: LocalRawStore) -> None:
    """Vote sums (AGENTS.md section 6): for every stored roll call with counts, the casts by
    position equal the counts."""
    backfill(conn, store)
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.reported_counts, (select jsonb_object_agg(p, n) from (select position p,"
        " count(*) n from core.vote_casts c where c.vote_id = v.id group by 1) x)"
        " from core.votes v join core.sessions s on s.id = v.session_id"
        " where s.jurisdiction_id = %s",
        (AK,),
    )
    rows = cur.fetchall()
    conn.commit()
    labels = {"yea": "aye", "nay": "nay", "excused": "excused", "absent": "absent"}
    with_counts = 0
    for _, reported, casts in rows:
        reported = json.loads(reported) if isinstance(reported, str) else reported
        casts = json.loads(casts) if isinstance(casts, str) else casts
        if not reported:
            continue
        with_counts += 1
        for label, n in reported.items():
            assert casts.get(labels[label], 0) == n
    assert with_counts >= 40


def test_out_of_session_a_run_is_due_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    assert run_live(conn, BasisReplay(routes()), store, now=OCT1) is not None
    quiet = BasisReplay({})
    assert run_live(conn, quiet, store, now=OCT1.replace(minute=2)) is None
    assert quiet.asked == []
