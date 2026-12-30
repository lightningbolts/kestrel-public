"""K-336: a U.S. senator's state in dashboard figures, and no bipartisan share where no sponsor
is a Democrat or a Republican.

Seed in fixtures/k336/, loaded after the K-11 and K-51 seeds.
docs/decisions/0408-senator-states-and-no-major-party-figures.md
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ml.dashboards.refresh import refresh_all
from test_dashboards import DB, SEEDS, TODAY, _admin, _connect, facts, figures, rows

from scripts.testing import scratch_db as scratch_dbs

K336 = Path(__file__).resolve().parent / "fixtures" / "k336"
SAND = "00000000-0000-7000-8000-000000336001"  # U.S. senator, "FL, Class 1"
BAKER = "00000000-0000-7000-8000-000000000116"  # U.S. senator, "WA, Class 1"
REP = "00000000-0000-7000-8000-000000000111"  # U.S. representative, district WA-1


@pytest.fixture(scope="module")
def ml() -> Iterator[Any]:
    name = f"{DB}_dash{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in (*SEEDS, *sorted(K336.glob("*.sql"))):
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


def test_senators_carry_their_state(ml: Any) -> None:
    """A senator has no district, so the name's suffix takes the state from the seat."""
    people = facts(ml, "us", "sponsors")["people"]
    assert people[SAND] == {"party": "Republican", "district": "FL"}
    assert people[BAKER] == {"party": "Democratic", "district": "WA"}
    # A representative keeps the district code, a string as before.
    assert isinstance(people[REP]["district"], str)
    assert (
        people[REP]["district"]
        == rows(
            ml,
            "select d.code from core.person_roles r join core.districts d on d.id = r.district_id"
            " where r.person_id = %s",
            (REP,),
        )[0][0]
    )


def test_senators_carry_their_state_in_metric_panels(ml: Any) -> None:
    """The metric panels name members through their own people facts."""
    people = facts(ml, "us", "bipartisan")["people"]
    assert people[SAND] == {"party": "Republican", "district": "FL"}


def test_no_major_parties_has_no_bipartisan_share(ml: Any) -> None:
    """Puerto Rico's sponsors are all PNP and PPD: no share, the reason instead."""
    f = figures(ml, "pr", "bipartisan")
    assert not [k for k in f if k[2] == "bipartisan_share"]
    # The count of bills with two or more sponsors is still true, and stays.
    assert f[("pr-lower", "House of Representatives", "multi_sponsor")] == 7
    # No member ranking by a share that cannot be above zero.
    assert not [k for k in f if k[1] not in ("House of Representatives", "Both chambers")]
    assert facts(ml, "pr", "bipartisan")["reasons"] == {"bipartisan_share": "no_major_parties"}
    assert not [k for k in figures(ml, "pr", "summary") if k[2] == "bipartisan_share"]
    assert facts(ml, "pr", "summary")["reasons"]["bipartisan_share"] == "no_major_parties"


def test_both_parties_keep_their_share(ml: Any) -> None:
    """Congress has Democratic and Republican sponsors: its share is counted as before."""
    f = figures(ml, "us", "bipartisan")
    assert f[("us-upper", "Senate", "bipartisan_share")] == 100.0
    assert facts(ml, "us", "bipartisan").get("reasons", {}) == {}
    assert "bipartisan_share" not in facts(ml, "us", "summary")["reasons"]
