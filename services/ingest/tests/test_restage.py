"""Stored bills' last action and died stage, recomputed quietly (decision 0108).

- The committer stores the latest action that has happened as `last_action_on`: a hearing listed
  ahead is not the last action.
- `restage_bills` (and `python -m kestrel_ingest.pipeline.restage`) moves `last_action_on` once a
  scheduled action's day comes, and sets a stored bill whose actions say it died to dead. It
  records no event and writes no delivery (AGENTS.md rule 5), and leaves `changed_at` alone.
- A live run that brings a new died action still records its stage change (spec section 5).

The Arkansas and Mississippi actions are the recorded ones test_stage.py reads. No test calls a
live source.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline import commit as commit_module
from kestrel_ingest.pipeline import restage
from kestrel_ingest.pipeline import stage as stage_module
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot, restage_bills
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import RunKind, start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot
from test_stage import act, ar_history, in_act, ms_history, ny_act

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_restage_test"
AR, MS, DC = JURISDICTIONS["ar"], JURISDICTIONS["ms"], JURISDICTIONS["dc"]
NY, IN, UT = JURISDICTIONS["ny"], JURISDICTIONS["in"], JURISDICTIONS["ut"]
NH, VA = JURISDICTIONS["nh"], JURISDICTIONS["va"]


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for j, identifier, kind in (
            (AR, "2025", "regular"),
            (MS, "2025", "regular"),
            (DC, "26", "regular"),
            (NY, "2025-2026", "regular"),
            (NY, "2023-2024", "regular"),
            (IN, "2027", "regular"),
            (UT, "2026", "regular"),
            (NH, "2023-2024", "regular"),
            (VA, "2024-2025", "regular"),
        ):
            ensure_jurisdiction(c, j, {})
            c.cursor().execute(
                "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                " bill_numbering) values (%s, %s, %s, %s, true) on conflict do nothing",
                (j.id, identifier, f"{identifier} session", kind),
            )
        c.cursor().execute(
            "update core.sessions set end_date = %s where jurisdiction_id = %s"
            " and identifier = '2023-2024'",
            (date(2024, 12, 31), NY.id),
        )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


_bodies = iter(range(1_000_000))


def commit(
    conn: Any, store: LocalRawStore, snap: BillSnapshot, kind: RunKind = "live"
) -> CommitResult:
    run_id = start_run(conn, snap.source, snap.jurisdiction_id, kind)
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url=f"test://{snap.source}/{snap.source_key}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=f"{snap.source} {next(_bodies)}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    tz = next(j.timezone for j in JURISDICTIONS.values() if j.id == snap.jurisdiction_id)
    return commit_snapshot(
        conn, snap, run_id=run_id, run_kind=kind, raw_object_id=raw_id, timezone=tz
    )


def snap(
    j: Any,
    session: str,
    number: int,
    actions: tuple[ActionSnap, ...],
    *,
    bill_type: str = "HB",
    origin: str | None = None,
) -> BillSnapshot:
    return BillSnapshot(
        source="openstates",
        source_key=f"ocd-bill/{j.abbr}-{number}",
        jurisdiction_id=j.id,
        session_identifier=session,
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        title="A bill",
        origin_chamber_id=origin
        or (f"{j.abbr}-lower" if not j.unicameral else f"{j.abbr}-council"),
        actions=actions,
        unicameral=j.unicameral,
    )


def bill(conn: Any, j: Any, number: int) -> tuple[Any, ...]:
    ((row),) = query(
        conn,
        "select b.id::text, b.stage, b.last_action_on, b.changed_at,"
        " (select count(*) from core.bill_events e where e.bill_id = b.id)"
        " from core.bills b where b.jurisdiction_id = %s and b.base_number = %s",
        j.id,
        number,
    )
    return row


def bill_row(conn: Any, j: Any, number: int) -> tuple[Any, ...]:
    ((row),) = query(
        conn,
        "select b.id::text, b.stage, b.last_action_on, b.enacted_on, b.executive_action,"
        " b.changed_at, b.content_hash,"
        " (select count(*) from core.bill_events e where e.bill_id = b.id)"
        " from core.bills b where b.jurisdiction_id = %s and b.base_number = %s",
        j.id,
        number,
    )
    return row


def all_events(conn: Any) -> int:
    ((n,),) = query(conn, "select count(*) from core.bill_events")
    return int(n)


def all_deliveries(_: Any) -> int:
    # The normalizer cannot read app (rule 2); the owner counts.
    owner = pg8000.dbapi.connect(host=HOST, database=SCRATCH, user="kestrel", password="kestrel")
    try:
        ((n,),) = query(
            owner,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        owner.close()
    return int(n)


def local_today(j: Any) -> date:
    return datetime.now(UTC).astimezone(ZoneInfo(j.timezone)).date()


def test_a_scheduled_hearing_becomes_the_last_action_on_its_day(
    conn: Any, store: LocalRawStore
) -> None:
    today = local_today(DC)
    hearing_day = today + timedelta(days=16)
    referred = ActionSnap(
        acted_on=today - timedelta(days=49),
        chamber_id="dc-council",
        description="Referred to Committee on Health",
        classification=("referral-committee",),
    )
    hearing = ActionSnap(
        acted_on=hearing_day, chamber_id="dc-council", description="Public Hearing held"
    )
    commit(conn, store, snap(DC, "26", 101, (referred, hearing)))
    _, _, last, changed, events = bill(conn, DC, 101)
    assert last == referred.acted_on  # not the hearing ahead

    totals = (all_events(conn), all_deliveries(conn))
    cur = conn.cursor()
    assert restage_bills(cur, DC.id, hearing_day - timedelta(days=1))["last_action_moved"] == 0
    conn.commit()
    assert restage_bills(cur, DC.id, hearing_day)["last_action_moved"] == 1
    conn.commit()
    assert bill(conn, DC, 101) == (
        bill(conn, DC, 101)[0],
        "in_committee",
        hearing_day,
        changed,
        events,
    )
    assert (all_events(conn), all_deliveries(conn)) == totals
    # A second pass on the same day moves nothing.
    assert restage_bills(cur, DC.id, hearing_day) == {"last_action_moved": 0, "died": 0}
    conn.commit()


def test_a_stored_future_last_action_is_pulled_back(conn: Any, store: LocalRawStore) -> None:
    # A bill written before decision 0108 holds the hearing date as its last action.
    today = local_today(DC)
    referred = ActionSnap(
        acted_on=today - timedelta(days=3),
        chamber_id="dc-council",
        description="Introduced",
        classification=("introduction",),
    )
    hearing = ActionSnap(
        acted_on=today + timedelta(days=16),
        chamber_id="dc-council",
        description="Public Hearing held",
    )
    commit(conn, store, snap(DC, "26", 102, (referred, hearing)))
    query(
        conn,
        "update core.bills set last_action_on = %s where jurisdiction_id = %s"
        " and base_number = 102",
        hearing.acted_on,
        DC.id,
    )
    _, _, _, changed, events = bill(conn, DC, 102)
    # Run today, the pass moves this bill back (and any DC bill an earlier test moved ahead).
    counts = restage.run(conn, ["dc"])["dc"]
    assert counts["last_action_moved"] >= 1
    assert bill(conn, DC, 102)[1:] == ("introduced", referred.acted_on, changed, events)


def test_the_last_action_pass_goes_in_bounded_chunks(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K-185 (decision 0273): one update reads at most RESTAGE_CHUNK bills, so a jurisdiction
    with 18,000 bills never runs one statement past the timeout. Every bill across the chunk
    boundaries moves, and a second pass moves none."""
    today = local_today(DC)
    introduced = ActionSnap(
        acted_on=today - timedelta(days=5),
        chamber_id="dc-council",
        description="Introduced",
        classification=("introduction",),
    )
    numbers = (111, 112, 113, 114, 115)
    for number in numbers:
        commit(conn, store, snap(DC, "26", number, (introduced,)))
    query(
        conn,
        "update core.bills set last_action_on = %s where jurisdiction_id = %s"
        " and base_number = any(%s)",
        today + timedelta(days=30),
        DC.id,
        list(numbers),
    )
    monkeypatch.setattr(commit_module, "RESTAGE_CHUNK", 2)
    ((stored,),) = query(
        conn,
        "select count(*) from core.bills where jurisdiction_id = %s and removed_at is null",
        DC.id,
    )

    class Counted:
        """A cursor that counts the last-action updates and the bills each one names."""

        def __init__(self, inner: Any) -> None:
            self.inner = inner
            self.sizes: list[int] = []

        def execute(self, sql: str, params: Any = ()) -> Any:
            if "set last_action_on" in sql:
                self.sizes.append(len(params[1]))
            return self.inner.execute(sql, params)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

    cur = Counted(conn.cursor())
    assert restage_bills(cur, DC.id, today)["last_action_moved"] >= len(numbers)
    conn.commit()
    assert max(cur.sizes) <= 2 and sum(cur.sizes) == stored  # every stored bill, two at a time
    assert [bill(conn, DC, n)[2] for n in numbers] == [introduced.acted_on] * len(numbers)
    assert restage_bills(cur, DC.id, today) == {"last_action_moved": 0, "died": 0}
    conn.commit()


@pytest.mark.parametrize(
    ("j", "number", "history"),
    [(AR, 1560, ar_history("HB1560")), (MS, 2, ms_history())],
    ids=["ar-sine-die", "ms-died-in-committee"],
)
def test_a_stored_died_bill_is_set_dead_quietly(
    conn: Any, store: LocalRawStore, j: Any, number: int, history: tuple[ActionSnap, ...]
) -> None:
    commit(conn, store, snap(j, "2025", number, history), kind="backfill")
    bill_id, stage, last, changed, events = bill(conn, j, number)
    assert (stage, events) == ("dead", 0)  # the committer already applies the rule
    # The row as it was stored before decision 0108.
    before = "passed_committee" if j is AR else "in_committee"
    query(conn, "update core.bills set stage = %s where id = %s", before, bill_id)
    totals = (all_events(conn), all_deliveries(conn))

    dry = restage.run(conn, [j.abbr], dry_run=True)[j.abbr]
    assert dry["died"] == 1
    assert bill(conn, j, number)[1] == before  # rolled back
    assert restage.run(conn, [j.abbr])[j.abbr] == {
        "last_action_moved": 0,
        "died": 1,
        f"{before}>dead": 1,
    }
    assert bill(conn, j, number) == (bill_id, "dead", last, changed, 0)
    assert (all_events(conn), all_deliveries(conn)) == totals

    # The next fetch, with a new action besides, announces the action but not the old death.
    more = ActionSnap(
        acted_on=history[-1].acted_on,
        chamber_id=history[-1].chamber_id,
        description="Notification that the bill is dead sent to the sponsor",
    )
    result = commit(conn, store, snap(j, "2025", number, (*history, more)))
    assert [e.type for e in result.events] == ["action.added"]
    assert bill(conn, j, number)[1] == "dead"


def test_a_live_run_with_a_new_died_action_records_the_stage_change(
    conn: Any, store: LocalRawStore
) -> None:
    referred, died = ms_history()
    first = commit(conn, store, snap(MS, "2025", 3, (referred,)))
    assert "stage.changed" in [e.type for e in first.events]
    assert bill(conn, MS, 3)[1] == "in_committee"
    result = commit(conn, store, snap(MS, "2025", 3, (referred, died)))
    changes = [(e.type, e.dedupe_key) for e in result.events]
    assert ("action.added" in [t for t, _ in changes]) and (
        ("stage.changed", "in_committee>dead") in changes
    )
    assert bill(conn, MS, 3)[1:3] == ("dead", died.acted_on)


def _restage_runs(conn: Any, j: Any) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select kind, status, counts - 'db_bytes_received', finished_at is not null"
        " from ingest.runs where adapter = 'restage' and jurisdiction_id = %s order by id",
        j.id,
    )


def test_a_restage_that_changes_bills_logs_a_run(conn: Any, store: LocalRawStore) -> None:
    """The dashboards recount a state only after a run for it (decision 0146), so a pass that
    changed a bill logs a replay run. A replay run is not a live run, so the health check does
    not list it as a source. A pass that changes nothing, or a dry run, logs none."""
    commit(conn, store, snap(MS, "2025", 3, ms_history()), kind="backfill")
    bill_id = bill(conn, MS, 3)[0]
    query(conn, "update core.bills set stage = 'in_committee' where id = %s", bill_id)
    before = _restage_runs(conn, MS)

    restage.run(conn, [MS.abbr], dry_run=True)
    assert _restage_runs(conn, MS) == before

    counts = restage.run(conn, [MS.abbr])[MS.abbr]
    assert counts["died"] == 1
    logged = _restage_runs(conn, MS)[len(before) :]
    assert logged == [("replay", "succeeded", counts, True)]

    restage.run(conn, [MS.abbr])  # nothing left to change
    assert len(_restage_runs(conn, MS)) == len(before) + 1


# --- K-948: restage revives dead bills whose stored actions now walk elsewhere ---------------


def ny_5998_actions() -> tuple[ActionSnap, ...]:
    return (
        ny_act(date(2025, 5, 14), "PASSED SENATE", "ny-upper"),
        ny_act(date(2026, 1, 15), "DIED IN ASSEMBLY", "ny-lower"),
        ny_act(date(2026, 1, 16), "RETURNED TO SENATE", "ny-lower"),
        ny_act(date(2026, 6, 5), "PASSED SENATE", "ny-upper"),
        ny_act(date(2026, 6, 5), "PASSED ASSEMBLY", "ny-lower"),
        ny_act(date(2026, 12, 8), "DELIVERED TO GOVERNOR", None),
        ny_act(date(2026, 12, 17), "SIGNED CHAP.480", None),
        ny_act(date(2026, 12, 17), "APPROVAL MEMO.27", None),
    )


def stored_dead(conn: Any, j: Any, number: int) -> str:
    """The bill row as the old committer and restage stored it: dead, no law fields."""
    row = bill_row(conn, j, number)
    bill_id = row[0]
    query(
        conn,
        "update core.bills set stage = 'dead', enacted_on = null, executive_action = null"
        " where id = %s",
        bill_id,
    )
    return str(bill_id)


def test_restage_corrects_a_dead_bill_signed_into_law_quietly(
    conn: Any, store: LocalRawStore
) -> None:
    actions = ny_5998_actions()
    commit(
        conn,
        store,
        snap(NY, "2025-2026", 5998, actions, bill_type="S", origin="ny-upper"),
        kind="backfill",
    )
    stored_dead(conn, NY, 5998)
    before = bill_row(conn, NY, 5998)
    assert before[1:5] == ("dead", date(2026, 12, 17), None, None)
    events, deliveries = all_events(conn), all_deliveries(conn)
    runs = _restage_runs(conn, NY)

    examples: dict[str, dict[str, list[str]]] = {}
    dry = restage.run(conn, [NY.abbr], dry_run=True, examples=examples)[NY.abbr]
    assert dry["revived"] == 1 and dry["dead>enacted"] == 1
    assert examples[NY.abbr]["dead>enacted"] == ["S 5998"]
    assert bill_row(conn, NY, 5998) == before
    assert (all_events(conn), all_deliveries(conn), _restage_runs(conn, NY)) == (
        events,
        deliveries,
        runs,
    )

    done = restage.run(conn, [NY.abbr])[NY.abbr]
    assert done["revived"] == 1 and done["dead>enacted"] == 1
    after = bill_row(conn, NY, 5998)
    assert after[1:5] == ("enacted", date(2026, 12, 17), date(2026, 12, 17), "signed")
    assert after[5:] == before[5:]  # changed_at, content_hash, events count
    assert (all_events(conn), all_deliveries(conn)) == (events, deliveries)
    logged = _restage_runs(conn, NY)[len(runs) :]
    assert logged == [("replay", "succeeded", done, True)]

    # A second pass changes nothing and logs no run.
    again = restage.run(conn, [NY.abbr])[NY.abbr]
    assert again == {"last_action_moved": 0, "died": 0}
    assert bill_row(conn, NY, 5998) == after
    assert _restage_runs(conn, NY) == [*runs, *logged]


def test_restage_applies_the_session_ended_rule_and_veto_override(
    conn: Any, store: LocalRawStore
) -> None:
    # An ended session keeps a bill short of final passage dead even when its stored actions
    # now walk to passed_origin; a bill that reached enacted is not killed.
    ended_actions = (
        ny_act(date(2023, 5, 1), "PASSED SENATE", "ny-upper"),
        ny_act(date(2024, 1, 15), "DIED IN ASSEMBLY", "ny-lower"),
        ny_act(date(2024, 6, 5), "PASSED SENATE", "ny-upper"),
    )
    commit(
        conn,
        store,
        snap(NY, "2023-2024", 6001, ended_actions, bill_type="S", origin="ny-upper"),
        kind="backfill",
    )
    stored_dead(conn, NY, 6001)
    before_stayed = bill_row(conn, NY, 6001)

    signed_actions = (
        *ended_actions,
        ny_act(date(2024, 6, 10), "SIGNED CHAP.1", None),
    )
    commit(
        conn,
        store,
        snap(NY, "2023-2024", 6002, signed_actions, bill_type="S", origin="ny-upper"),
        kind="backfill",
    )
    stored_dead(conn, NY, 6002)
    announced = restage.run(conn, [NY.abbr])[NY.abbr]
    assert announced["revived"] == 1 and announced["dead>enacted"] == 1
    assert bill_row(conn, NY, 6001) == before_stayed
    assert bill_row(conn, NY, 6002)[1:5] == (
        "enacted",
        date(2024, 6, 10),
        date(2024, 6, 10),
        "signed",
    )

    # Indiana: failed in the House, passed both houses, vetoed, then overridden by both houses.
    veto_actions = (
        in_act(date(2026, 12, 1), "Authored by Representative Example", "in-lower"),
        in_act(date(2026, 12, 2), "Committee report: do pass, adopted", "in-lower"),
        in_act(
            date(2026, 12, 3), "Third reading: failed; Roll Call 9: yeas 20, nays 29", "in-lower"
        ),
        in_act(
            date(2026, 12, 4), "Third reading: passed; Roll Call 12: yeas 60, nays 30", "in-lower"
        ),
        in_act(
            date(2026, 12, 5), "Third reading: passed; Roll Call 8: yeas 40, nays 10", "in-upper"
        ),
        in_act(date(2026, 12, 7), "Vetoed by the Governor", None),
        in_act(date(2026, 12, 8), "Veto overridden by the House", "in-lower"),
        in_act(date(2026, 12, 9), "Veto overridden by the Senate", "in-upper"),
    )
    # The in_act helper marks veto override with the chamber we pass; keep the governor veto
    # action's actor executive and its chamber empty.
    commit(conn, store, snap(IN, "2027", 1001, veto_actions), kind="backfill")
    stored_dead(conn, IN, 1001)
    result = restage.run(conn, [IN.abbr])[IN.abbr]
    assert result["dead>enacted"] == 1
    assert bill_row(conn, IN, 1001)[1:5] == (
        "enacted",
        date(2026, 12, 9),
        date(2026, 12, 9),
        "veto_overridden",
    )


def test_restage_leaves_other_jurisdictions_alone(conn: Any, store: LocalRawStore) -> None:
    commit(
        conn,
        store,
        snap(NY, "2025-2026", 6010, ny_5998_actions(), bill_type="S", origin="ny-upper"),
        kind="backfill",
    )
    stored_dead(conn, NY, 6010)
    ms_actions = (
        ActionSnap(
            acted_on=date(2025, 1, 10),
            chamber_id="ms-lower",
            description="Referred To Ways and Means",
            classification=("referral-committee",),
        ),
        ActionSnap(
            acted_on=date(2025, 2, 26),
            chamber_id="ms-lower",
            description="Died In Committee",
        ),
        ActionSnap(
            acted_on=date(2025, 3, 1),
            chamber_id=None,
            actor="executive",
            description="Signed by the Governor",
            classification=("executive-signature",),
        ),
    )
    commit(conn, store, snap(MS, "2025", 901, ms_actions), kind="backfill")
    stored_dead(conn, MS, 901)
    before_ms = bill_row(conn, MS, 901)

    restage.run(conn, [NY.abbr])
    assert bill_row(conn, NY, 6010)[1] == "enacted"
    assert bill_row(conn, MS, 901) == before_ms
    restage.run(conn, [MS.abbr])
    assert bill_row(conn, MS, 901)[1] == "enacted"


def test_restage_finds_a_revival_before_a_later_amendment_death(
    conn: Any, store: LocalRawStore
) -> None:
    actions = (
        ny_act(date(2025, 5, 14), "PASSED SENATE", "ny-upper"),
        ny_act(date(2026, 1, 15), "DIED IN ASSEMBLY", "ny-lower"),
        ny_act(date(2026, 6, 5), "PASSED SENATE", "ny-upper"),
        ActionSnap(
            acted_on=date(2026, 6, 10),
            chamber_id="ny-upper",
            actor="chamber",
            description="Amendment No. 1 died",
            classification=("amendment-failure",),
        ),
    )
    commit(
        conn,
        store,
        snap(NY, "2025-2026", 6011, actions, bill_type="S", origin="ny-upper"),
        kind="backfill",
    )
    stored_dead(conn, NY, 6011)
    counts = restage.run(conn, [NY.abbr])[NY.abbr]
    assert counts["dead>passed_origin"] == 1
    assert bill_row(conn, NY, 6011)[1:5] == (
        "passed_origin",
        date(2026, 6, 10),
        None,
        None,
    )


def test_restage_dry_run_prints_examples_and_reads_in_chunks(
    conn: Any,
    store: LocalRawStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    numbers = (500, 501, 502, 503, 504, 505)
    day = date(2026, 1, 5)
    for n in numbers:
        actions = (
            ActionSnap(
                acted_on=day,
                chamber_id="dc-council",
                description="Introduced",
                classification=("introduction",),
            ),
            ActionSnap(
                acted_on=day + timedelta(days=1),
                chamber_id="dc-council",
                description="Failed",
                classification=("failure",),
            ),
            ActionSnap(
                acted_on=day + timedelta(days=2),
                chamber_id=None,
                actor="executive",
                description="Signed",
                classification=("executive-signature",),
            ),
        )
        commit(conn, store, snap(DC, "26", n, actions), kind="backfill")
        stored_dead(conn, DC, n)
    events, deliveries = all_events(conn), all_deliveries(conn)
    before = {n: bill_row(conn, DC, n) for n in numbers}

    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{SCRATCH}",
    )
    monkeypatch.setattr(commit_module, "RESTAGE_CHUNK", 2)
    assert restage.main(["--dry-run", DC.abbr]) == 0
    out = capsys.readouterr().out
    assert DC.abbr in out and "dead>enacted" in out and out.count("HB 50") == 5
    assert {n: bill_row(conn, DC, n) for n in numbers} == before
    assert (all_events(conn), all_deliveries(conn)) == (events, deliveries)

    class Sized:
        def __init__(self, inner: Any) -> None:
            self.inner = inner
            self.bill_lists: list[int] = []

        def execute(self, sql: str, params: Any = ()) -> Any:
            for p in params or ():
                if isinstance(p, list) and p and isinstance(p[0], str) and len(p[0]) == 36:
                    self.bill_lists.append(len(p))
            return self.inner.execute(sql, params)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

    cur = Sized(conn.cursor())
    done = restage_bills(cur, DC.id, local_today(DC), unicameral=True)
    conn.commit()
    assert done["revived"] == len(numbers) and done["dead>enacted"] == len(numbers)
    assert max(cur.bill_lists) <= 2
    assert all(bill_row(conn, DC, n)[1] == "enacted" for n in numbers)
    assert restage_bills(conn.cursor(), DC.id, local_today(DC), unicameral=True) == {
        "last_action_moved": 0,
        "died": 0,
    }
    conn.commit()


# --- K-952: recorded failed votes never revive or kill a bill -----------------------------


def dead_revivable(conn: Any, bill_ids: list[str]) -> list[str]:
    """The restage revival candidate query, run directly on the named bills."""
    sql, params = commit_module._bind_named(
        commit_module._DEAD_REVIVABLE,
        {**commit_module._DEAD_REVIVABLE_PARAMS, "dead_ids": bill_ids},
    )
    return [str(r[0]) for r in query(conn, sql, *params)]


def test_restage_corrects_the_nh_failed_kill_and_keeps_real_deaths_dead(
    conn: Any, store: LocalRawStore
) -> None:
    hb113 = (
        act(
            date(2024, 1, 3),
            "Inexpedient to Legislate: MA VV 01/03/2024 HJ 1 P.",
            "failure",
            chamber="nh-lower",
        ),
        act(
            date(2024, 1, 3),
            "Ought to Pass: MF DV 178-195 01/03/2024 HJ 1 P. 87",
            "committee-passage-favorable",
            "passage",
            chamber="nh-lower",
        ),
    )
    hb1115 = (
        act(
            date(2024, 3, 21),
            "Inexpedient to Legislate: MF DV 182-191 03/21/2024",
            "failure",
            chamber="nh-lower",
        ),
        act(
            date(2024, 3, 21),
            "Ought to Pass: MA DV 194-180 03/21/2024 HJ 9 P. 84",
            "committee-passage-favorable",
            "passage",
            chamber="nh-lower",
        ),
        act(
            date(2024, 3, 26),
            "Introduced 03/21/2024 and Referred to Commerce; SJ 8",
            "introduction",
            "referral-committee",
            chamber="nh-upper",
        ),
    )
    hb1199 = (
        act(
            date(2024, 4, 11),
            "Inexpedient to Legislate: MF RC 190-191 04/11/2024 HJ 11 P. 24",
            "failure",
            chamber="nh-lower",
        ),
        act(
            date(2024, 4, 11),
            "Ought to Pass: MF RC 191-192 04/11/2024 HJ 11 P. 24",
            "committee-passage-favorable",
            "passage",
            chamber="nh-lower",
        ),
    )
    hb1000 = (
        act(
            date(2024, 2, 15),
            "Inexpedient to Legislate: MA RC 184-174 02/15/2024 HJ 5 P. 55",
            "failure",
            chamber="nh-lower",
        ),
        act(
            date(2024, 4, 23),
            "Introduced 01/03/2024 and referred to Legislative Administration HJ 1 P. 3",
            "introduction",
            "referral-committee",
            chamber="nh-lower",
        ),
    )
    histories = {
        113: hb113,
        1115: hb1115,
        1199: hb1199,
        1000: hb1000,
        1001: hb1000,
    }
    for number, actions in histories.items():
        commit(
            conn,
            store,
            snap(NH, "2023-2024", number, actions, origin="nh-lower"),
            kind="backfill",
        )
        stored_dead(conn, NH, number)
    before = {number: bill_row(conn, NH, number) for number in histories}
    assert before[113][1] == "dead" and before[1000][1] == "dead" and before[1001][1] == "dead"
    assert before[1115][1] == "dead" and before[1199][1] == "dead"
    events, deliveries = all_events(conn), all_deliveries(conn)
    runs = _restage_runs(conn, NH)

    examples: dict[str, dict[str, list[str]]] = {}
    dry = restage.run(conn, [NH.abbr], dry_run=True, examples=examples)[NH.abbr]
    assert dry == {
        "last_action_moved": 0,
        "died": 0,
        "revived": 2,
        "dead>in_second_chamber": 1,
        "dead>introduced": 1,
    }
    assert examples[NH.abbr]["dead>in_second_chamber"] == ["HB 1115"]
    assert examples[NH.abbr]["dead>introduced"] == ["HB 1199"]
    assert {number: bill_row(conn, NH, number) for number in histories} == before
    assert (all_events(conn), all_deliveries(conn), _restage_runs(conn, NH)) == (
        events,
        deliveries,
        runs,
    )

    done = restage.run(conn, [NH.abbr])[NH.abbr]
    assert done == dry
    assert bill_row(conn, NH, 1115)[1] == "in_second_chamber"
    assert bill_row(conn, NH, 1199)[1] == "introduced"
    for number in (1115, 1199):
        assert bill_row(conn, NH, number)[5:] == before[number][5:]  # changed_at and rest
    for number in (113, 1000, 1001):
        assert bill_row(conn, NH, number) == before[number]
    assert (all_events(conn), all_deliveries(conn)) == (events, deliveries)
    logged = _restage_runs(conn, NH)[len(runs) :]
    assert logged == [("replay", "succeeded", done, True)]

    again = restage.run(conn, [NH.abbr])[NH.abbr]
    assert again == {"last_action_moved": 0, "died": 0}
    assert bill_row(conn, NH, 113) == before[113]
    assert bill_row(conn, NH, 1000) == before[1000]
    assert bill_row(conn, NH, 1001) == before[1001]
    assert _restage_runs(conn, NH) == [*runs, *logged]


def test_restage_corrects_va_real_passage_after_defeat_and_keeps_failed_vote_dead(
    conn: Any, store: LocalRawStore
) -> None:
    hb1220 = (
        act(
            date(2024, 2, 13),
            "Read third time and defeated by House (49-Y 50-N)",
            "reading-3",
            "failure",
            chamber="va-lower",
        ),
        act(
            date(2024, 2, 13),
            "VOTE: Passage (49-Y 50-N)",
            "passage",
            chamber="va-lower",
        ),
    )
    hb1266 = (
        act(
            date(2024, 2, 13),
            "Read third time and defeated by House (49-Y 49-N)",
            "reading-3",
            "failure",
            chamber="va-lower",
        ),
        act(
            date(2024, 2, 13),
            "Passed House (51-Y 47-N)",
            "passage",
            chamber="va-lower",
        ),
        act(
            date(2024, 2, 13),
            "VOTE: Passage #2 (51-Y 47-N)",
            "passage",
            chamber="va-lower",
        ),
    )
    hb1053 = (
        act(
            date(2026, 2, 5),
            "Read third time and defeated by House (33-Y 64-N)",
            "reading-3",
            "failure",
            chamber="va-lower",
        ),
        act(
            date(2026, 2, 6),
            "Passed House (97-Y 1-N 0-A)",
            "passage",
            chamber="va-lower",
        ),
    )
    histories = {1220: hb1220, 1266: hb1266, 1053: hb1053}
    for number, actions in histories.items():
        commit(
            conn,
            store,
            snap(VA, "2024-2025", number, actions, origin="va-lower"),
            kind="backfill",
        )
        stored_dead(conn, VA, number)
    before = {number: bill_row(conn, VA, number) for number in histories}
    ids = {number: before[number][0] for number in histories}
    assert dead_revivable(conn, [ids[1220]]) == []
    assert dead_revivable(conn, [ids[1266]]) == [ids[1266]]
    events, deliveries = all_events(conn), all_deliveries(conn)
    runs = _restage_runs(conn, VA)

    examples: dict[str, dict[str, list[str]]] = {}
    dry = restage.run(conn, [VA.abbr], dry_run=True, examples=examples)[VA.abbr]
    assert dry == {
        "last_action_moved": 0,
        "died": 0,
        "revived": 2,
        "dead>passed_origin": 2,
    }
    assert sorted(examples[VA.abbr]["dead>passed_origin"]) == ["HB 1053", "HB 1266"]
    assert {number: bill_row(conn, VA, number) for number in histories} == before
    assert (all_events(conn), all_deliveries(conn), _restage_runs(conn, VA)) == (
        events,
        deliveries,
        runs,
    )

    done = restage.run(conn, [VA.abbr])[VA.abbr]
    assert done == dry
    assert bill_row(conn, VA, 1220) == before[1220]
    for number in (1266, 1053):
        assert bill_row(conn, VA, number)[1] == "passed_origin"
        assert bill_row(conn, VA, number)[5:] == before[number][5:]
    assert (all_events(conn), all_deliveries(conn)) == (events, deliveries)
    logged = _restage_runs(conn, VA)[len(runs) :]
    assert logged == [("replay", "succeeded", done, True)]

    again = restage.run(conn, [VA.abbr])[VA.abbr]
    assert again == {"last_action_moved": 0, "died": 0}
    assert bill_row(conn, VA, 1220) == before[1220]
    assert _restage_runs(conn, VA) == [*runs, *logged]


def test_restage_ignores_a_later_failed_inexpedient_motion_without_raising(
    conn: Any, store: LocalRawStore
) -> None:
    actions = (
        act(
            date(2024, 1, 3),
            "Inexpedient to Legislate: MA VV 01/03/2024 HJ 1 P.",
            "failure",
            chamber="nh-lower",
        ),
        act(
            date(2024, 1, 4),
            "Inexpedient to Legislate: MF RC 10-20 01/03/2024",
            "committee-passage-unfavorable",
            chamber="nh-lower",
        ),
    )
    commit(
        conn,
        store,
        snap(NH, "2023-2024", 1201, actions, origin="nh-lower"),
        kind="backfill",
    )
    stored_dead(conn, NH, 1201)
    before = bill_row(conn, NH, 1201)
    assert dead_revivable(conn, [before[0]]) == []
    assert restage_bills(conn.cursor(), NH.id, local_today(NH)) == {
        "last_action_moved": 0,
        "died": 0,
    }
    conn.commit()
    assert bill_row(conn, NH, 1201) == before


K952_REAL_WORDINGS = (
    "Ought to Pass: MF DV 178-195 01/03/2024 HJ 1 P. 87",
    "Ought to Pass: MF RC 191-192 04/11/2024 HJ 11 P. 24",
    "Ought to Pass: MF DV 180-183 Lacking Necessary Three-Fifths Vote 03/07/2024 HJ 7",
    "Ought to Pass: MF, VV; 03/07/2024; SJ 7",
    "Ought to Pass with Amendment : MF RC 184-191 03/28/2024 HJ 10 P. 118",
    "Ought to Pass: MA DV 194-180 03/21/2024 HJ 9 P. 84",
    "Ought to Pass: mf DV 1-2",
    "Amendment to Ought to Pass: MF",
    "Inexpedient to Legislate: MA VV 01/03/2024 HJ 1 P.",
    "Inexpedient to Legislate: MA RC 184-174 02/15/2024 HJ 5 P. 55",
    "Inexpedient to Legislate: MF DV 182-191 03/21/2024",
    "Inexpedient to Legislate: MF RC 190-191 04/11/2024 HJ 11 P. 24",
    "Inexpedient to Legislate: MF RC 10-20 01/03/2024",
    "Introduced 01/03/2024 and referred to Legislative Administration HJ 1 P. 3",
    "VOTE: Passage (49-Y 50-N)",
    "VOTE: Passage (49-Y 49-N)",
    "VOTE: Passage #2 (49-Y 50-N)",
    "VOTE: Passage #2 (51-Y 47-N)",
    "VOTE: Block Vote Passage (12-Y 28-N)",
    "VOTE: Block Vote Passage (51-Y 47-N)",
    "Read third time and defeated by House (49-Y 50-N)",
    "Passed House (51-Y 47-N)",
    "Passed House (97-Y 1-N 0-A)",
    "(H) RESCIND ACTION (FAILED) AM 5 PASSED Y21 N19",
)


def test_the_sql_failed_motion_predicate_matches_the_stage_machine(conn: Any) -> None:
    template = (
        f"select {commit_module._failed_motion_sql('a')}"
        " from (select %(description)s::text as description) a"
    )
    for description in K952_REAL_WORDINGS:
        action = act(date(2024, 1, 3), description, "failure")
        expected = stage_module._failed_passage(action) or stage_module._inexpedient_not_death(
            action
        )
        sql, params = commit_module._bind_named(
            template, {**commit_module._DEAD_REVIVABLE_PARAMS, "description": description}
        )
        ((got,),) = query(conn, sql, *params)
        assert got is expected, description
