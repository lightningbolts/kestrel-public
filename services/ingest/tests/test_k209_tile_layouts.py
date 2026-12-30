"""K-209: a district tile layout for every chamber with districts (spec section 15, decision 0292).

The layout files are checked against `fixtures/k209/district-codes.json`, the codes the TIGER
parser reads from the real TIGER2026 SLDU and SLDL zips and the TIGER2025 CD119 zips (codes
only; the zips are 240 MB). The database test loads the K-04 TIGER fixtures and runs the daily
loader (`tiles load`) as kestrel_normalizer in a transaction that is rolled back.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.districts.tiles import (
    build_layout,
    dump_layout,
    grid_size,
    layout_chambers,
    layout_doc,
    load_all,
    read_layout,
)
from test_k04_backfill_db import load_all as load_k04

CODES = json.loads((Path(__file__).parent / "fixtures/k209/district-codes.json").read_text())
CHAMBERS: dict[str, list[str]] = CODES["chambers"]


def test_every_chamber_with_districts_has_a_layout() -> None:
    assert sorted(CHAMBERS) == layout_chambers()
    assert len(CHAMBERS) == 103  # 49 x 2, Nebraska, D.C., Puerto Rico x 2, the U.S. House


@pytest.mark.parametrize("chamber_id", sorted(CHAMBERS))
def test_layout_places_every_district_in_its_own_cell(chamber_id: str) -> None:
    layout = read_layout(chamber_id)
    assert layout["chamber_id"] == chamber_id
    tiles = layout["tiles"]
    assert set(tiles) == set(CHAMBERS[chamber_id])
    cells = [tuple(c) for c in tiles.values()]
    assert len(set(cells)) == len(cells), "two districts share a cell"
    assert all(0 <= c < layout["cols"] and 0 <= r < layout["rows"] for c, r in cells)
    assert layout["checked_by"] is None


def test_us_house_layout_is_national() -> None:
    tiles = read_layout("us-lower")["tiles"]
    assert len(tiles) == 441  # 435 seats, D.C., Puerto Rico, and four island areas
    # Seattle is northwest of Miami, and the insets sit on the bottom rows.
    assert tiles["WA-7"][0] < tiles["FL-27"][0] and tiles["WA-7"][1] < tiles["FL-27"][1]
    rows = read_layout("us-lower")["rows"]
    assert all(tiles[c][1] >= rows - 3 for c in ("AK-AL", "HI-1", "HI-2", "PR-AL", "GU-AL"))


def test_grid_fits_the_districts_with_room() -> None:
    points = {str(i): (-120.0 + i % 7, 45.0 + i // 7) for i in range(49)}
    cols, rows = grid_size(points)
    assert cols * rows >= 49 * 1.4
    assert 0.4 <= cols / rows <= 2.5


def test_dump_layout_is_json_with_one_tile_per_line() -> None:
    tiles = build_layout({"1": (-120.0, 47.0), "2": (-118.0, 46.0), "10A": (-119.0, 45.0)}, 3, 2)
    text = dump_layout(layout_doc("xx-lower", 2026, "tl_2026_99_sldl.zip", 3, 2, tiles))
    assert json.loads(text)["tiles"] == tiles
    assert '  "10A": [' in text


# --- Loading --------------------------------------------------------------------------------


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


def _commit_is_rollback(conn: Any) -> None:
    """Keep the test inside one transaction: load_tiles commits, so commit is a no-op here."""
    conn.commit = lambda: None


def test_daily_load_places_every_district_and_writes_nothing_twice(
    conn: Any, tmp_path: Path
) -> None:
    load_k04(conn, tmp_path)
    _commit_is_rollback(conn)
    day = date(2026, 11, 28)
    first = load_all(conn, day)
    assert all(codes == [] for _, codes in first.values()), first
    assert sum(n for n, _ in first.values()) > 0
    cur = conn.cursor()
    cur.execute(
        "select d.chamber_id, count(*), count(t.district_id),"
        " count(distinct (t.col, t.row)) from core.districts d"
        " left join core.district_tiles t on t.district_id = d.id"
        " where d.valid_from <= %s and (d.valid_to is null or d.valid_to > %s)"
        " group by 1 order by 1",
        (day, day),
    )
    for chamber_id, districts, placed, cells in cur.fetchall():
        assert placed == districts, f"{chamber_id}: {districts - placed} districts have no tile"
        assert cells == placed, f"{chamber_id}: two districts share a cell"
    again = load_all(conn, day)
    assert sum(n for n, _ in again.values()) == 0
