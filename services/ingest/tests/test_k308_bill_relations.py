"""K-308: related bills from Open States into core.bill_relations, and Tennessee sponsors settled
through the companion bill (decision 0381).

- The Open States reader reads `opencivicdata_relatedbill`, and the committer writes one
  core.bill_relations row per related bill: the stored bill linked by identity (rule 6) when it
  is stored, the source's identifier always kept, no event, nothing new on a second read.
- Tennessee's folded-era bills list the bill's own prime sponsor and its companion's as two
  primaries, with no chamber. When the companion is stored in the other chamber with its own
  prime sponsor linked, a primary that sponsor's name fits is the companion's, and the other is
  decided in the origin chamber.

Fixtures: fixtures/k308 (see its README), and the K-305 Tennessee people files. No test calls a
live source.
"""

from __future__ import annotations

import json
import os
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
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import RELATION_KINDS, related_snaps
from kestrel_ingest.people.openstates import StatePerson, importer_for, parse_person
from kestrel_ingest.pipeline.legislators import (
    Seat,
    SponsorName,
    link_bill_sponsors,
    match_sponsors,
    member,
)
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.snapshot import BillSnapshot, RelatedBillSnap

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures"
K308 = FIXTURES / "k308"
K305_PEOPLE = FIXTURES / "k305" / "people" / "tn"
TODAY = date(2026, 11, 30)
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/"

GLORIA = "ocd-person/4dbbf89b-69ab-459f-97ee-c53866e81296"
JACK = "ocd-person/83e732c5-55af-4d56-b3ed-9ff358ed641e"
BILL_POWERS = "ocd-person/46b6a1b2-f0c0-4e9a-a506-a81e12e329f5"
DENNIS_POWERS = "ocd-person/67643e56-9e53-437b-999d-987f8b0692c1"
JOHN_STEVENS = "ocd-person/cb6c477c-ceb7-41af-ab96-b03debc1b7e3"
ROBERT_STEVENS = "ocd-person/c8be1020-e805-46a9-a8b0-79e206b57540"
DAWN_WHITE = "ocd-person/80bf42b1-4942-4187-af19-94e830333ce2"
MARK_WHITE = "ocd-person/8765a8d9-17ac-4a88-90e3-ef1f7d1b4e61"
LAMBERTH = "ocd-person/5026d19f-d4ec-47b2-b106-f318a45e8585"

GA114 = (date(2025, 1, 14), date(2026, 11, 3))

# The recorded bills (fixtures/k308/os_rows.json).
NY = JURISDICTIONS["ny"]
TN = JURISDICTIONS["tn"]
NY_A2627 = "ocd-bill/6769829f-ce86-4c6a-9dea-04bb23705102"
NY_S1123 = "ocd-bill/27c1d7e5-5465-44f5-b093-8988c2393c1e"
TN_HB7004 = "ocd-bill/40c5a82c-1d45-4c05-8574-b3ba62b3466f"
TN_SB7081 = "ocd-bill/43ffb723-a94d-4917-a803-54c405b71ac2"


# --- the reader --------------------------------------------------------------------------------


def test_relation_types_map_to_the_schema_s_kinds() -> None:
    rows = [
        ("b", "SB 2", "114", "companion"),
        ("b", "HB 9", "114", "replaced-by"),
        ("b", "HB 8", "114", "replaces"),
        ("b", "HB 7", "113", "prior-session"),
        ("b", "HB 6", "114", "related"),  # Texas's 89th 2nd Called Session (44 rows in the dump)
        ("b", "HD 1129", "", "replaces"),  # no session: the bill's own
        ("b", "S 1123", "114", "companion"),
        ("b", "S 1123", "114", "companion"),  # New York lists a companion twice
        ("b", "LB 12", "999", "companion"),  # a session the dump does not hold
    ]
    snaps = related_snaps("tn", {"113": "113", "114": "114"}, "114", rows)
    got = {(r.kind, r.identifier, r.session_identifier, r.bill_type, r.base_number) for r in snaps}
    assert got == {
        ("companion", "SB 2", "114", "SB", 2),
        ("replaced_by", "HB 9", "114", "HB", 9),
        ("replaces", "HB 8", "114", "HB", 8),
        ("prior_session", "HB 7", "113", "HB", 7),
        ("other", "HB 6", "114", "HB", 6),
        ("replaces", "HD 1129", "114", "HD", 1129),
        ("companion", "S 1123", "114", "S", 1123),
        ("companion", "LB 12", None, None, None),
    }
    assert len(snaps) == 8
    assert set(RELATION_KINDS.values()) <= {
        "companion",
        "replaces",
        "replaced_by",
        "prior_session",
        "other",
    }


def _snap(**kw: Any) -> BillSnapshot:
    return BillSnapshot(
        source="openstates",
        source_key="ocd-bill/x",
        jurisdiction_id=TN.id,
        session_identifier="114",
        bill_type="HB",
        base_number=1,
        identifier="HB 1",
        origin_chamber_id="tn-lower",
        title="A bill",
        **kw,
    )


def test_a_snapshot_with_no_related_bills_hashes_as_before() -> None:
    assert b"related_bills" not in canonical_json(normalize(_snap()))
    one = RelatedBillSnap(
        identifier="SB 2", kind="companion", session_identifier="114", bill_type="SB", base_number=2
    )
    assert b'"related_bills"' in canonical_json(normalize(_snap(related_bills=(one, one))))
    assert normalize(_snap(related_bills=(one, one))).related_bills == (one,)


# --- the companion rule ------------------------------------------------------------------------


def people() -> list[StatePerson]:
    return [
        parse_person(yaml.safe_load(p.read_bytes()), "tn", TODAY)
        for p in sorted(K305_PEOPLE.glob("*.yml"))
    ]


def roster(start: date, end: date) -> list[Seat]:
    out = []
    for p in people():
        m = member(p.ocd_person_id, p.full_name, p.given_name, p.family_name)
        out.extend(
            Seat(r.chamber_id, r.start_date, r.end_date, m)
            for r in p.roles
            if r.start_date <= end and (r.end_date is None or r.end_date > start)
        )
    return out


def test_the_companion_s_prime_sponsor_settles_two_primaries() -> None:
    seats = roster(*GA114)
    names = [
        SponsorName("j", "Johnson", "primary", None, None, "tn-lower"),
        SponsorName("p", "Powers", "primary", None, None, "tn-lower"),
    ]
    # No companion stored: decision 0379 links neither.
    assert match_sponsors(names, seats) == {}
    # The Senate companion's own prime sponsor is Bill Powers: "Powers" is the companion's,
    # and "Johnson" is the House bill's own, in the House.
    assert match_sponsors(names, seats, companions={BILL_POWERS}) == {
        "p": BILL_POWERS,
        "j": GLORIA,
    }
    # The same on the Senate bill whose House companion's sponsor is Dennis Powers.
    senate = [SponsorName(n.key, n.name_raw, "primary", None, None, "tn-upper") for n in names]
    assert match_sponsors(senate, seats, companions={DENNIS_POWERS}) == {
        "p": DENNIS_POWERS,
        "j": JACK,
    }


def test_the_companion_rule_leaves_a_lone_primary_and_unfit_names_alone() -> None:
    seats = roster(*GA114)
    # One primary is the bill's own (HB 401 "White" and SB 679 "White" in the dump): the
    # origin chamber decides, whatever the companion's sponsor is.
    one = [SponsorName("w", "White", "primary", None, None, "tn-lower")]
    assert match_sponsors(one, seats, companions={DAWN_WHITE}) == {"w": MARK_WHITE}
    # A companion's sponsor neither name fits settles nothing.
    names = [
        SponsorName("j", "Johnson", "primary", None, None, "tn-lower"),
        SponsorName("p", "Powers", "primary", None, None, "tn-lower"),
    ]
    assert match_sponsors(names, seats, companions={DAWN_WHITE}) == {}
    # Both names fit the companion's sponsors: the rule decides nothing for either, and the
    # origin chamber does not decide with the other unknown.
    assert match_sponsors(names, seats, companions={JACK, BILL_POWERS}) == {}
    # A name with a printed title keeps its chamber.
    titled = [
        SponsorName("s", "Senator Powers", "primary", None, None, "tn-lower"),
        SponsorName("j", "Johnson", "primary", None, None, "tn-lower"),
    ]
    assert match_sponsors(titled, seats, companions={DENNIS_POWERS}) == {
        "s": BILL_POWERS,
        "j": GLORIA,
    }


# --- the database --------------------------------------------------------------------------------

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k308_test"
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="17a77a9d8bce114bb2a0b6859e76938a05a7374cd46f433d8075fe5e9fc82d2c",
    bytes=10815768767,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-30T00:00:00+00:00",
)


def connect(user: str) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=SCRATCH, user=user, password=user)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(sql: str, *params: Any, user: str = "kestrel") -> list[tuple[Any, ...]]:
    conn = connect(user)
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
        conn.commit()
        return rows
    finally:
        conn.close()


@pytest.fixture(scope="module")
def db() -> Iterator[None]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute((FIXTURES / "openstates" / "os_tables.sql").read_text())
        rows = json.loads((K308 / "os_rows.json").read_text())
        for table, records in rows.items():
            cur.execute(
                f"insert into os.{table} select * from json_populate_recordset(null::os.{table},"
                " %s::json)",
                (json.dumps(records),),
            )
        owner.commit()
    finally:
        owner.close()
    yield
    scratch_dbs.release(SCRATCH)


def run_backfill(state: str) -> dict[str, Any]:
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        return backfill_state(source, target, JURISDICTIONS[state], MANIFEST, "test")
    finally:
        source.close()
        target.close()


def relations(jurisdiction_id: str) -> list[tuple[Any, ...]]:
    """(bill, kind, related identifier, related bill or None, source), by bill identifier."""
    return query(
        "select b.identifier, r.kind, r.related_identifier, o.identifier, r.source"
        " from core.bill_relations r join core.bills b on b.id = r.bill_id"
        " left join core.bills o on o.id = r.related_bill_id"
        " where b.jurisdiction_id = %s order by 1, 2, 3",
        jurisdiction_id,
    )


def events() -> int:
    return int(query("select count(*) from core.bill_events")[0][0])


NY_RELATIONS = [
    ("A 2627", "companion", "S 1123", "S 1123", "openstates"),
    ("A 2627", "prior_session", "A 8656", None, "openstates"),
    ("S 1123", "companion", "A 2627", "A 2627", "openstates"),
    ("S 1123", "prior_session", "A 8656", None, "openstates"),
    ("S 1123", "prior_session", "S 8680", None, "openstates"),
]


def test_related_bills_are_stored_once_and_linked_by_identity(db: None) -> None:
    first = run_backfill("ny")
    assert first["status"] == "succeeded"
    # A 2627 lists its companion S 1123 twice and a 2021-2022 bill the fixtures do not hold:
    # two rows, the companion linked. S 1123 was written first, before A 2627 was stored: its
    # companion row was linked when A 2627 arrived.
    assert relations(NY.id) == NY_RELATIONS
    ids = query("select id from core.bill_relations order by id")
    # Reading the dump again writes nothing new, and no relation ever writes an event.
    again = run_backfill("ny")
    assert again["status"] == "succeeded"
    assert relations(NY.id) == NY_RELATIONS
    assert query("select id from core.bill_relations order by id") == ids
    assert events() == 0


def test_an_unchanged_bill_links_a_related_bill_stored_since(db: None) -> None:
    # A relation that lost its link (as when the companion was stored after the bill was last
    # written) is linked again on the next read, though the bill's hash is unchanged.
    query(
        "update core.bill_relations set related_bill_id = null where kind = 'companion'",
        user="kestrel",
    )
    run_backfill("ny")
    assert relations(NY.id) == NY_RELATIONS
    assert events() == 0


def import_people(tmp: Path) -> None:
    conn = connect("kestrel_normalizer")
    try:
        run = Run(conn, "openstates-people", "backfill", TN.id, commit_every=None)
        raws = [
            record_raw(
                conn,
                DirStore(tmp),
                run.id,
                "openstates-people",
                f"{PEOPLE}tn/{p.name}",
                p.read_bytes(),
            )
            for p in sorted(K305_PEOPLE.glob("*.yml"))
        ]
        importer_for("tn", today=TODAY)(conn, run, raws)
        run.finish()
        assert run.errors == []
        conn.commit()
    finally:
        conn.close()


def sponsors(os_bill: str) -> list[tuple[Any, ...]]:
    return query(
        "select s.name_raw, p.ocd_person_id from core.bill_sponsors s"
        " join core.bill_source_ids k on k.bill_id = s.bill_id and k.source = 'openstates'"
        " left join core.people p on p.id = s.person_id"
        " where k.source_key = %s order by s.name_raw",
        os_bill,
    )


def relink(os_bills: list[str]) -> dict[str, int]:
    conn = connect("kestrel_normalizer")
    try:
        cur = conn.cursor()
        cur.execute(
            "select bill_id::text from core.bill_source_ids where source = 'openstates'"
            " and source_key = any(%s)",
            (os_bills,),
        )
        ids = [r[0] for r in cur.fetchall()]
        out = link_bill_sponsors(cur, ids)
        conn.commit()
        return out
    finally:
        conn.close()


def test_a_tennessee_primary_is_settled_through_the_companion(db: None, tmp_path: Path) -> None:
    import_people(tmp_path / "people")
    before = events()
    assert run_backfill("tn")["status"] == "succeeded"
    # HB 7004 and SB 7081 of the 113th First Extraordinary Session are companions, and both
    # list "Lamberth" (House only; Open States resolved him) and "Stevens" (Robert Stevens in
    # the House, John Stevens in the Senate) as primaries.
    assert relations(TN.id) == [
        ("HB 7004", "companion", "SB 7081", "SB 7081", "openstates"),
        ("SB 7081", "companion", "HB 7004", "HB 7004", "openstates"),
    ]
    # As written (decision 0379): on the Senate bill Lamberth sits in the other chamber, so
    # the Senate decides "Stevens"; on the House bill Lamberth sits in the origin chamber, so
    # "Stevens" may be the companion's and is left.
    assert sponsors(TN_SB7081) == [("Lamberth", LAMBERTH), ("Stevens", JOHN_STEVENS)]
    assert sponsors(TN_HB7004) == [("Lamberth", LAMBERTH), ("Stevens", None)]

    # With the companion relation gone, the relink leaves the House bill as decision 0379 does.
    query(
        "delete from core.bill_relations r using core.bills b where b.id = r.bill_id"
        " and b.jurisdiction_id = %s",
        TN.id,
    )
    assert relink([TN_HB7004])["sponsors_linked"] == 0
    assert sponsors(TN_HB7004) == [("Lamberth", LAMBERTH), ("Stevens", None)]

    # Read again, the unchanged bills get their relations back; the relink then finds the
    # Senate companion's own prime sponsor, John Stevens, whom "Stevens" fits: the House
    # bill's "Stevens" is the companion's.
    run_backfill("tn")
    assert len(relations(TN.id)) == 2
    assert relink([TN_HB7004, TN_SB7081])["sponsors_linked"] == 1
    assert sponsors(TN_HB7004) == [("Lamberth", LAMBERTH), ("Stevens", JOHN_STEVENS)]
    assert sponsors(TN_SB7081) == [("Lamberth", LAMBERTH), ("Stevens", JOHN_STEVENS)]
    assert relink([TN_HB7004, TN_SB7081])["sponsors_linked"] == 0
    assert events() == before
