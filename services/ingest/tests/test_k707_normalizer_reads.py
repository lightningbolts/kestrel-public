"""K-707: the normalizer reads each lookup once per run, and only the rows it needs
(decision 0688).

Each test counts the statements and the rows a call sends, through a connection whose cursors
log them (`Counted`), or reads the plan with EXPLAIN. Every one fails on the code before K-707:

- congress.live: the people map was read whole on every run; now only the bioguide ids a
  payload names are read, once each per run.
- committee_refs: LOAD_COMMITTEES ran once per bill; now once per run and (jurisdiction,
  session), read again after this process writes a committee or a hearing, never kept from a
  rolled-back transaction, and read again once for a name that fits none.
- cast_names: a vote whose casts are all linked sends no casts, and the seated members are
  read once per (chamber, date), not once per vote.
- commit.drop_stored_repeats and recount_votes read only the votes that can change.
- commit.clear_version_text deletes a minhash row through the primary key, not a scan.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.congress import live as congress_live
from kestrel_ingest.congress.live import BILLSTATUS_ADAPTER, BillstatusAdapter
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline import cast_names
from kestrel_ingest.pipeline import commit as committer
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import (
    clear_version_text,
    commit_snapshot,
    drop_stored_repeats,
    recount_votes,
    write_committees,
    write_held_hearing,
    write_vote,
)
from kestrel_ingest.pipeline.committee_refs import (
    LOAD_COMMITTEES,
    committee_scope,
    committees,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    VersionSnap,
    VoteSnap,
)

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k707_test"
AL = JURISDICTIONS["al"]
K07 = Path(__file__).parent / "fixtures" / "k07"
TODAY = date(2026, 11, 20)


# --- counting -----------------------------------------------------------------------------------


class Counted:
    """A connection whose cursors log each statement and the rows it returned."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.log: list[list[Any]] = []  # [sql, rows]

    def cursor(self) -> _CountingCursor:
        return _CountingCursor(self, self._conn.cursor())

    def rows_of(self, sql: str) -> list[int]:
        return [n for s, n in self.log if s == sql]

    @property
    def rows(self) -> int:
        return sum(n for _, n in self.log)

    def __getattr__(self, name: str) -> Any:  # commit, rollback, _in_transaction
        return getattr(self._conn, name)


class _CountingCursor:
    def __init__(self, owner: Counted, cur: Any) -> None:
        self._owner = owner
        self._cur = cur

    def execute(self, sql: str, args: Any = (), stream: Any = None) -> Any:
        self._owner.log.append([sql, 0])
        return self._cur.execute(sql, args)

    def fetchall(self) -> Any:
        rows = self._cur.fetchall()
        self._owner.log[-1][1] += len(rows)
        return rows

    def fetchone(self) -> Any:
        row = self._cur.fetchone()
        if row is not None:
            self._owner.log[-1][1] += 1
        return row

    def __getattr__(self, name: str) -> Any:  # rowcount, description
        return getattr(self._cur, name)


# --- database -----------------------------------------------------------------------------------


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
        ensure_jurisdiction(c, AL, {})
        c.commit()
        query(
            c,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date) values (%s, '2025rs', '2025 Regular Session', 'regular', true,"
            " '2025-02-04')",
            AL.id,
        )
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


def session_id(conn: Any) -> str:
    ((sid,),) = query(
        conn,
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = '2025rs'",
        AL.id,
    )
    return str(sid)


def committee(conn: Any, name: str, chamber: str = "al-upper") -> str:
    ((cid,),) = query(
        conn,
        "insert into core.committees (jurisdiction_id, chamber_id, name, kind)"
        " values (%s, %s, %s, 'policy') returning id::text",
        AL.id,
        chamber,
        name,
    )
    return str(cid)


def member(conn: Any, full: str, given: str, family: str, start: str = "2022-11-09") -> str:
    ((pid,),) = query(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name)"
        " values (%s, %s, %s, %s) returning id::text",
        full,
        given,
        family,
        f"{family}, {given}",
    )
    query(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, 'al-upper', 'Republican', %s)",
        pid,
        start,
    )
    return str(pid)


# --- 1. Congress people, by the ids a payload names ------------------------------------------


def test_a_billstatus_run_reads_only_the_people_its_payloads_name(conn: Any) -> None:
    named = {"O000177", "M001204"}  # two of the file's four sponsors are stored
    pids = {}
    for bioguide in [*sorted(named), "K707X01", "K707X02", "K707X03"]:
        ((pid,),) = query(
            conn,
            "insert into core.people (full_name, given_name, family_name, sort_name, bioguide_id)"
            " values (%s, 'A', %s, %s, %s) returning id::text",
            f"A {bioguide}",
            bioguide,
            f"{bioguide}, A",
            bioguide,
        )
        pids[bioguide] = str(pid)
    ((stored,),) = query(conn, "select count(*) from core.people where bioguide_id is not null")
    counted = Counted(conn)
    people = congress_live._people(counted)
    adapter = BillstatusAdapter(None, people, today=TODAY)  # type: ignore[arg-type]
    # Nothing is read before a payload asks (before K-707: every person with a bioguide id).
    assert counted.log == []
    body = (K07 / "billstatus" / "BILLSTATUS-119hr1945.xml").read_bytes()
    raw = RawObject(
        RawRef(BILLSTATUS_ADAPTER, "hr1945"),
        (RawPart("billstatus", "test://hr1945", datetime.now(UTC), 200, "text/xml", body),),
    )
    snap = adapter.parse(raw)[0]
    assert len(counted.log) == 1
    assert counted.rows == 2 < stored
    assert {s.person_id for s in snap.sponsors} - {None} == {pids[b] for b in named}
    # The same members in a later payload of the run are not read again.
    adapter.parse(raw)
    assert len(counted.log) == 1


def test_a_house_roll_call_reads_its_members_in_one_statement(conn: Any) -> None:
    counted = Counted(conn)
    people = congress_live._people(counted)
    people.load_payload((K07 / "house" / "roll001.xml").read_bytes())
    assert len(counted.log) == 1
    # A lookup the payload did not name is read alone, once; a missing id is remembered.
    assert people.get("K707X01") is not None
    assert people.get("Z999999") is None
    assert people.get("Z999999") is None
    assert len(counted.log) == 3


# --- 2. The committee list, once per run ------------------------------------------------------


_bodies = iter(range(1_000_000))


def commit_bill(
    conn: Any, store: LocalRawStore, run_id: int, number: int, text: str
) -> list[str | None]:
    snap = BillSnapshot(
        source="k707-test",
        source_key=f"k707-test/al/2025rs/SB {number}",
        jurisdiction_id=AL.id,
        session_identifier="2025rs",
        bill_type="SB",
        base_number=number,
        identifier=f"SB {number}",
        origin_chamber_id="al-upper",
        title="Courts; revise",
        introduced_on=date(2025, 2, 4),
        actions=(
            ActionSnap(
                acted_on=date(2025, 2, 4),
                chamber_id="al-upper",
                description=text,
                classification=("referral-committee",),
            ),
        ),
    )
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                "body",
                f"test://{snap.source_key}",
                datetime.now(UTC),
                200,
                "application/json",
                f"k707 {next(_bodies)}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    done = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=AL.timezone
    )
    return [
        r[0]
        for r in query(
            conn,
            "select committee_id::text from core.bill_actions where bill_id = %s",
            done.bill_id,
        )
    ]


def test_the_committer_reads_the_committee_list_once_per_run(
    conn: Any, store: LocalRawStore
) -> None:
    judiciary = committee(conn, "Judiciary")
    counted = Counted(conn)
    run_id = start_run(conn, "k707-test", AL.id, "backfill")
    assert commit_bill(counted, store, run_id, 1, "Referred to Judiciary") == [judiciary]
    assert commit_bill(counted, store, run_id, 2, "Referred to Judiciary") == [judiciary]
    assert len(counted.rows_of(LOAD_COMMITTEES)) == 1  # before K-707: once per bill
    # A committee another process stores during the run still resolves: the name fits none
    # on the list, so the list is read once more.
    rules = committee(conn, "Rules")
    assert commit_bill(counted, store, run_id, 3, "Referred to Rules") == [rules]
    assert len(counted.rows_of(LOAD_COMMITTEES)) == 2
    assert commit_bill(counted, store, run_id, 4, "Referred to Rules") == [rules]
    # A name that fits nothing is read again once in the run, not once per bill.
    assert commit_bill(counted, store, run_id, 5, "Referred to Nowhere") == [None]
    assert commit_bill(counted, store, run_id, 6, "Referred to Nowhere") == [None]
    assert len(counted.rows_of(LOAD_COMMITTEES)) == 3
    # A new run reads the list again.
    next_run = start_run(conn, "k707-test", AL.id, "backfill")
    assert commit_bill(counted, store, next_run, 7, "Referred to Rules") == [rules]
    assert len(counted.rows_of(LOAD_COMMITTEES)) == 4


def test_an_own_write_is_seen_and_a_rolled_back_one_is_not_kept(conn: Any) -> None:
    sid = session_id(conn)
    counted = Counted(conn)
    run_id = start_run(conn, "k707-test", AL.id, "backfill")

    def names() -> set[str]:
        return {c.name for c in committees(counted.cursor(), AL.id, sid)}

    with committee_scope(counted, run_id):
        assert "Ethics" not in names()
    reads = len(counted.rows_of(LOAD_COMMITTEES))
    with committee_scope(counted, run_id):
        assert "Ethics" not in names()
        assert len(counted.rows_of(LOAD_COMMITTEES)) == reads  # from the run's list
        write_committees(
            counted.cursor(),
            AL.id,
            [CommitteeSnap(source_key="k707/ethics", name="Ethics", chamber_id="al-upper")],
            None,
            run_id,
        )
        assert "Ethics" in names()  # read again inside the writing transaction
    counted.rollback()
    with committee_scope(counted, run_id):
        assert "Ethics" not in names()  # the rolled-back committee was never kept
    reads = len(counted.rows_of(LOAD_COMMITTEES))
    with committee_scope(counted, run_id):
        names()
    assert len(counted.rows_of(LOAD_COMMITTEES)) == reads


def test_a_hearing_written_in_the_run_marks_its_committee_as_one_that_sat(conn: Any) -> None:
    sid = session_id(conn)
    ways = committee(conn, "Ways and Means")
    counted = Counted(conn)
    run_id = start_run(conn, "k707-test", AL.id, "backfill")

    def sat() -> bool:
        listed = committees(counted.cursor(), AL.id, sid)
        return next(c.sat for c in listed if c.committee_id == ways)

    with committee_scope(counted, run_id):
        assert sat() is False
        listed = committees(counted.cursor(), AL.id, sid)
        write_held_hearing(
            counted.cursor(),
            source_key="k707/hearing/1",
            jurisdiction_id=AL.id,
            session_id=sid,
            chamber_id="al-upper",
            committee="Ways and Means",
            starts_at=datetime(2025, 2, 10, 15, tzinfo=UTC),
            committees=listed,
            raw_object_id=None,
            run_id=run_id,
        )
        assert sat() is True
    counted.commit()
    with committee_scope(counted, run_id):
        assert sat() is True


# --- 3. Casts linked by name: only open votes, members once per day ---------------------------


def vote(conn: Any, key: str, on: date, *names: str, counts: dict[str, int] | None = None) -> str:
    run_id = start_run(conn, "openstates", AL.id, "live")
    snap = VoteSnap(
        source_key=key,
        chamber_id="al-upper",
        voted_on=on,
        motion="Third reading",
        motion_kind="passage",
        threshold="majority_voting",
        reported_counts=counts or {},
        casts=tuple(CastSnap(name_raw=n, position="aye") for n in names),
    )
    vote_id = write_vote(conn.cursor(), snap, None, session_id(conn), {}, None, run_id)
    conn.commit()
    return str(vote_id)


def seated(conn: Any, on: date) -> int:
    ((n,),) = query(
        conn,
        "select count(distinct person_id) from core.person_roles where chamber_id = 'al-upper'"
        " and start_date <= %s and (end_date is null or end_date > %s)",
        on,
        on,
    )
    return int(n)


def test_link_cast_names_reads_only_open_votes_and_members_once_per_day(conn: Any) -> None:
    member(conn, "Arthur Orr", "Arthur", "Orr")
    member(conn, "Bobby D. Singleton", "Bobby", "Singleton")
    day, other_day = date(2025, 3, 4), date(2025, 3, 5)
    closed = vote(conn, "k707/closed", day, "Arthur Orr", "Bobby D. Singleton")
    open1 = vote(conn, "k707/open1", day, "Arthur Orr", "Someone Else")
    open2 = vote(conn, "k707/open2", day, "Bobby D. Singleton", "Nobody Here")
    open3 = vote(conn, "k707/open3", other_day, "Late Comer")
    comer = member(conn, "Late Comer", "Late", "Comer")  # stored after its vote
    counted = Counted(conn)
    assert cast_names.link_cast_names(counted.cursor(), [closed, open1, open2, open3]) == 1
    counted.commit()
    # The casts of the three open votes only (before K-707: the closed vote's too).
    assert counted.rows_of(cast_names._CASTS) == [5]
    # Members once per (chamber, date): two days, not three votes.
    assert counted.rows_of(cast_names._MEMBERS) == [seated(conn, day) + seated(conn, other_day)]
    linked = query(conn, "select person_id::text from core.vote_casts where vote_id = %s", open3)
    assert linked == [(comer,)]
    assert query(
        conn,
        "select name_raw from core.vote_casts where vote_id = any(%s::uuid[])"
        " and person_id is null order by name_raw",
        [open1, open2],
    ) == [("Nobody Here",), ("Someone Else",)]


# --- 4. Stored repeats and recounts: only the votes that can change -------------------------


def test_drop_stored_repeats_and_recount_read_only_votes_that_can_change(conn: Any) -> None:
    on = date(2025, 3, 6)
    plain = vote(conn, "k707/plain", on, "Someone A", "Someone B", counts={"yes": 2})
    copied = vote(conn, "k707/copied", on, "Twice Printed", counts={"yes": 1})
    no_counts = vote(conn, "k707/no-counts", on, "Someone C")
    # A copy stored before the vote writer dropped repeats (K-256).
    query(
        conn,
        "insert into core.vote_casts (vote_id, name_raw, position) values (%s, 'Twice Printed',"
        " 'aye')",
        copied,
    )
    counted = Counted(conn)
    assert drop_stored_repeats(counted.cursor(), [plain, copied, no_counts]) == 1
    counted.commit()
    # Only the vote with a copy (before K-707: every vote with counts, every cast).
    assert counted.rows_of(committer._STORED_CASTS) == [2]
    left = query(conn, "select count(*) from core.vote_casts where vote_id = %s", copied)
    assert left == [(1,)]
    counted = Counted(conn)
    recount_votes(counted.cursor(), [plain, copied, no_counts])
    counted.commit()
    # A vote with no counts has nothing to recount: it is not read.
    assert counted.rows_of(committer._RECOUNT_VOTES) == [2]


# --- 5. The minhash delete uses the primary key -------------------------------------------------


def test_clear_version_text_deletes_the_minhash_row_by_the_primary_key(
    conn: Any, store: LocalRawStore
) -> None:
    run_id = start_run(conn, "k707-test", AL.id, "backfill")
    snap = BillSnapshot(
        source="k707-test",
        source_key="k707-test/al/2025rs/SB 900",
        jurisdiction_id=AL.id,
        session_identifier="2025rs",
        bill_type="SB",
        base_number=900,
        identifier="SB 900",
        origin_chamber_id="al-upper",
        title="Minhash; clear",
        introduced_on=date(2025, 2, 4),
        versions=(
            VersionSnap(source_version_key="v1", version_label="Introduced", url="test://v1"),
            VersionSnap(source_version_key="v2", version_label="Engrossed", url="test://v2"),
        ),
    )
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (RawPart("body", "test://sb900", datetime.now(UTC), 200, "application/json", b"k707"),),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    done = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=AL.timezone
    )
    (first, second) = [
        str(r[0])
        for r in query(
            conn,
            "select id from core.bill_versions where bill_id = %s order by ordinal",
            done.bill_id,
        )
    ]
    query(
        conn,
        "insert into core.bill_minhash (bill_id, version_id, minhash_version, shingles,"
        " signature, bands) values (%s, %s, 'k707', 1, '{1}', '{1}')",
        done.bill_id,
        first,
    )

    def rows() -> int:
        ((n,),) = query(
            conn, "select count(*) from core.bill_minhash where bill_id = %s", done.bill_id
        )
        return int(n)

    counted = Counted(conn)
    clear_version_text(counted.cursor(), second)  # another version: the row stays
    counted.commit()
    assert rows() == 1
    clear_version_text(counted.cursor(), first)
    counted.commit()
    assert rows() == 0
    # The plan reads the primary key, not the whole table (no index on version_id).
    (sql,) = {s for s, _ in counted.log if "bill_minhash" in s}
    cur = conn.cursor()
    cur.execute("set local enable_seqscan = off")
    cur.execute("explain " + sql, (first,) * sql.count("%s"))
    plan = "\n".join(r[0] for r in cur.fetchall())
    conn.rollback()
    assert "bill_minhash_pkey" in plan
    assert "Seq Scan on bill_minhash" not in plan
