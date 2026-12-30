"""Point-in-polygon district lookup (spec section 8, district finder step 3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class Match:
    chamber_id: str
    code: str
    name: str
    plan_year: int


def districts_at(conn: Any, lon: float, lat: float, on: date | None = None) -> list[Match]:
    """Every district in effect on `on` (default today) whose shape covers the point."""
    day = on or date.today()
    cur = conn.cursor()
    cur.execute(
        "select chamber_id, code, name, plan_year from core.districts"
        " where ST_Covers(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography)"
        " and valid_from <= %s and (valid_to is null or valid_to > %s)"
        " order by chamber_id",
        (lon, lat, day, day),
    )
    return [Match(r[0], r[1], r[2], int(r[3])) for r in cur.fetchall()]
