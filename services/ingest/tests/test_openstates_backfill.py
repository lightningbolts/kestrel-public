"""The Open States backfill on fixture rows: counts, backfill silence, idempotency, identity,
dates, and vote sums (AGENTS.md section 6).

Each test module gets a scratch database copied from the migrated local database, with the
Open States tables from tests/fixtures/openstates in `os`. The backfill reads `os` and writes
core as the kestrel_normalizer role, as it does in production.
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, state_chambers
from kestrel_ingest.openstates import report
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state, ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import iter_sessions

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_os_backfill_test"
FIXTURES = Path(__file__).parent / "fixtures" / "openstates"
WA = JURISDICTIONS["wa"]
NE = JURISDICTIONS["ne"]
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)


def connect(user: str, database: str = SCRATCH) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture(scope="module")
def db() -> Iterator[None]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute((FIXTURES / "os_tables.sql").read_text())
        rows = json.loads((FIXTURES / "os_rows.json").read_text())
        for table, records in rows.items():
            cur.execute(
                f"insert into os.{table} select * from json_populate_recordset(null::os.{table},"
                " %s::json)",
                (json.dumps(records),),
            )
        owner.commit()
    finally:
        owner.close()
    yield
    scratch_dbs.release(SCRATCH)


def run_backfill(state: str, **kw: Any) -> dict[str, Any]:
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        return backfill_state(source, target, JURISDICTIONS[state], MANIFEST, "test", **kw)
    finally:
        source.close()
        target.close()


def query(sql: str, *params: Any) -> list[tuple[Any, ...]]:
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return [tuple(r) for r in cur.fetchall()]
    finally:
        conn.close()


def core_counts(jurisdiction_id: str) -> dict[str, int]:
    (row,) = query(
        """select
             (select count(*) from core.bills where jurisdiction_id = %s),
             (select count(*) from core.bill_actions a join core.bills b on b.id = a.bill_id
               where b.jurisdiction_id = %s and a.removed_at is null),
             (select count(*) from core.votes v join core.sessions s on s.id = v.session_id
               where s.jurisdiction_id = %s)""",
        jurisdiction_id,
        jurisdiction_id,
        jurisdiction_id,
    )
    return {"bills": row[0], "actions": row[1], "votes": row[2]}


@pytest.fixture(scope="module")
def first_runs(db: None) -> dict[str, dict[str, Any]]:
    return {"wa": run_backfill("wa"), "ne": run_backfill("ne")}


def test_counts_match_the_dump(first_runs: dict[str, dict[str, Any]]) -> None:
    wa, ne = first_runs["wa"], first_runs["ne"]
    # Washington: 5 Open States bills. HB 12A is rejected, and the two 2025-2026 copies of
    # HB 1000 are one bill, so core has 3. Its shared first action is kept once.
    assert (wa["os_bills"], wa["os_actions"], wa["os_votes"]) == (5, 12, 3)
    assert (wa["bills"], wa["actions"], wa["votes"]) == (3, 10, 3)
    assert (wa["errors"], wa["merged_bills"], wa["status"]) == (1, 1, "partial")
    assert core_counts(WA.id) == {"bills": 3, "actions": 10, "votes": 3}
    assert (ne["os_bills"], ne["os_actions"], ne["os_votes"]) == (1, 7, 2)
    assert core_counts(NE.id) == {"bills": 1, "actions": 7, "votes": 2}
    assert ne["status"] == "succeeded"


def test_backfill_writes_no_events_or_deliveries(first_runs: dict[str, dict[str, Any]]) -> None:
    (row,) = query(
        "select (select count(*) from core.bill_events), (select count(*) from core.event_keys),"
        " (select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end)"  # noqa: E501
    )
    assert row == (0, 0, 0)
    runs = query(
        "select kind, (counts->>'events')::int from ingest.runs where adapter = 'openstates'"
    )
    assert runs and all(r == ("backfill", 0) for r in runs)


def test_every_run_has_its_raw_object(first_runs: dict[str, dict[str, Any]]) -> None:
    rows = query(
        "select count(*) from core.bills b join ingest.raw_objects r on r.id = b.raw_object_id"
        " where r.object_key = %s and r.run_id = b.last_run_id",
        MANIFEST.object_key,
    )
    assert rows == [(4,)]


SNAPSHOT_SQL = (
    "select (select max(changed_at) from core.bills), (select count(*) from core.bill_actions),"
    " (select count(*) from core.vote_casts), (select count(*) from core.bill_source_ids)"
)


def test_second_run_writes_nothing(first_runs: dict[str, dict[str, Any]]) -> None:
    before = query(SNAPSHOT_SQL)
    again = run_backfill("wa")
    assert (again["unchanged"], again.get("inserted", 0), again.get("updated", 0)) == (3, 0, 0)
    assert again["loose_votes_written"] == 0
    assert query(SNAPSHOT_SQL) == before


def test_every_bill_goes_through_the_shared_committer(
    first_runs: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision 0008: the backfill hands each bill to pipeline.commit, the one writer of core
    bills, as a backfill run."""
    from kestrel_ingest.pipeline import commit

    calls: list[tuple[str, str, str]] = []
    real = commit._write

    def spy(conn: Any, snap: Any, run_id: int, run_kind: Any, *rest: Any) -> Any:
        calls.append((snap.source, snap.jurisdiction_id, run_kind))
        return real(conn, snap, run_id, run_kind, *rest)

    monkeypatch.setattr(commit, "_write", spy)
    run_backfill("wa")
    run_backfill("ne")
    wa_bills = core_counts(WA.id)["bills"]
    ne_bills = core_counts(NE.id)["bills"]
    assert sorted(set(calls)) == [
        ("openstates", NE.id, "backfill"),
        ("openstates", WA.id, "backfill"),
    ]
    assert len(calls) == wa_bills + ne_bills


def _forget_hashes(jurisdiction_id: str) -> None:
    """Makes every stored bill of the state look changed, so the next backfill rewrites it."""
    conn = connect("kestrel")
    try:
        conn.cursor().execute(
            "update core.bill_source_ids s set content_hash = '\\x00'::bytea from core.bills b"
            " where b.id = s.bill_id and b.jurisdiction_id = %s",
            (jurisdiction_id,),
        )
        conn.commit()
    finally:
        conn.close()


def _transactions(jurisdiction_id: str) -> int:
    """How many transactions last wrote the state's bills."""
    ((n,),) = query(
        "select count(distinct xmin::text) from core.bills where jurisdiction_id = %s",
        jurisdiction_id,
    )
    return int(n)


def test_a_batch_of_bills_commits_in_one_transaction(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """Decision 0105: the backfill writes many bills per transaction, one batch per session
    at most here, where one bill per transaction was the old cost."""
    bills = core_counts(WA.id)["bills"]
    ((sessions,),) = query(
        "select count(distinct session_id) from core.bills where jurisdiction_id = %s", WA.id
    )
    assert sessions < bills  # else the test cannot tell batches from single bills
    _forget_hashes(WA.id)
    one = run_backfill("wa", batch=1)
    assert one["updated"] == bills
    assert _transactions(WA.id) == bills
    _forget_hashes(WA.id)
    many = run_backfill("wa")
    assert many["updated"] == bills
    assert _transactions(WA.id) == sessions
    assert core_counts(WA.id) == {"bills": 3, "actions": 10, "votes": 3}
    assert query("select count(*) from core.bill_events") == [(0,)]


def test_a_failing_bill_in_a_batch_costs_only_itself(
    first_runs: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bill that fails in the middle of a batch rolls the batch back. The batch is written
    again one bill per transaction: the others go in, the bad one is logged."""
    from kestrel_ingest.pipeline import commit

    real = commit._write
    calls: Counter[str] = Counter()
    seen: list[Any] = []  # (source_key, session) of each bill, in order
    picked: list[str] = []  # the bad bill, then the written bill before it in its batch

    def spy(conn: Any, snap: Any, *rest: Any) -> Any:
        calls[snap.source_key] += 1
        here = (snap.source_key, snap.session_identifier)
        # The bad bill is the first one that follows a bill of its own session.
        if not picked and seen and seen[-1][1] == here[1] and seen[-1][0] != here[0]:
            picked.extend([here[0], seen[-1][0]])
        seen.append(here)
        if picked and snap.source_key == picked[0]:
            raise pg8000.dbapi.DatabaseError({"C": "23505", "M": "duplicate key"})
        return real(conn, snap, *rest)

    bills = core_counts(WA.id)["bills"]
    _forget_hashes(WA.id)
    before = core_counts(WA.id)
    monkeypatch.setattr(commit, "_write", spy)
    result = run_backfill("wa")
    monkeypatch.undo()
    bad, partner = picked
    assert (result["bills_failed"], result["updated"]) == (1, bills - 1)
    assert calls[bad] == 2  # in the batch, then alone: not transient, so not retried
    assert calls[partner] == 2  # rolled back with the batch, then written alone
    assert core_counts(WA.id) == before
    (errors,) = query("select errors from ingest.runs where id = %s", result["run_id"])[0]
    assert any(e["os_id"] == bad and "23505" in e["reason"] for e in errors)
    # The bad bill kept its forgotten hash, so a clean run rewrites it and only it.
    again = run_backfill("wa")
    assert (again["updated"], again["unchanged"], again.get("bills_failed", 0)) == (1, bills - 1, 0)


def test_session_workers_write_what_one_writer_does(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """Decision 0106: --session-workers writes a state's sessions at once, each on a connection
    of its own, and the run counts and core rows come out as with one writer."""
    bills = core_counts(WA.id)["bills"]
    before = core_counts(WA.id)
    _forget_hashes(WA.id)
    opened: list[Any] = []

    def connect_target() -> Any:
        conn = connect("kestrel_normalizer")
        opened.append(conn)
        return conn

    result = run_backfill("wa", session_workers=3, connect_target=connect_target)
    assert opened  # a second session ran on a connection of its own, beside the state's
    assert result["updated"] == bills
    assert result["status"] == first_runs["wa"]["status"]
    for key in ("os_bills", "os_actions", "os_votes", "errors", "bills", "actions", "votes"):
        assert result[key] == first_runs["wa"][key], key
    assert core_counts(WA.id) == before
    assert query("select count(*) from core.bill_events") == [(0,)]
    again = run_backfill("wa", session_workers=3, connect_target=connect_target)
    assert (again["unchanged"], again.get("updated", 0)) == (bills, 0)


def test_session_workers_share_the_state_connection_when_the_pooler_is_full(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """Decision 0106: with no pooler slot to spare, the other sessions wait for the state's own
    connection to come back, instead of waiting on the pooler, and every bill still goes in."""
    bills = core_counts(WA.id)["bills"]
    _forget_hashes(WA.id)
    tries: list[int] = []

    def connect_target() -> Any:
        tries.append(1)
        raise Exception({"M": "max clients reached"})

    started = time.monotonic()
    result = run_backfill("wa", session_workers=3, connect_target=connect_target)
    assert result["updated"] == bills
    assert result["status"] == first_runs["wa"]["status"]
    assert tries  # the pooler was asked, and refused
    assert time.monotonic() - started < 120  # handed back, not waited out


@pytest.mark.parametrize("session_workers", [1, 2])
def test_a_stopped_load_closes_its_run_as_failed(
    first_runs: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch, session_workers: int
) -> None:
    """Decision 0136: SIGTERM (k03.sh stop) sets a stop flag; the load stops before its next
    bill, rolls back the open batch, and closes its run as 'failed' instead of leaving it
    'running'. A session worker stops too."""
    import signal

    from kestrel_ingest.openstates import backfill as bf
    from kestrel_ingest.pipeline import commit

    real = commit._write
    written: list[str] = []

    def spy(conn: Any, snap: Any, *rest: Any) -> Any:
        if not written:
            bf._on_term(signal.SIGTERM, None)  # the signal lands while the first bill writes
        written.append(snap.source_key)
        return real(conn, snap, *rest)

    _forget_hashes(WA.id)
    before = query(
        "select b.id, s.content_hash from core.bills b join core.bill_source_ids s"
        " on s.bill_id = b.id where b.jurisdiction_id = %s order by 1",
        WA.id,
    )
    monkeypatch.setattr(commit, "_write", spy)
    connections: list[Any] = []

    def connect_target() -> Any:
        conn = connect("kestrel_normalizer")
        connections.append(conn)
        return conn

    try:
        with pytest.raises(bf.Stopped):
            run_backfill("wa", session_workers=session_workers, connect_target=connect_target)
    finally:
        bf._stop.clear()
        for conn in connections:  # the load closes the ones it opened; this is for the rest
            try:
                conn.close()
            except Exception:
                pass
    assert len(written) <= session_workers  # each writer stopped before its next bill
    (status, reason) = query(
        "select status, errors->0->>'reason' from ingest.runs"
        " where jurisdiction_id = %s and kind = 'backfill' order by id desc limit 1",
        WA.id,
    )[0]
    assert status == "failed" and reason.startswith("Stopped")
    after = query(
        "select b.id, s.content_hash from core.bills b join core.bill_source_ids s"
        " on s.bill_id = b.id where b.jurisdiction_id = %s order by 1",
        WA.id,
    )
    assert after == before  # the open batch was rolled back
    assert query("select count(*) from core.bill_events") == [(0,)]
    run_backfill("wa")  # store the hashes again for the tests after this one


def test_one_bill_per_key(first_runs: dict[str, dict[str, Any]]) -> None:
    rows = query(
        "select s.identifier, b.identifier, b.stage, b.executive_action, b.enacted_on,"
        " (select count(*) from core.bill_source_ids i where i.bill_id = b.id)"
        " from core.bills b join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s order by 1, 2",
        WA.id,
    )
    assert rows == [
        ("2023-2024", "HB 1000", "in_committee", None, None, 1),
        ("2025-2026", "HB 1000", "enacted", "signed", date(2025, 4, 15), 2),
        ("2025-2026", "SB 5001", "in_committee", None, None, 1),
    ]
    special = query(
        "select c.kind, c.bill_numbering, p.identifier from core.sessions c"
        " join core.sessions p on p.id = c.parent_id where c.identifier = '2025S1'"
    )
    assert special == [("special", False, "2025-2026")]


def test_date_boundary(first_runs: dict[str, dict[str, Any]]) -> None:
    # Signed at 11:30 PM Pacific on April 15; the source wrote 06:30 UTC on April 16.
    rows = query(
        "select acted_on, chamber_id, actor from core.bill_actions"
        " where description = 'Governor signed.'"
    )
    assert rows == [(date(2025, 4, 15), None, "executive")]


def test_repeated_action_on_one_day_is_kept(first_runs: dict[str, dict[str, Any]]) -> None:
    rows = query(
        "select occurrence from core.bill_actions where description like 'Notice of hearing%%'"
        " order by occurrence"
    )
    assert rows == [(1,), (2,)]


def test_vote_positions_and_sums(first_runs: dict[str, dict[str, Any]]) -> None:
    rows = query(
        "select v.motion, v.motion_kind, v.record_kind, v.counts_match, v.committee_id is not null,"
        " array(select c.position from core.vote_casts c where c.vote_id = v.id"
        " order by c.name_raw) from core.votes v order by v.voted_on, v.motion"
    )
    assert rows == [
        ("Confirmation report adopted", "other", "roll_call", None, False, []),
        ("Do pass", "committee", "roll_call", True, True, ["nay", "aye", "aye", "aye"]),
        ("Final Reading", "passage", "roll_call", True, False, ["aye", "aye", "nay"]),
        ("Final Passage", "passage", "roll_call", None, False, []),
        ("Final Passage", "passage", "roll_call", False, False, ["aye"]),
    ]
    # Every stored roll call whose casts match equals its reported counts.
    mismatched = query(
        """select v.source_key from core.votes v
           where v.counts_match and exists (
             select 1 from jsonb_each_text(v.reported_counts) r
             where r.value::int <> (select count(*) from core.vote_casts c where c.vote_id = v.id
               and c.position = case r.key when 'yes' then 'aye' when 'no' then 'nay'
                 when 'not voting' then 'not_voting' when 'abstain' then 'present'
                 else r.key end))"""
    )
    assert mismatched == []


def test_unicameral_override(first_runs: dict[str, dict[str, Any]]) -> None:
    rows = query(
        "select identifier, origin_chamber_id, stage, executive_action from core.bills"
        " where jurisdiction_id = %s",
        NE.id,
    )
    assert rows == [("LB 1", "ne-legislature", "enacted", "veto_overridden")]


@pytest.mark.parametrize("abbr", sorted(set(JURISDICTIONS) & set(BY_ABBR)))
def test_one_house_chamber_matches_the_seed(abbr: str) -> None:
    """Open States bills and votes use the chamber ids backfill/seed.py seeds ('dc-council')."""
    j = JURISDICTIONS[abbr]
    seeded = {c.id for c in state_chambers(BY_ABBR[abbr])}
    for classification in ("lower", "upper") if not j.unicameral else ("legislature", "upper"):
        assert j.chamber_id(classification) in seeded


@pytest.mark.parametrize("seed_first", [True, False])
def test_dc_chamber_in_either_load_order(db: None, seed_first: bool) -> None:
    dc = JURISDICTIONS["dc"]
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute("delete from core.chambers where jurisdiction_id = %s", (dc.id,))
        owner.commit()
    finally:
        owner.close()
    conn = connect("kestrel_normalizer")
    try:
        if seed_first:
            ensure_state(conn, "dc")
            ensure_jurisdiction(conn, dc, {"legislature": "Council of the District of Columbia"})
        else:
            ensure_jurisdiction(conn, dc, {"legislature": "Council of the District of Columbia"})
            ensure_state(conn, "dc")
        conn.commit()
    finally:
        conn.close()
    rows = query("select id from core.chambers where jurisdiction_id = %s", dc.id)
    assert rows == [("dc-council",)]
    assert dc.chamber_id("legislature") == "dc-council"


def test_casts_link_after_people_load(first_runs: dict[str, dict[str, Any]]) -> None:
    """Votes first, people second, the same dump again: the unchanged bills' casts are linked
    and no bill's changed_at moves (rule 4)."""
    linked = "select c.name_raw from core.vote_casts c where c.person_id is not null order by 1"
    before = query("select id, changed_at from core.bills order by id")
    unlinked = query(linked)
    owner = connect("kestrel")
    try:
        owner.cursor().execute(
            "insert into core.people (ocd_person_id, full_name, sort_name) values"
            " ('ocd-person/3493a2f6-6dc4-502e-8a27-d1c2d84007be', 'Davina Fey', 'Fey, Davina'),"
            " ('ocd-person/eac995e7-104d-502c-a01f-6e149194be88', 'Test King', 'King, Test')"
            " on conflict (ocd_person_id) do nothing"
        )
        owner.commit()
    finally:
        owner.close()
    again = run_backfill("wa")
    assert again["unchanged"] == 3
    assert sorted(set(query(linked)) - set(unlinked)) == [("Fey",), ("King",)]
    assert query("select id, changed_at from core.bills order by id") == before


def test_relinked_casts_get_party_from_the_role(first_runs: dict[str, dict[str, Any]]) -> None:
    """Decision 0053: a cast linked by OCD id takes party and district from the person's role
    in the vote's chamber, both on a relink and for casts linked earlier with no party."""
    fey = "ocd-person/3493a2f6-6dc4-502e-8a27-d1c2d84007be"
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute(
            "insert into core.people (ocd_person_id, full_name, sort_name)"
            " values (%s, 'Davina Fey', 'Fey, Davina') on conflict (ocd_person_id) do nothing",
            (fey,),
        )
        cur.execute("select id from core.people where ocd_person_id = %s", (fey,))
        pid = cur.fetchone()[0]
        for chamber in ("wa-lower", "wa-upper"):
            cur.execute(
                "insert into core.person_roles (person_id, chamber_id, party, start_date)"
                " values (%s, %s, 'Democratic', '2020-01-01')",
                (pid, chamber),
            )
        owner.commit()
    finally:
        owner.close()
    before = query("select id, changed_at from core.bills order by id")
    run_backfill("wa")
    rows = query("select party_at_vote from core.vote_casts where person_id = %s", pid)
    assert rows and all(r[0] == "Democratic" for r in rows)
    assert query("select id, changed_at from core.bills order by id") == before


def test_written_casts_get_party_from_the_role(first_runs: dict[str, dict[str, Any]]) -> None:
    """Decision 0136: a vote the backfill writes (a new or changed bill) replaces its casts, and
    each cast linked by OCD id takes party and district from the role at once. Open States
    vote keys are OCD ids ('ocd-vote/...'), not 'openstates:...'."""
    fey = "ocd-person/3493a2f6-6dc4-502e-8a27-d1c2d84007be"
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute(
            "insert into core.people (ocd_person_id, full_name, sort_name)"
            " values (%s, 'Davina Fey', 'Fey, Davina') on conflict (ocd_person_id) do nothing",
            (fey,),
        )
        cur.execute("select id from core.people where ocd_person_id = %s", (fey,))
        pid = cur.fetchone()[0]
        for chamber in ("wa-lower", "wa-upper"):
            cur.execute(
                "insert into core.person_roles (person_id, chamber_id, party, start_date)"
                " select %s, %s, 'Democratic', '2020-01-01' where not exists (select 1"
                " from core.person_roles where person_id = %s and chamber_id = %s)",
                (pid, chamber, pid, chamber),
            )
        owner.commit()
    finally:
        owner.close()
    _forget_hashes(WA.id)  # every bill is written again, votes and casts included
    result = run_backfill("wa")
    assert result["updated"] == core_counts(WA.id)["bills"] and result["events"] == 0
    rows = query(
        "select c.party_at_vote, v.source_key from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id where c.person_id = %s",
        pid,
    )
    assert rows and all(r[1].startswith("ocd-vote/") for r in rows)
    assert all(r[0] == "Democratic" for r in rows)


def versions_of(identifier: str) -> list[tuple[Any, ...]]:
    return query(
        "select v.source_version_key, v.version_label, v.version_date, v.ordinal, v.url,"
        " v.media_type from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.identifier = %s and v.removed_at is null order by v.ordinal",
        identifier,
    )


def test_backfill_writes_versions_with_no_events_or_jobs(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """K-47: each version with a link is stored, PDF first; one with no link is left out. A
    backfill queues each version's text job at the backlog's priority (decision 0312, which
    replaced 0046's later queueing) and writes no event."""
    assert versions_of("LB 1") == [
        (
            "Introduced|2025-01-08",
            "Introduced",
            date(2025, 1, 8),
            1,
            "https://nebraskalegislature.gov/FloorDocs/109/PDF/Intro/LB1.pdf",
            "application/pdf",
        ),
        (
            "Final Reading|2025-04-01",
            "Final Reading",
            date(2025, 4, 1),
            2,
            "https://nebraskalegislature.gov/FloorDocs/109/PDF/Final/LB1.pdf",
            "application/pdf",
        ),
    ]
    (row,) = query(
        "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " join core.sessions s on s.id = b.session_id"
        " where b.identifier = 'HB 1000' and s.identifier = '2025-2026'"
        " and v.url like '%%/Pdf/Bills/House%%20Bills/1000.pdf'"
    )
    assert row == (1,)
    # Decision 0312: each stored version gets its text job, behind live work (5), at its bill's
    # backlog tier. Still no event.
    (jobs,) = query(
        "select count(*), count(*) filter (where j.priority between 6 and 8)"
        " from ingest.jobs j where j.kind = 'fetch_text'"
    )
    (versions,) = query("select count(*) from core.bill_versions where removed_at is null")
    assert jobs[0] > 0 and jobs[0] == jobs[1]
    assert jobs[0] <= versions[0]
    assert query(
        "select count(*) from core.bill_versions v where v.removed_at is null and not exists"
        " (select 1 from ingest.jobs j where j.kind = 'fetch_text'"
        "  and j.dedupe_key = 'fetch_text:' || v.id::text)"
    ) == [(0,)]
    assert query("select count(*) from core.bill_events") == [(0,)]


def test_a_state_loaded_before_versions_gets_them_silently(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """Decision 0057: a state the backfill loaded before it read versions has bills whose
    stored hash predates them. --missing-versions picks it; the rerun writes the versions as
    a backfill, with no events, and the state is then no longer picked."""
    from kestrel_ingest.openstates.backfill import versionless_states

    expected = versions_of("LB 1")
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(
            "delete from core.bill_versions where bill_id in"
            " (select id from core.bills where jurisdiction_id = %s)",
            (NE.id,),
        )
        cur.execute(  # the hash the reader gave before it read versions
            "update core.bill_source_ids set content_hash = decode('00', 'hex')"
            " where source = 'openstates' and bill_id in"
            " (select id from core.bills where jurisdiction_id = %s)",
            (NE.id,),
        )
        conn.commit()
    finally:
        conn.close()
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        assert versionless_states(source, target, [WA, NE]) == [NE]
        again = run_backfill("ne")
        assert again["updated"] == 1 and again["events"] == 0
        assert versions_of("LB 1") == expected
        assert versionless_states(source, target, [WA, NE]) == []
    finally:
        source.close()
        target.close()
    assert query("select count(*) from core.bill_events") == [(0,)]
    assert run_backfill("ne")["unchanged"] == 1  # and a second pass writes nothing


def test_a_partly_versioned_state_still_gets_its_dump_only_bills_versions(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """Decision 0057: a live run can give some of a state's bills versions while bills only the
    dump holds have none. The state is still picked, per bill, and the rerun fills the dump-only
    bill. Bills the dump lists no linked version for (the other Washington bills) never pick it,
    so a filled state is not picked again."""
    from kestrel_ingest.openstates.backfill import versionless_states

    expected = versions_of("HB 1000")
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(  # SB 5001 has a version from a live run
            "insert into core.bill_versions (bill_id, source_version_key, version_label,"
            " ordinal, url) select id, 'live|2025-01-20', 'Live', 1, 'https://example.test/l.pdf'"
            " from core.bills where jurisdiction_id = %s and identifier = 'SB 5001'",
            (WA.id,),
        )
        cur.execute(  # HB 1000, only in the dump, was loaded before versions were read
            "delete from core.bill_versions where bill_id in (select id from core.bills"
            " where jurisdiction_id = %s and identifier = 'HB 1000')",
            (WA.id,),
        )
        cur.execute(
            "update core.bill_source_ids set content_hash = decode('00', 'hex')"
            " where source = 'openstates' and bill_id in (select id from core.bills"
            " where jurisdiction_id = %s and identifier = 'HB 1000')",
            (WA.id,),
        )
        conn.commit()
    finally:
        conn.close()
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        assert versionless_states(source, target, [WA, NE]) == [WA]
        again = run_backfill("wa")
        assert again["events"] == 0 and again["updated"] >= 1
        assert versions_of("HB 1000") == expected
        assert versions_of("SB 5001")[0][0] == "live|2025-01-20"  # unchanged bill untouched
        assert versionless_states(source, target, [WA, NE]) == []
    finally:
        source.close()
        target.close()
        conn = connect("kestrel")
        try:
            conn.cursor().execute(
                "delete from core.bill_versions where source_version_key = 'live|2025-01-20'"
            )
            conn.commit()
        finally:
            conn.close()
    assert query("select count(*) from core.bill_events") == [(0,)]


def test_size_report(first_runs: dict[str, dict[str, Any]]) -> None:
    source, target = connect("kestrel"), connect("kestrel")
    try:
        text = report.build_report(source, target, MANIFEST)
    finally:
        source.close()
        target.close()
    assert "| wa | 5 | 3 | 12 | 10 | 3 | 3 | 1 | 1 | yes |" in text
    assert "| ne | 1 | 1 | 7 | 7 | 2 | 2 | 0 | 0 | yes |" in text


def test_changed_bill_is_rewritten_without_events(first_runs: dict[str, dict[str, Any]]) -> None:
    """Runs last: it edits the os rows. A changed title and a withdrawn action update the bill,
    move changed_at, and mark the action removed, and still no event is written."""
    sb = "select changed_at from core.bills where identifier = 'SB 5001'"
    (before,) = query(sb)
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(
            "update os.opencivicdata_bill set title = 'Concerning public records requests.'"
            " where identifier = 'SB 5001'"
        )
        cur.execute(
            "delete from os.opencivicdata_billaction where description like 'By resolution%%'"
            " and bill_id = (select id from os.opencivicdata_bill where identifier = 'SB 5001')"
        )
        conn.commit()
    finally:
        conn.close()
    again = run_backfill("wa")
    assert (again["updated"], again["unchanged"]) == (1, 2)
    (after,) = query(sb)
    assert after[0] > before[0]
    removed = query(
        "select a.description from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " where b.identifier = 'SB 5001' and a.removed_at is not null"
    )
    assert removed == [("By resolution, reintroduced and retained in present status.",)]
    assert query("select count(*) from core.bill_events") == [(0,)]


@pytest.mark.parametrize(
    ("since", "expected"),
    [(None, 3), (2024, 3), (2025, 2), (2027, 0)],
)
def test_since_skips_sessions_that_end_earlier(db: None, since: int | None, expected: int) -> None:
    # WA's fixture sessions: 2023-2024 (ends 2024), 2025-2026, and the 2025 special session.
    source = connect("kestrel_normalizer")
    try:
        groups = [r.group.os_sessions for r in iter_sessions(source, WA, since)]
    finally:
        source.close()
    assert sum(len(g) for g in groups) == expected


def test_a_state_with_live_runs_keeps_its_live_bills(first_runs: dict[str, dict[str, Any]]) -> None:
    """Decision 0043: once the live runner scrapes a state (Oregon), its bills in core are newer
    than the dump. A backfill keeps them as they are and loads only the bills core lacks. The
    live copy is found by bill identity (rule 6), not by Open States id: the dump and the live
    os database give the same bill different random ids."""
    title = "select title, changed_at from core.bills where identifier = 'LB 1'"
    dump_id, live_id = "ocd-bill/d5fe32b7-5e87-56ea-8e08-14a56722a41a", "ocd-bill/live-lb1"
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version, status)"
            " values ('openstates', %s, 'live', 'test', 'succeeded') returning id",
            (NE.id,),
        )
        (live_run,) = cur.fetchone()
        # Core's LB 1 as the live runner wrote it: its raw object is a live scrape, and its
        # Open States id is the live database's, not the dump's.
        cur.execute(
            "insert into ingest.raw_objects (run_id, source, url, http_status, media_type, bytes,"
            " sha256, object_key) values (%s, 'openstates', 'openstates-scrape://ne/bills', 200,"
            " 'application/gzip', 1, '\\x00', 'test') returning id",
            (live_run,),
        )
        (live_raw,) = cur.fetchone()
        cur.execute("select raw_object_id from core.bills where identifier = 'LB 1'")
        (dump_raw,) = cur.fetchone()
        cur.execute(
            "update core.bills set raw_object_id = %s where identifier = 'LB 1'", (live_raw,)
        )
        cur.execute(
            "update core.bill_source_ids set source_key = %s where source_key = %s",
            (live_id, dump_id),
        )
        cur.execute(
            "update os.opencivicdata_bill set title = 'An older title' where identifier = 'LB 1'"
        )
        owner.commit()
        before = query(title)
        again = run_backfill("ne")
        assert (again["kept_live"], again.get("updated", 0), again.get("inserted", 0)) == (1, 0, 0)
        assert query(title) == before
        assert query("select count(*) from core.bills where identifier = 'LB 1'") == [(1,)]
        assert query("select count(*) from core.bill_events") == [(0,)]

        # A bill the dump wrote (no live scrape since) is loaded from the dump as before.
        cur.execute(
            "update core.bills set raw_object_id = %s where identifier = 'LB 1'", (dump_raw,)
        )
        owner.commit()
        again = run_backfill("ne")
        assert (again.get("kept_live", 0), again["updated"]) == (0, 1)
        assert query("select title from core.bills where identifier = 'LB 1'") == [
            ("An older title",)
        ]
    finally:
        owner.rollback()
        cur = owner.cursor()
        cur.execute(
            "update core.bills set raw_object_id = %s where identifier = 'LB 1'", (dump_raw,)
        )
        cur.execute("delete from ingest.raw_objects where url = 'openstates-scrape://ne/bills'")
        cur.execute("delete from ingest.runs where id = %s", (live_run,))
        owner.commit()
        owner.close()


def test_unlinked_picks_states_with_unlinked_casts_and_legislators(
    first_runs: dict[str, dict[str, Any]],
) -> None:
    """--unlinked (decision 0053): a state is re-read only when some of its Open States casts
    have no person and core holds legislators for it."""
    from kestrel_ingest.openstates.backfill import unlinked_states

    with_unlinked = {
        r[0]
        for r in query(
            "select distinct s.jurisdiction_id from core.vote_casts c"
            " join core.votes v on v.id = c.vote_id join core.sessions s on s.id = v.session_id"
            " where c.person_id is null and v.source_key like %s",
            "ocd-vote/%",
        )
    }
    assert WA.id in with_unlinked
    target = connect("kestrel_normalizer")
    try:
        with_roles = {
            r[0]
            for r in query(
                "select distinct ch.jurisdiction_id from core.person_roles r"
                " join core.chambers ch on ch.id = r.chamber_id"
            )
        }
        expected = [j for j in (WA, NE) if j.id in with_unlinked and j.id in with_roles]
        assert unlinked_states(target, [WA, NE]) == expected
        owner = connect("kestrel")
        try:
            cur = owner.cursor()
            cur.execute(
                "insert into core.people (full_name, sort_name) values ('Role Holder', 'Holder')"
                " returning id"
            )
            pid = cur.fetchone()[0]
            cur.execute(
                "insert into core.person_roles (person_id, chamber_id, party, start_date)"
                " values (%s, 'wa-lower', 'Democratic', '2025-01-13')",
                (pid,),
            )
            owner.commit()
        finally:
            owner.close()
        assert WA in unlinked_states(target, [WA, NE])
    finally:
        target.close()


# Decision 0075: a bill that keeps hitting a statement or lock timeout is retried, then logged,
# and the state goes on; --jobs loads states in processes of their own.


def _timeout() -> Exception:
    return pg8000.dbapi.DatabaseError(
        {"S": "ERROR", "C": "57014", "M": "canceling statement due to statement timeout"}
    )


def test_a_bill_that_times_out_is_retried_then_logged(
    first_runs: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kestrel_ingest.openstates import backfill
    from kestrel_ingest.pipeline import commit

    real = commit._write
    calls: Counter[str] = Counter()
    keys: list[str] = []

    def flaky(conn: Any, snap: Any, *kw: Any) -> Any:
        if not keys:
            keys.append(snap.source_key)  # this bill always times out
        elif len(keys) == 1 and snap.source_key != keys[0]:
            keys.append(snap.source_key)  # this one times out once
        calls[snap.source_key] += 1
        if snap.source_key == keys[0] or (snap.source_key == keys[1] and calls[keys[1]] == 1):
            raise _timeout()
        return real(conn, snap, *kw)

    monkeypatch.setattr(commit, "_write", flaky)
    monkeypatch.setattr(backfill.time, "sleep", lambda _s: None)
    # with_retries took time.sleep as its default when it was defined, so patch that too:
    # otherwise every failing pass really waits out the 5+10+20+40 s backoff.
    monkeypatch.setitem(backfill.with_retries.__kwdefaults__, "sleep", lambda _s: None)
    before = core_counts(WA.id)
    result = run_backfill("wa")
    assert result["status"] == "partial"
    assert result["bills_failed"] == 1
    # One try in the batch, then RETRIES + 1 alone (decision 0105).
    assert calls[keys[0]] == backfill.RETRIES + 2
    assert calls[keys[1]] == 2
    assert result["unchanged"] == first_runs["wa"]["bills"] - 1
    (errors,) = query("select errors from ingest.runs where id = %s", result["run_id"])[0]
    assert any(e["os_id"] == keys[0] and "57014" in e["reason"] for e in errors)
    assert core_counts(WA.id) == before


def test_a_non_transient_error_is_not_retried() -> None:
    from kestrel_ingest.openstates.backfill import with_retries

    class Conn:
        rollbacks = 0

        def rollback(self) -> None:
            self.rollbacks += 1

    conn, tries = Conn(), []

    def bad() -> None:
        tries.append(1)
        raise pg8000.dbapi.DatabaseError({"C": "23505", "M": "duplicate key"})

    with pytest.raises(pg8000.dbapi.DatabaseError):
        with_retries(conn, bad, sleep=lambda _s: None)
    assert len(tries) == 1 and conn.rollbacks == 1


def test_jobs_load_states_in_parallel(
    first_runs: dict[str, dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kestrel_ingest.openstates import backfill

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST.__dict__))
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{SCRATCH}"
    monkeypatch.setenv("OS_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("KESTREL_CODE_VERSION", "test")
    before = {s: core_counts(JURISDICTIONS[s].id) for s in ("wa", "ne")}
    (last,) = query("select coalesce(max(id), 0) from ingest.runs")[0]
    assert (
        backfill.main(
            ["--manifest", str(manifest), "--state", "wa", "--state", "ne", "--jobs", "2"]
        )
        == 0
    )
    runs = query(
        "select jurisdiction_id, status from ingest.runs where id > %s and kind = 'backfill'"
        " order by jurisdiction_id",
        last,
    )
    assert sorted(r[0] for r in runs) == sorted([WA.id, NE.id])
    # Washington's fixture has a bill Open States cannot read, so its runs end 'partial'.
    assert {r[1] for r in runs} <= {"succeeded", "partial"}
    assert {s: core_counts(JURISDICTIONS[s].id) for s in ("wa", "ne")} == before


def test_skip_done_leaves_out_states_that_succeeded_from_this_dump(
    first_runs: dict[str, dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0086: a load moved part way through starts again only where it stopped.
    from kestrel_ingest.openstates import backfill

    assert first_runs["ne"]["status"] == "succeeded"
    assert first_runs["wa"]["status"] == "partial"  # a bill Open States cannot read
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{SCRATCH}"
    monkeypatch.setenv("OS_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("KESTREL_CODE_VERSION", "test")
    args = ["--state", "wa", "--state", "ne", "--skip-done"]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST.__dict__))
    (last,) = query("select coalesce(max(id), 0) from ingest.runs")[0]
    assert backfill.main(["--manifest", str(manifest), *args]) == 0
    loaded = query("select jurisdiction_id from ingest.runs where id > %s", last)
    assert {r[0] for r in loaded} == {WA.id}  # Nebraska succeeded from this dump

    # Another month's dump has a different SHA-256, so every state loads again.
    other = tmp_path / "other.json"
    other.write_text(json.dumps(MANIFEST.__dict__ | {"sha256": "11" * 32}))
    (last,) = query("select coalesce(max(id), 0) from ingest.runs")[0]
    assert backfill.main(["--manifest", str(other), *args]) == 0
    loaded = query("select jurisdiction_id from ingest.runs where id > %s", last)
    assert {r[0] for r in loaded} == {WA.id, NE.id}


def test_largest_states_start_first(db: None) -> None:
    from kestrel_ingest.openstates.backfill import largest_first

    source = connect("kestrel_normalizer")
    try:
        cur = source.cursor()
        cur.execute(
            "select s.jurisdiction_id, count(*) from os.opencivicdata_bill b"
            " join os.opencivicdata_legislativesession s on s.id = b.legislative_session_id"
            " group by 1"
        )
        sizes = dict(cur.fetchall())
        order = largest_first(source, [NE, WA])
    finally:
        source.close()
    assert [sizes.get(j.id, 0) for j in order] == sorted(
        (sizes.get(j.id, 0) for j in order), reverse=True
    )


@pytest.mark.parametrize(("failing_passes", "code"), [(1, 0), (2, 1)])
def test_a_skipped_bill_runs_again_and_still_failing_exits_1(
    first_runs: dict[str, dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failing_passes: int,
    code: int,
) -> None:
    # A state that skipped a bill runs once more; the K-03 job marks the month done only on 0.
    from kestrel_ingest.openstates import backfill
    from kestrel_ingest.pipeline import commit

    real = commit._write
    runs: list[int] = []
    target: list[str] = []

    def flaky(conn: Any, snap: Any, run_id: int, *rest: Any) -> Any:
        if not target:
            target.append(snap.source_key)
        if run_id not in runs:
            runs.append(run_id)
        if snap.source_key == target[0] and len(runs) <= failing_passes:
            raise _timeout()
        return real(conn, snap, run_id, *rest)

    monkeypatch.setattr(commit, "_write", flaky)
    monkeypatch.setattr(backfill.time, "sleep", lambda _s: None)
    # with_retries took time.sleep as its default when it was defined, so patch that too:
    # otherwise every failing pass really waits out the 5+10+20+40 s backoff.
    monkeypatch.setitem(backfill.with_retries.__kwdefaults__, "sleep", lambda _s: None)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST.__dict__))
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{SCRATCH}"
    monkeypatch.setenv("OS_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("KESTREL_CODE_VERSION", "test")
    assert backfill.main(["--manifest", str(manifest), "--state", "wa"]) == code
    assert len(runs) == 2


# Nothing listens on port 1, so a connection there fails at once, with no database.
DEAD_URL = "postgres://kestrel_normalizer:x@127.0.0.1:1/none"


def test_a_state_that_cannot_connect_fails_alone(tmp_path: Path) -> None:
    # On 2026-11-25 a --jobs worker's connect hit the pooler's client cap. The error escaped
    # load_state, so the state was never retried and the command would crash once every other
    # state finished. A failed connect is a failed state like any other.
    from kestrel_ingest.openstates import backfill

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST.__dict__))
    work = [(s, str(manifest), "test", None, DEAD_URL, DEAD_URL) for s in ("wa", "ne")]
    result = backfill.load_state(*work[0])
    assert result["state"] == "wa" and result["status"] == "failed"
    assert backfill._load_all(work, 1) == ["ne", "wa"]
    assert backfill._load_all(work, 2) == ["ne", "wa"]


def test_a_full_pooler_is_waited_out() -> None:
    from kestrel_ingest.openstates.backfill import connect_waiting

    full = pg8000.dbapi.DatabaseError(
        {"C": "XX000", "M": "(EMAXCONNSESSION) max clients reached in session mode"}
    )
    tries: list[str] = []

    def flaky(url: str) -> str:
        tries.append(url)
        if len(tries) < 3:
            raise full
        return "conn"

    assert connect_waiting("u", connect=flaky, sleep=lambda _s: None) == "conn"
    assert len(tries) == 3

    # Any other error, or a pooler still full when the wait runs out, is raised.
    def refused(url: str) -> str:
        raise pg8000.dbapi.InterfaceError("connection refused")

    with pytest.raises(pg8000.dbapi.InterfaceError):
        connect_waiting("u", connect=refused, sleep=lambda _s: None)

    def always_full(url: str) -> str:
        raise full

    with pytest.raises(pg8000.dbapi.DatabaseError):
        connect_waiting("u", connect=always_full, sleep=lambda _s: None, wait=10)


def test_a_backfill_run_records_its_owner(first_runs: dict[str, dict[str, Any]]) -> None:
    """Decision 0110: the run records its host and process id, so the stale-run sweep leaves a
    live backfill alone, and stops being tracked once its close is committed."""
    import os

    from kestrel_ingest.pipeline import run_guard

    result = run_backfill("wa")
    (pid,) = query("select pid from ingest.runs where id = %s", result["run_id"])[0]
    assert pid == os.getpid()
    assert result["run_id"] not in run_guard.open_runs()
