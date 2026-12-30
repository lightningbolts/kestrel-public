"""K-492: the bipartisan cosponsor score groups the session's sponsor rows once.

Wisconsin lists about ten primary sponsors a bill. The planner guessed one row where the Senate's
members met their prime sponsorships, ran a nested loop, and grouped every sponsor row again for
each member's bill; the Senate map timed out on every hourly run. These tests give Washington the
same shape (every legislator a primary sponsor of every bill) and check the plan and the figures.

Seeds: the K-11 and K-51 seeds (test_dashboards.SEEDS).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from kestrel_ml.dashboards import maps
from kestrel_ml.dashboards.figures import BILLS, figure_session
from test_dashboards import DB, SEEDS, TODAY, _admin, _connect, rows

from scripts.testing import scratch_db as scratch_dbs

# Every Washington legislator with a role becomes a primary sponsor of every Washington bill that
# has a sponsor row already, as Wisconsin's joint authors are.
JOINT_PRIMARIES = """
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, p.person_id, 'joint author', 'primary', 100 + p.k
  from core.bills b
  join (select person_id, row_number() over (order by person_id) as k
          from (select distinct r.person_id from core.person_roles r
                  join core.chambers ch on ch.id = r.chamber_id
                 where ch.jurisdiction_id = (select id from core.jurisdictions where abbr = 'wa'))
               people) p on true
 where b.jurisdiction_id = (select id from core.jurisdictions where abbr = 'wa')
   and exists (select from core.bill_sponsors s where s.bill_id = b.id)
   and not exists (select from core.bill_sponsors s
                    where s.bill_id = b.id and s.person_id = p.person_id);
analyze core.bill_sponsors;
analyze core.bills;
analyze core.person_roles;
"""


KEYS = ("wa-upper", "wa-lower")


@pytest.fixture(scope="module")
def ml() -> Iterator[Any]:
    """A scratch copy of the test database with the dashboard seeds and joint primary sponsors."""
    name = f"{DB}_dash{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in SEEDS:
                su.cursor().execute(seed.read_text())
            su.cursor().execute(JOINT_PRIMARIES)
            su.commit()
        finally:
            su.close()
        conn = _connect(name, "kestrel_ml")
        try:
            # The maps' districts (ml.district_shapes), which the score query reads.
            for key in KEYS:
                maps.refresh_map(conn, spec(conn, key), TODAY)
            conn.commit()
            yield conn
        finally:
            conn.close()
    finally:
        scratch_dbs.release(name)


def spec(conn: Any, key: str) -> maps.MapSpec:
    return next(s for s in maps.map_specs(conn, TODAY) if s.key == key)


def cosponsor_query(
    conn: Any, s: maps.MapSpec, today: date, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, tuple[Any, ...]]:
    """The cosponsor score's query and parameters, as the map refresh would run them."""
    session = figure_session(conn, s.bills_jurisdiction_id, today, BILLS)
    assert session is not None
    seen: dict[str, Any] = {}

    def capture(
        _c: Any, _scope: str, _panel: str, query: str, params: Any, typed: bool = False
    ) -> int:
        seen["query"], seen["params"] = query, tuple(params)
        return 0

    monkeypatch.setattr(maps, "insert_figures", capture)
    maps._score_figures(conn, s, today, None, session.id)
    monkeypatch.undo()
    return seen["query"], seen["params"]


def nodes(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


@pytest.mark.parametrize("key", KEYS)
def test_the_sponsor_rows_are_grouped_once(
    ml: Any, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    query, params = cosponsor_query(ml, spec(ml, key), TODAY, monkeypatch)
    cur = ml.cursor()
    # The production plan (K-492): the planner's row guesses made it loop where a hash join was
    # needed. Without hash and merge joins every join here is a loop, so the grouping must be
    # kept to run once.
    cur.execute("set local enable_hashjoin = off")
    cur.execute("set local enable_mergejoin = off")
    cur.execute("explain (analyze, format json) " + query, params)
    plan = cur.fetchone()[0][0]["Plan"]
    ml.rollback()
    assert plan["Actual Rows"] > 0, "the query scores the districts"
    grouped = [n for n in nodes(plan) if "Group Key" in n]
    assert grouped, "the query groups the sponsor rows by bill"
    # A grouping that runs once per row of another node is the K-492 loop. (A parallel worker's
    # share that never started counts 0 loops.)
    for n in grouped:
        assert n["Actual Loops"] <= 1, (n["Node Type"], n["Group Key"], n["Actual Loops"])


def test_the_scores_are_written(ml: Any) -> None:
    """Every district with a current member who is a prime sponsor has a score, and with every
    legislator a sponsor of every bill, each of those bills is bipartisan."""
    for key in KEYS:
        got = rows(
            ml,
            "select value from ml.dashboard_figures where scope = %s and panel = 'district_map'"
            " and measure = 'cosponsor_bipartisan'",
            (key,),
        )
        assert got, key
        assert {v for (v,) in got} == {100.0}, key
