"""Census TIGER/Line shapefiles -> core.districts (spec section 8).

- CD (congressional districts): one file per state or island area per Congress, for example
  tl_2025_53_cd119.zip. Each Congress's file is its own plan: plan_year is the year the
  Congress starts and valid_from its first day (decision 0005). Codes are 'WA-7', and 'AK-AL'
  for an at-large or delegate seat.
- SLDU and SLDL (state legislative districts): plan_year is the file's LSY field, the
  legislative session year the map is for.

After a load, each plan for a chamber and state ends where the next one starts (valid_to),
and the newest stays open. Rows TIGER marks as not defined ('ZZ', 'ZZZ') are
skipped. The TIGER internal point is stored as the centroid, because it always lies inside the
district.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import shapefile

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import (
    BY_FIPS,
    FIPS_TO_POSTAL,
    congress_dates,
    ensure_state,
    ensure_us,
)

ISLAND_NAMES = {
    "60": "American Samoa",
    "66": "Guam",
    "69": "Northern Mariana Islands",
    "78": "U.S. Virgin Islands",
}
AT_LARGE = {"00", "98"}  # '98' is a delegate or resident commissioner seat
UNDEFINED = re.compile(r"^Z+$")


@dataclass(frozen=True)
class District:
    chamber_id: str
    plan_year: int
    valid_from: date
    statefp: str
    code: str
    name: str
    seats: int
    geoid: str | None
    geojson: dict[str, Any]
    point: tuple[float, float]  # lon, lat
    kind: str = "base"  # 'floterial' for a New Hampshire House district (K-606)


def read_zip(payload: bytes) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """(attributes, GeoJSON geometry) for each record of the one shapefile in a TIGER zip."""
    z = zipfile.ZipFile(io.BytesIO(payload))
    shp = next(n for n in z.namelist() if n.endswith(".shp"))
    base = shp[:-4]
    prj = z.read(base + ".prj").decode("ascii", "replace")
    if "North_American_1983" not in prj:
        raise ValueError(f"unexpected projection in {shp}: {prj[:60]}")
    reader = shapefile.Reader(
        shp=io.BytesIO(z.read(base + ".shp")),
        shx=io.BytesIO(z.read(base + ".shx")),
        dbf=io.BytesIO(z.read(base + ".dbf")),
        encoding="utf-8",
    )
    for sr in reader.iterShapeRecords():
        yield sr.record.as_dict(), sr.shape.__geo_interface__


def _point(attrs: dict[str, Any]) -> tuple[float, float]:
    return float(attrs["INTPTLON"]), float(attrs["INTPTLAT"])


def _area_name(statefp: str) -> str:
    state = BY_FIPS.get(statefp)
    return state.name if state else ISLAND_NAMES[statefp]


def parse_cd(payload: bytes, congress: int) -> Iterator[District]:
    start, _ = congress_dates(congress)
    field = f"CD{congress}FP"
    for attrs, geom in read_zip(payload):
        fp = str(attrs[field])
        if UNDEFINED.match(fp):
            continue
        statefp = str(attrs["STATEFP"])
        postal = FIPS_TO_POSTAL[statefp].upper()
        seat = "AL" if fp in AT_LARGE else str(int(fp))
        yield District(
            chamber_id="us-lower",
            plan_year=start.year,
            valid_from=start,
            statefp=statefp,
            code=f"{postal}-{seat}",
            name=f"{_area_name(statefp)} {attrs['NAMELSAD']}",
            seats=1,
            geoid=str(attrs["GEOID"]),
            geojson=geom,
            point=_point(attrs),
        )


# Seats per district where it is more than one and the same for every district in the chamber.
SEATS = {"wa-lower": 2}


def sld_chamber(abbr: str, layer: str) -> str:
    if abbr == "ne":
        return "ne-legislature"
    if abbr == "dc":
        return "dc-council"
    return f"{abbr}-{'upper' if layer == 'sldu' else 'lower'}"


def parse_sld(payload: bytes, layer: str) -> Iterator[District]:
    field = "SLDUST" if layer == "sldu" else "SLDLST"
    for attrs, geom in read_zip(payload):
        raw_code = str(attrs[field]).strip()
        if UNDEFINED.match(raw_code):
            continue
        statefp = str(attrs["STATEFP"])
        abbr = FIPS_TO_POSTAL[statefp]
        chamber = sld_chamber(abbr, layer)
        year = int(attrs["LSY"])
        yield District(
            chamber_id=chamber,
            plan_year=year,
            valid_from=date(year, 1, 1),
            statefp=statefp,
            code=str(int(raw_code)) if raw_code.isdigit() else raw_code,
            name=f"{_area_name(statefp)} {attrs['NAMELSAD']}",
            seats=SEATS.get(chamber, 1),
            geoid=str(attrs["GEOID"]),
            geojson=geom,
            point=_point(attrs),
        )


GEOM = (
    "ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Transform(ST_SetSRID("
    "ST_GeomFromGeoJSON(%s), 4269), 4326)), 3))::geography"
)


def upsert_district(conn: Any, run: Run, d: District) -> None:
    cur = conn.cursor()
    cur.execute(
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats,"
        " geoid, kind, geom, centroid) values (%s, %s, %s, %s, %s, %s, %s, %s, "
        + GEOM
        + ", ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography)"
        " on conflict (chamber_id, plan_year, code) do update set valid_from ="
        " excluded.valid_from, name = excluded.name, seats = excluded.seats,"
        " geoid = excluded.geoid, kind = excluded.kind, geom = excluded.geom,"
        " centroid = excluded.centroid,"
        # A floterial district has no census count and no estimate (K-606).
        " population = case when excluded.kind = 'floterial' then null"
        " else districts.population end,"
        " population_raw_object_id = case when excluded.kind = 'floterial' then null"
        " else districts.population_raw_object_id end,"
        " population_estimate = case when excluded.kind = 'floterial' then null"
        " else districts.population_estimate end,"
        " population_estimate_date = case when excluded.kind = 'floterial' then null"
        " else districts.population_estimate_date end,"
        " population_estimate_raw_object_id = case when excluded.kind = 'floterial' then null"
        " else districts.population_estimate_raw_object_id end"
        " where (districts.valid_from, districts.name, districts.seats, districts.geoid,"
        " districts.kind, ST_AsBinary(districts.geom), ST_AsBinary(districts.centroid))"
        " is distinct from (excluded.valid_from, excluded.name, excluded.seats, excluded.geoid,"
        " excluded.kind, ST_AsBinary(excluded.geom), ST_AsBinary(excluded.centroid))"
        " or (excluded.kind = 'floterial' and (districts.population is not null"
        " or districts.population_raw_object_id is not null"
        " or districts.population_estimate is not null"
        " or districts.population_estimate_date is not null"
        " or districts.population_estimate_raw_object_id is not null))"
        " returning (xmax = 0)",
        (
            d.chamber_id,
            d.plan_year,
            d.valid_from,
            d.code,
            d.name,
            d.seats,
            d.geoid,
            d.kind,
            json.dumps(d.geojson),
            d.point[0],
            d.point[1],
        ),
    )
    row = cur.fetchone()
    key = "unchanged" if row is None else ("inserted" if row[0] else "updated")
    run.counts[f"districts_{key}"] += 1


def chain_plans(conn: Any, chamber_id: str, statefp: str) -> int:
    """Each plan for one chamber and state ends where the next one starts; the newest stays
    open (valid_to null). Returns the number of rows whose valid_to changed."""
    cur = conn.cursor()
    cur.execute(
        "with plans as (select plan_year, valid_from, lead(valid_from) over (order by"
        " valid_from) as next_from from (select distinct plan_year, valid_from"
        " from core.districts where chamber_id = %s and kind = 'base'"
        " and left(geoid, 2) = %s) p)"
        " update core.districts d set valid_to = plans.next_from from plans"
        " where d.chamber_id = %s and d.kind = 'base' and left(d.geoid, 2) = %s"
        " and d.plan_year = plans.plan_year"
        " and d.valid_to is distinct from plans.next_from",
        (chamber_id, statefp, chamber_id, statefp),
    )
    return int(cur.rowcount or 0)


def _load(conn: Any, run: Run, raw: RawObject, districts: Iterator[District]) -> None:
    plans: set[tuple[str, str]] = set()
    for d in districts:
        with run.item(f"{raw.url} {d.chamber_id} {d.code}"):
            upsert_district(conn, run, d)
            plans.add((d.chamber_id, d.statefp))
    for chamber, statefp in sorted(plans):
        run.counts["districts_valid_to_set"] += chain_plans(conn, chamber, statefp)
    if run.commit_every:
        conn.commit()


def cd_importer(congress: int) -> Callable[[Any, Run, list[RawObject]], None]:
    def import_cd(conn: Any, run: Run, raws: list[RawObject]) -> None:
        ensure_us(conn)
        for raw in raws:
            _load(conn, run, raw, parse_cd(raw.payload, congress))

    return import_cd


def import_sld(conn: Any, run: Run, raws: list[RawObject]) -> None:
    for raw in raws:
        layer = "sldu" if raw.url.endswith("_sldu.zip") else "sldl"
        statefp = re.search(r"tl_\d{4}_(\d\d)_", raw.url)
        if not statefp or statefp[1] not in BY_FIPS:
            run.error(raw.url, "not a state or territory with a legislature in the seed table")
            continue
        ensure_state(conn, BY_FIPS[statefp[1]].abbr)
        _load(conn, run, raw, parse_sld(raw.payload, layer))
