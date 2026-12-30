"""K-92 appointed senators stay current until their successor takes the seat (decision 0109).

The fixtures are the real upstream entries for Husted (OH) and Moody (FL), at two commits
(`fixtures/k92/README.md`). The parser tests need no database. The database tests run as
kestrel_normalizer in one transaction that is rolled back, and check the import is quiet: a
role change writes no event and queues no job, and a second run writes nothing.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.backfill import sources
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.roles import Role
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.congress.legislators import import_legislators, parse_legislator

FIXTURES = Path(__file__).parent / "fixtures" / "k92"
BEFORE = FIXTURES / "appointees-2026-10-05.yaml"  # what the production import read
AFTER = FIXTURES / "appointees-2026-11-14.yaml"
CURRENT_URL, HISTORICAL_URL = sources.legislators_urls()
AUDIT_DAY = date(2026, 11, 25)
APPOINTED = date(2025, 1, 21)


def parse(path: Path, today: date, listed_current: bool = True) -> dict[str, list[Role]]:
    docs = yaml.safe_load(path.read_bytes())
    return {d["id"]["bioguide"]: parse_legislator(d, today, listed_current).roles for d in docs}


def spans(roles: list[Role]) -> list[tuple[str, str | None, date, date | None, str | None]]:
    return [(r.chamber_id, r.seat_label, r.start_date, r.end_date, r.end_reason) for r in roles]


def test_appointees_past_the_special_election_stay_current() -> None:
    # The F-23 case: the file still lists both, and their appointed terms ended on 2026-11-03.
    people = parse(BEFORE, AUDIT_DAY)
    assert spans(people["H001104"]) == [("us-upper", "OH, Class 3", APPOINTED, None, None)]
    assert spans(people["M001244"]) == [("us-upper", "FL, Class 3", APPOINTED, None, None)]
    assert parse_legislator(yaml.safe_load(BEFORE.read_bytes())[0], AUDIT_DAY, True).held_over


def test_the_rule_reads_the_data_not_the_name() -> None:
    # The same record outside the current file, or without the appointment marks, ends as dated.
    (husted, _) = yaml.safe_load(BEFORE.read_bytes())
    ended = ("us-upper", "OH, Class 3", APPOINTED, date(2026, 11, 3), "other")
    assert spans(parse_legislator(husted, AUDIT_DAY, listed_current=False).roles) == [ended]
    term = husted["terms"][0]
    for key in ("how", "end-type"):
        plain = {**husted, "terms": [{k: v for k, v in term.items() if k != key}]}
        roles = parse_legislator(plain, AUDIT_DAY, listed_current=True).roles
        assert [r.end_date for r in roles] == [date(2026, 11, 3)]


def test_before_the_election_the_term_is_current_as_dated() -> None:
    people = parse(BEFORE, date(2026, 10, 20))
    assert [r.end_date for r in people["H001104"]] == [None]
    held = parse_legislator(yaml.safe_load(BEFORE.read_bytes())[0], date(2026, 10, 20), True)
    assert not held.held_over


def test_the_next_term_joins_the_appointed_one() -> None:
    # Once upstream adds Moody's special-election term, the two are one stretch of service.
    people = parse(AFTER, AUDIT_DAY)
    assert spans(people["M001244"]) == [("us-upper", "FL, Class 3", APPOINTED, None, None)]
    # Husted's term now runs to 2026-12-15; past it, he stays current while the file lists him.
    assert [r.end_date for r in parse(AFTER, AUDIT_DAY)["H001104"]] == [None]
    assert [r.end_date for r in parse(AFTER, date(2026, 12, 20))["H001104"]] == [None]


# --- Database -----------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def run_import(conn: Any, store: DirStore, files: list[tuple[str, bytes]], today: date) -> Run:
    run = Run(conn, "congress-legislators", "backfill", commit_every=None)
    raws = [record_raw(conn, store, run.id, "congress-legislators", u, b) for u, b in files]
    import_legislators(conn, run, raws, today=today)
    run.finish()
    assert run.errors == []
    return run


def current_senators(conn: Any) -> set[str]:
    cur = conn.cursor()
    cur.execute(
        "select p.bioguide_id from core.person_roles r join core.people p on p.id = r.person_id"
        " where r.chamber_id = 'us-upper' and r.end_date is null"
        " and p.bioguide_id in ('H001104', 'M001244')"
    )
    return {r[0] for r in cur.fetchall()}


def quiet_counts(conn: Any) -> tuple[int, int]:
    cur = conn.cursor()
    cur.execute("select count(*) from core.bill_events")
    events = cur.fetchone()[0]
    cur.execute("select count(*) from ingest.jobs")
    return events, cur.fetchone()[0]


def test_import_keeps_appointees_current_and_is_quiet(conn: Any, tmp_path: Path) -> None:
    store = DirStore(tmp_path)
    before = quiet_counts(conn)
    # The old code's result: the file read on a day after the election, as historical.
    run_import(conn, store, [(HISTORICAL_URL, BEFORE.read_bytes())], AUDIT_DAY)
    assert current_senators(conn) == set()
    # The same entries in the current file: both senators are current again.
    first = run_import(conn, store, [(CURRENT_URL, BEFORE.read_bytes())], AUDIT_DAY)
    assert current_senators(conn) == {"H001104", "M001244"}
    assert first.counts["appointees_held_over"] == 2
    assert first.counts["roles_replaced"] == 2
    # The upstream update joins Moody's new term to her appointment: nothing to rewrite.
    later = run_import(conn, store, [(CURRENT_URL, AFTER.read_bytes())], AUDIT_DAY)
    assert later.counts["roles_replaced"] == 0
    assert current_senators(conn) == {"H001104", "M001244"}
    again = run_import(conn, store, [(CURRENT_URL, AFTER.read_bytes())], AUDIT_DAY)
    assert again.counts["roles_replaced"] == 0
    assert again.counts["people_unchanged"] == 2
    # A person or role change writes no event and queues nothing (rule 5).
    assert quiet_counts(conn) == before
