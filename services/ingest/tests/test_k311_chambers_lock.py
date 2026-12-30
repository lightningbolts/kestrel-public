"""K-311: no chamber row lock held by the seed upsert or a people run, and the committees
import relinks only the sessions it seated (decision 0384).

- `ensure_state` in one open transaction does not block a second connection's `ensure_state`
  for the same state, and still keeps decision 0110 (a missing seat count is filled, a stored
  one stays).
- The three people jobs (Open States people, retired people, committees) commit right after
  `ensure_state`, so their connection holds no lock on core.chambers while the people load.
- `relink_jurisdiction(sessions=...)` reads only those sessions and links them as a full
  relink does; the committees import passes its current sessions.

One scratch database copied from the migrated template, since each check needs committed rows
and a second connection. The people files are the recorded fixtures of K-171 and K-220.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people import committees, openstates, retired
from kestrel_ingest.pipeline.committee_links import relink_jurisdiction
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from test_k220_retired_people import archive as retired_archive
from test_k227_committee_links import (
    D1,
    D2,
    act,
    action_links,
    admin,
    bill,
    commit,
    committee,
    jur,
    query,
    quiet_state,
)
from test_k227_committee_links import archive as committees_archive

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = ""  # named by `db`, anew each time it is set up
K171 = Path(__file__).parent / "fixtures" / "k171" / "openstates" / "people"
AK_PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/ak/legislature/"
TODAY = date(2026, 11, 27)

# The upsert `seed._chambers` ran before K-311: it locks the stored row even when its `where`
# is false, until the transaction ends.
OLD_UPSERT = (
    "insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)"
    " values ('ca-upper', %s, 'upper', 'Senate', 'Senator', 40) on conflict (id) do update"
    " set seats = excluded.seats where chambers.seats is null and excluded.seats is not null"
)


def connect() -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )


@pytest.fixture(scope="module")
def db() -> Iterator[None]:
    # Work stealing can split this file's tests around another file's on one worker, which sets
    # this fixture up again while the first copy is still there: CI drops copies at the end.
    global SCRATCH
    SCRATCH = f"{BASE}_t{uuid.uuid4().hex[:8]}"
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    try:
        c = connect()
        for abbr in ("ca", "ny", "ak", "wv"):
            ensure_state(c, abbr)
        c.commit()
        c.close()
        yield
    finally:
        scratch_dbs.release(SCRATCH)


@pytest.fixture
def two(db: None) -> Iterator[tuple[Any, Any]]:
    """Two connections; the second gives up on any lock after 2 seconds."""
    a, b = connect(), connect()
    b.cursor().execute("set lock_timeout = '2s'")  # this test's own connection
    b.commit()
    try:
        yield a, b
    finally:
        for c in (a, b):
            c.rollback()
            c.close()


def session(conn: Any, jurisdiction: str, identifier: str, start: str, end: str | None) -> str:
    query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        jurisdiction,
        identifier,
        f"{identifier} Regular Session",
        start,
        end,
    )
    ((sid,),) = query(
        conn,
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        jurisdiction,
        identifier,
    )
    return str(sid)


def seats(conn: Any, chamber: str) -> int | None:
    ((n,),) = query(conn, "select seats from core.chambers where id = %s", chamber)
    return n


def chamber_locks(conn: Any, pid: int) -> int:
    cur = conn.cursor()
    cur.execute(
        "select count(*) from pg_locks where pid = %s and relation = 'core.chambers'::regclass",
        (pid,),
    )
    (n,) = cur.fetchone()
    conn.rollback()
    return int(n)


def pid(conn: Any) -> int:
    cur = conn.cursor()
    cur.execute("select pg_backend_pid()")
    return int(cur.fetchone()[0])


# --- the seed upsert -------------------------------------------------------------------------


def test_an_open_ensure_state_does_not_block_another(two: tuple[Any, Any]) -> None:
    a, b = two
    assert seats(b, "ca-upper") == 40
    ensure_state(a, "ca")  # left open
    started = time.monotonic()
    ensure_state(b, "ca")  # lock_timeout 2 s: raises if it waits on a's row lock
    b.commit()
    assert time.monotonic() - started < 2
    # The row is free: a second connection can lock it at once.
    cur = b.cursor()
    cur.execute("select id from core.chambers where id = 'ca-upper' for update nowait")
    b.rollback()
    a.rollback()


def test_the_old_upsert_did_block(two: tuple[Any, Any]) -> None:
    """The check above would catch the old statement: it locks the row with its `where` false."""
    a, b = two
    a.cursor().execute(OLD_UPSERT, (jur("ca"),))
    with pytest.raises(pg8000.dbapi.DatabaseError, match="55P03"):
        b.cursor().execute(OLD_UPSERT, (jur("ca"),))
    b.rollback()
    a.rollback()


def test_seat_counts_keep_decision_0110(two: tuple[Any, Any]) -> None:
    a, _ = two
    query(a, "update core.chambers set seats = null where id = 'ny-upper'")
    query(a, "update core.chambers set seats = 151 where id = 'ny-lower'")  # read from the site
    try:
        ensure_state(a, "ny")
        a.commit()
        assert seats(a, "ny-upper") == 63  # filled from SEATS
        assert seats(a, "ny-lower") == 151  # a stored count stays
    finally:
        query(a, "update core.chambers set seats = 150 where id = 'ny-lower'")


def test_a_new_state_gets_its_chambers_and_seats(two: tuple[Any, Any]) -> None:
    a, _ = two
    query(a, "delete from core.chambers where jurisdiction_id = %s", jur("vt"))
    ensure_state(a, "vt")
    a.commit()
    assert (seats(a, "vt-upper"), seats(a, "vt-lower")) == (30, 150)


# --- the people jobs commit before they load -------------------------------------------------


def spy(
    monkeypatch: pytest.MonkeyPatch, module: Any, name: str, a: Any, b: Any, seen: list[int]
) -> None:
    """Wrap `module.name` so each call first records the locks `a` holds on core.chambers, then
    runs `ensure_state` for Alaska and West Virginia on `b` (lock_timeout 2 s), as an adapter
    would mid-load. Each person's foreign keys take FOR KEY SHARE on their chamber rows (which
    blocks neither statement of `_chambers`) for the rest of the run's transaction, so only the
    first call can see no lock at all."""
    real: Callable[..., Any] = getattr(module, name)
    a_pid = pid(a)

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        seen.append(chamber_locks(b, a_pid))
        try:
            ensure_state(b, "ak")
            ensure_state(b, "wv")
            b.commit()
        except BaseException:
            b.rollback()
            raise
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, wrapped)


AK_J = jur("ak")


def test_a_people_run_holds_no_chamber_lock_while_it_loads(
    two: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    a, b = two
    seen: list[int] = []
    spy(monkeypatch, openstates, "upsert_person", a, b, seen)
    run = Run(a, "openstates-people", "backfill", AK_J)  # commits as it goes, as in production
    files = sorted(K171.glob("*.yml"))
    raws = [
        record_raw(a, DirStore(tmp_path), run.id, run.adapter, AK_PEOPLE + p.name, p.read_bytes())
        for p in files
    ]
    openstates.importer_for("ak", today=TODAY)(a, run, raws)
    run.finish()
    a.commit()
    assert run.errors == []
    assert run.counts["people_inserted"] + run.counts["people_updated"] == len(files)
    assert seen and seen[0] == 0  # the seed rows were committed before the first person


def test_a_retired_run_holds_no_chamber_lock_while_it_loads(
    two: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    a, b = two
    seen: list[int] = []
    spy(monkeypatch, retired, "upsert_person", a, b, seen)
    run = Run(a, "openstates-people-retired", "backfill")
    raw = record_raw(a, DirStore(tmp_path), run.id, run.adapter, retired.ARCHIVE, retired_archive())
    retired.importer(today=date(2026, 11, 28))(a, run, [raw])
    run.finish()
    a.commit()
    assert run.errors == []
    assert run.counts["people_inserted"] + run.counts["people_updated"] > 0
    assert seen and seen[0] == 0  # the seed rows were committed before the first person


# --- the committee relink reads only the seated sessions -------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def two_sessions(conn: Any, store: LocalRawStore) -> tuple[str, str, str, str]:
    """One NY bill in a past and one in the current session, each referred to Codes with no
    link yet. Returns (past session, current session, past bill, current bill)."""
    past = session(conn, jur("ny"), "2023-2024", "2023-01-04", "2024-12-31")
    current = session(conn, jur("ny"), "2025-2026", "2025-01-08", None)
    ids = []
    for ident, n, day in (("2023-2024", 4001, date(2023, 2, 1)), ("2025-2026", 4002, D1)):
        snap = bill(
            "openstates",
            "ny",
            ident,
            "ny-lower",
            n,
            (
                act(day, "ny-lower", "REFERRED TO CODES", "referral-committee"),
                act(max(day, D2), "ny-lower", "REPORTED TO CALENDAR", "committee-passage"),
            ),
        )
        ids.append(commit(conn, store, snap, "America/New_York").bill_id)
    return past, current, ids[0], ids[1]


def test_a_scoped_relink_reads_only_its_sessions(
    two: tuple[Any, Any], store: LocalRawStore
) -> None:
    a, _ = two
    _, current, past_bill, current_bill = two_sessions(a, store)
    codes = committee(a, "ny", "ny-lower", "Codes")
    before = quiet_state(a)

    assert relink_jurisdiction(a, jur("ny"), commit=True, sessions=[]) == {}
    assert relink_jurisdiction(a, jur("ny"), commit=True, sessions=[current]) == {
        "action_committees_linked": 2
    }
    assert [c for _, c in action_links(a, current_bill)] == [codes, codes]
    assert [c for _, c in action_links(a, past_bill)] == [None, None]  # not read

    # A full relink links the past bill alike and finds nothing left in the current one.
    assert relink_jurisdiction(a, jur("ny"), commit=True) == {"action_committees_linked": 2}
    assert [c for _, c in action_links(a, past_bill)] == [codes, codes]
    assert [c for _, c in action_links(a, current_bill)] == [codes, codes]
    assert quiet_state(a)[0] == before[0]  # no events


def test_the_committees_run_holds_no_lock_and_relinks_only_its_current_sessions(
    two: tuple[Any, Any], store: LocalRawStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its bills are written before any Alaska committee is stored, so none is linked as it is
    written; the import then seats session 34 only."""
    a, b = two
    session(a, AK_J, "33", "2023-01-17", "2024-05-15")
    session(a, AK_J, "34", "2025-01-21", "2026-05-20")
    snaps = [
        bill(
            "openstates",
            "ak",
            ident,
            "ak-lower",
            n,
            (
                act(day, "ak-lower", "REFERRED TO FINANCE", "referral-committee"),
                act(max(day, D2), "ak-lower", "FIN RPT 6DP", "committee-passage"),
            ),
        )
        for ident, n, day in (("33", 501, date(2023, 2, 1)), ("34", 502, D1))
    ]
    past_bill, current_bill = (commit(a, store, s, "America/Anchorage").bill_id for s in snaps)
    seen: list[int] = []
    spy(monkeypatch, committees, "_existing", a, b, seen)
    run = Run(a, "openstates-people-committees", "backfill")
    raw = record_raw(
        a, DirStore(tmp_path), run.id, run.adapter, committees.ARCHIVE, committees_archive()
    )
    committees.importer(today=TODAY, states={"ak"})(a, run, [raw])
    run.finish()
    a.commit()
    assert run.errors == []
    assert run.counts["states"] == 1
    assert seen == [0]
    ((finance,),) = query(
        a,
        "select id::text from core.committees where jurisdiction_id = %s"
        " and chamber_id = 'ak-lower' and name = 'Finance'",
        AK_J,
    )
    assert run.counts["action_committees_linked"] == 2
    assert [c for _, c in action_links(a, current_bill)] == [finance, finance]
    assert [c for _, c in action_links(a, past_bill)] == [None, None]
