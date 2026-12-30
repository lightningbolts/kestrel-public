"""K-606: New Hampshire's floterial House districts link their members (decision 0634).

The Census SLDL files carry only the 164 base House districts. The 39 floterial districts are
recorded here from NH GRANIT's official 2022 layer and their seats from RSA 662:5; the people
files are real openstates/people files. No test calls a live source (AGENTS.md rule 14).

The database test runs as kestrel_normalizer inside one transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill import sources
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.roles import resolve_district
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.districts.blocks import StateBlocks, apply_blocks
from kestrel_ingest.districts.new_hampshire import (
    import_floterial,
    parse_floterial,
    parse_seats,
)
from kestrel_ingest.districts.tiger import District, import_sld, parse_sld
from kestrel_ingest.people.openstates import importer_for

FIXTURES = Path(__file__).parent / "fixtures" / "k606"
TIGER_URL = "https://www2.census.gov/geo/tiger/TIGER2026/SLDL/tl_2026_33_sldl.zip"
PEOPLE_URL = "https://raw.githubusercontent.com/openstates/people/main/data/nh/legislature/"
TODAY = date(2026, 12, 1)
PLAN_YEAR = 2026
VALID_FROM = date(2026, 1, 1)
SCHULTZ = "ocd-person/8698b473-ea4e-4126-8766-a2b5b5878702"  # Merrimack 29, floterial
DEVOID = "ocd-person/3ce1bede-22ef-4c98-b958-1bca45624608"  # Merrimack 1, base
PLOSZAJ = "ocd-person/8f685697-5fb0-4966-8cd0-ad3059650f8d"  # Belknap 1, a district not loaded


def seats() -> dict[tuple[str, int], int]:
    return parse_seats((FIXTURES / "nh_rsa662_5.html").read_bytes())


def floterial() -> list[District]:
    return list(
        parse_floterial(
            (FIXTURES / "nh_floterial.geojson").read_bytes(), seats(), PLAN_YEAR, VALID_FROM
        )
    )


class Cursor:
    """The two methods resolve_district uses on a database cursor."""

    def __init__(self, districts: list[District]) -> None:
        self.districts = districts
        self.chamber = ""

    def execute(self, _sql: str, args: tuple[Any, ...]) -> None:
        self.chamber = str(args[0])

    def fetchall(self) -> list[tuple[str, str, str]]:
        return [
            (f"{d.chamber_id}/{d.code}", d.code, d.name)
            for d in self.districts
            if d.chamber_id == self.chamber
        ]


# --- the official sources ---------------------------------------------------------------


def test_rsa_gives_every_district_its_seats() -> None:
    parsed = seats()
    assert len(parsed) == 203
    assert sum(parsed.values()) == 400
    # Floterial districts, and the page's two formatting habits (a seat count appended to
    # Ossipee and to Merrimack 2's last town).
    assert parsed[("Merrimack", 29)] == 1
    assert parsed[("Belknap", 8)] == 2
    assert parsed[("Hillsborough", 40)] == 4
    assert parsed[("Rockingham", 40)] == 1
    assert parsed[("Cheshire", 15)] == 2
    assert parsed[("Merrimack", 2)] == 1
    assert parsed[("Carroll", 5)] == 1


def test_granit_floterial_shapes_carry_the_official_names_and_seats() -> None:
    rows = {d.code: d for d in floterial()}
    assert set(rows) == {"008", "537", "629"}  # Belknap 8, Hillsborough 37, Merrimack 29
    assert (rows["629"].name, rows["629"].seats) == (
        "New Hampshire State House District Merrimack 29",
        1,
    )
    assert (rows["008"].name, rows["008"].seats) == (
        "New Hampshire State House District Belknap 08",
        2,
    )
    assert all(d.chamber_id == "nh-lower" and d.statefp == "33" for d in rows.values())
    assert all(d.plan_year == PLAN_YEAR and d.valid_from == VALID_FROM for d in rows.values())
    # A floterial district is not a Census district: no GEOID, and its kind says so (K-606).
    assert all(d.kind == "floterial" and d.geoid is None for d in rows.values())
    # The service's one blank feature is not a district.
    assert len(rows) == 3


def test_a_floterial_member_and_a_base_member_link_to_their_districts() -> None:
    base = list(parse_sld((FIXTURES / "tiger" / "tl_2026_33_sldl.zip").read_bytes(), "sldl"))
    cursor = Cursor(base + floterial())
    assert resolve_district(cursor, "nh-lower", "Merrimack 29", TODAY) == (
        "nh-lower/629",
        None,
    )
    assert resolve_district(cursor, "nh-lower", "Merrimack 1", TODAY) == (
        "nh-lower/601",
        None,
    )


def test_a_district_with_no_shape_stays_unmatched() -> None:
    cursor = Cursor(floterial())
    assert resolve_district(cursor, "nh-lower", "Merrimack 31", TODAY) == (None, None)
    assert resolve_district(cursor, "nh-lower", "Cheshire 1", TODAY) == (None, None)


# --- the importer, against a local database ---------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    connection = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def load(
    conn: Any,
    store: DirStore,
    adapter: str,
    importer: Any,
    files: list[tuple[str, bytes]],
) -> Run:
    run = Run(conn, adapter, "backfill", commit_every=None)
    raws = [record_raw(conn, store, run.id, adapter, url, body) for url, body in files]
    importer(conn, run, raws)
    run.finish()
    assert run.errors == []
    return run


def test_import_links_both_members_and_writes_nothing_twice(conn: Any, tmp_path: Path) -> None:
    store = DirStore(tmp_path)
    load(
        conn,
        store,
        "census-tiger",
        import_sld,
        [(TIGER_URL, (FIXTURES / "tiger" / "tl_2026_33_sldl.zip").read_bytes())],
    )
    files = [
        (sources.NH_SEATS_URL, (FIXTURES / "nh_rsa662_5.html").read_bytes()),
        (sources.NH_FLOTERIAL_URL, (FIXTURES / "nh_floterial.geojson").read_bytes()),
    ]
    first = load(conn, store, "nh-house-floterial", import_floterial, files)
    assert first.counts["districts_inserted"] == 3
    second = load(conn, store, "nh-house-floterial", import_floterial, files)
    assert second.counts["districts_inserted"] == 0
    assert second.counts["districts_updated"] == 0

    people = [
        (PEOPLE_URL + name, (FIXTURES / "people" / name).read_bytes())
        for name in sorted(os.listdir(FIXTURES / "people"))
    ]
    load(conn, store, "openstates-people", importer_for("nh", today=TODAY), people)

    cur = conn.cursor()
    cur.execute(
        "select p.ocd_person_id, r.chamber_id, d.code, d.name from core.person_roles r"
        " join core.people p on p.id = r.person_id"
        " left join core.districts d on d.id = r.district_id"
        " where p.ocd_person_id = any(%s) and r.end_date is null order by d.code",
        ([SCHULTZ, DEVOID, PLOSZAJ],),
    )
    rows = {row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()}
    assert rows[SCHULTZ] == (
        "nh-lower",
        "629",
        "New Hampshire State House District Merrimack 29",
    )
    assert rows[DEVOID] == (
        "nh-lower",
        "601",
        "New Hampshire State House District Merrimack 01",
    )
    # Belknap 1 has no row in this fixture's TIGER subset: the role keeps a null district.
    assert rows[PLOSZAJ] == ("nh-lower", None, None)

    # The floterial rows carry their kind, no GEOID, and no population; the base plan stays open
    # (the floterial rows did not end it) (K-606).
    cur.execute(
        "select code, kind, geoid, population, valid_to from core.districts"
        " where chamber_id = 'nh-lower' order by code"
    )
    stored = {row[0]: tuple(row[1:]) for row in cur.fetchall()}
    assert stored["629"] == ("floterial", None, None, None)
    assert stored["008"] == ("floterial", None, None, None)
    assert stored["537"] == ("floterial", None, None, None)
    base = [v for k, v in stored.items() if v[0] == "base"]
    assert base and all(v[3] is None for v in base)


def test_a_block_sum_ignores_a_floterial_district(conn: Any, tmp_path: Path) -> None:
    """A base district takes the blocks; the floterial shape over it takes none (K-606)."""
    tag = "k606block"
    jurisdiction = f"ocd-jurisdiction/test:{tag}/government"
    chamber = f"{tag}-lower"
    cur = conn.cursor()
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (%s, 'city', %s, %s, 'America/New_York', 'Test Legislature')",
        (jurisdiction, tag, tag[:2]),
    )
    cur.execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)"
        " values (%s, %s, 'lower', 'House', 'Representative', 2)",
        (chamber, jurisdiction),
    )
    square = "MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))"
    cur.execute(
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, geoid,"
        " kind, geom, centroid) values"
        " (%s, 2026, '2026-01-01', '1', 'Base 1', '99001', 'base',"
        "  st_geogfromtext(%s), st_centroid(st_geogfromtext(%s))),"
        " (%s, 2026, '2026-01-01', '629', 'Floterial 629', null, 'floterial',"
        "  st_geogfromtext(%s), st_centroid(st_geogfromtext(%s)))",
        (chamber, square, square, chamber, square, square),
    )
    blocks = StateBlocks(statefp="99", total=10, lat=[0.5], lon=[0.5], pop=[10])
    run = Run(conn, "census-population", "backfill", commit_every=None)
    raw = record_raw(
        conn,
        DirStore(tmp_path),
        run.id,
        "census-population",
        "https://example.test/99/99.zip",
        b"blocks",
    )
    apply_blocks(conn, run, raw, blocks)
    run.finish()
    assert run.errors == []
    assert run.counts.get("population_blocks_in_two", 0) == 0
    cur.execute(
        "select code, population from core.districts where chamber_id = %s order by code",
        (chamber,),
    )
    assert dict(cur.fetchall()) == {"1": 10, "629": None}


def test_map_tiles_draw_only_base_districts() -> None:
    from kestrel_ingest.maptiles import build

    assert "d.kind = 'base'" in build._CURRENT
