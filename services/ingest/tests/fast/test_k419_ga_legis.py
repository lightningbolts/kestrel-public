"""K-419: Georgia between sessions checks its vote lists at every idle start, sweeps the search
listing every half hour, and rotates through its bills once a day (decision 0477).

The site has no change list, conditional GET or hearing list the adapter reads, so the cheap
check is the token and the two vote lists. The server is `FakeGeorgia` (fast/ga_fake.py),
answering from responses recorded once (rule 14); its `calls` list every request but the token.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from kestrel_ingest.adapters.ga_legis import api, live
from kestrel_ingest.adapters.ga_legis.parse import GA
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult

from fast.ga_fake import FakeGeorgia, detail_ids
from fast.kit import assert_idempotent, assert_silent_backfill, count
from fast.test_k115_ga_db import HB_1409, april_2, eastern

VOTE_LISTS = [api.vote_list_url(api.HOUSE, 1033), api.vote_list_url(api.SENATE, 1033)]
WRITES = (
    "select (select count(*) from ingest.raw_objects) + (select count(*) from core.bill_actions)"
    " + (select count(*) from core.votes) + (select count(*) from core.bill_events)"
)


def ended(conn: Any) -> None:
    """The 2025-2026 session's dates, ending on April 6, 2026: from then on Georgia is between
    sessions."""
    conn.cursor().execute(
        "update core.sessions set start_date = '2025-01-13', end_date = '2026-04-06'"
        " where jurisdiction_id = %s and identifier = '2025_26'",
        (GA,),
    )
    conn.commit()


def run(conn: Any, store: LocalRawStore, fake: FakeGeorgia, now: datetime) -> RunResult:
    result = live.run_live(conn, fake, store, now=now)
    assert result is not None
    assert result.status == "succeeded", result.errors
    return result


def details(fake: FakeGeorgia) -> list[int]:
    prefix = api.detail_url(0)[:-1]
    return [int(u[len(prefix) :]) for u in fake.calls if u.startswith(prefix)]


def test_between_sessions_the_vote_lists_every_start_and_the_sweep_by_pace(
    conn: Any, store: LocalRawStore
) -> None:
    assert idle_every("ga-legis") == fast.IDLE
    assert_silent_backfill(conn, live.run_live(conn, april_2(), store, now=eastern(4, 2, 21)))
    ended(conn)

    # April 10, the day's first idle start: the search sweep and the day's rotation (its
    # whole pool: the session holds fewer bills than ROTATE_OUT_OF_SESSION).
    fake = april_2()
    result = run(conn, store, fake, eastern(4, 10, 9))
    assert_idempotent(conn, result)
    rotated = result.counts["bills_rotated"]
    assert 0 < rotated <= len(detail_ids()) < live.ROTATE_OUT_OF_SESSION
    assert len(details(fake)) == rotated
    assert api.search_url(0) in fake.calls

    # Within the idle pace, nothing is asked.
    fake = april_2()
    assert live.run_live(conn, fake, store, now=eastern(4, 10, 9, 3)) is None
    assert fake.calls == [] and fake.tokens == 0

    # Five minutes on, nothing changed: the cheap check only (the token and two vote lists),
    # and nothing written but the run log.
    writes = count(conn, WRITES)
    fake = april_2()
    result = run(conn, store, fake, eastern(4, 10, 9, 5))
    assert fake.calls == VOTE_LISTS and fake.tokens == 1
    assert result.counts["requests"] == 2 and result.counts["token_calls"] == 1
    assert result.counts["sweeps_skipped"] == 1 and result.counts["vote_lists_unchanged"] == 2
    assert count(conn, WRITES) == writes

    # The check shows a change: a new roll call on the Senate list is fetched alone. HB 1409's
    # new row waits for the next search sweep.
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(4, 10, 9, 10))
    assert api.vote_detail_url(26581) in fake.calls
    assert details(fake) == [] and api.search_url(0) not in fake.calls
    assert result.counts["votes_written"] >= 1

    # Half an hour after the last sweep: the search listing again, and only the bill whose row
    # changed is fetched; the day's rotation has run.
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(4, 10, 9, 30))
    assert details(fake) == [HB_1409]
    assert result.counts["bills_rotated"] == 0 and result.counts["changed"] == 1

    # The next Eastern day's first sweep rotates through the bills again.
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(4, 11, 9))
    assert result.counts["bills_rotated"] > 0
    assert_idempotent(conn, result)
