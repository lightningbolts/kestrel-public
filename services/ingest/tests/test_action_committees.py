"""Actions linked to their committees, for Washington and Open States (decision 0118).

- Washington: WSLWS history lines carry no committee id, so the parser keeps the committee as
  the line names it (`committee_ref`: an acronym or a referral's name) and the committer
  matches it, one to one, among the committees of the action's chamber that sat in the bill's
  session. A name two committees share matches nobody.
- Open States: the reader takes the committee from the action's organization or its one
  committee related entity, as the committee's Open States id, the key the committee is stored
  under.
- An action stored with no committee gets one in place: no event, no move of `changed_at`.

The WSLWS payloads and rosters are the recorded fixtures (tests/fixtures/wa_wslws). The Open
States bills and organizations are the recorded Illinois rows (il_104th_sponsors.json); that
recording has no opencivicdata_billactionrelatedentity rows, so the tests add related-entity
rows that point its actions at its own committee organizations. No test calls a live source.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.wa_wslws.history import committee_ref, stored_refs
from kestrel_ingest.adapters.wa_wslws.parse import TZ as WA_TZ
from kestrel_ingest.adapters.wa_wslws.parse import parse_bill
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, ReplayAdapter, _run
from kestrel_ingest.adapters.wa_wslws.roster import run_roster
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state, ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.live import is_baseline, relink_live_committees
from kestrel_ingest.openstates.source import read_groups, read_orgs, read_session
from kestrel_ingest.pipeline.commit import commit_snapshot, link_action_committees, upsert_committee
from kestrel_ingest.pipeline.committees import link_openstates, link_wa
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import load_cursor, start_run

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
FIXTURES = Path(__file__).parent / "fixtures"
WA_FIXTURES = FIXTURES / "wa_wslws"
WA, IL = JURISDICTIONS["wa"], JURISDICTIONS["il"]
SESSION = "2025-2026"
HOUSE_SGOV = "wa-wslws:committee:31650"  # State Government & Tribal Relations, acronym SGOV
SENATE_WM = "wa-wslws:committee:456"  # Ways & Means, WM
SENATE_SGTE = "wa-wslws:committee:28245"  # State Government, Tribal Affairs & Elections
REFERRAL = ("2025-01-29", "First reading, referred to State Government & Tribal Relations.")
WM_REFERRAL = ("2026-02-25", "Referred to Ways & Means.")
IL_RULES = "ocd-organization/4d50951e-b8a7-4e0c-ad52-587eaccdf570"  # House Rules
ASSIGNED = "Assigned to Appropriations-Health and Human Services Committee"
IL_EXEC = "ocd-organization/0e0996cc-2d0c-4106-804f-1f51878d8f13"  # House Executive
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


def connect(name: str, user: str = "kestrel_normalizer") -> Any:
    return pg8000.dbapi.connect(host=HOST, database=name, user=user, password=user)


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{BASE}_c{uuid.uuid4().hex[:8]}"
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f'create database "{name}" template "{BASE}"')
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(db: str) -> Iterator[Any]:
    c = connect(db)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def wa_parts(number: int) -> dict[str, bytes]:
    return {f.stem: f.read_bytes() for f in (WA_FIXTURES / "2025-26" / str(number)).glob("*.xml")}


def load_wa(conn: Any, store: LocalRawStore, kind: str, numbers: list[int]) -> None:
    client = FixtureClient(WA_FIXTURES)
    result = _run(conn, ReplayAdapter(client), store, kind, numbers)  # type: ignore[arg-type]
    assert result.errors == []


def roster(conn: Any, store: LocalRawStore) -> None:
    counts = run_roster(conn, FixtureClient(WA_FIXTURES), store, "2025-26", kind="replay")
    assert counts["members"] > 0


def wa_actions(conn: Any, number: int) -> dict[tuple[str, str], str | None]:
    """(Date, description) -> committee source key, for one Washington bill's actions."""
    rows = query(
        conn,
        "select a.acted_on::text, a.description, c.source_key from core.bill_actions a"
        " join core.bills b on b.id = a.bill_id"
        " left join core.committees c on c.id = a.committee_id"
        " where b.jurisdiction_id = %s and b.base_number = %s",
        WA.id,
        number,
    )
    return {(r[0], r[1]): r[2] for r in rows}


def bill_state(conn: Any) -> tuple[Any, ...]:
    """Events, and every bill's changed_at and content hash: what a quiet link leaves alone."""
    ((events,),) = query(conn, "select count(*) from core.bill_events")
    bills = query(conn, "select id::text, changed_at, content_hash from core.bills order by 1")
    return events, bills


# --- parsing, no database --------------------------------------------------------------------


def test_committee_ref_reads_acronyms_and_referrals() -> None:
    assert committee_ref("TR - Majority; do pass.") == "TR"
    assert committee_ref("APP - Executive action taken by committee.") == "APP"
    assert committee_ref("First reading, referred to Transportation.") == "Transportation"
    assert committee_ref("And refer to Ways & Means.") == "Ways & Means"
    assert (
        committee_ref(
            "First reading, referred to Community Safety (Not Officially read and referred"
            " until adoption of Introduction report)."
        )
        == "Community Safety"
    )
    assert committee_ref("Minority; do not pass.", "SGOV") == "SGOV"
    assert committee_ref("Third reading, passed; yeas, 97; nays, 0; absent, 0; excused, 1.") is None
    assert stored_refs(
        [
            (1, "wa-upper", "committee", "SGTE - Majority; do pass with amendment(s)."),
            (2, "wa-upper", "committee", "And refer to Ways & Means."),
            (3, "wa-upper", "committee", "Minority; do not pass."),
            (4, None, "executive", "Governor signed."),
        ]
    ) == ["SGTE", "Ways & Means", "SGTE", None]


def test_wa_fixture_actions_carry_the_committee_ref() -> None:
    refs = {a.description: a.committee_ref for a in parse_bill(wa_parts(1710), "2025-26").actions}
    assert refs["First reading, referred to State Government & Tribal Relations."] == (
        "State Government & Tribal Relations"
    )
    assert refs["SGOV - Majority; 1st substitute bill be substituted, do pass."] == "SGOV"
    assert refs["Referred to Appropriations."] == "Appropriations"
    assert refs["Governor signed."] is None


def test_an_empty_ref_leaves_the_hash_as_before() -> None:
    """A snapshot with no ref (every source but Washington) dumps no committee_ref key, so its
    content hash is what it was before the field existed (rule 4)."""
    snap = parse_bill(wa_parts(1710), "2025-26")
    bare = snap.model_copy(
        update={
            "actions": tuple(a.model_copy(update={"committee_ref": None}) for a in snap.actions)
        }
    )
    assert "committee_ref" not in bare.model_dump()["actions"][0]
    assert content_hash(normalize(bare)) != content_hash(normalize(snap))


# --- Washington, database --------------------------------------------------------------------


def test_wa_commit_links_actions_to_roster_committees(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, SESSION)
    roster(conn, store)
    load_wa(conn, store, "replay", [1710])
    got = wa_actions(conn, 1710)
    assert got[REFERRAL] == HOUSE_SGOV
    assert got[("2025-02-11", "SGOV - Majority; 1st substitute bill be substituted, do pass.")] == (
        HOUSE_SGOV
    )
    assert got[("2025-02-11", "Minority; do not pass.")] == HOUSE_SGOV  # the report before it
    assert got[("2026-02-24", "And refer to Ways & Means.")] == SENATE_WM
    assert got[("2026-02-24", "Minority; do not pass.")] == SENATE_SGTE  # not the referral
    assert got[WM_REFERRAL] == SENATE_WM
    assert got[("2025-02-28", "Referred to Rules 2 Review.")] is None  # no such committee
    assert got[("2026-03-25", "Governor signed.")] is None


def test_wa_backfill_links_committees_and_writes_no_events(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, SESSION)
    roster(conn, store)
    load_wa(conn, store, "backfill", [1710, 2215])
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]
    assert wa_actions(conn, 1710)[WM_REFERRAL] == SENATE_WM


def test_stored_actions_get_committees_quietly_on_an_unchanged_fetch(
    conn: Any, store: LocalRawStore
) -> None:
    ensure_wa(conn, SESSION)
    load_wa(conn, store, "replay", [1710])  # no roster yet: nothing to match
    assert set(wa_actions(conn, 1710).values()) == {None}
    roster(conn, store)
    before = bill_state(conn)
    load_wa(conn, store, "replay", [1710])  # the same payload: an unchanged snapshot
    assert bill_state(conn) == before  # zero events, changed_at and hash unchanged
    assert wa_actions(conn, 1710)[WM_REFERRAL] == SENATE_WM


def test_link_wa_links_stored_actions_with_no_events(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, SESSION)
    load_wa(conn, store, "replay", [1710, 2215])
    roster(conn, store)
    before = bill_state(conn)
    counts = link_wa(conn.cursor())
    conn.commit()
    assert counts["linked"] > 0 and counts["named"] >= counts["linked"]
    assert bill_state(conn) == before
    assert wa_actions(conn, 1710)[("2025-02-11", "Minority; do not pass.")] == HOUSE_SGOV
    assert link_wa(conn.cursor())["linked"] == 0  # a second run finds nothing left
    conn.rollback()


def test_a_name_two_committees_share_links_nobody(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, SESSION)
    roster(conn, store)
    run_id = start_run(conn, "test", WA.id, "replay")
    cur = conn.cursor()
    twin = upsert_committee(
        cur,
        WA.id,
        "wa-lower",
        "State Government & Tribal Relations",
        "SGTR",
        "policy",
        "test:committee:twin",
        None,
        run_id,
    )
    cur.execute(
        "insert into core.committee_members (committee_id, person_id, session_id)"
        " select %s, m.person_id, m.session_id from core.committee_members m"
        " join core.committees c on c.id = m.committee_id where c.source_key = %s limit 1",
        (twin, HOUSE_SGOV),
    )
    conn.commit()
    load_wa(conn, store, "replay", [1710])
    got = wa_actions(conn, 1710)
    assert got[REFERRAL] is None
    assert got[("2025-02-11", "SGOV - Executive action taken by committee.")] == HOUSE_SGOV
    ((action_id, session_id),) = query(
        conn,
        "select a.id::text, b.session_id::text from core.bill_actions a"
        " join core.bills b on b.id = a.bill_id where b.base_number = 1710"
        " and a.description = 'First reading, referred to State Government & Tribal Relations.'",
    )
    assert (
        link_action_committees(
            conn.cursor(),
            [(action_id, "wa-lower", "State Government & Tribal Relations", session_id)],
        )
        == 0
    )
    conn.rollback()


# --- Open States, database -------------------------------------------------------------------


def related(action_id: str, org_id: str, name: str) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "name": name,
        "entity_type": "organization",
        "action_id": action_id,
        "organization_id": org_id,
        "person_id": None,
    }


# Referred to Rules Committee (HB 1016 and HB 1026), and one HB 1016 assignment that names two
# committees, so it names none.
RELATED = [
    related("3d475c60-1f97-4feb-8e97-85e637513509", IL_RULES, "Rules Committee"),
    related("de69befd-d239-4c87-9eaa-00f6b634f08f", IL_RULES, "Rules Committee"),
    related("d85ccaac-a504-4912-a8f8-76e1e8584b31", IL_RULES, "Rules Committee"),
    related("d85ccaac-a504-4912-a8f8-76e1e8584b31", IL_EXEC, "Executive Committee"),
]


def load_os(db: str, extra: list[dict[str, Any]]) -> None:
    owner = connect(db, "kestrel")
    try:
        cur = owner.cursor()
        tables = {"opencivicdata_billactionrelatedentity": extra}
        if extra == []:
            cur.execute((FIXTURES / "openstates" / "os_tables.sql").read_text())
            tables = json.loads((FIXTURES / "openstates" / "il_104th_sponsors.json").read_text())
        for table, records in tables.items():
            cur.execute(
                f"insert into os.{table} select * from"
                f" json_populate_recordset(null::os.{table}, %s::json)",
                (json.dumps(records),),
            )
        owner.commit()
    finally:
        owner.close()


def il_actions(conn: Any) -> dict[tuple[str, str, str], str | None]:
    rows = query(
        conn,
        "select b.identifier, a.acted_on::text, a.description, c.source_key"
        " from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " left join core.committees c on c.id = a.committee_id where b.jurisdiction_id = %s",
        IL.id,
    )
    return {(r[0], r[1], r[2]): r[3] for r in rows}


def test_openstates_reader_and_relink_name_the_action_committee(db: str, conn: Any) -> None:
    load_os(db, [])
    ensure_jurisdiction(conn, IL, {})
    conn.commit()
    source, target = connect(db), connect(db)
    try:
        backfill_state(source, target, IL, MANIFEST, "test")  # stored with no related entities
    finally:
        source.close()
        target.close()
    assert set(il_actions(conn).values()) == {None}
    load_os(db, RELATED)

    # The reader: the one committee among an action's related entities, carried as a snap.
    orgs = read_orgs(conn, IL.id)
    reads = [read_session(conn, IL, orgs, g) for g in read_groups(conn, IL)]
    conn.rollback()
    snaps = {s.identifier: s for r in reads for s in r.bills}
    hb1016 = snaps["HB 1016"]
    keys = {(str(a.acted_on), a.description): a.committee_source_key for a in hb1016.actions}
    assert keys[("2025-01-09", "Referred to Rules Committee")] == IL_RULES
    assert keys[("2025-02-04", ASSIGNED)] is None  # names two committees
    assert [c.source_key for c in hb1016.committees] == [IL_RULES]
    assert hb1016.committees[0].chamber_id == "il-lower"

    # The relink: stored actions get the committee in place, with no events.
    before = bill_state(conn)
    run_id = start_run(conn, "openstates", IL.id, "backfill")
    conn.commit()
    linked = relink_live_committees(conn, conn, IL, run_id)
    assert linked == 2
    assert bill_state(conn) == before
    got = il_actions(conn)
    assert got[("HB 1016", "2025-01-09", "Referred to Rules Committee")] == IL_RULES
    assert got[("HB 1026", "2025-01-09", "Referred to Rules Committee")] == IL_RULES
    assert got[("HB 1016", "2025-02-04", ASSIGNED)] is None
    assert relink_live_committees(conn, conn, IL, run_id) == 0


def test_a_changed_fetch_that_names_no_committee_keeps_the_link(
    conn: Any, store: LocalRawStore
) -> None:
    """A changed snapshot whose action no longer names a committee keeps the stored link, as a
    sponsor keeps its person: a source dropping the committee is not news that it changed."""
    ensure_wa(conn, SESSION)
    roster(conn, store)
    load_wa(conn, store, "replay", [1710])
    assert wa_actions(conn, 1710)[WM_REFERRAL] == SENATE_WM
    snap = parse_bill(wa_parts(1710), "2025-26")
    bare = snap.model_copy(
        update={
            "title": snap.title + " (amended title)",
            "actions": tuple(a.model_copy(update={"committee_ref": None}) for a in snap.actions),
        }
    )
    run_id = start_run(conn, "wa-wslws", WA.id, "live")
    conn.commit()
    result = commit_snapshot(
        conn, bare, run_id=run_id, run_kind="live", raw_object_id=None, timezone=WA_TZ
    )
    assert result.changed
    got = wa_actions(conn, 1710)
    assert got[WM_REFERRAL] == SENATE_WM
    assert got[REFERRAL] == HOUSE_SGOV


def test_the_committee_cli_leaves_a_fresh_state_unbaselined(conn: Any) -> None:
    """The CLI on a state with no stored Open States bills logs no run and writes no cursor,
    so the state's first live scrape still sends its alerts (is_baseline stays False)."""
    ensure_jurisdiction(conn, IL, {})
    conn.commit()
    assert not is_baseline(conn, IL, load_cursor(conn, "openstates", IL.id))
    assert link_openstates(conn, conn, "il") == {"linked": 0}
    assert not is_baseline(conn, IL, load_cursor(conn, "openstates", IL.id))
    assert query(conn, "select count(*) from ingest.runs") == [(0,)]
    assert query(conn, "select count(*) from ingest.cursors") == [(0,)]


DUPLICATE = "7f3c0a1e-5b2d-4c8e-9a61-0d4b2e8f1c35"  # a second "Referred to Rules Committee"
RULES = ("HB 1016", "2025-01-09", "Referred to Rules Committee")


def test_repeated_same_day_actions_link_only_when_every_one_agrees(db: str, conn: Any) -> None:
    """Two identical same-day actions share one action hash. The relink cannot tell them
    apart, so it links them only when every source occurrence names the same one committee."""
    load_os(db, [])
    records = json.loads((FIXTURES / "openstates" / "il_104th_sponsors.json").read_text())
    first = RELATED[0]["action_id"]
    (original,) = [a for a in records["opencivicdata_billaction"] if a["id"] == first]
    os_insert(db, "opencivicdata_billaction", [{**original, "id": DUPLICATE, "order": 99}])
    ensure_jurisdiction(conn, IL, {})
    conn.commit()
    source, target = connect(db), connect(db)
    try:
        backfill_state(source, target, IL, MANIFEST, "test")
    finally:
        source.close()
        target.close()
    assert il_committees(conn, RULES) == [None, None]  # stored twice, as occurrences 1 and 2
    os_runs = "select count(*) from ingest.runs where adapter = 'openstates'"
    openstates_runs = query(conn, os_runs)

    # The first names Rules; the second names two committees, so it names none.
    os_insert(
        db,
        "opencivicdata_billactionrelatedentity",
        [
            related(first, IL_RULES, "Rules Committee"),
            related(DUPLICATE, IL_RULES, "Rules Committee"),
            related(DUPLICATE, IL_EXEC, "Executive Committee"),
        ],
    )
    assert link_openstates(conn, conn, "il") == {"linked": 0}
    assert il_committees(conn, RULES) == [None, None]

    # The second names no committee at all: still nothing tells them apart.
    os_sql(
        db, "delete from os.opencivicdata_billactionrelatedentity where action_id = %s", DUPLICATE
    )
    assert link_openstates(conn, conn, "il") == {"linked": 0}
    assert il_committees(conn, RULES) == [None, None]

    # Both name Rules: both link.
    os_insert(
        db,
        "opencivicdata_billactionrelatedentity",
        [related(DUPLICATE, IL_RULES, "Rules Committee")],
    )
    assert link_openstates(conn, conn, "il") == {"linked": 2}
    assert il_committees(conn, RULES) == [IL_RULES, IL_RULES]
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]
    assert query(conn, os_runs) == openstates_runs  # no run that is_baseline would count


def il_committees(conn: Any, action: tuple[str, str, str]) -> list[str | None]:
    rows = query(
        conn,
        "select c.source_key from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " left join core.committees c on c.id = a.committee_id"
        " where b.identifier = %s and a.acted_on = %s::date and a.description = %s"
        " order by a.occurrence",
        *action,
    )
    return [r[0] for r in rows]


def os_sql(db: str, sql: str, *params: Any) -> None:
    owner = connect(db, "kestrel")
    try:
        owner.cursor().execute(sql, params)
        owner.commit()
    finally:
        owner.close()


def os_insert(db: str, table: str, records: list[dict[str, Any]]) -> None:
    os_sql(
        db,
        f"insert into os.{table} select * from json_populate_recordset(null::os.{table}, %s::json)",
        json.dumps(records),
    )
