"""K-1050: three reads send only what changed or what the caller asks about.

- committee_refs: a scheduled meeting read the jurisdiction's whole committee list
  (LOAD_COMMITTEES) for every meeting it wrote. `load_committees_checked` keeps the last list
  read and sends it again only when a one-row checksum of the same rows differs.
- nj_njleg: each run read every bill of each Legislature; now a file with roll calls to write
  asks only about the bills those roll calls name.
- ri_rilegislature: the per-run bill list no longer sends `left(bill_type, 1)` beside the bill
  type it is taken from.

Each test runs the old code (copied verbatim below) and the new code on the same rows and
asserts the same answer. The database tests run as kestrel_normalizer inside one transaction
that is rolled back. No test calls a live source.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.nj_njleg import live as nj_live
from kestrel_ingest.adapters.nj_njleg.parse import BillRef
from kestrel_ingest.adapters.ri_rilegislature import live as ri_live
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.pipeline import commit as committer
from kestrel_ingest.pipeline import committee_refs
from kestrel_ingest.pipeline.commit import FeedBill, commit_meeting
from kestrel_ingest.pipeline.committee_refs import (
    LOAD_COMMITTEES,
    LOAD_COMMITTEES_SUM,
    CommitteeRow,
    load_committees_checked,
    resolve,
)

WY = jurisdiction_id(BY_ABBR["wy"])

# --- the old code, verbatim ---------------------------------------------------------------------

OLD_LOAD_COMMITTEES = """
select c.id::text, c.chamber_id, c.name, c.short_name, c.active,
       exists (select 1 from core.committee_members m
                where m.committee_id = c.id and m.session_id = %s::uuid)
       or exists (select 1 from core.hearings h
                   where h.committee_id = c.id and h.session_id = %s::uuid)
  from core.committees c
 where c.jurisdiction_id = %s and c.parent_id is null
   and starts_with(c.source_key, 'unresolved-vote:') is not true
"""


def old_load_committees(cur: Any, jurisdiction_id: str, session_id: Any) -> list[CommitteeRow]:
    """The jurisdiction's committees (not subcommittees), each marked when it sat in the
    session."""
    cur.execute(OLD_LOAD_COMMITTEES, (str(session_id), str(session_id), jurisdiction_id))
    return [CommitteeRow(*r) for r in cur.fetchall()]


def old_nj_bills(run: Any, session: Any) -> set[tuple[str, int]]:
    # nj_njleg.live._Run.session before K-1050
    return {
        (r[0], int(r[1]))
        for r in run._rows(
            "select bill_type, base_number from core.bills where session_id = %s", session.id
        )
    }


def old_ri_bill_type(self: Any, bill: FeedBill) -> str | None:
    """The bill type of the one bill core holds for a feed's reference, else None. One query
    per session a run, in place of a locked lookup per bill (find_bill's rule: none, or two,
    is no bill)."""
    held = self._bills.get(bill.session_identifier)
    if held is None:
        cur = self.ctx.conn.cursor()
        cur.execute(
            "select left(b.bill_type, 1), b.base_number, b.bill_type from core.bills b"
            " join core.sessions s on s.id = b.session_id"
            " where s.jurisdiction_id = %s and s.identifier = %s",
            (ri_live.RI, bill.session_identifier),
        )
        held = {}
        for letter, number, kind in cur.fetchall():
            held.setdefault((str(letter), int(number)), []).append(str(kind))
        self.ctx.conn.commit()
        self._bills[bill.session_identifier] = held
    kinds = held.get((bill.chamber_letter, bill.number), [])
    return kinds[0] if len(kinds) == 1 else None


# --- database -----------------------------------------------------------------------------------


class Txn:
    """The test's connection: commit and rollback stay inside the outer transaction."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.log: list[list[Any]] = []  # [sql, rows]

    def cursor(self) -> _Counting:
        return _Counting(self, self._conn.cursor())

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def count(self, sql: str) -> int:
        return sum(1 for s, _ in self.log if s == sql)

    def rows(self, sql: str) -> int:
        return sum(n for s, n in self.log if s == sql)


class _Counting:
    def __init__(self, owner: Txn, cur: Any) -> None:
        self._owner = owner
        self._cur = cur

    def execute(self, sql: str, args: Any = ()) -> Any:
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

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cur, name)


@pytest.fixture
def db() -> Iterator[Txn]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    committee_refs._CHECKED.clear()
    try:
        yield Txn(c)
    finally:
        c.rollback()
        c.close()
        committee_refs._CHECKED.clear()


def one(db: Txn, sql: str, *args: Any) -> Any:
    cur = db._conn.cursor()
    cur.execute(sql, args)
    return cur.fetchone()[0]


def session(db: Txn, jurisdiction: str, identifier: str) -> str:
    cur = db._conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, 'Test session', 'regular', true, '2025-01-03')"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (jurisdiction, identifier),
    )
    return str(
        one(
            db,
            "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
            jurisdiction,
            identifier,
        )
    )


def committee(
    db: Txn,
    name: str,
    chamber: str | None,
    *,
    key: str | None = None,
    short: str | None = None,
    parent: str | None = None,
    active: bool = True,
) -> str:
    return str(
        one(
            db,
            "insert into core.committees (jurisdiction_id, chamber_id, name, short_name,"
            " source_key, parent_id, active) values (%s, %s, %s, %s, %s, %s, %s)"
            " returning id::text",
            WY,
            chamber,
            name,
            short,
            key,
            parent,
            active,
        )
    )


def run_id(db: Txn) -> int:
    return int(
        one(
            db,
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version)"
            " values ('k1050-test', %s, 'live', 'test') returning id",
            WY,
        )
    )


def wyoming(db: Txn) -> tuple[str, str, str]:
    chambers = {c.kind: c.id for c in ensure_state(db._conn, "wy")}
    return chambers["lower"], chambers["upper"], session(db, WY, "K1050-cached-2025")


NAMES = [
    "Judiciary",
    "JUDICIARY",
    "Committee on Revenue",
    "Agricultura y Pesca",
    "REV.",
    "JUD, REV",
    "Appropriations",
    "Rules",
    "Nowhere",
]


def answers(rows: list[CommitteeRow], chambers: list[str | None]) -> list[str | None]:
    return [resolve(n, list(rows), c) for n in NAMES for c in chambers]


# --- 1. committee_refs: the checked read ---------------------------------------------------------


def test_the_checked_read_gives_the_old_list_after_every_change(db: Txn) -> None:
    house, senate, sid = wyoming(db)
    committee(db, "Judiciary", house)
    judiciary_senate = committee(db, "Judiciary", senate)
    committee(db, "Revenue", None, short="REV.")
    committee(db, "Agricultura y Pesca – Cámara", house)
    parent = committee(db, "Appropriations", house, active=False)
    committee(db, "Appropriations subcommittee on K-12", house, parent=parent)
    committee(db, "Unresolved", senate, key="unresolved-vote:k1050")
    chambers: list[str | None] = [house, senate, None]

    def same() -> None:
        old = old_load_committees(db._conn.cursor(), WY, sid)
        new = load_committees_checked(db.cursor(), WY, sid)
        assert sorted(new, key=lambda r: r.committee_id) == sorted(
            old, key=lambda r: r.committee_id
        )
        assert answers(new, chambers) == answers(old, chambers)

    same()
    same()  # from the kept list
    committee(db, "Rules", None)  # a committee added
    same()
    db._conn.cursor().execute(
        "update core.committees set short_name = 'JUD' where id = %s", (judiciary_senate,)
    )
    same()
    db._conn.cursor().execute(
        "update core.committees set short_name = null where id = %s", (judiciary_senate,)
    )
    same()
    db._conn.cursor().execute("update core.committees set active = true where id = %s", (parent,))
    same()
    db._conn.cursor().execute(
        "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id,"
        " starts_at, source_key, content_hash) values (%s, %s, %s, %s, now(), 'k1050/h1', '\\x00')",
        (WY, sid, senate, judiciary_senate),
    )
    same()  # the senate Judiciary now sat in the session
    db._conn.cursor().execute(
        "update core.committees set name = 'Judiciary ' where id = %s", (parent,)
    )
    same()
    other = session(db, WY, "K1050-cached-2027")
    old = old_load_committees(db._conn.cursor(), WY, other)
    new = load_committees_checked(db.cursor(), WY, other)
    assert sorted(new, key=lambda r: r.committee_id) == sorted(old, key=lambda r: r.committee_id)
    assert not any(r.sat for r in old)  # the hearing was in the other session


def test_the_checked_read_sends_the_list_once_while_it_is_unchanged(db: Txn) -> None:
    house, _senate, sid = wyoming(db)
    committee(db, "Judiciary", house)
    for _ in range(3):
        load_committees_checked(db.cursor(), WY, sid)
    assert db.count(LOAD_COMMITTEES) == 1  # before K-1050: once per meeting
    assert db.count(LOAD_COMMITTEES_SUM) == 2
    assert db.rows(LOAD_COMMITTEES_SUM) == 2  # one row each
    committee(db, "Rules", house)
    rows = load_committees_checked(db.cursor(), WY, sid)
    assert "Rules" in {r.name for r in rows}
    assert db.count(LOAD_COMMITTEES) == 2  # changed: read again
    load_committees_checked(db.cursor(), WY, sid)
    assert db.count(LOAD_COMMITTEES) == 2
    other = session(db, WY, "K1050-cached-2027")
    load_committees_checked(db.cursor(), WY, other)
    load_committees_checked(db.cursor(), WY, other)
    assert db.count(LOAD_COMMITTEES) == 3  # once per (jurisdiction, session)


@dataclass(frozen=True)
class Meeting:
    source_key: str
    committee_name: str | None
    chamber_id: str | None
    session_identifier: str = "K1050-cached-2025"
    committee_code: str | None = None
    kind: str = "committee"
    starts_at: datetime = datetime(2025, 2, 10, 15, tzinfo=UTC)
    location: str | None = "Room 1"
    status: str = "scheduled"
    agenda_url: str | None = None
    title: str = ""
    items: tuple[Any, ...] = ()


def test_scheduled_meetings_link_the_same_committees_with_one_list_read(
    db: Txn, monkeypatch: pytest.MonkeyPatch
) -> None:
    house, senate, _sid = wyoming(db)
    committee(db, "Judiciary", house)
    committee(db, "Judiciary", senate)
    committee(db, "Revenue", None, short="REV.")
    rid = run_id(db)
    meetings = [
        Meeting("k1050/m1", "House Judiciary", house),
        Meeting("k1050/m2", "Judiciary", senate),
        Meeting("k1050/m3", "REV.", house),
        Meeting("k1050/m4", "Travel, Recreation and Wildlife", house),  # stored under its name
        Meeting("k1050/m5", "Travel, Recreation and Wildlife", house),
        Meeting("k1050/m1", "House Judiciary", house),  # again, unchanged
        Meeting("k1050/m6", "Judiciary", house),
    ]

    def linked() -> list[str | None]:
        cur = db._conn.cursor()
        out = []
        for m in meetings:
            commit_meeting(
                db.cursor(),
                m,
                jurisdiction_id=WY,
                timezone="America/Denver",
                source="k1050",
                raw_object_id=None,
                run_id=rid,
                live=True,
            )
            cur.execute(
                "select c.name, c.chamber_id from core.hearings h"
                " left join core.committees c on c.id = h.committee_id where h.source_key = %s",
                (m.source_key,),
            )
            out.append(tuple(cur.fetchone()))
        return out

    db._conn.cursor().execute("savepoint meetings")
    with monkeypatch.context() as patch:
        patch.setattr(committer, "load_committees_checked", old_load_committees)
        before = linked()
    db._conn.cursor().execute("rollback to savepoint meetings")
    db.log.clear()
    assert linked() == before
    assert before[0] == ("Judiciary", house)
    assert before[3] == before[4] == ("Travel, Recreation and Wildlife", house)
    # Read whole at the first meeting and after each change to the list: the named committee
    # stored for m4, and each new hearing (its committee then sat). Else one checksum row.
    full = db.count(LOAD_COMMITTEES)
    assert full < len(meetings)
    assert db.count(LOAD_COMMITTEES_SUM) == len(meetings) - 1


# --- 2. nj_njleg: only the bills in hand -------------------------------------------------------


def nj_run(db: Txn) -> Any:
    return SimpleNamespace(conn=db, _rows=nj_live._Run._rows.__get__(SimpleNamespace(conn=db)))


def test_new_jersey_asks_only_about_the_bills_its_roll_calls_name(db: Txn) -> None:
    ensure_state(db._conn, "nj")
    nj = jurisdiction_id(BY_ABBR["nj"])
    sid = session(db, nj, "K1050-222")
    cur = db._conn.cursor()
    stored = [("A", 1), ("A", 2), ("S", 1), ("AJR", 1), ("SCR", 40), ("A", 4071)]
    for kind, number in stored:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at) values (%s, %s, %s, %s, %s,"
            " 'A test bill', 'introduced', '\\x00', now())",
            (nj, sid, kind, number, f"{kind}{number}"),
        )
    sess = nj_live.Session("K1050-222", sid, (2026, 2027))
    run = nj_run(db)
    old = old_nj_bills(run, sess)
    asked = [
        BillRef("A", 1),
        BillRef("S", 1),
        BillRef("S", 2),
        BillRef("AJR", 1),
        BillRef("SJR", 1),
        BillRef("A", 4071),
        BillRef("A", 9999),
    ]
    rolls: list[Any] = [SimpleNamespace(bill=b) for b in asked]
    new = nj_live.stored_bills(run._rows, sess, rolls)
    for b in asked:
        assert ((b.bill_type, b.number) in new) == ((b.bill_type, b.number) in old)
    assert new == {(b.bill_type, b.number) for b in asked} & old
    sent = [n for s, n in db.log if s.startswith("select bill_type, base_number")]
    assert sent[-1] == 4  # before K-1050: every bill of the session, here 6
    assert nj_live.stored_bills(run._rows, sess, []) == set()


# --- 3. ri_rilegislature: the per-run bill list -------------------------------------------------


def test_rhode_island_finds_the_same_bill_types(db: Txn) -> None:
    ensure_state(db._conn, "ri")
    session(db, ri_live.RI, "K1050-2025")
    sid = one(
        db,
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        ri_live.RI,
        "K1050-2025",
    )
    cur = db._conn.cursor()
    for kind, number in [("H", 5001), ("HR", 5002), ("S", 1), ("SR", 1), ("H", 7)]:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at) values (%s, %s, %s, %s, %s,"
            " 'A test bill', 'introduced', '\\x00', now())",
            (ri_live.RI, sid, kind, number, f"{kind} {number}"),
        )
    ctx = SimpleNamespace(conn=db, now=datetime.now(UTC))
    old_work = ri_live._Work(ctx, {}, datetime.now(UTC).date())  # type: ignore[arg-type]
    new_work = ri_live._Work(ctx, {}, datetime.now(UTC).date())  # type: ignore[arg-type]
    for letter, number in [("H", 5001), ("H", 5002), ("S", 1), ("H", 7), ("S", 7), ("H", 1)]:
        bill = FeedBill("K1050-2025", letter, number)
        assert new_work.bill_type(bill) == old_ri_bill_type(old_work, bill)
    assert new_work._bills == old_work._bills
