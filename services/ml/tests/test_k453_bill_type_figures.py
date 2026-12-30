"""K-453: every dashboard and district figure for each bill-type group.

Seeds: the K-11 and K-51 seeds, K-318's Oklahoma and D.C. (fixtures/k318/), then
fixtures/k453/bill_types_seed.sql. docs/decisions/0509-dashboard-bill-type-filter.md
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ml.dashboards.figures import BILL_TYPES
from kestrel_ml.dashboards.refresh import refresh_all
from test_dashboards import DB, SEEDS, TODAY, _admin, _connect, facts, figures, rows

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WARD_1 = "00000000-0000-7000-8000-000000453001"


@pytest.fixture(scope="module")
def ml() -> Iterator[Any]:
    name = f"{DB}_bt{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in (
                *SEEDS,
                *sorted((FIXTURES / "k318").glob("*.sql")),
                FIXTURES / "k453" / "bill_types_seed.sql",
            ):
                su.cursor().execute(seed.read_text())
            su.commit()
        finally:
            su.close()
        conn = _connect(name, "kestrel_ml")
        try:
            refresh_all(conn, today=TODAY)
            yield conn
        finally:
            conn.close()
    finally:
        scratch_dbs.release(name)


def typed(conn: Any, scope: str, panel: str, bill_type: str) -> dict[tuple[Any, str, str], float]:
    """(chamber, label, measure) -> value for one bill-type group."""
    return {
        (ch, label, measure): value
        for ch, label, measure, value in rows(
            conn,
            "select chamber_id, label, measure, value from ml.dashboard_type_figures"
            " where scope = %s and panel = %s and bill_type = %s",
            (scope, panel, bill_type),
        )
    }


def test_each_bill_is_counted_in_its_groups(ml: Any) -> None:
    """Every measure counts in "All"; bills in Bills; every resolution and memorial in
    Resolutions and in its own kind; a nomination only in "All"."""
    intro = (None, "Bills this session", "introduced")
    assert figures(ml, "ok", "summary")[intro] == 36
    counts = {t: typed(ml, "ok", "summary", t).get(intro) for t in BILL_TYPES[1:]}
    assert counts == {
        "bills": 27,
        "resolutions": 8,
        "joint-resolutions": 1,
        "concurrent-resolutions": 1,
        "simple-resolutions": 5,
        "memorials": 1,
    }
    # The menu lists the groups the legislature has, in menu order.
    assert facts(ml, "ok", "summary")["billTypes"] == list(BILL_TYPES)
    # Washington's seed has only bills: no resolution group, and no rows for one.
    assert facts(ml, "wa", "summary")["billTypes"] == ["all", "bills"]
    assert not rows(
        ml,
        "select 1 from ml.dashboard_type_figures where scope = 'wa' and bill_type <> 'bills'",
    )


def test_every_bill_panel_has_type_figures(ml: Any) -> None:
    """Each panel that counts bills writes the groups; the makeup counts seats and has none."""
    panels = {
        p for (p,) in rows(ml, "select panel from ml.dashboard_type_figures where scope = 'ok'")
    }
    # The committees panel counts committee actions, and Oklahoma's seed has none.
    assert panels == {
        "bipartisan",
        "bottlenecks",
        "pace",
        "passage_time",
        "sponsor_success",
        "sponsors",
        "summary",
        "topics",
    }
    assert not rows(ml, "select 1 from ml.dashboard_type_figures where panel = 'makeup'")
    assert rows(ml, "select 1 from ml.dashboard_type_figures where panel = 'committees'")
    # Every bill behind a Bills figure is a bill (or not classified, as Washington's seed), and
    # behind a Resolutions figure a resolution.
    wrong = rows(
        ml,
        """
        select f.panel, f.measure, f.bill_type, b.identifier
          from ml.dashboard_type_figures f, unnest(f.bill_ids) as x(id)
          join core.bills b on b.id = x.id
         where (f.bill_type = 'bills'
                and not ('bill' = any(b.classification) or b.classification = '{}'))
            or (f.bill_type = 'resolutions'
                and not b.classification && array['resolution', 'joint resolution',
                  'concurrent resolution', 'memorial', 'joint memorial', 'concurrent memorial'])
            or (f.bill_type = 'simple-resolutions' and not 'resolution' = any(b.classification))
        """,
    )
    assert wrong == []


def test_bill_counts_per_type(ml: Any) -> None:
    """The panel facts carry the bills behind each group's charts, for the 20-bill rule."""
    f = facts(ml, "ok", "passage_time")
    assert f["billCounts"]["|median_days"] == 15
    assert f["typeBillCounts"]["bills"]["|median_days"] == 9
    assert f["typeBillCounts"]["resolutions"]["|median_days"] == 6


def test_all_ids_unchanged_and_type_ids_distinct(ml: Any) -> None:
    """An "All" figure keeps the id it had before K-453, so its links stay; a group's figure has
    its own."""
    ((all_id, same),) = rows(
        ml,
        "select id::text, id = md5(concat_ws('|', 'ok', 'summary', '', '*', 'introduced'))::uuid"
        " from ml.dashboard_figures where scope = 'ok' and panel = 'summary'"
        " and measure = 'introduced'",
    )
    assert same
    ids = rows(
        ml,
        "select id::text from ml.dashboard_type_figures where scope = 'ok' and panel = 'summary'"
        " and measure = 'introduced'",
    )
    assert len(ids) == 6 and all_id not in {i for (i,) in ids}


def test_district_median_matches_the_summary(ml: Any) -> None:
    """The district median uses the summary's definition, the one-chamber final-reading fallback
    included: Ward 1 holds every D.C. measure, so its figures are the Council's."""
    ((shape_figures, type_figures),) = rows(
        ml,
        "select figures, type_figures from ml.district_shapes where map_key = 'dc-council'"
        " and district_id = %s",
        (WARD_1,),
    )
    summary = figures(ml, "dc", "summary")
    median = (None, "Median days to pass the first chamber", "median_days")
    assert shape_figures["median_days"]["value"] == summary[median] == 28
    assert shape_figures["sponsored"]["value"] == 6
    assert type_figures["bills"]["median_days"]["value"] == 35
    assert (
        type_figures["bills"]["median_days"]["value"] == typed(ml, "dc", "summary", "bills")[median]
    )
    assert type_figures["bills"]["sponsored"]["value"] == 5
    assert type_figures["resolutions"]["median_days"]["value"] == 0
    assert type_figures["simple-resolutions"]["sponsored"]["value"] == 1
    # Each district figure of a group links to its own row.
    ((value,),) = rows(
        ml,
        "select value from ml.dashboard_type_figures where id = %s",
        (type_figures["bills"]["median_days"]["id"],),
    )
    assert value == 35


def test_type_reasons(ml: Any) -> None:
    """A group with no figure for a mode says why: Oklahoma's memorial never passed."""
    reasons = facts(ml, "ok", "summary")["typeReasons"]
    assert reasons["memorials"]["median_days"] == "no_passed_bills"
    assert "bills" not in reasons or "median_days" not in reasons["bills"]


def test_refresh_is_idempotent(ml: Any) -> None:
    """A second count of unchanged data writes the same rows with the same ids, in both tables
    and in the districts' type figures."""

    def snapshot() -> tuple[Any, ...]:
        return (
            rows(ml, "select id, value, bill_ids from ml.dashboard_figures order by id"),
            rows(
                ml,
                "select id, bill_type, value, bill_ids from ml.dashboard_type_figures order by id",
            ),
            rows(
                ml,
                "select map_key, district_id, type_figures from ml.district_shapes order by 1, 2",
            ),
        )

    first = snapshot()
    refresh_all(ml, today=TODAY, everything=True)
    assert snapshot() == first
