"""K-302: Puerto Rico sponsors linked through the other names the people source gives, and
sponsor rows that name no sponsor dropped (decision 0377).

- openstates/people stores Puerto Rico members by the nickname they go by ("Rafy Santos") and
  gives the legal name in `other_names` or in a profile URL ("rafael-santos-ortiz"). The import
  keeps those names, and the matcher reads their first names, so "Rafael Santos Ortiz" links.
- The Puerto Rico sponsor lists carry statuses and events ("Retirada por su Autor"), SUTRA's
  page title after a name, and party delegations ("Miembros PNP").

The person files in fixtures/k302 were recorded once from openstates/people (commit 6c96e494,
2026-11-26). No test calls a live source.
"""

from __future__ import annotations

import os
import re
import time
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
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import _Chambers, sponsor_snaps
from kestrel_ingest.people.openstates import (
    LEGISLATURE_HOSTS,
    PROFILE_HOSTS,
    StatePerson,
    importer_for,
    parse_person,
    url_name,
)
from kestrel_ingest.pipeline.legislators import (
    Member,
    Seat,
    SponsorName,
    body_kind,
    link_bill_sponsors,
    match_sponsor,
    other_firsts,
    sponsor_name,
)

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "k302"
TODAY = date(2026, 11, 30)
ON = date(2025, 3, 1)  # a date in the 2025-2028 term
PR = "ocd-jurisdiction/country:us/territory:pr/government"
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/pr/"

# The printed sponsor names production stores unlinked, and the member each one is.
SPONSORS = {
    "Rafael Santos Ortiz": "ocd-person/ff8811ce-21b5-48db-a7cb-da94f0953105",  # Rafy Santos
    "Axel Roque Gracia": "ocd-person/6dca879a-0c66-4642-90ea-3a8fc892b0d6",  # Chino Roque
    "Ricardo R. Ocasio Ramos": "ocd-person/77ab4f8e-7665-428c-beb8-e10a0ff913ed",  # Chino Ocasio
    "Joe Colón Rodríguez": "ocd-person/4b21c0ef-0e24-4e2a-92d4-5828b8d8b904",  # Joito Colón
    "Luis J. Jiménez Torres": "ocd-person/ba0efd41-f7ff-4830-8068-054f40e2b650",  # Josean Jiménez
    "Lilibeth Rosas Vargas": "ocd-person/71cb1a9e-7449-4695-bec5-1f0349ad2e2c",  # Lilly Rosas
    "Reinaldo Figueroa Acevedo": "ocd-person/0c0dc0a3-60fa-4993-a93e-01c376346c79",  # Rey Figueroa
}
GABY = "ocd-person/0a3a6a9f-8f7d-4a19-8abb-098ca272de6d"
TATITO = "ocd-person/ff6cf822-1916-4aec-ae06-8574ee9e9b49"


def people() -> list[StatePerson]:
    return [
        parse_person(yaml.safe_load(p.read_bytes()), "pr", TODAY)
        for p in sorted(FIXTURES.glob("*.yml"))
    ]


def seats(*, with_other_names: bool = True) -> list[Seat]:
    out = []
    for p in people():
        firsts = other_firsts(n for n, _ in p.other_names) if with_other_names else ()
        member = Member(
            p.ocd_person_id, p.full_name, p.given_name, p.family_name, None, None, None, firsts
        )
        out.extend(Seat(r.chamber_id, r.start_date, r.end_date, member) for r in p.roles)
    return out


def term(roster: list[Seat], start: date, end: date) -> list[Seat]:
    """The seats held during a term, as `session_seats` reads them for a bill's session."""
    return [s for s in roster if s.start <= end and (s.end is None or s.end > start)]


TERM_2021 = (date(2021, 1, 2), date(2024, 12, 31))


def one(raw: str, roster: list[Seat], on: date = ON) -> str | None:
    return match_sponsor(SponsorName("k", raw, "cosponsor", None, on, None), roster)


# --- the people import --------------------------------------------------------------------------


def test_the_import_reads_the_other_names_the_source_gives() -> None:
    names = {p.full_name: dict(p.other_names) for p in people() if p.other_names}
    assert names["Rafy Santos"] == {"Rafael Santos Ortiz": "profile_url"}
    # The nickname in the URL goes: "axel-chino-roque-gracia".
    assert names["Chino Roque"] == {"Axel Roque Gracia": "profile_url", "Axel Roque": "profile_url"}
    assert names["Chino Ocasio"] == {"Ricardo Rey Ocasio Ramos": "profile_url"}
    assert "Joe Colon Rodriguez" in names["Joito Colón"]
    assert "Luis J Jimenez Torres" in names["Josean Jiménez"]
    assert names["Lilly Rosas"] == {"Lilibeth Rosas": "profile_url"}
    assert names["Rey Figueroa"] == {"Reinaldo Figueroa": "profile_url"}
    # other_names entries with a first name: "R. Santos" and "Hernández, T." are not kept.
    assert names["Tatito Hernández"] == {"Rafael Hernández Montañez": "other_names"}
    assert names["Migdalia González"] == {
        "Migdalia González Arroyo": "other_names",
        "Migdalia I. González Arroyo": "other_names",
    }
    # The Senate's own profile spells Gaby González's legal name.
    assert names["Gaby González"] == {"Héctor Gabriel González López": "profile_url"}


@pytest.mark.parametrize(
    ("url", "family", "name"),
    [
        ("https://www.senado.pr.gov/rafael-santos-ortiz", "Santos", "Rafael Santos Ortiz"),
        ("https://ballotpedia.org/Joe_Col%C3%B3n", "Colón", "Joe Colón"),
        ("https://www.camara.pr.gov/team/lilibeth-lilly-rosas/", "Rosas", "Lilibeth Rosas"),
        # Another host's path is not read.
        ("https://www.linkedin.com/in/ricardo-rey-ocasio-ramos-050129a6", "Ocasio", None),
        ("https://camara.registrok12.com/team/axel-chino-roque-gracia", "Roque", None),
        ("https://en.wikipedia.org/wiki/Axel_Roque", "Roque", None),
        # The family name run into another word, or missing: not a name.
        ("https://www.camara.pr.gov/team/reinaldo-reyfigueroa/", "Figueroa", None),
        ("https://www.camara.pr.gov/team/joe-joitocolon/", "Colón", None),
        ("https://senado.pr.gov/index.cfm?module=senadores", "González", None),
        ("https://ballotpedia.org/John_Smith_(Ohio)", "Smith", None),
        (
            "https://ballotpedia.org/Rafael_Hern%C3%A1ndez_Monta%C3%B1ez",
            "Hernández",
            "Rafael Hernández Montañez",
        ),
        # The nickname first is no other first name.
        ("https://www.camara.pr.gov/team/chino-roque/", "Roque", None),
    ],
)
def test_a_profile_url_spells_a_name_only_on_a_profile_host(
    url: str, family: str, name: str | None
) -> None:
    nicknames = {"rafy", "joito", "lilly", "chino", "rey"}
    assert url_name(url, family, nicknames, PROFILE_HOSTS + LEGISLATURE_HOSTS["pr"]) == name


# --- the matcher --------------------------------------------------------------------------------


def test_each_sponsor_links_to_its_member_through_the_other_names() -> None:
    roster = seats()
    assert {raw: one(raw, roster) for raw in SPONSORS} == SPONSORS
    # Before: the member's nickname alone, and none of them links.
    bare = seats(with_other_names=False)
    assert {raw: one(raw, bare) for raw in SPONSORS} == dict.fromkeys(SPONSORS)


def test_an_initial_still_decides_nothing_in_the_spanish_names_rule() -> None:
    roster = seats()
    assert one("R. Santos Ortiz", roster) is None
    assert one("A. Roque Gracia", roster) is None


def test_hector_gonzalez_lopez_is_not_gaby_gonzalez_by_an_initial() -> None:
    # The K-299 roster: Gaby González with no other name. "G." is a middle initial.
    gaby = Seat(
        "pr-upper", date(2025, 1, 2), None, Member("gaby", "Gaby González", "Gaby", "González")
    )
    assert one("Héctor G. González López", [gaby]) is None
    # In 2021-2024 the senator was not seated, so the printed name of that term finds no one.
    assert one("Héctor G. González López", term(seats(), *TERM_2021), date(2023, 3, 1)) is None
    # The Senate's profile of Gaby González is "héctor-gabriel-gonzález-lópez": the source names
    # the senator Héctor Gabriel González López, so the full first name Héctor links in the
    # 2025-2028 term (decision 0377).
    assert one("Héctor G. González López", seats()) == GABY


def test_two_profiles_of_one_member_link_neither() -> None:
    # Migdalia González has two openstates/people profiles that overlap in 2021-2023.
    assert one("Migdalia González Arroyo", term(seats(), *TERM_2021), date(2022, 3, 1)) is None


# --- rows that name no sponsor ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        ("Retirada por su Autor", None),
        ("Nominado", None),
        ("Inspección Ocular: Barrio Juan Martín, Yabucoa", None),
        (
            "Rafael Hernández Montañez - Sistema Único de Trámite Legislativo",
            "Rafael Hernández Montañez",
        ),
        ("Rafael Hernández Montañez", "Rafael Hernández Montañez"),
        ("Miembros PNP", "Miembros PNP"),
    ],
)
def test_a_status_is_not_a_sponsor_and_the_page_title_is_cut(raw: str, stored: str | None) -> None:
    assert sponsor_name(raw) == stored


def test_the_open_states_reader_drops_and_cuts_puerto_rico_sponsor_names() -> None:
    rows = [
        ("b", "Retirada por su Autor", False, None, None),
        ("b", "Rafael Hernández Montañez - Sistema Único de Trámite Legislativo", True, None, None),
        ("b", "Miembros PNP", False, None, None),
    ]
    snaps = sponsor_snaps(_Chambers(JURISDICTIONS["pr"], {}), rows)
    assert [(s.name_raw, s.kind) for s in snaps] == [
        ("Rafael Hernández Montañez", "primary"),
        ("Miembros PNP", "cosponsor"),
    ]
    # The cut name links to Tatito Hernández through the full name the source gives.
    assert one(snaps[0].name_raw, term(seats(), *TERM_2021), date(2023, 3, 1)) == TATITO


def test_a_party_delegation_is_a_body() -> None:
    assert body_kind("Miembros PNP") == "committee"
    assert body_kind("Miembros PPD") == "committee"
    assert body_kind("Miembros MVC") == "committee"
    assert body_kind("Rafael Santos Ortiz") is None


# --- the database: the import stores the names; the migration cleans the stored rows ------------

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k302_test"
MIGRATION = (
    Path(__file__).parents[3]
    / "packages"
    / "schema"
    / "alembic"
    / "versions"
    / "k302_pr_sponsor_names.sql"
)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_state(c, "pr")
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def events(conn: Any) -> int:
    return int(query(conn, "select count(*) from core.bill_events")[0][0])


def import_pr(conn: Any, tmp: Path) -> Run:
    files = sorted(FIXTURES.glob("*.yml"))
    run = Run(conn, "openstates-people", "backfill", PR, commit_every=None)
    raws = [
        record_raw(
            conn, DirStore(tmp), run.id, "openstates-people", PEOPLE + p.name, p.read_bytes()
        )
        for p in files
    ]
    importer_for("pr", today=TODAY)(conn, run, raws)
    run.finish()
    assert run.errors == []
    conn.commit()
    return run


def bill(conn: Any, session_id: str, number: int, sponsors: list[tuple[str, str]]) -> str:
    ((bid,),) = query(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, classification, stage, content_hash, changed_at)"
        " values (%s, %s, 'PS', %s, %s, 'Proyecto', '{bill}', 'introduced', '\\x00', now())"
        " returning id::text",
        PR,
        session_id,
        number,
        f"PS {number}",
    )
    for i, (name, kind) in enumerate(sponsors):
        query(
            conn,
            "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
            " values (%s, %s, %s, %s)",
            bid,
            name,
            kind,
            i,
        )
    return str(bid)


def sponsors_of(conn: Any, bill_id: str) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select s.name_raw, s.kind, s.entity, p.ocd_person_id from core.bill_sponsors s"
        " left join core.people p on p.id = s.person_id where s.bill_id = %s order by s.ordinal",
        bill_id,
    )


def test_the_import_stores_the_other_names_and_the_relink_uses_them(
    conn: Any, tmp_path: Path
) -> None:
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2028', '2025-2028', 'regular', true,"
        " '2025-01-02', '2028-12-31') returning id::text",
        PR,
    )
    bid = bill(conn, str(sid), 1, [(raw, "cosponsor") for raw in SPONSORS])
    before = events(conn)
    run = import_pr(conn, tmp_path / "first")
    assert run.counts["other_names_replaced"] == 10  # every file but one Migdalia González
    assert sorted(
        query(
            conn,
            "select o.name, o.source from core.person_other_names o"
            " join core.people p on p.id = o.person_id where p.ocd_person_id = %s",
            SPONSORS["Rafael Santos Ortiz"],
        )
    ) == [("Rafael Santos Ortiz", "profile_url")]
    # The import relinked the bill's sponsors through the new names, writing no event.
    assert {name: person for name, _, _, person in sponsors_of(conn, bid)} == SPONSORS
    assert events(conn) == before
    # A second import changes no other name.
    again = import_pr(conn, tmp_path / "again")
    assert again.counts["other_names_replaced"] == 0


def test_the_migration_drops_and_cuts_the_stored_puerto_rico_rows(conn: Any) -> None:
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2021-2024', '2021-2024', 'regular', true,"
        " '2021-01-02', '2024-12-31') returning id::text",
        PR,
    )
    suffix = " - Sistema Único de Trámite Legislativo"
    one_bill = bill(
        conn,
        str(sid),
        2,
        [
            ("Rafael Hernández Montañez" + suffix, "primary"),
            ("Retirada por su Autor", "cosponsor"),
            ("Nominado", "cosponsor"),
            ("Inspección Ocular: Barrio Juan Martín", "cosponsor"),
            ("Miembros PNP", "cosponsor"),
            ("Jesús Manuel Ortiz" + suffix, "cosponsor"),
            ("Jesús Manuel Ortiz", "cosponsor"),
        ],
    )
    before = events(conn)
    sql = MIGRATION.read_text()
    data = sql[sql.index("-- Puerto Rico sponsor rows") :]
    for statement in [s for s in re.split(r";\s*\n", data) if s.strip()]:
        query(conn, statement)
    assert [(n, k, e) for n, k, e, _ in sponsors_of(conn, one_bill)] == [
        ("Rafael Hernández Montañez", "primary", "person"),
        ("Miembros PNP", "cosponsor", "committee"),
        ("Jesús Manuel Ortiz", "cosponsor", "person"),
    ]
    # Then the matcher links the cut name to the member the source names so.
    link_bill_sponsors(conn.cursor(), [one_bill])
    conn.commit()
    assert sponsors_of(conn, one_bill)[0][3] == TATITO
    assert events(conn) == before
