"""K-07 live runners against a scratch database, from recorded fixtures only (AGENTS.md
section 6): idempotency, change detection, backfill silence, and vote sums.

Each test gets a scratch database copied from the migrated one (KESTREL_DB_NAME) and connects
as kestrel_normalizer, the only writer of core (rule 2). The HTTP clients below answer from
tests/fixtures/k07; no test calls a live source (rule 14).
"""

from __future__ import annotations

import gzip
import os
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.congress import live as congress_live
from kestrel_ingest.congress.legislators import import_legislators
from kestrel_ingest.congress.live import (
    BILLSTATUS_ADAPTER,
    FEED_URL,
    VOTES_ADAPTER,
    BillstatusAdapter,
    run_billstatus,
    run_votes,
)
from kestrel_ingest.congress.votes import TZ, house_url, senate_menu_url, senate_url
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, save_cursor, start_run

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures"
K07 = FIXTURES / "k07"
TODAY = date(2026, 11, 20)
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
US = "ocd-jurisdiction/country:us/government"
BULK = "https://www.govinfo.gov/bulkdata/BILLSTATUS/119/"


def admin_sql(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def billstatus_file(name: str) -> bytes:
    path = K07 / "billstatus" / name
    if path.exists():
        return path.read_bytes()
    return gzip.decompress((K07 / "billstatus" / (name + ".gz")).read_bytes())


def bill_url(name: str) -> str:
    kind = "s" if name.startswith("BILLSTATUS-119s") else "hr"
    return f"{BULK}{kind}/{name}"


class Fixtures:
    """Answers GETs from recorded payloads; anything else is `missing`."""

    def __init__(self, routes: dict[str, bytes], missing: tuple[int, bytes] = (404, b"")) -> None:
        self.routes = routes
        self.missing = missing
        self.calls: list[str] = []

    def get(self, url: str) -> Response:
        self.calls.append(url)
        if url in self.routes:
            return Response(url, 200, "application/xml", self.routes[url])
        return Response(url, self.missing[0], "text/html", self.missing[1])


def govinfo(feed: str, **override: str) -> Fixtures:
    """The feed plus every BILLSTATUS fixture, at their govinfo URLs."""
    routes = {FEED_URL: (K07 / "billstatus" / feed).read_bytes()}
    for path in (K07 / "billstatus").glob("BILLSTATUS-119*.xml*"):
        name = path.name.removesuffix(".gz")
        if ".before." not in name:
            routes[bill_url(name)] = billstatus_file(name)
    for name, fixture in override.items():
        routes[bill_url(name)] = billstatus_file(fixture)
    return Fixtures(routes)


def house_clerk(*rolls: int) -> Fixtures:
    routes = {house_url(2026, n): (K07 / "house" / f"roll{n:03d}.xml").read_bytes() for n in rolls}
    return Fixtures(routes, missing=(200, (K07 / "house" / "not-posted.xml").read_bytes()))


def senate_lis(*numbers: int) -> Fixtures:
    routes = {senate_menu_url(119, 2): (K07 / "senate" / "vote_menu_119_2.xml").read_bytes()}
    for n in numbers:
        routes[senate_url(119, 2, n)] = (K07 / "senate" / f"vote_119_2_{n:05d}.xml").read_bytes()
    return Fixtures(routes)


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(rows(conn, sql, *args)[0][0])


def events(conn: Any, run_id: int) -> list[tuple[str, str]]:
    return sorted(
        (f"{b} {n}", t)
        for b, n, t in rows(
            conn,
            "select b.bill_type, b.base_number, k.type from core.bill_events e"
            " join core.event_keys k on k.id = e.event_id join core.bills b on b.id = e.bill_id"
            " where e.run_id = %s",
            run_id,
        )
    )


def seed_bills(conn: Any, store: LocalRawStore, *names: str) -> None:
    """Store bills as the K-04 BILLSTATUS backfill would: same adapter, raw source, and
    committer, in a backfill run (no events)."""
    from kestrel_ingest.backfill.seed import ensure_congress

    ensure_congress(conn, 119)
    conn.commit()
    adapter = BillstatusAdapter(govinfo("feed-a.xml"), {}, today=TODAY)
    run_id = start_run(conn, BILLSTATUS_ADAPTER, US, "backfill")
    refs = [adapter_ref(adapter, n) for n in names]
    result = run_refs(conn, adapter, store, run_id, "backfill", refs, timezone=TZ)
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == []


def adapter_ref(adapter: BillstatusAdapter, name: str) -> Any:
    from kestrel_ingest.pipeline.adapter import RawRef

    url = bill_url(name)
    return RawRef(adapter.name, url, {"url": url})


def seed_people(conn: Any, tmp: Path) -> None:
    store = DirStore(tmp / "people")
    run = Run(conn, "congress-legislators", "backfill", commit_every=None)
    raws = [
        record_raw(
            conn,
            store,
            run.id,
            "congress-legislators",
            f"https://unitedstates.github.io/congress-legislators/{p.name}",
            p.read_bytes(),
        )
        for p in sorted((FIXTURES / "k04" / "legislators").glob("*.yaml"))
    ]
    import_legislators(conn, run, raws, today=TODAY)
    run.finish()
    conn.commit()
    assert run.errors == []


# --- BILLSTATUS --------------------------------------------------------------------------------


def test_feed_change_writes_the_expected_events(conn: Any, store: LocalRawStore) -> None:
    first = run_billstatus(
        conn,
        govinfo("feed-a.xml", **{"BILLSTATUS-119hr9613.xml": "BILLSTATUS-119hr9613.before.xml"}),
        store,
        today=TODAY,
    )
    assert first.status == "succeeded", first.errors
    assert first.counts["bills"] == 3
    client = govinfo("feed-b.xml")
    second = run_billstatus(conn, client, store, today=TODAY)
    assert second.status == "succeeded", second.errors
    # Only the batches after the cursor: hr9613 again, then the three new bills.
    assert sorted(u.rsplit("-", 1)[1] for u in client.calls[1:]) == [
        "119hr11005.xml",
        "119hr4261.xml",
        "119hr9613.xml",
        "119hr9624.xml",
    ]
    changed = [e for e in events(conn, second.run_id) if e[0] == "HR 9613"]
    assert changed == [("HR 9613", "action.added"), ("HR 9613", "stage.changed")]
    stage = rows(conn, "select stage from core.bills where bill_type = 'HR' and base_number = 9613")
    assert stage == [("in_second_chamber",)]


def test_same_payloads_twice_write_nothing_new(conn: Any, store: LocalRawStore) -> None:
    first = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    assert first.status == "succeeded", first.errors
    assert first.counts["bills"] == 6
    changed_at = rows(conn, "select id, changed_at from core.bills order by id")
    # A run from the same cursor finds nothing; a run from no cursor refetches all six.
    again = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    assert again.counts["bills"] == 0
    save_cursor(conn, BILLSTATUS_ADAPTER, US, Cursor())
    conn.commit()
    replay = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    assert replay.counts["bills"] == 6
    assert replay.counts["unchanged"] == 6
    assert events(conn, replay.run_id) == []
    assert rows(conn, "select id, changed_at from core.bills order by id") == changed_at


def test_raw_payloads_are_stored_before_parsing(conn: Any, store: LocalRawStore) -> None:
    result = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    stored = rows(
        conn,
        "select source, url from ingest.raw_objects where run_id = %s order by id",
        result.run_id,
    )
    assert stored[0] == (BILLSTATUS_ADAPTER, FEED_URL)
    assert len(stored) == 4
    assert {s for s, _ in stored} == {BILLSTATUS_ADAPTER}
    assert (
        count(
            conn,
            "select count(*) from core.bills b join ingest.raw_objects r on r.id = b.raw_object_id"
            " where r.source = %s",
            BILLSTATUS_ADAPTER,
        )
        == 3
    )


def test_a_failed_bill_is_retried_and_the_cursor_moves(conn: Any, store: LocalRawStore) -> None:
    client = govinfo("feed-a.xml")
    broken = bill_url("BILLSTATUS-119s650.xml")
    del client.routes[broken]
    result = run_billstatus(conn, client, store, today=TODAY)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == [broken]
    cursor = rows(
        conn,
        "select cursor from ingest.cursors where adapter = %s and jurisdiction_id = %s",
        BILLSTATUS_ADAPTER,
        US,
    )[0][0]
    assert cursor["through"] == "BILLSTATUS-2026-11-17T00:16:02Z"
    assert cursor["retry"] == {broken: 1}
    fixed = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert fixed.status == "succeeded" and fixed.counts["bills"] == 1


def test_the_first_run_without_a_backfill_is_silent(conn: Any, store: LocalRawStore) -> None:
    # No cursor and no K-04 backfill: the feed's history loads as a backfill, with no events.
    first = run_billstatus(
        conn,
        govinfo("feed-a.xml", **{"BILLSTATUS-119hr9613.xml": "BILLSTATUS-119hr9613.before.xml"}),
        store,
        today=TODAY,
    )
    assert first.status == "succeeded", first.errors
    assert rows(conn, "select kind from ingest.runs where id = %s", first.run_id) == [("backfill",)]
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills") == 3
    # The next run has a cursor and is live: a change to a bill it loaded is news.
    second = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    assert rows(conn, "select kind from ingest.runs where id = %s", second.run_id) == [("live",)]
    assert events(conn, second.run_id) != []


def test_the_first_run_after_a_backfill_is_live(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, store, "BILLSTATUS-119hr9613.xml")
    result = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert result.status == "succeeded", result.errors
    assert rows(conn, "select kind from ingest.runs where id = %s", result.run_id) == [("live",)]


def test_a_k04_backfill_with_no_jurisdiction_counts(conn: Any, store: LocalRawStore) -> None:
    # The K-04 command (backfill.__main__ billstatus) logs its run with no jurisdiction.
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values (%s, null, 'backfill', 'succeeded', 'test')",
        (BILLSTATUS_ADAPTER,),
    )
    conn.commit()
    result = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert rows(conn, "select kind from ingest.runs where id = %s", result.run_id) == [("live",)]


def test_a_bill_that_failed_in_the_first_run_stays_silent(conn: Any, store: LocalRawStore) -> None:
    client = govinfo("feed-a.xml")
    broken = bill_url("BILLSTATUS-119s650.xml")
    del client.routes[broken]
    first = run_billstatus(conn, client, store, today=TODAY)
    assert first.status == "partial"
    cursor = rows(conn, "select cursor from ingest.cursors where adapter = %s", BILLSTATUS_ADAPTER)
    assert cursor[0][0]["quiet"] == [broken]
    retried = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert retried.status == "succeeded", retried.errors
    assert retried.counts["bills"] == 1
    assert events(conn, retried.run_id) == []
    cursor = rows(conn, "select cursor from ingest.cursors where adapter = %s", BILLSTATUS_ADAPTER)
    assert cursor[0][0].get("quiet", []) == []


def k04_backfill_finished(conn: Any) -> None:
    """Log a finished K-04 bulk backfill run, as `backfill billstatus` does: no jurisdiction."""
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version,"
        " finished_at) values (%s, null, 'backfill', 'succeeded', 'test', clock_timestamp())",
        (BILLSTATUS_ADAPTER,),
    )
    conn.commit()


def test_a_live_run_before_the_k04_backfill_loads_new_bills_silently(
    conn: Any, store: LocalRawStore
) -> None:
    # Decision 0051, as on production: a live run with a cursor and no K-04 backfill finished
    # (run 2 left a cursor, run 96 was live). Every bill core does not hold yet is history.
    save_cursor(conn, BILLSTATUS_ADAPTER, US, Cursor({"retry": {}}))
    conn.commit()
    result = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert result.status == "succeeded", result.errors
    assert rows(conn, "select kind from ingest.runs where id = %s", result.run_id) == [("live",)]
    assert count(conn, "select count(*) from core.bills") == 3
    assert events(conn, result.run_id) == []
    assert count(conn, "select count(*) from ingest.jobs where kind = 'match_event'") == 0
    assert result.counts["new_bills_silent"] == 3


def test_before_the_k04_backfill_a_change_to_a_stored_bill_is_news(
    conn: Any, store: LocalRawStore
) -> None:
    # The first run loads the feed silently; the second finds HR 9613 changed (news) and three
    # bills core has never held (history: silent), all before any K-04 backfill.
    run_billstatus(
        conn,
        govinfo("feed-a.xml", **{"BILLSTATUS-119hr9613.xml": "BILLSTATUS-119hr9613.before.xml"}),
        store,
        today=TODAY,
    )
    second = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    assert second.status == "succeeded", second.errors
    assert events(conn, second.run_id) == [
        ("HR 9613", "action.added"),
        ("HR 9613", "stage.changed"),
    ]
    assert second.counts["new_bills_silent"] == 3
    assert count(conn, "select count(*) from core.bills") == 6


def test_after_the_k04_backfill_a_new_bill_is_news(conn: Any, store: LocalRawStore) -> None:
    # Once the bulk backfill has loaded the Congress, a bill core does not hold is a new bill.
    k04_backfill_finished(conn)
    save_cursor(conn, BILLSTATUS_ADAPTER, US, Cursor({"retry": {}}))
    conn.commit()
    result = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert result.status == "succeeded", result.errors
    introduced = [e for e in events(conn, result.run_id) if e[1] == "bill.introduced"]
    assert len(introduced) == 3
    assert "new_bills_silent" not in result.counts


HISTORY_SQL = (
    Path(__file__).parents[3] / "packages/schema/alembic/versions/0005_congress_history_alerts.sql"
)


def apply_history_migration(conn: Any) -> None:
    """Run the 0005 data migration's SQL on the test database, as the migration owner would."""
    (name,) = rows(conn, "select current_database()")[0]
    admin = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    try:
        admin.cursor().execute(HISTORY_SQL.read_text(encoding="utf-8"))
        admin.commit()
    finally:
        admin.close()


def match_jobs(conn: Any, run_id: int) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select j.status, j.last_error is not null from ingest.jobs j"
        " join core.bill_events e on e.event_id = (j.payload->>'event_id')::bigint"
        " where j.kind = 'match_event' and e.run_id = %s",
        run_id,
    )


def match_jobs_by_bill(conn: Any, run_id: int) -> dict[str, set[tuple[Any, ...]]]:
    out: dict[str, set[tuple[Any, ...]]] = {}
    for bill, status, why in rows(
        conn,
        "select b.bill_type || ' ' || b.base_number, j.status, j.last_error is not null"
        " from ingest.jobs j"
        " join core.bill_events e on e.event_id = (j.payload->>'event_id')::bigint"
        " join core.bills b on b.id = e.bill_id"
        " where j.kind = 'match_event' and e.run_id = %s",
        run_id,
    ):
        out.setdefault(bill, set()).add((status, why))
    return out


def test_the_history_migration_closes_only_history_before_the_backfill(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first run loads the feed silently. Then a live run on the old code, as run 96 was on
    # production: no K-04 backfill finished, and every new bill's history recorded as events.
    run_billstatus(
        conn,
        govinfo("feed-a.xml", **{"BILLSTATUS-119hr9613.xml": "BILLSTATUS-119hr9613.before.xml"}),
        store,
        today=TODAY,
    )
    monkeypatch.setattr(congress_live, "_bulk_loaded", lambda _conn: True)
    old = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    monkeypatch.undo()
    jobs = match_jobs_by_bill(conn, old.run_id)
    assert len(jobs) == 4 and all(v == {("pending", False)} for v in jobs.values())
    apply_history_migration(conn)
    jobs = match_jobs_by_bill(conn, old.run_id)
    # HR 9613 was already held, so its new action and stage are news and stay pending (Devin
    # review on #63). The three bills the run introduced are history, closed with a reason.
    assert jobs.pop("HR 9613") == {("pending", False)}
    assert len(jobs) == 3 and all(v == {("done", True)} for v in jobs.values())


def test_the_history_migration_leaves_runs_after_the_backfill(
    conn: Any, store: LocalRawStore
) -> None:
    k04_backfill_finished(conn)
    save_cursor(conn, BILLSTATUS_ADAPTER, US, Cursor({"retry": {}}))
    conn.commit()
    after = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert len([e for e in events(conn, after.run_id) if e[1] == "bill.introduced"]) == 3
    apply_history_migration(conn)
    assert set(match_jobs(conn, after.run_id)) == {("pending", False)}


def test_a_bill_written_silently_still_gets_its_text_queued(
    conn: Any, store: LocalRawStore
) -> None:
    # Decision 0051: a live run before the K-04 backfill writes new bills with no events, but
    # their versions still need text, queued behind live work (Devin review on #63).
    save_cursor(conn, BILLSTATUS_ADAPTER, US, Cursor({"retry": {}}))
    conn.commit()
    result = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert result.counts["new_bills_silent"] == 3
    versions = count(conn, "select count(*) from core.bill_versions where removed_at is null")
    assert versions > 0
    # At the bill's backlog tier, 6 to 8 (decision 0312).
    [(n, low, high)] = rows(
        conn,
        "select count(*), min(priority), max(priority) from ingest.jobs where kind = 'fetch_text'",
    )
    assert n == versions and 6 <= low <= high <= 8


# --- Roll call votes ---------------------------------------------------------------------------


def votes_cursor(conn: Any, house_last: int, senate_last: int) -> None:
    save_cursor(
        conn,
        VOTES_ADAPTER,
        US,
        Cursor(
            {
                "house": {"year": 2026, "last": house_last},
                "senate": {"congress": 119, "session": 2, "last": senate_last},
                "retry": {},
            }
        ),
    )
    conn.commit()


def no_sleep(_: float) -> None:
    return None


def test_live_votes_attach_to_bills_and_record_events(
    conn: Any, store: LocalRawStore, tmp_path: Path
) -> None:
    seed_people(conn, tmp_path)
    seed_bills(conn, store, "BILLSTATUS-119hr4464.xml", "BILLSTATUS-119hr2347.xml")
    votes_cursor(conn, 325, 266)
    house, senate = house_clerk(326, 327), senate_lis(267, 268, 269, 270, 271, 272)
    result = run_votes(conn, house, senate, store, today=TODAY, sleep=no_sleep)
    assert result.status == "succeeded", result.errors
    assert house.calls == [house_url(2026, n) for n in (326, 327, 328)]
    assert events(conn, result.run_id) == [
        ("HR 2347", "vote.recorded"),
        ("HR 2347", "vote.recorded"),
        ("HR 2347", "vote.recorded"),
        ("HR 4464", "vote.recorded"),
    ]
    # Two votes wait for bills not stored yet; two Senate nominations are on no bill.
    assert result.counts["votes_waiting_for_bill"] == 2
    assert count(conn, "select count(*) from core.votes where bill_id is null") == 2
    assert count(conn, "select count(*) from core.votes where not counts_match") == 0
    # Vote sums: casts by position equal the reported counts for every stored roll call.
    for key, reported, casts in rows(
        conn,
        "select v.source_key, v.reported_counts, count(c.*) from core.votes v"
        " join core.vote_casts c on c.vote_id = v.id group by v.id",
    ):
        assert sum(reported.values()) == casts, key
    # Casts match people: House members by bioguide, Murray and Cantwell by state and name.
    matched = rows(
        conn,
        "select v.source_key, p.bioguide_id, c.position from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id join core.people p on p.id = c.person_id"
        " where v.source_key in ('us-house-119-2-327', 'us-senate-119-2-270') order by 1, 2",
    )
    assert matched == [
        ("us-house-119-2-327", "B001323", "aye"),
        ("us-house-119-2-327", "J000298", "aye"),
        ("us-senate-119-2-270", "C000127", "nay"),
        ("us-senate-119-2-270", "M001111", "nay"),
    ]
    stored = rows(
        conn,
        "select r.source, count(*) from core.votes v"
        " join ingest.raw_objects r on r.id = v.raw_object_id group by 1 order by 1",
    )
    assert stored == [("house-clerk", 1), ("senate-lis", 5)]

    # The next run reads the two waiting votes again and nothing else is new.
    again = run_votes(conn, house, senate, store, today=TODAY, sleep=no_sleep)
    assert again.status == "succeeded", again.errors
    assert events(conn, again.run_id) == []
    assert again.counts["votes_waiting_for_bill"] == 2

    # After PENDING_DAYS a vote is stored on no bill, and the run says so.
    late = run_votes(conn, house, senate, store, today=TODAY + timedelta(days=3), sleep=no_sleep)
    assert late.status == "partial"
    assert sorted(e["ref"] for e in late.errors) == ["house/2026/326", "senate/119/2/269"]
    assert count(conn, "select count(*) from core.votes where bill_id is null") == 4
    cursor = rows(conn, "select cursor from ingest.cursors where adapter = %s", VOTES_ADAPTER)
    assert cursor[0][0]["retry"] == {}


def test_a_waiting_vote_attaches_when_its_bill_arrives(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, store, "BILLSTATUS-119hr4464.xml")
    votes_cursor(conn, 326, 269)
    senate = senate_lis(270, 271, 272)
    first = run_votes(conn, house_clerk(327), senate, store, today=TODAY, sleep=no_sleep)
    assert first.counts["votes_waiting_for_bill"] == 1  # 270, on H.R. 2347
    seed_bills(conn, store, "BILLSTATUS-119hr2347.xml")
    second = run_votes(conn, house_clerk(), senate, store, today=TODAY, sleep=no_sleep)
    assert events(conn, second.run_id) == [("HR 2347", "vote.recorded")]


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, store, "BILLSTATUS-119hr4464.xml", "BILLSTATUS-119hr2347.xml")
    result = run_votes(
        conn,
        house_clerk(1),
        senate_lis(267, 268, 269, 270, 271, 272),
        store,
        today=TODAY,
        sleep=no_sleep,
    )
    assert result.status == "succeeded", result.errors
    assert rows(conn, "select kind from ingest.runs where id = %s", result.run_id) == [
        ("backfill",)
    ]
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.votes") == 6  # 269 waits for its bill
    cursor = rows(conn, "select cursor from ingest.cursors where adapter = %s", VOTES_ADAPTER)
    position = cursor[0][0]
    assert position["house"] == {"year": 2026, "last": 1}
    assert position["senate"] == {"congress": 119, "session": 2, "last": 272}
    assert position["retry"]["senate/119/2/269"]["backfill"] is True


def test_same_vote_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, store, "BILLSTATUS-119hr4464.xml")
    votes_cursor(conn, 326, 272)
    first = run_votes(conn, house_clerk(327), senate_lis(), store, today=TODAY, sleep=no_sleep)
    assert first.counts["votes_written"] == 1
    votes_cursor(conn, 326, 272)
    second = run_votes(conn, house_clerk(327), senate_lis(), store, today=TODAY, sleep=no_sleep)
    assert second.counts["votes_written"] == 0
    assert events(conn, second.run_id) == []


def test_senate_menu_refused_keeps_the_cursor(conn: Any, store: LocalRawStore) -> None:
    votes_cursor(conn, 327, 266)
    refused = Fixtures({}, missing=(403, b"Access Denied"))
    waits: list[float] = []
    result = run_votes(conn, house_clerk(), refused, store, today=TODAY, sleep=waits.append)
    assert result.status == "partial"
    assert waits == [5.0, 10.0]
    position = rows(conn, "select cursor from ingest.cursors where adapter = %s", VOTES_ADAPTER)
    assert position[0][0]["senate"]["last"] == 266


def test_a_listed_senate_vote_not_posted_yet_waits(conn: Any, store: LocalRawStore) -> None:
    votes_cursor(conn, 327, 270)
    senate = senate_lis(272)
    senate.routes[senate_url(119, 2, 271)] = (K07 / "senate" / "not-posted.html").read_bytes()
    result = run_votes(conn, house_clerk(), senate, store, today=TODAY, sleep=no_sleep)
    assert result.status == "succeeded", result.errors
    assert senate.calls[-1] == senate_url(119, 2, 271)  # stops there; 272 waits too
    position = rows(conn, "select cursor from ingest.cursors where adapter = %s", VOTES_ADAPTER)
    assert position[0][0]["senate"]["last"] == 270
    assert position[0][0]["retry"] == {}


# --- K-290: waiting votes are read back, an unchanged feed is not stored (decision 0368) ---------


def run_objects(conn: Any, run_id: int) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def test_k290_a_waiting_vote_is_read_back_not_fetched(
    conn: Any, store: LocalRawStore, tmp_path: Path
) -> None:
    """Two posted roll calls wait for bills not stored yet. Before K-290 every later run
    fetched and stored both again (the runner starts every 30 minutes, for up to 3 days); now
    they are read back from the raw store. A copy the store lost is fetched again."""
    seed_people(conn, tmp_path)
    seed_bills(conn, store, "BILLSTATUS-119hr4464.xml", "BILLSTATUS-119hr2347.xml")
    votes_cursor(conn, 325, 266)
    house, senate = house_clerk(326, 327), senate_lis(267, 268, 269, 270, 271, 272)
    run_votes(conn, house, senate, store, today=TODAY, sleep=no_sleep)
    house.calls.clear()
    senate.calls.clear()
    again = run_votes(conn, house, senate, store, today=TODAY, sleep=no_sleep)
    assert again.counts["votes_waiting_for_bill"] == 2
    assert again.counts["votes_read_back"] == 2
    assert house_url(2026, 326) not in house.calls
    assert (len(house.calls) + len(senate.calls), run_objects(conn, again.run_id)) == (
        2,
        2,
    )  # (4, 4) before K-290
    # The raw store lost them: they are fetched (and stored) again.
    empty = LocalRawStore(tmp_path / "empty")
    house.calls.clear()
    lost = run_votes(conn, house, senate, empty, today=TODAY, sleep=no_sleep)
    assert lost.counts["votes_waiting_for_bill"] == 2 and "votes_read_back" not in lost.counts
    assert house_url(2026, 326) in house.calls


def test_k290_an_unchanged_feed_is_not_stored_again(conn: Any, store: LocalRawStore) -> None:
    run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    again = run_billstatus(conn, govinfo("feed-b.xml"), store, today=TODAY)
    assert run_objects(conn, again.run_id) == 0  # 1 before K-290: the feed
    changed = run_billstatus(conn, govinfo("feed-a.xml"), store, today=TODAY)
    assert run_objects(conn, changed.run_id) >= 1
