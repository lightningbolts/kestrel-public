"""A district plan loaded before it takes effect is not current until its first day
(decision 0085). The 120th Congress plan (TIGER2026 `tl_2026_53_cd120.zip`, WA-7 and WA-9 kept)
takes effect on 2027-01-03, the day the 119th plan's districts stop (decision 0005).

Runs as kestrel_normalizer in one transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.districts.lookup import districts_at
from kestrel_ingest.districts.tiger import cd_importer
from kestrel_ingest.districts.tiles import districts_in_effect
from kestrel_ingest.maptiles.build import shapes_hash
from test_k04_backfill_db import FIXTURES, load, load_all

CD120 = "https://www2.census.gov/geo/tiger/TIGER2026/CD/tl_2026_53_cd120.zip"
LAST_119 = date(2027, 1, 2)
FIRST_120 = date(2027, 1, 3)
SEATTLE = (-122.3391760, 47.6066328)  # a census block internal point in WA-7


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


@pytest.fixture
def loaded(conn: Any, tmp_path: Path) -> Any:
    load_all(conn, tmp_path)
    body = (FIXTURES / "tiger/tl_2026_53_cd120.zip").read_bytes()
    load(conn, DirStore(tmp_path), "census-tiger", cd_importer(120), [(CD120, body)])
    return conn


def plans(conn: Any) -> dict[int, tuple[date, date | None]]:
    cur = conn.cursor()
    cur.execute(
        "select distinct plan_year, valid_from, valid_to from core.districts"
        " where chamber_id = 'us-lower' and code like 'WA-%'"
    )
    return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


def test_the_new_plan_takes_over_on_its_first_day(loaded: Any) -> None:
    assert plans(loaded) == {
        2025: (date(2025, 1, 3), FIRST_120),
        2027: (FIRST_120, None),
    }


def test_lookup_picks_the_plan_by_date(loaded: Any) -> None:
    def house(day: date) -> list[tuple[str, int]]:
        return [
            (m.code, m.plan_year)
            for m in districts_at(loaded, *SEATTLE, on=day)
            if m.chamber_id == "us-lower"
        ]

    assert house(LAST_119) == [("WA-7", 2025)]
    assert house(FIRST_120) == [("WA-7", 2027)]


def test_tiles_and_map_tiles_pick_the_plan_by_date(loaded: Any) -> None:
    cur = loaded.cursor()
    cur.execute(
        "select plan_year, array_agg(id::text order by code) from core.districts"
        " where chamber_id = 'us-lower' and code like 'WA-%' group by 1"
    )
    ids = dict(cur.fetchall())
    assert [i for i, _ in districts_in_effect(loaded, "us-lower", LAST_119)] == ids[2025]
    assert [i for i, _ in districts_in_effect(loaded, "us-lower", FIRST_120)] == ids[2027]
    # The map tiles rebuild when the plan in effect changes, and not before.
    assert shapes_hash(loaded, date(2026, 12, 1)) == shapes_hash(loaded, LAST_119)
    assert shapes_hash(loaded, LAST_119) != shapes_hash(loaded, FIRST_120)
