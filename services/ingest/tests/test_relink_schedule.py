"""A vote adapter relinks its casts only when its roster changed, and a failed relink does
not fail the run (decision 0139)."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.pipeline.relink import fingerprint, relink_if_changed
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs


@dataclass(frozen=True)
class Member:
    person_id: str
    name: str
    start: date


A = Member("p-1", "Achor", date(2025, 1, 13))
B = Member("p-2", "Bentley", date(2025, 1, 13))


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def test_the_fingerprint_ignores_order_and_sees_a_change() -> None:
    assert fingerprint([A, B]) == fingerprint([B, A])
    assert fingerprint([A]) != fingerprint([A, B])
    assert fingerprint({"k": [A, B]}) == fingerprint({"k": [B, A]})
    assert fingerprint({"k": [A]}) != fingerprint({"j": [A]})


def test_a_relink_runs_once_per_roster(conn: Any) -> None:
    calls: list[int] = []

    def relink() -> int:
        calls.append(1)
        return 3

    def run(roster: list[Member]) -> Counter[str]:
        counts: Counter[str] = Counter()
        errors: list[dict[str, str]] = []
        relink_if_changed(conn, "x-votes", "ocd-x", fingerprint(roster), counts, errors, relink)
        assert errors == []
        return counts

    assert run([A]) == Counter({"casts_relinked": 3})
    assert run([A]) == Counter({"relink_skipped": 1})
    assert run([A, B]) == Counter({"casts_relinked": 3})  # a new member: link again
    assert len(calls) == 2


def test_a_failed_relink_is_an_error_and_is_tried_again(conn: Any) -> None:
    def timeout() -> int:
        conn.cursor().execute("select pg_sleep(0.2)")
        conn.cursor().execute("select 1/0")  # stands in for a statement timeout
        return 0

    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    print_ = fingerprint([A])
    relink_if_changed(conn, "x-votes", "ocd-x", print_, counts, errors, timeout)
    assert [e["ref"] for e in errors] == ["relink"] and "casts_relinked" not in counts
    # The connection is usable again, and the roster is not marked done.
    cur = conn.cursor()
    cur.execute("select 1")
    assert cur.fetchone() == [1]
    conn.commit()
    counts = Counter()
    relink_if_changed(conn, "x-votes", "ocd-x", print_, counts, [], lambda: 2)
    assert counts == Counter({"casts_relinked": 2})


def test_the_relink_gets_a_longer_statement_timeout(conn: Any) -> None:
    seen: list[str] = []

    def relink() -> int:
        cur = conn.cursor()
        cur.execute("show statement_timeout")
        seen.append(cur.fetchone()[0])
        return 0

    relink_if_changed(conn, "x-votes", "ocd-x", fingerprint([A]), Counter(), [], relink)
    assert seen == ["10min"]
