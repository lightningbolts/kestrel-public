"""K-475: each legislature's bills and actions by week, for the dashboards map's time slider.

Seeds: the K-11 and K-51 seeds (test_dashboards.SEEDS).
docs/decisions/0527-dashboard-map-toolbar-slider-parity.md
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from kestrel_ml.dashboards.refresh import refresh_all
from kestrel_ml.dashboards.weeks import WEEKS, first_week, write_weeks
from test_dashboards import DB, SEEDS, TODAY, _admin, _connect, rows

from scripts.testing import scratch_db as scratch_dbs


@pytest.fixture(scope="module")
def ml() -> Iterator[Any]:
    """A scratch copy of the test database with the dashboard seeds, after one dashboard run."""
    name = f"{DB}_wk{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in SEEDS:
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


Week = tuple[list[str], list[str], list[str], int]


def weeks(conn: Any, scope: str, bill_type: str = "all") -> dict[date, Week]:
    return {
        w: (sorted(map(str, i)), sorted(map(str, e)), sorted(map(str, a)), n)
        for w, i, e, a, n in rows(
            conn,
            "select week, introduced, enacted, acted, actions from ml.dashboard_weeks"
            " where scope = %s and bill_type = %s",
            (scope, bill_type),
        )
    }


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def test_window_ends_with_todays_week() -> None:
    lo = first_week(TODAY)
    assert lo.weekday() == 0
    assert monday(TODAY) - lo == timedelta(weeks=WEEKS - 1)


def test_weeks_match_the_bills_and_actions(ml: Any) -> None:
    got = weeks(ml, "wa")
    assert got, "Washington's seed has bills and actions in the window"
    lo = first_week(TODAY)
    # Every week is a Monday inside the window, and a stored week is never empty.
    for w, (i, e, a, n) in got.items():
        assert w.weekday() == 0 and lo <= w <= TODAY
        assert i or e or a
        assert (n > 0) == bool(a)
    # The introduced and enacted bills, and the actions, add up to what core holds in the window.
    jur = rows(ml, "select id from core.jurisdictions where abbr = 'wa'")[0][0]
    intro = rows(
        ml,
        "select id, introduced_on from core.bills where jurisdiction_id = %s and removed_at is null"
        " and introduced_on between %s and %s",
        (jur, lo, TODAY),
    )
    assert sum(len(i) for i, _, _, _ in got.values()) == len(intro)
    for bill, on in intro:
        assert str(bill) in got[monday(on)][0]
    enacted = rows(
        ml,
        "select count(*) from core.bills where jurisdiction_id = %s and removed_at is null"
        " and enacted_on between %s and %s",
        (jur, lo, TODAY),
    )[0][0]
    assert sum(len(e) for _, e, _, _ in got.values()) == enacted
    actions = rows(
        ml,
        "select count(*) from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " where b.jurisdiction_id = %s and b.removed_at is null and a.removed_at is null"
        " and a.acted_on between %s and %s",
        (jur, lo, TODAY),
    )[0][0]
    assert sum(n for _, _, _, n in got.values()) == actions


def test_bill_type_groups_split_the_all_rows(ml: Any) -> None:
    sql = "select distinct bill_type from ml.dashboard_weeks where scope = 'wa'"
    groups = {t for (t,) in rows(ml, sql)}
    assert "all" in groups
    total = sum(len(i) for i, _, _, _ in weeks(ml, "wa").values())
    # Every bill is in "all" and in exactly one of Bills or Resolutions.
    split = sum(
        len(i) for t in ("bills", "resolutions") for i, _, _, _ in weeks(ml, "wa", t).values()
    )
    assert split == total


def test_a_second_write_changes_nothing(ml: Any) -> None:
    jur = rows(ml, "select id from core.jurisdictions where abbr = 'wa'")[0][0]
    before = weeks(ml, "wa")
    write_weeks(ml, "wa", jur, TODAY)
    ml.commit()
    assert weeks(ml, "wa") == before


def test_the_stored_counts_match_the_lists(ml: Any) -> None:
    jur = rows(ml, "select id from core.jurisdictions where abbr = 'wa'")[0][0]
    for i, e, a, ni, ne, na, ie in rows(
        ml,
        "select introduced, enacted, acted, introduced_count, enacted_count, acted_count,"
        " introduced_enacted from ml.dashboard_weeks where scope = 'wa'",
    ):
        assert (ni, ne, na) == (len(i), len(e), len(a))
        enacted = rows(
            ml,
            "select count(*) from core.bills where id = any(%s::uuid[]) and enacted_on <= %s",
            ([str(x) for x in i], TODAY),
        )[0][0]
        assert ie == enacted
    assert jur
