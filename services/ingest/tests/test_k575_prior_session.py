# ruff: noqa: F811  (the conn fixture is imported for pytest and used as test arguments)
"""K-575: derive `prior_session` bill relations from the related_bills job's own matches.

A bill reintroduced in a later session links to at most one bill of each earlier session: a
related bill at similarity 0.8 or more, or at 0.5 or more with the same normalised title. The
rows are the related_bills job's (`source = 'related_bills'`) and no other source's rows are
touched. A second run writes nothing. A carry-over merge moves the rows without a key conflict.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any

from kestrel_ingest.merge_carryover import merge_copy
from kestrel_ingest.text import prior_session
from wa_wslws.conftest import conn, scratch_db  # noqa: F401  (pytest fixtures)

JUR = "ocd-jurisdiction/country:us/state:zz/government"
KIND = "prior_session"
SOURCE = "related_bills"


def _rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()]


def _one(conn: Any, sql: str, *params: Any) -> Any:
    return _rows(conn, sql, *params)[0][0]


def _db(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (%s, 'state', 'Testland', 'zz', 'America/Los_Angeles', 'Test Legislature')"
        " on conflict do nothing",
        (JUR,),
    )
    conn.commit()


def _session(conn: Any, identifier: str, start: str | None) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'regular', true, %s) returning id",
        (JUR, identifier, f"{identifier} Regular Session", start),
    )
    session = str(cur.fetchone()[0])
    conn.commit()
    return session


def _bill(conn: Any, session: str, number: int, title: str) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at)"
        " values (%s, %s, 'HB', %s, %s, %s, 'introduced', %s, now()) returning id",
        (
            JUR,
            session,
            number,
            f"HB {number}",
            title,
            hashlib.sha256(f"{number}".encode()).digest(),
        ),
    )
    bill = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, 'v1', 'Introduced', 1, %s)",
        (bill, f"https://example.test/{number}.pdf"),
    )
    conn.commit()
    return bill


def _version(conn: Any, bill: str) -> str:
    return str(
        _one(conn, "select id from core.bill_versions where bill_id = %s and ordinal = 1", bill)
    )


def _related(conn: Any, bill: str, other: str, similarity: float) -> None:
    cur = conn.cursor()
    cur.execute(
        "insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank,"
        " similarity, version_id, related_version_id, method)"
        " values (%s, %s, true, 1, %s, %s, %s, 'test')",
        (bill, other, similarity, _version(conn, bill), _version(conn, other)),
    )
    conn.commit()


def _prior(conn: Any) -> list[tuple[Any, ...]]:
    """Every prior_session row as (bill identifier, related identifier, source)."""
    return _rows(
        conn,
        "select b.identifier, r.related_identifier, r.source from core.bill_relations r"
        " join core.bills b on b.id = r.bill_id where r.kind = %s"
        " order by 1, 2, 3",
        KIND,
    )


def _relations(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select id, bill_id::text, related_bill_id::text, related_identifier, kind, source"
        " from core.bill_relations where kind = %s order by id",
        KIND,
    )


def test_a_strong_text_match_links_the_earlier_bill(conn: Any) -> None:
    _db(conn)
    old = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    later = _session(conn, "2027-2028", "2027-01-11")
    earlier = _bill(conn, old, 1234, "A completely different title")
    same = _bill(conn, new, 5678, "Tenant notice by certified mail")
    future = _bill(conn, later, 1234, "Tenant notice by certified mail")
    bill = _bill(conn, new, 1234, "Tenant notice by certified mail")
    _related(conn, bill, earlier, 0.9)
    # The same session and a later session are not earlier, even at a stronger match.
    _related(conn, bill, same, 0.99)
    _related(conn, bill, future, 0.99)

    assert prior_session.derive(conn.cursor(), bill) == 1
    conn.commit()
    assert _prior(conn) == [("HB 1234", "HB 1234", SOURCE)]
    # Only bill -> earlier bill: the web reads both directions.
    assert _rows(
        conn,
        "select count(*) from core.bill_relations where bill_id = %s and kind = %s",
        earlier,
        KIND,
    ) == [(0,)]


def test_a_weaker_match_needs_the_same_normalised_title(conn: Any) -> None:
    _db(conn)
    old = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    same = _bill(conn, old, 100, "TENANT notice:  certified mail!")
    other = _bill(conn, old, 200, "A different subject entirely")
    bill = _bill(conn, new, 1234, "Tenant notice, certified mail")
    _related(conn, bill, same, 0.6)
    _related(conn, bill, other, 0.6)

    assert prior_session.derive(conn.cursor(), bill) == 1
    conn.commit()
    assert _prior(conn) == [("HB 1234", "HB 100", SOURCE)]


def test_a_weak_match_with_another_title_links_nothing(conn: Any) -> None:
    _db(conn)
    old = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    other = _bill(conn, old, 100, "A different subject entirely")
    bill = _bill(conn, new, 1234, "Tenant notice by certified mail")
    _related(conn, bill, other, 0.6)

    assert prior_session.derive(conn.cursor(), bill) == 0
    conn.commit()
    assert _prior(conn) == []


def test_one_bill_per_earlier_session_and_the_best_one_wins(conn: Any) -> None:
    _db(conn)
    first = _session(conn, "2017-2018", "2017-01-09")
    second = _session(conn, "2019-2020", "2019-01-14")
    third = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    bill = _bill(conn, new, 1234, "Tenant notice by certified mail")

    # Highest similarity wins.
    low = _bill(conn, first, 100, "A different subject entirely")
    high = _bill(conn, first, 200, "Another different subject")
    _related(conn, bill, low, 0.88)
    _related(conn, bill, high, 0.93)
    # At equal similarity, the same title wins over the lower identifier.
    lower = _bill(conn, second, 100, "A different subject entirely")
    titled = _bill(conn, second, 200, "TENANT NOTICE - by certified mail")
    _related(conn, bill, lower, 0.9)
    _related(conn, bill, titled, 0.9)
    # Then the lowest identifier wins.
    high_id = _bill(conn, third, 200, "Tenant  notice, by certified mail!")
    low_id = _bill(conn, third, 100, "Tenant notice: by certified mail")
    _related(conn, bill, high_id, 0.9)
    _related(conn, bill, low_id, 0.9)

    assert prior_session.derive(conn.cursor(), bill) == 3
    conn.commit()
    assert _prior(conn) == [
        ("HB 1234", "HB 100", SOURCE),
        ("HB 1234", "HB 200", SOURCE),
        ("HB 1234", "HB 200", SOURCE),
    ]
    assert _rows(
        conn,
        "select s.identifier, r.related_identifier from core.bill_relations r"
        " join core.bills b on b.id = r.related_bill_id"
        " join core.sessions s on s.id = b.session_id"
        " where r.kind = %s order by s.identifier, r.related_identifier",
        KIND,
    ) == [
        ("2017-2018", "HB 200"),
        ("2019-2020", "HB 200"),
        ("2021-2022", "HB 100"),
    ]


def test_a_second_run_writes_nothing(conn: Any) -> None:
    _db(conn)
    old = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    earlier = _bill(conn, old, 100, "Tenant notice by certified mail")
    bill = _bill(conn, new, 1234, "Tenant notice by certified mail")
    _related(conn, bill, earlier, 0.9)

    assert prior_session.derive(conn.cursor(), bill) == 1
    conn.commit()
    rows = _relations(conn)
    assert prior_session.derive(conn.cursor(), bill) == 0
    conn.commit()
    assert _relations(conn) == rows


def test_the_backfill_derives_every_bill_and_is_safe_twice(conn: Any) -> None:
    _db(conn)
    old = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    earlier_one = _bill(conn, old, 100, "Water")
    earlier_two = _bill(conn, old, 200, "Roads")
    first = _bill(conn, new, 1234, "Water")
    second = _bill(conn, new, 4321, "Roads")
    _related(conn, first, earlier_one, 0.9)
    _related(conn, second, earlier_two, 0.9)

    counts = prior_session.backfill(conn, batch=1)
    assert (counts["bills"], counts["bills_changed"], counts["rows"]) == (2, 2, 2)
    assert _prior(conn) == [
        ("HB 1234", "HB 100", SOURCE),
        ("HB 4321", "HB 200", SOURCE),
    ]
    rows = _relations(conn)
    again = prior_session.backfill(conn, batch=1)
    assert (again["bills"], again["bills_changed"], again["rows"]) == (2, 0, 0)
    assert _relations(conn) == rows


def test_another_source_s_prior_session_row_is_left_alone(conn: Any) -> None:
    _db(conn)
    old = _session(conn, "2021-2022", "2021-01-11")
    new = _session(conn, "2025-2026", "2025-01-13")
    earlier = _bill(conn, old, 100, "Tenant notice by certified mail")
    other = _bill(conn, old, 200, "A different subject entirely")
    bill = _bill(conn, new, 1234, "Tenant notice by certified mail")
    cur = conn.cursor()
    cur.execute(
        "insert into core.bill_relations (bill_id, related_bill_id, related_identifier, kind,"
        " source) values (%s, %s, 'HB 100', %s, 'openstates')",
        (bill, earlier, KIND),
    )
    # The old related_bills row this job wrote before is replaced; Open States' stays.
    cur.execute(
        "insert into core.bill_relations (bill_id, related_bill_id, related_identifier, kind,"
        " source) values (%s, %s, 'HB 200', %s, %s)",
        (bill, other, KIND, SOURCE),
    )
    conn.commit()
    _related(conn, bill, earlier, 0.9)

    prior_session.derive(conn.cursor(), bill)
    conn.commit()
    assert _prior(conn) == [("HB 1234", "HB 100", "openstates")]


def test_a_carry_over_merge_moves_the_rows_without_a_key_conflict(conn: Any) -> None:
    _db(conn)
    first = _session(conn, "2017-2018", "2017-01-09")
    second = _session(conn, "2021-2022", "2021-01-11")
    term = _session(conn, "2025-2026", "2025-01-13")
    one = _bill(conn, first, 100, "Water")
    two = _bill(conn, second, 100, "Water")
    dup = _bill(conn, term, 1817, "Public finance")
    keep = _bill(conn, term, 1816, "Public finance")
    other = _bill(conn, term, 1900, "Roads")
    cur = conn.cursor()
    cur.executemany(
        "insert into core.bill_relations (bill_id, related_bill_id, related_identifier, kind,"
        " source) values (%s, %s, %s, %s, %s)",
        [
            (dup, one, "HB 100", KIND, SOURCE),
            (dup, two, "HB 100", KIND, SOURCE),
            (keep, two, "HB 100", KIND, "openstates"),
            (other, dup, "HB 1817", KIND, "openstates"),
            (other, keep, "HB 1816", KIND, "openstates"),
        ],
    )
    conn.commit()

    merge_copy(cur, keep, dup, Counter())
    conn.commit()
    assert _prior(conn) == [
        ("HB 1816", "HB 100", "openstates"),
        ("HB 1816", "HB 100", SOURCE),
        ("HB 1900", "HB 1816", "openstates"),
    ]
