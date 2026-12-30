"""K-366: every seated Hawaii legislator loads from openstates/people (decision 0436).

After the 2022 redistricting, openstates/people lists, for nine sitting Hawaii members, the
current role in the new district from 2022-11-08 and also a role in the old district with no
start date that ends on 2022-12-30. The import gave the undated role a start of 2022-12-29, and
the overlap clip in one chamber then ended the current role there: 44 of 51 House members and 23
of 25 senators were stored. Florida (2023-02-10) and Iowa (2023-01) have the same shape. A role
with no start date that overlaps a dated role in the same chamber is now left out and counted;
the dated role is the source's own record of that time.

The files in fixtures/k366 were recorded once from openstates/people (commit 6c96e494,
2026-11-26). No test calls a live source. The database tests run as kestrel_normalizer inside
one transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people.openstates import StatePerson, importer_for, parse_person

FIXTURES = Path(__file__).parent / "fixtures" / "k366" / "data"
TODAY = date(2026, 11, 30)
HI = "ocd-jurisdiction/country:us/state:hi/government"
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/hi/legislature/"

# The nine members the import lost, and the district each sits for.
LOST = {
    "Chris Todd": ("hi-lower", "3"),
    "Nicole Lowen": ("hi-lower", "7"),
    "David Tarnas": ("hi-lower", "8"),
    "Dee Morikawa": ("hi-lower", "17"),
    "Mark Hashem": ("hi-lower", "19"),
    "Jackson Sayama": ("hi-lower", "21"),
    "Della Belatti": ("hi-lower", "26"),
    "Donovan Dela Cruz": ("hi-upper", "17"),
    "Kurt Fevella": ("hi-upper", "20"),
}


def person(path: Path, state: str) -> StatePerson:
    return parse_person(yaml.safe_load(path.read_bytes()), state, TODAY)


def hawaii() -> list[StatePerson]:
    return [person(p, "hi") for p in sorted((FIXTURES / "hi" / "legislature").glob("*.yml"))]


def current(p: StatePerson) -> list[tuple[str, str | None, date]]:
    return [(r.chamber_id, r.district_code, r.start_date) for r in p.roles if r.end_date is None]


# --- the parser ---------------------------------------------------------------------------------


def test_every_seated_hawaii_member_has_a_current_role() -> None:
    seated: dict[str, list[str | None]] = {"hi-lower": [], "hi-upper": []}
    for p in hawaii():
        for chamber, district, start in current(p):
            assert start <= TODAY
            seated[chamber].append(district)
    assert sorted(seated["hi-lower"], key=int) == [str(n) for n in range(1, 52)]
    assert sorted(seated["hi-upper"], key=int) == [str(n) for n in range(1, 26)]


def test_the_lost_members_sit_for_their_new_districts_since_the_2022_election() -> None:
    by_name = {p.full_name: p for p in hawaii()}
    for name, (chamber, district) in LOST.items():
        p = by_name[name]
        assert current(p) == [(chamber, district, date(2022, 11, 8))], name
        # The undated old-district role is left out and counted, not stored.
        assert p.covered_roles == 1, name
        assert p.skipped_roles == 0, name
        ended = [(r.district_code, r.end_date) for r in p.roles if r.end_date is not None]
        assert all(end <= date(2022, 11, 8) for _, end in ended), name


def test_an_undated_role_with_no_dated_role_in_its_chamber_is_kept() -> None:
    by_name = {p.full_name: p for p in hawaii()}
    # Troy Hashimoto's House seats have no start dates and no dated House role covers them.
    troy = by_name["Troy Hashimoto"]
    assert troy.covered_roles == 0
    house = [
        (r.district_code, r.end_date, r.start_known) for r in troy.roles if "lower" in r.chamber_id
    ]
    assert house == [("8", date(2022, 11, 7), False), ("10", date(2023, 11, 8), False)]
    # Karl Rhoads's undated House roles sit in another chamber from his dated Senate roles.
    assert by_name["Karl Rhoads"].covered_roles == 0


def test_lamosao_sits_for_senate_district_19_after_two_house_terms() -> None:
    (lamosao,) = [p for p in hawaii() if p.full_name == "Rachele Lamosao"]
    assert current(lamosao) == [("hi-upper", "19", date(2025, 12, 3))]
    assert [(r.chamber_id, r.district_code, r.start_date, r.end_date) for r in lamosao.roles] == [
        ("hi-lower", "36", date(2022, 11, 8), date(2024, 11, 5)),
        ("hi-lower", "36", date(2024, 11, 5), date(2025, 12, 3)),
        ("hi-upper", "19", date(2025, 12, 3), None),
    ]


def test_holt_served_district_28_until_he_left() -> None:
    (path,) = (FIXTURES / "hi" / "retired").glob("Daniel-Holt-*.yml")
    holt = person(path, "hi")
    assert holt.covered_roles == 1
    assert [(r.district_code, r.start_date, r.end_date) for r in holt.roles] == [
        ("28", date(2016, 11, 9), date(2022, 11, 7)),
        ("28", date(2022, 11, 8), date(2026, 4, 8)),
    ]


@pytest.mark.parametrize(
    ("state", "name", "district"),
    [
        ("fl", "Angie Nixon", "13"),
        ("fl", "Fiona McFarland", "73"),
        ("ia", "Jane Bloomingdale", "60"),
        ("ia", "Pat Grassley", "57"),
    ],
)
def test_florida_and_iowa_members_of_the_same_shape_load(
    state: str, name: str, district: str
) -> None:
    (p,) = [
        q
        for q in (
            person(f, state) for f in sorted((FIXTURES / state / "legislature").glob("*.yml"))
        )
        if q.full_name == name
    ]
    assert [(c, d) for c, d, _ in current(p)] == [(f"{state}-lower", district)]
    assert p.covered_roles == 1


# --- the database -------------------------------------------------------------------------------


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


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()] if cur.description else []


def hawaii_districts(conn: Any) -> None:
    """The 2022 plan's 51 House and 25 Senate districts, each a small square."""
    ensure_state(conn, "hi")
    for chamber, seats in (("hi-lower", 51), ("hi-upper", 25)):
        for n in range(1, seats + 1):
            query(
                conn,
                "insert into core.districts (chamber_id, plan_year, valid_from, code, name,"
                " geom, centroid) values (%s, 2022, '2022-01-01', %s, %s,"
                " st_multi(st_makeenvelope(%s, 20, %s, 20.01, 4326))::geography,"
                " st_setsrid(st_makepoint(%s, 20.005), 4326)::geography)"
                " on conflict (chamber_id, plan_year, code) do nothing",
                chamber,
                f"{n:03d}",
                f"State {'House' if chamber == 'hi-lower' else 'Senate'} District {n}",
                -160 + n / 100,
                -160 + n / 100 + 0.005,
                -160 + n / 100 + 0.0025,
            )


def import_hawaii(conn: Any, tmp: Path) -> Run:
    files = sorted((FIXTURES / "hi" / "legislature").glob("*.yml"))
    run = Run(conn, "openstates-people", "backfill", HI, commit_every=None)
    raws = [
        record_raw(
            conn, DirStore(tmp), run.id, "openstates-people", PEOPLE + p.name, p.read_bytes()
        )
        for p in files
    ]
    importer_for("hi", today=TODAY, listing=[r.url for r in raws])(conn, run, raws)
    run.finish()
    assert run.errors == []
    return run


def seated(conn: Any, chamber: str) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select p.full_name, d.code from core.person_roles r"
        " join core.people p on p.id = r.person_id"
        " left join core.districts d on d.id = r.district_id"
        " where r.chamber_id = %s and r.start_date <= %s and r.end_date is null"
        " and p.ocd_person_id like 'ocd-person/%%' order by d.code",
        chamber,
        TODAY,
    )


def roles(conn: Any) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select p.ocd_person_id, r.chamber_id, r.district_id::text, r.party, r.start_date,"
        " r.end_date, r.end_reason, r.start_known from core.person_roles r"
        " join core.people p on p.id = r.person_id where r.chamber_id like 'hi-%%'"
        " order by 1, 2, 5",
    )


def test_the_import_seats_all_51_representatives_and_25_senators(conn: Any, tmp_path: Path) -> None:
    hawaii_districts(conn)
    events = query(conn, "select count(*) from core.bill_events")[0][0]
    run = import_hawaii(conn, tmp_path)
    assert run.counts["roles_covered"] == 9
    assert run.counts["roles_skipped"] == 0
    house, senate = seated(conn, "hi-lower"), seated(conn, "hi-upper")
    assert [code for _, code in house] == [f"{n:03d}" for n in range(1, 52)]
    assert [code for _, code in senate] == [f"{n:03d}" for n in range(1, 26)]
    for name, (chamber, district) in LOST.items():
        assert (name, f"{int(district):03d}") in (house if chamber == "hi-lower" else senate)
    assert ("Rachele Lamosao", "019") in senate
    assert query(conn, "select count(*) from core.bill_events")[0][0] == events


def test_importing_the_same_files_again_writes_nothing(conn: Any, tmp_path: Path) -> None:
    hawaii_districts(conn)
    import_hawaii(conn, tmp_path)
    before = roles(conn)
    again = import_hawaii(conn, tmp_path)
    assert again.counts["roles_replaced"] == 0
    assert again.counts["people_inserted"] == again.counts["people_updated"] == 0
    assert again.counts["people_unchanged"] == 76
    assert again.counts["roles_closed_departed"] == 0
    assert roles(conn) == before
