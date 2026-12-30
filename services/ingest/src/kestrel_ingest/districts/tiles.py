"""District tile layouts (spec section 15, district map).

One layout file per chamber maps each district code to a cell of an equal-tile grid, from the
Census TIGER internal points: each point is scaled into the grid, and the Hungarian algorithm
assigns districts to cells so the total squared distance is smallest. A person then checks the
layout; until then `checked_by` stays empty. `load_tiles` writes core.district_tiles for the
chamber's current plan.

- `python -m kestrel_ingest.districts.tiles <TIGER zip> <chamber> <cols> <rows>` builds one
  chamber's layout on a grid you pick (decision 0012).
- `python -m kestrel_ingest.districts.tiles build [--force] <TIGER zip>...` builds the layout of
  every chamber in the zips (SLDU, SLDL, or CD), on a grid `grid_size` picks. A chamber that
  already has a layout file is kept unless `--force`. The CD zips together make one national
  us-lower layout (decision 0292).
- `python -m kestrel_ingest.districts.tiles load` writes core.district_tiles for every layout
  file: the daily cron line in infra/cron/crontab. Needs KESTREL_NORMALIZER_DATABASE_URL.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

LAYOUTS = Path(__file__).parent / "tile_layouts"

# Grid cells per district. Washington's 49 districts sit on 70 cells (decision 0012).
CELLS_PER_DISTRICT = 1.45

# The places off the lower 48 sit in a row under it on the national House layout, the way a
# printed map insets them: (lon, lat) stand-ins by state FIPS code.
INSETS = {
    "02": (-118.0, 24.6),  # Alaska
    "15": (-110.0, 24.6),  # Hawaii
    "66": (-124.5, 24.6),  # Guam
    "69": (-124.5, 26.0),  # Northern Mariana Islands
    "60": (-121.5, 24.6),  # American Samoa
    "72": (-73.0, 24.6),  # Puerto Rico
    "78": (-69.0, 24.6),  # U.S. Virgin Islands
}


def hungarian(cost: Sequence[Sequence[float]]) -> list[int]:
    """Minimum-cost assignment of n rows to m >= n columns. Returns each row's column."""
    n = len(cost)
    m = len(cost[0]) if n else 0
    if n > m:
        raise ValueError("more rows than columns")
    inf = math.inf
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)  # p[j]: the row (1-based) assigned to column j
    way = [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = inf
            j1 = 0
            for j in range(1, m + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j] = cur
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out = [-1] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out


def _spread(values: list[float]) -> list[float]:
    """Each value scaled to 0..1, averaged with its rank, so a dense area (Puget Sound) gets
    more cells than its land area alone would give it while the shape stays recognizable."""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    order = sorted(range(len(values)), key=lambda i: values[i])
    rank = [0.0] * len(values)
    for r, i in enumerate(order):
        rank[i] = r / max(len(values) - 1, 1)
    return [((v - lo) / span + rank[i]) / 2 for i, v in enumerate(values)]


def build_layout(
    points: dict[str, tuple[float, float]], cols: int, rows: int
) -> dict[str, list[int]]:
    """Map district code -> [col, row] from lon/lat points. Row 0 is the north edge."""
    if len(points) > cols * rows:
        raise ValueError(f"{len(points)} districts do not fit a {cols} x {rows} grid")
    codes = sorted(points, key=lambda c: (len(c), c))
    xs = _spread([points[c][0] for c in codes])
    ys = _spread([-points[c][1] for c in codes])
    cells = [(col, row) for row in range(rows) for col in range(cols)]
    cost = [
        [(x * (cols - 1) - col) ** 2 + (y * (rows - 1) - row) ** 2 for col, row in cells]
        for x, y in zip(xs, ys, strict=True)
    ]
    picked = hungarian(cost)
    return {code: list(cells[j]) for code, j in zip(codes, picked, strict=True)}


def grid_size(points: dict[str, tuple[float, float]]) -> tuple[int, int]:
    """(cols, rows) for these lon/lat points: about CELLS_PER_DISTRICT cells per district, in
    the shape of the area (longitude shrunk by the cosine of the mean latitude), never thinner
    than 1 to 2 either way."""
    n = len(points)
    lons = [p[0] for p in points.values()]
    lats = [p[1] for p in points.values()]
    mid = math.radians(sum(lats) / n)
    width = (max(lons) - min(lons)) * math.cos(mid)
    height = max(lats) - min(lats)
    aspect = min(max(width / height if height else 1.0, 0.5), 2.0)
    cells = max(n + 2, math.ceil(n * CELLS_PER_DISTRICT))
    cols = max(2, round(math.sqrt(cells * aspect)))
    rows = math.ceil(cells / cols)
    return cols, rows


def layout_doc(
    chamber_id: str, plan_year: int, source: str, cols: int, rows: int, tiles: dict[str, list[int]]
) -> dict[str, Any]:
    return {
        "_note": "Built by kestrel_ingest.districts.tiles from the file named in source; "
        "checked_by is empty until a person reviews the layout.",
        "chamber_id": chamber_id,
        "plan_year": plan_year,
        "source": source,
        "cols": cols,
        "rows": rows,
        "checked_by": None,
        "tiles": dict(sorted(tiles.items(), key=lambda kv: (len(kv[0]), kv[0]))),
    }


def dump_layout(doc: dict[str, Any]) -> str:
    """The layout as JSON with one tile per line, so a review diff shows each moved district."""
    head = json.dumps({k: v for k, v in doc.items() if k != "tiles"}, indent=1)
    tiles = ",\n".join(f"  {json.dumps(code)}: [{c}, {r}]" for code, (c, r) in doc["tiles"].items())
    return head[:-2] + ',\n "tiles": {\n' + tiles + "\n }\n}\n"


def build_chambers(paths: list[Path], force: bool = False) -> dict[str, dict[str, Any]]:
    """Build and write the layout of every chamber in these TIGER zips (SLDU, SLDL, or CD) that
    has no layout file yet (or every one, with `force`). Returns the layouts written."""
    from kestrel_ingest.districts.tiger import District, parse_cd, parse_sld

    found: dict[str, list[District]] = {}
    sources: dict[str, set[str]] = {}
    for path in paths:
        name = path.name
        cd = re.search(r"_cd(\d+)\.zip$", name)
        if cd:
            districts = list(parse_cd(path.read_bytes(), int(cd[1])))
        else:
            districts = list(parse_sld(path.read_bytes(), "sldu" if "_sldu" in name else "sldl"))
        for d in districts:
            found.setdefault(d.chamber_id, []).append(d)
            sources.setdefault(d.chamber_id, set()).add(name)
    written: dict[str, dict[str, Any]] = {}
    for chamber_id, districts in sorted(found.items()):
        target = LAYOUTS / f"{chamber_id}.json"
        if target.exists() and not force:
            continue
        national = chamber_id == "us-lower"
        points = {
            d.code: INSETS.get(d.statefp, d.point) if national else d.point for d in districts
        }
        cols, rows = grid_size(points)
        tiles = build_layout(points, cols, rows)
        names = sorted(sources[chamber_id])
        source = names[0] if len(names) == 1 else re.sub(r"_\d\d_", "_<fips>_", names[0])
        doc = layout_doc(chamber_id, districts[0].plan_year, source, cols, rows, tiles)
        LAYOUTS.mkdir(exist_ok=True)
        target.write_text(dump_layout(doc))
        written[chamber_id] = doc
    return written


def layout_chambers() -> list[str]:
    """Every chamber with a layout file."""
    return sorted(p.stem for p in LAYOUTS.glob("*.json"))


def read_layout(chamber_id: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((LAYOUTS / f"{chamber_id}.json").read_text())
    return data


def districts_in_effect(conn: Any, chamber_id: str, day: date) -> list[tuple[str, str]]:
    """(id, code) of the chamber's districts in effect on `day`."""
    cur = conn.cursor()
    cur.execute(
        "select id, code from core.districts where chamber_id = %s"
        " and valid_from <= %s and (valid_to is null or valid_to > %s) order by code",
        (chamber_id, day, day),
    )
    return [(str(r[0]), r[1]) for r in cur.fetchall()]


def load_tiles(
    conn: Any, chamber_id: str, layout: dict[str, Any] | None = None, day: date | None = None
) -> int:
    """Write core.district_tiles for the chamber's districts in effect on `day` (default today)
    from its layout file, in one statement. A plan loaded before it takes effect is not current
    yet (decision 0085). A district already placed keeps its review (checked_by) unless its cell
    moved, and an unchanged tile is not written. Returns the tiles written."""
    layout = layout or read_layout(chamber_id)
    placed = [
        (district_id, layout["tiles"][code])
        for district_id, code in districts_in_effect(conn, chamber_id, day or date.today())
        if code in layout["tiles"]
    ]
    written = 0
    if placed:
        cur = conn.cursor()
        cur.execute(
            "insert into core.district_tiles (district_id, col, row)"
            " select x.id::uuid, x.col, x.row"
            " from unnest(%s::text[], %s::int[], %s::int[]) as x(id, col, row)"
            " on conflict (district_id) do update set col = excluded.col, row = excluded.row,"
            "   checked_by = null, checked_at = null"
            " where (core.district_tiles.col, core.district_tiles.row)"
            "   is distinct from (excluded.col, excluded.row)",
            (
                [d for d, _ in placed],
                [cell[0] for _, cell in placed],
                [cell[1] for _, cell in placed],
            ),
        )
        written = max(int(cur.rowcount or 0), 0)
    conn.commit()
    return written


def load_all(conn: Any, day: date | None = None) -> dict[str, tuple[int, list[str]]]:
    """load_tiles for every layout file: chamber -> (tiles written, codes in effect with no
    cell). A chamber with no districts loaded writes nothing."""
    day = day or date.today()
    out: dict[str, tuple[int, list[str]]] = {}
    for chamber_id in layout_chambers():
        layout = read_layout(chamber_id)
        written = load_tiles(conn, chamber_id, layout, day)
        codes = [c for _, c in districts_in_effect(conn, chamber_id, day)]
        out[chamber_id] = (written, [c for c in codes if c not in layout["tiles"]])
    conn.commit()
    return out


def _normalizer_url() -> str:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{db}"


def run_load() -> int:
    """The cron job: load every layout. Exits 1 when a district in effect has no cell, so the
    log and the exit status show a layout that needs rebuilding."""
    from kestrel_ingest.db import connect

    conn = connect(_normalizer_url())
    try:
        result = load_all(conn)
    finally:
        conn.close()
    total = sum(n for n, _ in result.values())
    print(f"district tiles: {len(result)} layouts, {total} tiles written")
    missing = {c: codes for c, (_, codes) in result.items() if codes}
    for chamber_id, codes in sorted(missing.items()):
        print(f"  {chamber_id}: {len(codes)} districts with no cell: {', '.join(codes[:20])}")
    return 1 if missing else 0


def build_one(argv: list[str]) -> int:
    from kestrel_ingest.districts.tiger import parse_sld

    if len(argv) != 4:
        raise SystemExit(
            "usage: tiles <TIGER sldu/sldl zip> <chamber_id> <cols> <rows>"
            " | tiles build [--force] <zip>... | tiles load"
        )
    path, chamber_id, cols, rows = argv[0], argv[1], int(argv[2]), int(argv[3])
    layer = "sldu" if path.endswith("_sldu.zip") else "sldl"
    districts = list(parse_sld(Path(path).read_bytes(), layer))
    points = {d.code: d.point for d in districts}
    tiles = build_layout(points, cols, rows)
    out = layout_doc(chamber_id, districts[0].plan_year, Path(path).name, cols, rows, tiles)
    LAYOUTS.mkdir(exist_ok=True)
    (LAYOUTS / f"{chamber_id}.json").write_text(json.dumps(out, indent=1) + "\n")
    for row in range(rows):
        line = ["  ."] * cols
        for code, (c, r) in tiles.items():
            if r == row:
                line[c] = f"{code:>3}"
        print(" ".join(line))
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["load"]:
        return run_load()
    if argv[:1] == ["build"]:
        parser = argparse.ArgumentParser(prog="tiles build")
        parser.add_argument("zips", nargs="+", type=Path)
        parser.add_argument("--force", action="store_true", help="rebuild existing layouts")
        args = parser.parse_args(argv[1:])
        for chamber_id, doc in build_chambers(args.zips, args.force).items():
            print(f"{chamber_id}: {len(doc['tiles'])} districts on {doc['cols']} x {doc['rows']}")
        return 0
    return build_one(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
