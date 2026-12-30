"""K-271 Georgia live runs fetch only what changed (decision 0349).

The server is `FakeGeorgia` (fast/ga_fake.py), answering from the responses recorded once from
the site API (rule 14). The story is K-115's: a silent backfill on the evening of April 2, 2026,
then live polls. These tests show that

* a listing with no change fetches no bill page, and a roll call waiting for its bill is read
  back from the raw store, not the site;
* a changed bill is fetched alone and writes exactly its new events;
* the same payloads twice write nothing, and parsing a bill twice gives one content hash;
* the rotation reads a few bills a sweep, in order, the recently moved ones first, and catches a
  change the search row does not show;
* a failed bill is retried at most RETRY_PER_RUN a run, fewest attempts first, and given up
  after MAX_ATTEMPTS; a bill that failed in the backfill still comes in silently;
* changed bills past BILLS_PER_RUN wait in the queue for the next run, even when the search
  page is unchanged by then.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.ga_legis import api, live
from kestrel_ingest.adapters.ga_legis import parse as p
from kestrel_ingest.adapters.ga_legis.parse import GA, SOURCE
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import save_cursor

from fast.ga_fake import FakeGeorgia, detail_ids, recorded
from fast.kit import assert_changes, assert_idempotent, assert_silent_backfill, count, run_events
from fast.test_k115_ga_db import HB_1409, MAY_13, april_2, cursor, eastern, in_session

LIBRARY = "20252026"
# The bills whose status moved on or after March 31, 2026 in the recorded rows: the rotation's
# first pool on April 2 and on May 13.
RECENT = [69550, 70850, 71630, 72487, 72694, 73462, 73732, 73888, 74167]


def run(
    conn: Any, store: LocalRawStore, fake: FakeGeorgia, now: datetime, rotate: int = 0
) -> RunResult:
    result = live.run_live(conn, fake, store, now=now, rotate=rotate)
    in_session(conn)
    assert result is not None
    return result


def backfill(conn: Any, store: LocalRawStore, fake: FakeGeorgia | None = None) -> RunResult:
    result = run(conn, store, fake or april_2(), eastern(4, 2, 21))
    assert_silent_backfill(conn, result)
    return result


def details(fake: FakeGeorgia) -> list[int]:
    prefix = api.detail_url(0)[:-1]
    return [int(u[len(prefix) :]) for u in fake.calls if u.startswith(prefix)]


def state(conn: Any) -> dict[str, Any]:
    return dict(cursor(conn)["state"][LIBRARY])


# --- the listing -----------------------------------------------------------------------------


def test_a_listing_with_no_change_fetches_no_bill_page(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    fake = april_2()
    result = run(conn, store, fake, eastern(4, 2, 21, 4))
    assert_idempotent(conn, result)
    assert details(fake) == []
    # Two search requests (the unchanged page and the site's 204) and the two vote lists. The
    # roll call that waits for SB 622 is read back from the raw store.
    assert fake.calls == [
        api.search_url(0),
        api.search_url(1),
        api.vote_list_url(api.HOUSE, 1033),
        api.vote_list_url(api.SENATE, 1033),
    ]
    assert result.counts["requests"] == 4
    assert result.counts["pages_unchanged"] == 1
    assert result.counts["vote_details_reused"] == 1 and result.counts["vote_details"] == 0
    assert result.counts["roll_calls_no_bill"] == 1


def test_a_changed_bill_is_fetched_alone_and_writes_its_new_events(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(5, 13, 9))
    assert_changes(conn, result, MAY_13)
    assert details(fake) == [HB_1409]
    assert result.counts["changed"] == 1 and result.counts["unchanged"] == 0
    assert state(conn)["queue"] == {}


def test_a_second_run_over_the_same_payloads_writes_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    value = cursor(conn)
    s = value["state"][LIBRARY]
    s["markers"], s["pages"], s["lists"], s["done"] = {}, {}, {}, []
    save_cursor(conn, SOURCE, GA, Cursor(value))
    conn.commit()
    events = count(conn, "select count(*) from core.bill_events")
    result = run(conn, store, april_2(), eastern(4, 2, 21, 4))
    assert_idempotent(conn, result)
    assert (result.counts["unchanged"], result.counts["changed"]) == (15, 0)
    assert result.counts["votes_written"] == 0
    assert count(conn, "select count(*) from core.bill_events") == events


def test_parsing_a_bill_twice_gives_one_content_hash() -> None:
    for lid in detail_ids():
        body = recorded(f"detail-{lid}")
        first = content_hash(normalize(p.parse_detail(body).snapshot))
        assert content_hash(normalize(p.parse_detail(body).snapshot)) == first, lid


# --- the rotation ----------------------------------------------------------------------------


def test_the_rotation_reads_a_few_bills_a_sweep_in_order(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    assert sorted(int(k) for k in state(conn)["recent"]) == RECENT
    seen = []
    for minute in (4, 8, 12):
        fake = april_2()
        result = run(conn, store, fake, eastern(4, 2, 21, minute), rotate=4)
        assert_idempotent(conn, result)
        assert result.counts["bills_rotated"] == 4
        seen.append(sorted(details(fake)))  # a run commits its bills in id order
    assert seen == [RECENT[:4], RECENT[4:8], sorted(RECENT[8:] + RECENT[:3])]  # wraps
    # A start between two sweeps reads no bill.
    fake = april_2()
    result = run(conn, store, fake, eastern(4, 2, 21, 14), rotate=4)
    assert result.counts["sweeps_skipped"] == 1 and details(fake) == []
    # Weeks later nothing moved recently: the rotation goes on after 71630 through every bill
    # of the session, and wraps.
    fake = april_2()
    result = run(conn, store, fake, eastern(6, 20, 9), rotate=4)
    assert state(conn)["recent"] == {}
    assert details(fake) == [72487, 72694, 73462, 73732]
    fake = april_2()
    run(conn, store, fake, eastern(6, 20, 9, 4), rotate=4)
    assert details(fake) == [69262, 69267, 73888, 74167]


def test_the_rotation_catches_a_change_the_row_does_not_show(
    conn: Any, store: LocalRawStore
) -> None:
    """SB 609 (73732) gains a version under the same status: its search row is the same, so
    only the rotation sees it, and it records the new version as live news."""
    early = april_2()
    newest = early.details[73732]["versions"]
    early.details[73732]["versions"] = sorted(newest, key=lambda v: v["versionNumber"])[:-1]
    backfill(conn, store, early)
    fake = april_2()
    result = run(conn, store, fake, eastern(4, 2, 21, 4), rotate=len(RECENT))
    assert result.status == "succeeded", result.errors
    assert result.counts["bills_rotated"] == len(RECENT)
    assert run_events(conn, result.run_id) == [("SB 609", "version.added")]
    assert result.counts["changed"] == 1


def test_the_default_rotation_follows_the_session(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "ROTATE_IN_SESSION", 2)
    backfill(conn, store)
    result = live.run_live(conn, april_2(), store, now=eastern(4, 2, 21, 4))
    assert result is not None and result.counts["bills_rotated"] == 2


# --- failures and the queue ------------------------------------------------------------------


def test_a_failed_bill_is_retried_under_its_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "RETRY_PER_RUN", 2)
    monkeypatch.setattr(live, "MAX_ATTEMPTS", 3)
    first = april_2()
    first.missing = {69281, 69282, 69283}
    result = run(conn, store, first, eastern(4, 2, 21))
    assert result.status == "partial" and run_events(conn, result.run_id) == []
    assert set(state(conn)["retry"]) == {"69281", "69282", "69283"}
    # The next run retries two, fewest attempts first, then by id; the third waits.
    fake = april_2()
    fake.missing = {69281, 69282, 69283}
    result = run(conn, store, fake, eastern(4, 2, 21, 4))
    assert details(fake) == [69281, 69282]
    assert result.counts["retries_waiting"] == 1
    retry = state(conn)["retry"]
    assert {k: e["attempts"] for k, e in retry.items()} == {"69281": 2, "69282": 2, "69283": 1}
    # Then the one that waited (fewest attempts), and 69281; 69281 reaches the cap and is
    # given up.
    fake = april_2()
    fake.missing = {69281, 69282, 69283}
    result = run(conn, store, fake, eastern(4, 2, 21, 8))
    assert details(fake) == [69281, 69283]
    assert {"ref": f"{LIBRARY}/69281", "error": "gave up"} in result.errors
    assert set(state(conn)["retry"]) == {"69282", "69283"}
    # The site answers again: both come in, silently, for they failed in the backfill.
    fake = april_2()
    result = run(conn, store, fake, eastern(4, 2, 21, 12))
    assert result.status == "succeeded", result.errors
    assert details(fake) == [69282, 69283]
    assert run_events(conn, result.run_id) == []
    assert state(conn)["retry"] == {}


def test_changed_bills_past_the_cap_wait_in_the_queue(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two bills change in one sweep with room for one a run. The search page is unchanged at
    the next sweep, and the queue still brings the second bill in."""
    monkeypatch.setattr(live, "BILLS_PER_RUN", 1)
    early = april_2()
    early.before(69550, 1, lambda row: row.update(status="Senate Sent to Governor"))
    backfill(conn, store, early)
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(5, 13, 9))
    assert result.status == "succeeded", result.errors
    assert details(fake) == [69550]
    assert result.counts["bills_queued"] == 1
    assert list(state(conn)["queue"]) == [str(HB_1409)]
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(5, 13, 9, 4))
    assert result.counts["pages_unchanged"] == 1
    assert details(fake) == [HB_1409]
    assert ("HB 1409", "bill.vetoed") in run_events(conn, result.run_id)
    assert state(conn)["queue"] == {}
