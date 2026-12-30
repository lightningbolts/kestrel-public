"""Pipeline tests on the recorded Washington payloads (AGENTS.md section 6): idempotency,
change detection, backfill silence, and the K-05 replay check."""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any

from kestrel_ingest.adapters.wa_wslws.adapter import WashingtonAdapter
from kestrel_ingest.adapters.wa_wslws.parse import TZ, parse_bill
from kestrel_ingest.adapters.wa_wslws.replay import (
    BIENNIUM,
    FixtureClient,
    ReplayAdapter,
    existed_before_session,
    replay_session,
    single_load,
)
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.normalize import action_hash, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import RunResult, run_adapter, run_refs
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run
from kestrel_ingest.snapshot import BillSnapshot

from scripts.testing import scratch_db as scratch_dbs

from .conftest import DB, FIXTURES, admin_sql, connect


def _run(
    conn: Any, adapter: ReplayAdapter, store: LocalRawStore, kind: RunKind, numbers: list[int]
) -> RunResult:
    run_id = start_run(conn, adapter.name, WA, kind)
    result = run_refs(
        conn, adapter, store, run_id, kind, [adapter.ref(n) for n in numbers], timezone=TZ
    )
    finish_run(
        conn,
        run_id,
        "partial" if result.errors else "succeeded",
        dict(result.counts),
        result.errors,
    )
    assert result.errors == []
    return result


def _events(conn: Any, run_id: int | None = None) -> list[tuple[str, str, str, str | None]]:
    """(bill identifier, type, dedupe key, occurred_on) for every stored event."""
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, k.type, k.dedupe_key, e.occurred_on::text"
        " from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " join core.bills b on b.id = e.bill_id"
        + (" where e.run_id = %s" if run_id is not None else "")
        + " order by 1, 2, 3",
        (run_id,) if run_id is not None else (),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def _count(conn: Any, sql: str) -> int:
    cur = conn.cursor()
    cur.execute(sql)
    n = int(cur.fetchone()[0])
    conn.commit()
    return n


def test_same_payload_twice_writes_nothing_new(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")
    adapter = ReplayAdapter(FixtureClient(FIXTURES))
    first = _run(conn, adapter, store, "replay", [1710, 5998])
    assert first.counts["events"] > 0
    changed_at = _count(conn, "select count(*) from core.bills where changed_at is not null")
    second = _run(conn, adapter, store, "replay", [1710, 5998])
    assert second.counts["events"] == 0
    assert second.counts["unchanged"] == 2 and second.counts["changed"] == 0
    assert (
        _count(conn, f"select count(*) from core.bill_events where run_id = {second.run_id}") == 0
    )
    # The raw payloads are still stored for the second fetch (rule 3); nothing else moves.
    assert (
        _count(conn, f"select count(*) from ingest.raw_objects where run_id = {second.run_id}")
        == 12
    )
    assert (
        _count(conn, "select count(*) from core.bills where changed_at is not null") == changed_at
    )


def test_change_detection_pair(conn: Any, store: LocalRawStore) -> None:
    """HB 1710 as of 2026-02-11, then as of 2026-02-12 (third reading in the House)."""
    ensure_wa(conn, "2025-2026")
    client = FixtureClient(FIXTURES)
    adapter = ReplayAdapter(client)
    client.as_of = date(2026, 2, 11)
    _run(conn, adapter, store, "backfill", [1710])
    # The backfill queued its versions' text (decision 0312); count only what comes after.
    before = _count(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'")
    client.as_of = date(2026, 2, 12)
    after = _run(conn, adapter, store, "replay", [1710])
    got = [(t, k if t != "action.added" else "*", d) for _, t, k, d in _events(conn, after.run_id)]
    assert Counter(got) == Counter(
        {
            ("action.added", "*", "2026-02-12"): 4,
            ("stage.changed", "passed_committee>passed_origin", "2026-02-12"): 1,
            (
                "version.added",
                "http://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House Bills/"
                "1710-S3.E.pdf",
                "2026-02-12",
            ): 1,
            ("vote.recorded", "wa-wslws:2025-26:House:31:2026-02-12", "2026-02-12"): 1,
        }
    )
    # The new version queued its text fetch (step 5).
    assert _count(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'") == before + 1
    assert _count(conn, "select count(*) from ingest.jobs where priority = 5") == 1


def test_backfill_writes_no_events(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")
    adapter = ReplayAdapter(FixtureClient(FIXTURES))
    result = _run(conn, adapter, store, "backfill", [1710, 1128, 5998, 9018])
    assert result.counts["changed"] == 4
    assert _count(conn, "select count(*) from core.bill_actions") > 0
    assert _count(conn, "select count(*) from core.bill_events") == 0
    assert _count(conn, "select count(*) from core.event_keys") == 0
    # Text jobs only, behind live work (decision 0312); no alert matching.
    assert _count(conn, "select count(*) from ingest.jobs where kind <> 'fetch_text'") == 0
    assert _count(conn, "select count(*) from ingest.jobs where priority <= 5") == 0
    assert _count(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'") > 0


def _keys(snap: BillSnapshot) -> list[str]:
    seen: Counter[bytes] = Counter()
    keys = []
    for a in normalize(snap).actions:
        h = action_hash(a.acted_on, a.chamber_id, a.description)
        seen[h] += 1
        keys.append(h.hex() if seen[h] == 1 else f"{h.hex()}:{seen[h]}")
    return keys


def _actions_new_since_backfill() -> Counter[tuple[str, str]]:
    """Each bill's stored final history, less what the source showed on 2025-12-31.

    That is the 2026 actions, plus any older-dated line the source first published in 2026
    (SGA 9016: 'Term expired.', dated 2025-09-30, appears only in 2026)."""
    client = FixtureClient(FIXTURES)
    out: Counter[tuple[str, str]] = Counter()
    for number in client.numbers():
        folder = FIXTURES / BIENNIUM / str(number)
        parts = {f.stem: f.read_bytes() for f in folder.glob("*.xml")}
        final = parse_bill(parts, BIENNIUM)
        before: set[str] = set()
        if existed_before_session(client, number):
            parts["history"] = client.read(f"{BIENNIUM}/{number}/asof/2025-12-31.xml.gz")
            before = set(_keys(parse_bill(parts, BIENNIUM)))
        for key in _keys(final):
            if key not in before:
                out[(final.identifier, key)] += 1
    return out


def test_replay_matches_stored_histories_and_single_load(scratch_db: str, tmp_path: Any) -> None:
    day_by_day = connect(scratch_db)
    try:
        replay = replay_session(day_by_day, FIXTURES, LocalRawStore(tmp_path / "a"))
        assert replay.errors == []
        events = _events(day_by_day)
    finally:
        day_by_day.close()

    # 1. The day-by-day replay adds exactly the actions of the stored final histories that
    #    the backfill did not have, once each, and removes none.
    added = Counter((bill, key) for bill, t, key, _ in events if t == "action.added")
    assert added == _actions_new_since_backfill()
    assert sum(1 for b, _ in added if b == "SGA 9016") == 2
    assert not [e for e in events if e[1] == "action.removed"]
    assert len(events) == len(set((b, t, k) for b, t, k, _ in events))

    # 2. One load of the final payloads after the same backfill writes the same events.
    other = f"{scratch_db}_single"
    admin_sql(f'create database "{other}" template "{DB}"')
    try:
        single = connect(other)
        try:
            once = single_load(single, FIXTURES, LocalRawStore(tmp_path / "b"))
            assert once.errors == []
            assert _events(single) == events
        finally:
            single.close()
    finally:
        scratch_dbs.release(other)


class _FeedThenFixtures:
    """The recorded feeds for changed_since, then recorded bill payloads. Bills in the feed
    that were not recorded fail, as a source outage would."""

    def __init__(self) -> None:
        self.fixtures = FixtureClient(FIXTURES)

    def get(self, url: str) -> Response:
        if "DateRange" in url or "IntroducedSince" in url:
            name = (
                "status-changes-2026-03-25" if "DateRange" in url else "introduced-since-2026-03-20"
            )
            return Response(url, 200, "text/xml", (FIXTURES / "feeds" / f"{name}.xml").read_bytes())
        return self.fixtures.get(url)


def test_scheduled_run_with_failures_is_partial(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")
    adapter = WashingtonAdapter(_FeedThenFixtures(), today=lambda: date(2026, 3, 25))
    result = run_adapter(conn, adapter, store, kind="live", jurisdiction_id=WA, timezone=TZ)
    assert result.status == "partial" and result.errors
    assert all("not recorded" in e["error"] for e in result.errors)
    # The feeds were stored as raw objects, and the cursor did not move past failed bills.
    assert _count(conn, "select count(*) from ingest.raw_objects where url like '%DateRange%'") == 1
    assert _count(conn, "select count(*) from ingest.cursors") == 0
    assert _count(conn, "select count(*) from ingest.runs where status = 'partial'") == 1
