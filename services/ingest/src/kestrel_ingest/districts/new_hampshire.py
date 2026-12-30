"""New Hampshire House floterial districts (decision 0634).

The Census TIGER SLDL files carry New Hampshire's 164 base House districts and leave out the
39 floterial districts: a floterial district spans several base districts and elects its own
members, so its shape overlaps theirs. Open States labels 55 sitting members with a floterial
district ("Merrimack 29"), and with no row in `core.districts` the people import left their
`district_id` null. This loader adds the official 2022 floterial shapes from NH GRANIT, the
state's GIS office, and their seat counts from RSA 662:5 (2022, 9:1).

Both sources are free and official (AGENTS.md rule 1). The floterial rows join the plan that
the SLDL import already stored, so they are in effect on the same day and `resolve_district`
links the members by the official name. Members whose source label names no district in that
plan keep a null `district_id`: the import never guesses.

A floterial row has `kind = 'floterial'`, no Census GEOID (`geoid` is null), and no population:
its shape overlaps the base districts, so a census block must not be counted into it (K-606).
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import date
from typing import Any

from kestrel_ingest.backfill import sources
from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.districts.tiger import District, chain_plans, upsert_district

CHAMBER = "nh-lower"
STATEFP = "33"

# The layer's two-letter county code and the one-digit county prefix the TIGER SLDLST field
# uses (Belknap 001, Carroll 101, ... Sullivan 901), with the official county name.
COUNTIES: dict[str, tuple[str, str]] = {
    "BE": ("0", "Belknap"),
    "CA": ("1", "Carroll"),
    "CH": ("2", "Cheshire"),
    "CO": ("3", "Coos"),
    "GR": ("4", "Grafton"),
    "HI": ("5", "Hillsborough"),
    "ME": ("6", "Merrimack"),
    "RO": ("7", "Rockingham"),
    "ST": ("8", "Strafford"),
    "SU": ("9", "Sullivan"),
}
_COUNTY_NAMES = (
    "Belknap",
    "Carroll",
    "Cheshire",
    "Coos",
    "Grafton",
    "Hillsborough",
    "Merrimack",
    "Rockingham",
    "Strafford",
    "Sullivan",
)
_LABEL = re.compile(r"^([A-Z]{2})(\d+)$")
_DISTRICT = re.compile(r"^District No\.\s*(\d+)")
_TRAILING_NUMBER = re.compile(r"^(.*\S)\s+(\d+)$")


def _cells(row: str) -> list[str]:
    """The three table cells of one RSA row, as text."""
    return [
        html.unescape(re.sub(r"<[^>]+>", " ", cell)).strip()
        for cell in re.findall(r"<td>(.*?)</td>", row, re.S)
    ]


def parse_seats(payload: bytes) -> dict[tuple[str, int], int]:
    """RSA 662:5 -> (county, district number) -> representatives.

    The page puts the seat count in the third cell of a district's last row. Two of its
    formatting habits are handled: a city ward number rides in that cell on earlier rows
    ("Laconia Ward" | 1), and for three districts the count is appended to the last town's
    cell ("Ossipee 1"). A page whose totals stop adding up raises instead of storing a guess.
    """
    text = payload.decode("utf-8", "replace")
    sequence: list[tuple[str, str | list[str]]] = []
    for match in re.finditer(r"<tr>(.*?)</tr>|([IVX]+)\.\s*([A-Z][a-z]+) County", text, re.S):
        if match.group(1) is not None:
            sequence.append(("row", _cells(match.group(1))))
        else:
            sequence.append(("county", match.group(3)))
    out: dict[tuple[str, int], int] = {}
    county: str | None = None
    current: tuple[str, int] | None = None
    group: list[list[str]] = []

    def flush() -> None:
        nonlocal current, group
        if current is None or not group:
            return
        last = group[-1]
        third = last[2] if len(last) > 2 else ""
        seats: int | None = int(third) if third.isdigit() else None
        if seats is None:
            town = last[1] if len(last) > 1 else ""
            found = _TRAILING_NUMBER.match(town)
            if found:
                seats = int(found.group(2))
        if seats is None:
            raise ValueError(f"RSA 662:5 gives no seat count for {current[0]} {current[1]}")
        out[current] = seats
        current = None
        group = []

    for kind, value in sequence:
        if kind == "county":
            if isinstance(value, str) and value in _COUNTY_NAMES:
                flush()
                county = value
            continue
        if not isinstance(value, list) or not value:
            continue
        row = value
        label = row[0]
        if label.startswith("District No."):
            flush()
            found = _DISTRICT.match(label)
            if found is None:
                raise ValueError(f"unexpected RSA district label {label!r}")
            if county is None:
                raise ValueError("RSA 662:5 district before any county")
            current = (county, int(found.group(1)))
            group = [row]
        elif current is not None:
            group.append(row)
    flush()
    if len(out) != 203 or sum(out.values()) != 400:
        raise ValueError(
            f"RSA 662:5 parsed {len(out)} districts and {sum(out.values())} seats,"
            " expected 203 and 400"
        )
    return out


def _ring(ring: list[list[float]]) -> tuple[float, float, float]:
    """Twice the signed area and the two centroid numerators of one ring (shoelace)."""
    area = x = y = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False):
        cross = x1 * y2 - x2 * y1
        area += cross
        x += (x1 + x2) * cross
        y += (y1 + y2) * cross
    return area, x, y


def centroid(geometry: dict[str, Any]) -> tuple[float, float]:
    """The area-weighted centroid of a Polygon or MultiPolygon, in lon, lat.

    The floterial layer has no TIGER point field, so the shared upsert needs one computed here.
    Holes are ignored; every floterial shape is a simple exterior.
    """
    polygons = (
        [geometry["coordinates"]]
        if geometry.get("type") == "Polygon"
        else geometry.get("coordinates") or []
    )
    area = x = y = 0.0
    points: list[list[float]] = []
    for polygon in polygons:
        if not polygon:
            continue
        ring = polygon[0]
        points.extend(ring)
        a, cx, cy = _ring(ring)
        area += a
        x += cx
        y += cy
    if area == 0 or not points:
        return (
            sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points),
        )
    return (x / (3 * area), y / (3 * area))


def parse_floterial(
    payload: bytes,
    seats: dict[tuple[str, int], int],
    plan_year: int,
    valid_from: date,
) -> Iterator[District]:
    """The official floterial features as districts in the plan the SLDL import stored."""
    document = json.loads(payload)
    for feature in document.get("features") or []:
        label = str((feature.get("properties") or {}).get("floathse22") or "").strip()
        if not label:
            continue  # the service carries one blank feature
        found = _LABEL.match(label)
        if found is None:
            raise ValueError(f"unexpected NH floterial label {label!r}")
        county_code, county_name = COUNTIES[found.group(1)]
        number = int(found.group(2))
        try:
            seat_count = seats[(county_name, number)]
        except KeyError as err:
            raise ValueError(f"RSA 662:5 has no seat count for {county_name} {number}") from err
        geometry = feature.get("geometry")
        if not geometry:
            raise ValueError(f"NH floterial {label} has no shape")
        code = f"{county_code}{number:02d}"
        yield District(
            chamber_id=CHAMBER,
            plan_year=plan_year,
            valid_from=valid_from,
            statefp=STATEFP,
            code=code,
            name=f"New Hampshire State House District {county_name} {number:02d}",
            seats=seat_count,
            geoid=None,  # no Census GEOID: the shape is not a TIGER district (K-606)
            geojson=geometry,
            point=centroid(geometry),
            kind="floterial",
        )


def current_plan(conn: Any) -> tuple[int, date]:
    """The plan year and start of the newest New Hampshire House map already stored."""
    cur = conn.cursor()
    cur.execute(
        "select plan_year, valid_from from core.districts where chamber_id = %s"
        " and kind = 'base' order by valid_from desc, plan_year desc limit 1",
        (CHAMBER,),
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError("load the New Hampshire SLDL map before the floterial districts")
    return int(row[0]), row[1]


def import_floterial(conn: Any, run: Run, raws: list[RawObject]) -> None:
    """Store the floterial districts from one GRANIT GeoJSON and one RSA 662:5 page."""
    if not raws:
        return
    seats: dict[tuple[str, int], int] | None = None
    shapes: list[RawObject] = []
    for raw in raws:
        if b"FeatureCollection" in raw.payload:
            shapes.append(raw)
        elif b"State Representative Districts" in raw.payload:
            seats = parse_seats(raw.payload)
        else:
            run.error(raw.url, "not a NH floterial GeoJSON or the RSA 662:5 seats page")
    if seats is None:
        run.error(sources.NH_SEATS_URL, "the RSA 662:5 seats page is missing from the payloads")
        return
    plan_year, valid_from = current_plan(conn)
    for raw in shapes:
        for district in parse_floterial(raw.payload, seats, plan_year, valid_from):
            with run.item(f"{raw.url} {district.chamber_id} {district.code}"):
                upsert_district(conn, run, district)
    run.counts["districts_valid_to_set"] += chain_plans(conn, CHAMBER, STATEFP)
    if run.commit_every:
        conn.commit()
