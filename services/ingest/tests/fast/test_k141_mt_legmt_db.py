"""K-141 Montana runner against a scratch database (decision 0241).

Every payload is one recorded from `api.legmt.gov` (tests/fixtures/mt_legmt, rule 14). The
API keeps no history, so the "before" side of the change test is made here from the recorded
bill: its statuses and roll calls from a cutoff on are taken out, as the API showed them then.
No test calls a live source.

Checked here: a first run is a silent backfill; the same payloads twice write nothing; a
before-and-after pair writes exactly the expected events; a bill's roll calls, hearings and
versions are fetched only when the statuses that bring them change; a sweep stopped part way
resumes; and out of session the runner reads the API once a day.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.mt_legmt import parse as P
from kestrel_ingest.adapters.mt_legmt.live import Plan, run_live
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
    run_kind,
)
from fast.test_k141_mt_legmt_parse import BILL_IDS, bill_bytes, recorded

# In the 2025 session (January 6 to April 30), Montana time.
MAR20 = datetime(2025, 3, 20, 12, 0, tzinfo=UTC)
APR20 = datetime(2025, 4, 20, 18, 0, tzinfo=UTC)
# Long after it.
NOV27 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
CUTOFF = "2025-03-20"  # HB 135 before its Senate committee vote
VERSIONS = {  # bill id -> (bill type, number)
    1: ("HB", 135),
    22: ("SB", 239),
    61: ("SB", 158),
    2043: ("HR", 8),
    2311: ("HJ", 32),
    3140: ("SB", 446),
    3180: ("HB", 368),
    5215: ("HB", 570),
}


@dataclass
class ReplayApi(ReplayHttp):
    """ReplayHttp with the API's POST search. A search is answered by its URL alone (the page
    size and number); each request body is kept, so a test can read the filter it sent."""

    posted: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def post(self, url: str, body: bytes, media_type: str | None = None) -> Response:
        self.posted.append((url, json.loads(body)))
        return self.get(url)


def page(bills: list[bytes], *, last: bool = True, total: int | None = None) -> bytes:
    """A search page holding these bills' bytes, in the API's own layout."""
    tail = json.dumps({"last": last, "totalElements": total or len(bills)})[1:]
    return b'{"content":[' + b",".join(bills) + b"]," + tail.encode()


def api(
    bills: dict[int, bytes] | None = None,
    *,
    votes: dict[int, bytes] | None = None,
    pages: dict[str, bytes] | None = None,
) -> ReplayApi:
    """The API as recorded: the reference lists, one search page of the eight bills (or
    `pages`, by URL), and each bill's roll calls, hearings and versions."""
    bills = bills or bill_bytes()
    routes = {
        P.SESSIONS_URL: Recorded(recorded("sessions")),
        P.BILL_TYPES_URL: Recorded(recorded("bill-types")),
        P.CATEGORIES_URL: Recorded(recorded("categories")),
        P.LEGISLATORS_URL: Recorded(recorded("legislators")),
        P.COMMITTEES_URL: Recorded(recorded("committees")),
    }
    for url, body in (pages or {P.search_url(100, 0): page(list(bills.values()))}).items():
        routes[url] = Recorded(body)
    for bill_id in BILL_IDS:
        bill_type, number = VERSIONS[bill_id]
        routes[P.votes_url(bill_id)] = Recorded(
            (votes or {}).get(bill_id, recorded(f"votes-{bill_id}"))
        )
        routes[P.hearings_url(bill_id)] = Recorded(recorded(f"hearings-{bill_id}"))
        routes[P.versions_url("69", "20251", bill_type, number)] = Recorded(
            recorded(f"versions-{bill_id}")
        )
    return ReplayApi(routes)


def run(
    conn: Any, store: LocalRawStore, client: ReplayApi, now: datetime, **plan: Any
) -> RunResult:
    result = run_live(conn, client, store, now=now, plan=Plan(session_id=2, **plan))
    assert result is not None and result.status == "succeeded", result and result.errors
    return result


def cursor(conn: Any) -> dict[str, Any]:
    value = dict(load_cursor(conn, P.SOURCE, P.MT).value)
    conn.commit()
    return value


def detail_urls(client: ReplayApi) -> list[str]:
    return [u for u in client.urls if "findByBillId" in u or "getBillVersions" in u]


# --- the "before" side, made from the recorded bill ---------------------------------------------


def before_bill(bill_id: int, cutoff: str) -> tuple[bytes, bytes]:
    """The bill and its roll calls as the API showed them before `cutoff` (a Montana date):
    later statuses and roll calls taken out, and no chapter number yet."""
    doc = json.loads(bill_bytes()[bill_id])
    doc["draft"]["billStatuses"] = [
        s for s in doc["draft"]["billStatuses"] if s["timeStamp"] < cutoff
    ]
    doc["sessionLawChapterNumber"] = None
    votes = [v for v in json.loads(recorded(f"votes-{bill_id}")) if v["dateTime"] < cutoff]
    return json.dumps(doc).encode(), json.dumps(votes).encode()


def with_bill(bill_id: int, body: bytes) -> dict[int, bytes]:
    bills = bill_bytes()
    bills[bill_id] = body
    return bills


# --- tests --------------------------------------------------------------------------------------


def test_a_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    client = api()
    result = run(conn, store, client, NOV27)
    assert_silent_backfill(conn, result)
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", P.MT) == 8
    stages = dict(
        (str(k), str(v))
        for k, v in _rows(
            conn,
            "select bill_type || ' ' || base_number, stage from core.bills"
            " where jurisdiction_id = %s",
            P.MT,
        )
    )
    assert stages == {
        "HB 135": "enacted",
        "SB 239": "vetoed",
        "SB 158": "dead",
        "HR 8": "dead",
        "HJ 32": "passed_both",
        "SB 446": "enacted",
        "HB 368": "enacted",
        "HB 570": "dead",
    }
    assert count(conn, "select count(*) from core.votes") == 29
    # The search went out as a sweep of the session's bill types, with no change filter.
    ((url, body),) = client.posted
    assert url == P.search_url(100, 0)
    assert body == {"sessionIds": [2], "billTypeIds": [1, 2, 3, 4, 5, 6]}
    value = cursor(conn)
    assert "backfill" not in value and "page" not in value["sweep"]
    assert value["polled_at"] == NOV27.isoformat()  # the next poll looks back to the sweep
    assert sorted(value["bills"]) == sorted(str(i) for i in BILL_IDS)
    # Rule 3: every payload is stored raw, each bill as its own row cut from the page.
    raw = count(conn, "select count(*) from ingest.raw_objects where url like %s", "%#billId=%")
    assert raw == 8
    assert count(conn, "select count(*) from core.sessions where jurisdiction_id = %s", P.MT) == 1


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, api(), MAR20)
    # Unchanged bills are not even committed again: their bytes match the cursor.
    client = api()
    again = run(conn, store, client, MAR20 + timedelta(minutes=5))
    assert run_kind(conn, again.run_id) == "live"
    assert_idempotent(conn, again)
    assert again.counts["seen"] == 8  # the change list; the day's sweep is done
    assert again.counts["sweep_pages"] == 0
    assert detail_urls(client) == []
    # And committed again, from a cursor that forgot them, they still write no event.
    value = cursor(conn)
    value["bills"] = {}
    save_cursor(conn, P.SOURCE, P.MT, Cursor(value))
    third = run(conn, store, api(), MAR20 + timedelta(minutes=10))
    assert_idempotent(conn, third)
    assert third.counts["unchanged"] == 8, third.counts


def test_the_change_list_looks_back(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, api(), MAR20)
    client = api()
    run(conn, store, client, MAR20 + timedelta(minutes=5))
    change = [b for _, b in client.posted if "latestBillStatusProgressCategoryEffectivePeriod" in b]
    (body,) = change
    window = body["latestBillStatusProgressCategoryEffectivePeriod"]
    # The backfill started at MAR20; the first live poll looks back to it, less 3 hours.
    assert window == {
        "startDate": "2025-03-20T09:00:00.000Z",
        "progressCategoryIds": list(range(1, 25)),
    }


# HB 135 from its Senate committee vote on: 13 statuses (executive action, committee report,
# 2nd and 3rd reading and their scheduling, enrolling, both presiding officers' signatures,
# transmittal, the Governor's signature and the chapter number), the two Senate roll calls,
# three stage changes (passed both, to the Governor, enacted), and the enactment.
EXPECTED_HB135: list[tuple[str, str]] = (
    [("HB 135", "action.added")] * 13
    + [("HB 135", "bill.enacted")]
    + [("HB 135", "stage.changed")] * 3
    + [("HB 135", "vote.recorded")] * 2
)


def test_a_change_writes_exactly_its_events(conn: Any, store: LocalRawStore) -> None:
    bill, votes = before_bill(1, CUTOFF)
    run(conn, store, api(with_bill(1, bill), votes={1: votes}), MAR20)
    client = api()
    result = run(conn, store, client, APR20)
    assert_changes(conn, result, EXPECTED_HB135)
    # The Senate hearing was already listed before the cutoff, so its list is read back from
    # the raw store; the new roll calls and the enrolled text are fetched.
    assert result.counts["details_reused"] == 1
    assert result.counts["details_fetched"] == 2
    assert sorted(detail_urls(client)) == sorted(
        [P.votes_url(1), P.versions_url("69", "20251", "HB", 135)]
    )
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.base_number = 135",
        )
        == 4
    )


def test_a_stopped_sweep_resumes(conn: Any, store: LocalRawStore) -> None:
    bills = list(bill_bytes().values())
    pages = {
        P.search_url(3, 0): page(bills[0:3], last=False, total=8),
        P.search_url(3, 1): page(bills[3:6], last=False, total=8),
        P.search_url(3, 2): page(bills[6:8], last=True, total=8),
    }
    plan = {"sweep_page": 3, "sweep_pages_per_run": 1}
    kinds, saw = [], []
    for minutes in (0, 5, 10):
        client = api(pages=pages)
        result = run(conn, store, client, NOV27 + timedelta(minutes=minutes), **plan)
        kinds.append(run_kind(conn, result.run_id))
        saw.append([u for u, _ in client.posted])
        assert run_events(conn, result.run_id) == []
    assert kinds == ["backfill", "backfill", "backfill"]  # the backfill lasts until the sweep ends
    assert saw == [[P.search_url(3, 0)], [P.search_url(3, 1)], [P.search_url(3, 2)]]
    value = cursor(conn)
    assert "backfill" not in value and "done_at" in value["sweep"]
    assert value["polled_at"] == NOV27.isoformat()  # the sweep's start
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", P.MT) == 8


def test_out_of_session_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, api(), NOV27)
    assert (
        run_live(conn, api(), store, now=NOV27 + timedelta(minutes=2), plan=Plan(session_id=2))
        is None
    )
    client = api()
    later = run(conn, store, client, NOV27 + timedelta(days=1))
    assert_idempotent(conn, later)
    assert client.urls[0] == P.SESSIONS_URL


def _rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows
