"""K-318: dashboard sponsors under their own chamber, and median days that describe bills.

Seeds in fixtures/k318/, loaded after the K-11 and K-51 seeds.
docs/decisions/0391-dashboard-sponsors-own-chamber-and-medians.md
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ml.dashboards.refresh import refresh_all
from test_dashboards import DB, SEEDS, TODAY, _admin, _connect, figures, rows

from scripts.testing import scratch_db as scratch_dbs

K318 = Path(__file__).resolve().parent / "fixtures" / "k318"
REED = "00000000-0000-7000-8000-000000318001"
LANE = "00000000-0000-7000-8000-000000318002"
MOSS = "00000000-0000-7000-8000-000000318003"
PARK = "00000000-0000-7000-8000-000000318004"
VALE = "00000000-0000-7000-8000-000000318005"
SPONSOR_PANELS = ("sponsors", "sponsor_success", "bipartisan")


@pytest.fixture(scope="module")
def ml() -> Iterator[Any]:
    name = f"{DB}_dash{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in (*SEEDS, *sorted(K318.glob("*.sql"))):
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


def member_figures(conn: Any, scope: str, panel: str) -> dict[tuple[str, str, str], float]:
    """(chamber, person id, measure) -> value, for the figures that name one member."""
    return {
        (ch, grp, measure): value
        for ch, grp, measure, value in rows(
            conn,
            "select chamber_id, grp, measure, value from ml.dashboard_figures"
            " where scope = %s and panel = %s and grp <> '*' and grp not like '%%|%%'",
            (scope, panel),
        )
    }


def test_second_chamber_author_counts_under_own_chamber(ml: Any) -> None:
    """Moss, a Senator added as primary sponsor on HB 1-6 after they passed the House, is listed
    only under the Senate, and those House bills do not count toward his success."""
    sponsors = member_figures(ml, "ok", "sponsors")
    assert sponsors == {
        ("ok-lower", REED, "sponsored"): 6,
        ("ok-lower", LANE, "sponsored"): 5,
        ("ok-upper", MOSS, "sponsored"): 6,
        ("ok-upper", PARK, "sponsored"): 5,
        ("ok-upper", VALE, "sponsored"): 5,
    }
    success = member_figures(ml, "ok", "sponsor_success")
    assert success[("ok-upper", MOSS, "passed_share")] == 50.0  # SB 1-3 of SB 1-6
    assert success[("ok-upper", MOSS, "sponsored")] == 6
    assert success[("ok-lower", REED, "passed_share")] == 100.0
    assert ("ok-lower", MOSS, "passed_share") not in success
    # The bills behind Moss's share are his own Senate bills, not the House bills.
    (ids,) = rows(
        ml,
        "select array(select b.identifier from unnest(f.bill_ids) x(id)"
        "  join core.bills b on b.id = x.id order by b.identifier)"
        " from ml.dashboard_figures f where scope = 'ok' and panel = 'sponsor_success'"
        " and grp = %s and measure = 'sponsored'",
        (MOSS,),
    )[0]
    assert ids == ["SB 1", "SB 2", "SB 3", "SB 4", "SB 5", "SB 6"]
    bip = member_figures(ml, "ok", "bipartisan")
    assert bip == {
        ("ok-lower", REED, "bipartisan_share"): 100.0,
        ("ok-lower", REED, "multi_sponsor"): 6,
        ("ok-upper", MOSS, "bipartisan_share"): 100.0,
        ("ok-upper", MOSS, "multi_sponsor"): 6,
    }


def test_no_member_listed_under_another_chamber(ml: Any) -> None:
    """Across every seeded legislature, a member named in a sponsor figure is listed only under
    the chamber of their role in that session (Vale moved from the House to the Senate)."""
    wrong = rows(
        ml,
        """
        select f.scope, f.panel, f.chamber_id, f.label
          from ml.dashboard_figures f
          join ml.dashboard_panels p on p.scope = f.scope and p.panel = f.panel
          join core.sessions s on s.id = p.session_id
         where f.panel = any(%s::text[]) and f.grp <> '*'
           and not exists (
             select from core.person_roles r
              where r.person_id = split_part(f.grp, '|', -1)::uuid
                and r.chamber_id = f.chamber_id
                and r.start_date <= coalesce(s.end_date, %s::date)
                and (r.end_date is null or r.end_date > s.start_date))
        """,
        (list(SPONSOR_PANELS), TODAY),
    )
    assert wrong == []
    assert member_figures(ml, "ok", "sponsors")[("ok-upper", VALE, "sponsored")] == 5


def type_figures(
    conn: Any, scope: str, panel: str, bill_type: str
) -> dict[tuple[str | None, str, str], float]:
    """figures() for one bill-type group other than "All" (K-453)."""
    return {
        (ch, label, measure): value
        for ch, label, measure, value in rows(
            conn,
            "select chamber_id, label, measure, value from ml.dashboard_type_figures"
            " where scope = %s and panel = %s and bill_type = %s",
            (scope, panel, bill_type),
        )
    }


def test_median_days_counts_bills_not_same_day_resolutions(ml: Any) -> None:
    """HB n passed 10n days after introduction, SB n 7n days; the resolutions adopted on the
    day they were introduced do not pull the Bills median to zero. "All" counts them (K-453,
    decision 0509): five simple resolutions and a concurrent one, each at 0 days."""
    f = type_figures(ml, "ok", "passage_time", "bills")
    assert f[("ok-lower", "House of Representatives", "median_days")] == 35
    assert f[("ok-lower", "House of Representatives", "passed")] == 6
    assert f[("ok-upper", "Senate", "median_days")] == 14
    assert f[("ok-upper", "Senate", "passed")] == 3
    assert f[(None, "Both chambers", "median_days")] == 21
    assert f[(None, "Both chambers", "passed")] == 9
    s = type_figures(ml, "ok", "summary", "bills")
    assert s[(None, "Median days to pass the first chamber", "median_days")] == 21
    every = figures(ml, "ok", "passage_time")
    assert every[("ok-lower", "House of Representatives", "median_days")] == 5
    assert every[("ok-lower", "House of Representatives", "passed")] == 12
    assert every[(None, "Both chambers", "median_days")] == 10
    assert every[(None, "Both chambers", "passed")] == 15
    assert (
        figures(ml, "ok", "summary")[(None, "Median days to pass the first chamber", "median_days")]
        == 10
    )
    res = type_figures(ml, "ok", "passage_time", "resolutions")
    assert res[(None, "Both chambers", "median_days")] == 0
    assert res[(None, "Both chambers", "passed")] == 6


def test_unicameral_median_from_final_reading(ml: Any) -> None:
    """A one-chamber legislature whose actions say Final Reading, never passage, gets a median;
    its same-day resolution stays out of Bills and counts in "All" (K-453)."""
    f = type_figures(ml, "dc", "passage_time", "bills")
    assert f[("dc-council", "Council", "median_days")] == 35
    assert f[("dc-council", "Council", "passed")] == 4
    assert f[(None, "Both chambers", "median_days")] == 35
    every = figures(ml, "dc", "passage_time")
    assert every[("dc-council", "Council", "passed")] == 5
    assert member_figures(ml, "dc", "sponsors") == {
        ("dc-council", "00000000-0000-7000-8000-000000318011", "sponsored"): 5
    }
