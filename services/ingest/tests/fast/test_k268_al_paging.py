"""K-268: the Alabama change list reads its bills a page at a time.

ALISON stopped a list asked for with no `limit` at 2,500 rows, and the daily full sweep of the
2026 Regular Session matched 15,024 history rows. On alaleg.gov the change list is a list of
bills, each with its history rows, and the API refuses a `limit` over 1,000 (decision 0459): the
same sweep is 1,638 bills. The adapter asks with `limit`, `offset` and id order, and gathers
pages until it holds `count` bills. A page shorter than it should be still stops the run
(decision 0149, section 1, rule 9).

The paging fixtures were recorded from alaleg.gov at one request a second (rules 12 to 14): the
2026 First Special Session's 9 bills in pages of 3, and the second page of the 2026 Regular
Session's 1,638.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from fast.al_fake import ALL_BILLS, recorded, recorded_json
from fast.kit import count, run_events
from fast.test_k120_al_alison_db import WEDNESDAY, backfill, central, cursor, run

SINCE = live.FULL_SINCE
# The change list asks for no meetings since K-432 (decision 0490).
FIRST = {"session": "2026SS1", "since": SINCE, "afterId": "0", "limit": 3}
RAW = "select count(*) from ingest.raw_objects where run_id = %s and source = 'al-alison'"


def page(offset: int, session: str = "2026SS1", limit: int = 3) -> dict[str, Any]:
    return {"session": session, "since": SINCE, "offset": offset, "limit": limit}


# --- the recorded pages --------------------------------------------------------------------------


def test_recorded_pages_reach_the_total() -> None:
    found = p.parse_changes(recorded("alChanges", FIRST), 3)
    assert (len(found.changed_rows), found.changed_count) == (3, 9)
    bills = list(found.changed_rows)
    rows = found.histories("2026SS1", SINCE)
    for offset in (3, 6):
        got, total = p.parse_history_page(
            recorded("alHistories", page(offset)), "2026SS1", SINCE, offset, 3
        )
        assert total == 9
        rows += got
        bills += p.parse_page(recorded("alHistories", page(offset)), "x", "changed", offset, 3)[0]
    p.whole(bills, 9, "2026SS1")
    assert len(rows) == 56  # every history row of the session
    # The pages hold the same rows, bill by bill, as the whole session read in one request.
    session = p.parse_bills(recorded("alBills", {"session": "2026SS1", "bills": ALL_BILLS}))
    paged = {n: p.history_digest(r) for n, r in p.by_bill(rows).items()}
    assert paged == {n: p.history_digest(r) for n, r in session.histories.items() if r}


def test_the_regular_session_runs_past_one_page() -> None:
    v = page(1000, "2026RS", 1000)
    rows, total = p.parse_history_page(recorded("alHistories", v), "2026RS", SINCE, 1000, 1000)
    assert (len(p.by_bill(rows)), total) == (638, 1638)
    assert len(rows) == 4713


def test_a_page_that_falls_short_raises() -> None:
    doc = recorded_json("alHistories", page(3))
    doc["data"]["changed"]["data"].pop()
    with pytest.raises(p.ShapeChanged, match=r"gave 2 of 3 rows from row 3 \(9 in all\)"):
        p.parse_history_page(json.dumps(doc).encode(), "2026SS1", SINCE, 3, 3)
    # The first page is checked the same way.
    first = recorded_json("alChanges", FIRST)
    first["data"]["changed"]["data"].pop()
    with pytest.raises(p.ShapeChanged, match="gave 2 of 3 rows from row 0"):
        p.parse_changes(json.dumps(first).encode(), 3)
    # Pages that together hold fewer rows than the count raise too.
    with pytest.raises(p.ShapeChanged, match="the pages gave 6 of 9 rows"):
        p.whole([{}] * 6, 9, "2026SS1")


def test_an_unpaged_read_of_a_paged_list_still_raises() -> None:
    """The row-count check stays: a list read as whole that holds less than its count is the
    error this task fixed, and it still stops the run."""
    with pytest.raises(p.ShapeChanged, match="`changed` gave 3 of 9 rows"):
        p.parse_changes(recorded("alChanges", FIRST))


# --- the live runner ------------------------------------------------------------------------------


@pytest.fixture
def small_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "PAGE", 3)


def test_a_paged_sweep_records_exactly_its_events(
    conn: Any, store: LocalRawStore, small_pages: None
) -> None:
    backfill(conn, store)
    result, fake = run(conn, store, date(2026, 5, 6), central(6, 21))
    assert result is not None and result.status == "succeeded", result and result.errors
    pages = [v for op, v in fake.requests if op == "alHistories"]
    assert pages and [v["offset"] for v in pages] == [3 * (i + 1) for i in range(len(pages))]
    assert result.counts["history_pages"] == len(pages)
    assert run_events(conn, result.run_id) == sorted(WEDNESDAY)
    # Every page was stored before it was parsed (rule 3), and a paged list is not skipped by
    # the bytes of its first page.
    # Each GraphQL query is a request part, a headers part and a response part; each REST GET
    # its response (decision 0490).
    gets = sum(op.startswith("GET ") for op, _ in fake.requests)
    assert count(conn, RAW, result.run_id) == 3 * (len(fake.requests) - gets) + gets
    assert "changes_sha" not in cursor(conn)["state"]["2026SS1"]


def test_a_short_page_stops_the_run(conn: Any, store: LocalRawStore, small_pages: None) -> None:
    backfill(conn, store)
    before = cursor(conn)
    with pytest.raises(p.ShapeChanged, match="from row 3"):
        run(conn, store, date(2026, 5, 6), central(6, 21), short_at=3)
    assert cursor(conn) == before  # nothing moved


def test_a_row_added_mid_pass_reads_the_pages_again(
    conn: Any, store: LocalRawStore, small_pages: None
) -> None:
    backfill(conn, store)
    # A bill whose first row is entered after the first page: the count of bills moves.
    late = {
        "instrumentNbr": "HR3",
        "calendarDate": "2026-05-06",
        "body": "House",
        "matter": "Read for the first time and referred to the House Committee on Rules",
        "amdSub": None,
        "amdSubFileUrl": None,
        "committee": None,
        "voteType": None,
        "rollCallNbr": None,
        "voteSummary": None,
    }
    result, fake = run(conn, store, date(2026, 5, 6), central(6, 21), added_mid_pass=[late])
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["history_passes_restarted"] == 1
    offsets = [v["offset"] for op, v in fake.requests if op == "alHistories"]
    assert offsets[:2] == [3, 0]  # the count moved under the first page: start again
    assert "HR3" in next(v for op, v in fake.requests if op == "alBillParts")["bills"]
