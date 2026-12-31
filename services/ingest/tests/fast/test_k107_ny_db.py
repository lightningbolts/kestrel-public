"""K-107 New York fast adapter against a scratch database (decision 0207).

The Assembly pages are recorded (rule 14); the Open Legislation payloads are hand-written to the
documented shapes (see the fixtures' README). No test calls a live source: `ReplayHttp` fails
on any URL it was not given.

Checked here: a first run is a silent backfill; a quiet feed fetches no bill; the same payloads
twice write nothing; a before-and-after pair writes exactly the expected events; the update
feed's other sessions are skipped; every stored roll call's casts add up; no stored URL holds
the key; a committee Open States already stored is reused, not stored twice.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate.live import OVERLAP, ensure_ny, local_now, run_live
from kestrel_ingest.adapters.ny_nysenate.parse import NY
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from wa_wslws.conftest import HOST

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ny_nysenate"
SHAPE = FIXTURES / "shape"
KEY = "test-key"
T0 = datetime(2025, 3, 4, 14, 0, tzinfo=UTC)  # 9 AM in Albany
T1 = T0 + timedelta(minutes=10)
T2 = T1 + timedelta(minutes=2)


def api(name: str) -> Recorded:
    return Recorded((SHAPE / name).read_bytes())


def routes(s1234: str = "before", feed: dict[str, Recorded] | None = None) -> ReplayHttp:
    """Every URL as the KeyedClient sends it, with the key."""
    plain = {
        endpoints.listing(2025, 1): api("listing-2025-1.json"),
        endpoints.listing(2025, 3): api("listing-2025-3.json"),
        endpoints.bill(2025, "A500"): api("bill-2025-A500.json"),
        endpoints.bill(2025, "A3005"): api("bill-2025-A3005.json"),
        endpoints.bill(2025, "S1234"): api(f"bill-2025-S1234-{s1234}.json"),
    }
    keyed = {endpoints.keyed(u, KEY): r for u, r in {**plain, **(feed or {})}.items()}
    keyed[endpoints.assembly_votes(2025, "A3005")] = Recorded(
        (FIXTURES / "assembly-2025-A3005.html").read_bytes(), "text/html"
    )
    return ReplayHttp(keyed)


def feed(since: datetime, now: datetime, name: str) -> dict[str, Recorded]:
    return {endpoints.updates(local_now(since) - OVERLAP, local_now(now)): api(name)}


def in_session(conn: Any) -> None:
    """New York's 2025-2026 session, dated as Open States dates it, so every start runs."""
    ensure_ny(conn, 2025)
    conn.cursor().execute(
        "update core.sessions set start_date = '2025-01-08', end_date = '2026-12-31'"
        " where jurisdiction_id = %s and identifier = '2025-2026'",
        (NY,),
    )
    conn.commit()


def run(conn: Any, store: LocalRawStore, http: ReplayHttp, now: datetime) -> RunResult | None:
    """One start with no sweep (K-282's sweep has its own tests), so a run reads the feed only."""
    return run_live(conn, http, store, key=KEY, now=now, sweep=0)


def backfilled(conn: Any, store: LocalRawStore) -> RunResult | None:
    in_session(conn)
    return run(conn, store, routes(), T0)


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


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore, scratch_db: str) -> None:
    result = backfilled(conn, store)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 3
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NY) == 3
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s",
            NY,
        )
        == 3
    )  # A3005's Assembly votes
    # Rule 5: no event, so no delivery.
    assert deliveries(scratch_db) == 0


def test_no_stored_url_holds_the_key(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    assert count(conn, "select count(*) from ingest.raw_objects where source = 'ny-nysenate'") > 0
    assert count(conn, "select count(*) from ingest.raw_objects where url like %s", f"%{KEY}%") == 0
    assert count(conn, "select count(*) from core.bill_versions where url like %s", "%key=%") == 0


def test_a_quiet_feed_fetches_no_bill(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    before = count(conn, "select count(*) from ingest.raw_objects")
    quiet = feed(T0, T1, "updates-quiet.json")
    url, page = next(iter(quiet.items()))
    http = routes(
        feed={
            url: Recorded(
                page.body.replace(b'"toDateTime": ""', b'"toDateTime": "2025-03-04T10:00:00"')
            )
        }
    )
    result = run(conn, store, http, T1)
    assert count(conn, "select count(*) from ingest.raw_objects") == before
    assert_idempotent(conn, result)
    assert result is not None and result.counts["requests"] == 1 and result.counts["bills"] == 0


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    http = routes(feed=feed(T0, T1, "updates-s1234.json"))
    result = run(conn, store, http, T1)
    assert_idempotent(conn, result)
    assert result is not None
    assert result.counts["bills_changed"] == 2  # S1234 and A3005; S100 of 2023 is skipped
    assert result.counts["updates_other_sessions"] == 1
    # The same bytes as the committed rows, under the same code: neither stored nor committed
    # (K-282). tests/fast/test_k282_ny_nysenate_incremental.py runs them through the committer.
    assert result.counts["bills_same"] == 2 and result.counts["fetched"] == 0


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    backfilled(conn, store)
    http = routes("after", feed(T0, T1, "updates-s1234.json"))
    result = run(conn, store, http, T1)
    assert_changes(
        conn,
        result,
        [("S 1234", "action.added"), ("S 1234", "stage.changed"), ("S 1234", "vote.recorded")],
    )
    # The next start reads the same updates inside the overlap and skips them by digest.
    again = run(conn, store, routes("after", feed(T1, T2, "updates-s1234.json")), T2)
    assert_idempotent(conn, again)
    assert again is not None and again.counts["bills"] == 0


def test_every_stored_roll_call_adds_up(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    run(conn, store, routes("after", feed(T0, T1, "updates-s1234.json")), T1)
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, v.reported_counts, v.counts_match,"
        " (select jsonb_object_agg(position, n) from (select position, count(*) n"
        "  from core.vote_casts c where c.vote_id = v.id group by position) t)"
        " from core.votes v join core.bills b on b.id = v.bill_id where b.jurisdiction_id = %s",
        (NY,),
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == 4
    for key, reported, match, casts in rows:
        assert match is True, key
        assert {k: casts.get(k, 0) for k in reported} == reported, key


def test_a_committee_open_states_stored_is_reused(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    conn.cursor().execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, kind, classification,"
        " source_key) values (%s, 'ny-lower', 'Ways and Means', 'fiscal', 'committee',"
        " 'ocd-organization/ny-ways-and-means')",
        (NY,),
    )
    conn.commit()
    run(conn, store, routes(), T0)
    names = count(
        conn,
        "select count(*) from core.committees where jurisdiction_id = %s"
        " and lower(name) = 'ways and means'",
        NY,
    )
    assert names == 1
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.committees c on c.id = v.committee_id"
            " where c.source_key = 'ocd-organization/ny-ways-and-means'",
        )
        == 1
    )


def test_a_failed_bill_is_retried_at_the_next_start(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    http = routes("after", feed(T0, T1, "updates-s1234.json"))
    del http.routes[endpoints.keyed(endpoints.bill(2025, "S1234"), KEY)]
    first = run(conn, store, http, T1)
    assert first is not None and first.status == "partial"
    assert [e["ref"] for e in first.errors] == ["2025/S1234"]
    retry = run(conn, store, routes("after", feed(T1, T2, "updates-quiet.json")), T2)
    assert_changes(
        conn,
        retry,
        [("S 1234", "action.added"), ("S 1234", "stage.changed"), ("S 1234", "vote.recorded")],
    )


def test_a_page_whose_only_change_is_its_window_is_not_stored_again(
    conn: Any, store: LocalRawStore
) -> None:
    # K-900 (decision 0803): the feed names its own window, so every poll's bytes differed and
    # every poll stored a raw object. The comparison hash leaves the window out.
    backfilled(conn, store)
    run(conn, store, routes(feed=feed(T0, T1, "updates-s1234.json")), T1)
    stored = count(conn, "select count(*) from ingest.raw_objects")
    url, page = next(iter(feed(T1, T2, "updates-s1234.json").items()))
    moved = page.body.replace(b'"fromDateTime": ""', b'"fromDateTime": "2025-03-04T10:05:00"')
    moved = moved.replace(b'"toDateTime": ""', b'"toDateTime": "2025-03-04T10:12:00"')
    assert moved != page.body
    result = run(conn, store, routes(feed={url: Recorded(moved)}), T2)
    assert result is not None and result.counts["feed_same"] == 1
    assert count(conn, "select count(*) from ingest.raw_objects") == stored
