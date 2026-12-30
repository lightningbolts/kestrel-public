"""The member activity job (K-50, docs/decisions/0060) against fixtures/members_seed.sql.

Each test runs in a scratch database copied from the migrated one (KESTREL_DB_NAME). The seed
is loaded as the local superuser, standing in for the normalizer; the job runs as kestrel_ml,
the only writer of `ml` (AGENTS.md rule 2).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ml.members import votes as member_votes
from kestrel_ml.members.refresh import LOCK_KEY, REFRESH_SQL, main, refresh
from kestrel_ml.members.votes import refresh_votes

from scripts.testing import scratch_db as scratch_dbs

SEED = Path(__file__).resolve().parent / "fixtures" / "members_seed.sql"
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")

ANA = "00000000-0000-7000-8000-000000000101"
BEN = "00000000-0000-7000-8000-000000000102"
CAL = "00000000-0000-7000-8000-000000000103"


def _connect(database: str, user: str) -> Any:
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def _admin(sql: str) -> None:
    conn = _connect("postgres", "kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_mem{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            su.cursor().execute(SEED.read_text())
            su.commit()
        finally:
            su.close()
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def ml(db: str) -> Iterator[Any]:
    conn = _connect(db, "kestrel_ml")
    try:
        yield conn
    finally:
        conn.close()


def activity(conn: Any) -> dict[str, tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select a.person_id::text, a.sponsored, a.cosponsored,"
        " a.last_sponsored_on, a.last_voted_on, a.last_active_on, a.current, r.chamber_id"
        " from ml.member_activity a left join core.person_roles r on r.id = a.listed_role_id"
    )
    out = {r[0]: tuple(r[1:]) for r in cur.fetchall()}
    conn.commit()
    return out


def test_lists_each_seat_and_counts_bills_and_the_latest_activity(ml: Any) -> None:
    # The newest vote comes from the voting-record counts, which the job runs first (K-293).
    refresh_votes(ml)
    assert refresh(ml) == 3
    rows = activity(ml)
    # Three prime bills (two sessions) and one cosponsorship; the withdrawn sponsorship and the
    # removed bill are left out. HB 1003's added_on is the newest day.
    assert rows[ANA] == (3, 1, date(2025, 2, 10), None, date(2025, 2, 10), True, "wa-lower")
    # Left in 2025: listed by his last seat.
    assert rows[BEN] == (1, 0, date(2024, 1, 8), None, date(2024, 1, 8), False, "wa-lower")
    # Listed by his current seat, in Congress; his Washington cosponsorship still counts. Only
    # the standing roll call counts as a vote.
    assert rows[CAL] == (
        0,
        1,
        date(2024, 12, 1),
        date(2025, 3, 5),
        date(2025, 3, 5),
        True,
        "us-lower",
    )


def since(conn: Any) -> dict[str, date | None]:
    cur = conn.cursor()
    cur.execute("select person_id::text, service_since from ml.member_activity")
    out = {p: d for p, d in cur.fetchall()}
    conn.commit()
    return out


def test_stores_the_start_of_service_in_the_listed_seat(ml: Any, db: str) -> None:
    """The tenure sort reads service_since (K-188): the first day of the unbroken stretch in the
    listed seat's chamber, as SINCE_SQL in apps/web/lib/data/people.ts works it out."""
    refresh(ml)
    # Cal counts from Congress, not from his Washington seat.
    assert since(ml) == {ANA: date(2019, 1, 14), BEN: date(2017, 1, 9), CAL: date(2025, 1, 3)}
    su = _connect(db, "kestrel")
    try:
        cur = su.cursor()
        # Ana's seat splits at a party change with a 3-day gap: still one stretch. Ben came back
        # after a 2-year gap: he counts from his return.
        cur.execute(
            "update core.person_roles set end_date = '2023-01-06' where person_id = %s", (ANA,)
        )
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, 'wa-lower', 'Independent', '2023-01-09'),"
            "        (%s, 'wa-lower', 'Republican', '2027-01-11')",
            (ANA, BEN),
        )
        su.commit()
    finally:
        su.close()
    refresh(ml)
    got = since(ml)
    assert got[ANA] == date(2019, 1, 14)
    assert got[BEN] == date(2027, 1, 11)


def test_replaces_every_row(ml: Any, db: str) -> None:
    refresh(ml)
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(
            "update core.bill_sponsors set removed_on = '2025-03-01'"
            " where person_id = %s and kind = 'cosponsor'",
            (ANA,),
        )
        su.commit()
    finally:
        su.close()
    assert refresh(ml) == 3
    assert activity(ml)[ANA][:2] == (3, 0)


def test_exits_when_another_refresh_holds_the_lock(ml: Any, db: str) -> None:
    other = _connect(db, "kestrel_ml")
    try:
        other.cursor().execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        assert refresh(ml) is None
        assert activity(ml) == {}
    finally:
        other.close()


def test_the_web_role_may_read_but_not_write(db: str) -> None:
    web = _connect(db, "kestrel_web")
    try:
        cur = web.cursor()
        cur.execute("select count(*) from ml.member_activity")
        web.rollback()
        with pytest.raises(pg8000.dbapi.DatabaseError):
            cur.execute("delete from ml.member_activity")
    finally:
        web.close()


def test_the_refresh_reads_no_casts(ml: Any) -> None:
    """K-293: the newest vote comes from ml.member_session_votes. Reading core.vote_casts read
    all 9 GB of it every hour on production and passed the statement timeout."""
    cur = ml.cursor()
    cur.execute("explain " + REFRESH_SQL)
    plan = "\n".join(r[0] for r in cur.fetchall())
    ml.rollback()
    assert "vote_casts" not in plan
    assert "member_session_votes" in plan


def test_one_run_counts_the_votes_then_lists_the_newest(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """main() recounts the voting records before the directory, so one run gives the newest
    vote (K-293); it used to count them after, and a failed directory refresh skipped them."""
    monkeypatch.delenv("KESTREL_ML_DATABASE_URL", raising=False)
    monkeypatch.setenv("KESTREL_DB_NAME", db)
    assert main([]) == 0
    conn = _connect(db, "kestrel_ml")
    try:
        assert activity(conn)[CAL][3] == date(2025, 3, 5)
    finally:
        conn.close()


def test_a_failed_legislature_keeps_the_rest_counting(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One legislature whose vote count raises (a statement timeout, say) is reported and
    counted again next run; the others still count, the directory still refreshes, and the
    job exits 1 (K-293)."""
    real = member_votes.count_jurisdiction
    seen: list[str] = []

    def flaky(conn: Any, jurisdiction_id: str) -> None:
        seen.append(jurisdiction_id)
        if len(seen) == 1:
            conn.cursor().execute("select 1/0")
        real(conn, jurisdiction_id)

    monkeypatch.setattr(member_votes, "count_jurisdiction", flaky)
    monkeypatch.delenv("KESTREL_ML_DATABASE_URL", raising=False)
    monkeypatch.setenv("KESTREL_DB_NAME", db)
    assert main([]) == 1
    conn = _connect(db, "kestrel_ml")
    try:
        cur = conn.cursor()
        cur.execute("select jurisdiction_id from ml.member_vote_refreshes order by 1")
        counted = [j for (j,) in cur.fetchall()]
        conn.commit()
        assert len(seen) > 1
        assert counted == sorted(seen[1:])
        assert len(activity(conn)) == 3
    finally:
        conn.close()
