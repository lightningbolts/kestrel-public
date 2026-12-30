"""K-305: Tennessee surname sponsors and Nevada's nickname, mis-decoded and committee sponsor
rows (decision 0379).

- Tennessee prints a sponsor by family name alone, with no chamber. Since April 2024 the Open
  States scraper gives a bill its own prime sponsor; before, it also listed the companion's
  prime sponsor as a second primary. The origin chamber settles a bill's one primary sponsor;
  with two primaries it settles one only when the other is known to sit in the other chamber.
- Nevada: "Michelee \"Shelly\" Cruz-Crawford" is stored as Shelly Crawford, whose other names
  give the family name Cruz-Crawford; "PK Oâ\u0080\u0099Neill" is "PK O’Neill" with UTF-8
  read as Latin-1; the 2025 special session's committees sponsor bills as "Assembly Health and
  Wellness", while the committee is stored as "Health and Wellness Special".

Fixtures: fixtures/k305 (see its README). No test calls a live source.
"""

from __future__ import annotations

import gzip
import json
import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.adapters.nv_nelis.parse import parse_overview
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import _Chambers, sponsor_snaps
from kestrel_ingest.people.openstates import StatePerson, importer_for, parse_person
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.legislators import (
    Committee,
    Member,
    Seat,
    SponsorName,
    link_bill_sponsors,
    match_sponsor,
    match_sponsors,
    member,
    pick_committee,
    repair_mojibake,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures"
K305 = FIXTURES / "k305"
TODAY = date(2026, 11, 30)
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/"

SHELLY = "ocd-person/4acffaa7-5568-47e3-b476-bdf23867605e"
ONEILL = "ocd-person/a964be66-bd32-48ab-b6c4-9ede22177328"
GLORIA = "ocd-person/4dbbf89b-69ab-459f-97ee-c53866e81296"
CURTIS = "ocd-person/b8b3f196-58d2-48ea-806c-f357251a5cb4"
JACK = "ocd-person/83e732c5-55af-4d56-b3ed-9ff358ed641e"
BILL_POWERS = "ocd-person/46b6a1b2-f0c0-4e9a-a506-a81e12e329f5"
DENNIS_POWERS = "ocd-person/67643e56-9e53-437b-999d-987f8b0692c1"
JOHN_STEVENS = "ocd-person/cb6c477c-ceb7-41af-ab96-b03debc1b7e3"
ROBERT_STEVENS = "ocd-person/c8be1020-e805-46a9-a8b0-79e206b57540"
DAWN_WHITE = "ocd-person/80bf42b1-4942-4187-af19-94e830333ce2"
MARK_WHITE = "ocd-person/8765a8d9-17ac-4a88-90e3-ef1f7d1b4e61"
SHANE_REEVES = "ocd-person/fa4bd8d0-c567-4434-a24a-6d0bf9759f0b"
LEE_REEVES = "ocd-person/f7006293-9fb3-4053-bd79-d77f84c6e59a"
BILL_BECK = "ocd-person/722a4f1a-1019-44ad-955e-eb25c96d219c"
LAMBERTH = "ocd-person/5026d19f-d4ec-47b2-b106-f318a45e8585"
YAGER = "ocd-person/908edc68-a862-455c-a609-7619977252d1"

# Tennessee's two General Assemblies, as `session_seats` reads a bill's session.
GA113 = (date(2023, 1, 10), date(2024, 11, 5))
GA114 = (date(2025, 1, 14), date(2026, 11, 3))
NV83 = (date(2025, 2, 3), date(2025, 6, 2))

# The member forms as production stores them, unlinked (2026-11-30).
MOJIBAKE = "PK Oâ\u0080\u0099Neill"
NICKNAME = 'Michelee "Shelly" Cruz-Crawford'

# The six special session committee sponsors, the bill (billKey) each sponsors, and the
# openstates/people committee each one is.
COMMITTEE_SPONSORS = {
    "Assembly Health and Wellness": (
        "12986",
        "ocd-organization/b1223100-eab6-4411-b9e0-2bf52ffa84fa",
    ),
    "Assembly Public Safety and Security": (
        "12987",
        "ocd-organization/4d71c32b-0168-413a-aef9-4933162654fb",
    ),
    "Assembly Jobs and Economy": ("12989", "ocd-organization/e1107834-7c8e-4ce3-9af4-17a567b45083"),
    "Senate Public Safety and Security": (
        "12990",
        "ocd-organization/8895d691-e2fb-45e3-894c-20be8b6960e8",
    ),
    "Senate Health and Wellness": (
        "12996",
        "ocd-organization/020455d4-bdce-4637-97fc-c9ab93147f2b",
    ),
    "Senate Jobs and Economy": ("12998", "ocd-organization/231f1c2a-b145-4f09-bb00-7ae4d534c05c"),
}


def people(state: str) -> list[StatePerson]:
    return [
        parse_person(yaml.safe_load(p.read_bytes()), state, TODAY)
        for p in sorted((K305 / "people" / state).glob("*.yml"))
    ]


def roster(state: str, start: date, end: date, *, other_names: bool = True) -> list[Seat]:
    """The seats held during a session, each member with the other names the source gives."""
    out = []
    for p in people(state):
        names = [n for n, _ in p.other_names] if other_names else []
        m = member(p.ocd_person_id, p.full_name, p.given_name, p.family_name, others=names)
        out.extend(
            Seat(r.chamber_id, r.start_date, r.end_date, m)
            for r in p.roles
            if r.start_date <= end and (r.end_date is None or r.end_date > start)
        )
    return out


def overview(path: Path, key: str) -> Any:
    manifest = json.loads((path / "manifest.json").read_text())
    ((url, entry),) = [
        (u, e)
        for u, e in manifest.items()
        if "selectedTab=Overview" in u and u.endswith(f"billKey={key}")
    ]
    return parse_overview(gzip.decompress((path / entry["file"]).read_bytes()), path.name)


def nv_committees() -> list[Committee]:
    out = []
    for p in sorted((K305 / "committees" / "nv").glob("*.yml")):
        doc = yaml.safe_load(p.read_bytes())
        out.append(Committee(doc["id"], f"nv-{doc['chamber']}", doc["name"], True))
    return out


def tn(raw: str, origin: str, ga: tuple[date, date]) -> str | None:
    """One Tennessee primary sponsor, alone on its bill."""
    names = [SponsorName("k", raw, "primary", None, None, origin)]
    return match_sponsors(names, roster("tn", *ga)).get("k")


# --- Nevada: the nickname, the mis-decoded name ---------------------------------------------------


def test_utf8_read_as_latin1_is_repaired_only_when_it_decodes_cleanly() -> None:
    assert repair_mojibake(MOJIBAKE) == "PK O’Neill"
    assert repair_mojibake("PK Oâ€™Neill") == "PK O’Neill"  # Windows-1252
    for clean in ("PK O’Neill", "Héctor G. González López", "Nuñez", "O'Neill", "Johnson"):
        assert repair_mojibake(clean) == clean
    # The people file itself carries both forms of one name.
    doc = yaml.safe_load(next((K305 / "people" / "nv").glob("Philip-PK-ONeill-*.yml")).read_bytes())
    names = [o["name"] for o in doc["other_names"]]
    assert "Philip P.K. Oâ\u0080\u0099Neill" in names
    assert repair_mojibake("Philip P.K. Oâ\u0080\u0099Neill") in names


def test_the_open_states_reader_repairs_a_mis_decoded_sponsor_name() -> None:
    rows = [("b", MOJIBAKE, True, None, None)]
    (snap,) = sponsor_snaps(_Chambers(JURISDICTIONS["nv"], {}), rows)
    assert snap.name_raw == "PK O’Neill"


def test_the_nevada_member_forms_link_to_their_members() -> None:
    seats = roster("nv", *NV83)
    # As NELIS prints them (the K-135 fixtures), with the chamber NELIS gives.
    page = overview(FIXTURES / "nv_nelis" / "83rd2025", "12260")
    printed = {s.name_raw: s.chamber_id for s in page.sponsors}
    assert printed[NICKNAME] == "nv-upper"
    assert printed["PK O’Neill"] == "nv-lower"
    expected = {
        (NICKNAME, "nv-upper"): SHELLY,
        ("PK O’Neill", "nv-lower"): ONEILL,
        # As production stores them, with no chamber.
        (NICKNAME, None): SHELLY,
        ("Cruz-Crawford", None): SHELLY,  # session 84
        (MOJIBAKE, None): ONEILL,
    }
    found = {
        (raw, ch): match_sponsor(SponsorName("k", raw, "cosponsor", ch, None, None), seats)
        for raw, ch in expected
    }
    assert found == expected
    # Before: no other family name, and the mis-decoded apostrophe folds to "oaneill".
    bare = roster("nv", *NV83, other_names=False)
    assert match_sponsor(SponsorName("k", NICKNAME, "cosponsor", None, None, None), bare) is None
    assert (
        match_sponsor(SponsorName("k", "Cruz-Crawford", "primary", None, None, None), bare) is None
    )


def test_another_family_name_takes_a_full_first_name_not_an_initial() -> None:
    seats = roster("nv", *NV83)
    assert (
        match_sponsor(SponsorName("k", "M. Cruz-Crawford", "cosponsor", None, None), seats) is None
    )
    assert (
        match_sponsor(SponsorName("k", "Shelly Cruz-Crawford", "cosponsor", None, None), seats)
        == SHELLY
    )


def test_hector_gonzalez_lopez_still_is_not_gaby_gonzalez() -> None:
    gaby = Seat(
        "pr-upper", date(2025, 1, 2), None, Member("gaby", "Gaby González", "Gaby", "González")
    )
    assert match_sponsor(SponsorName("k", "Héctor G. González López", "cosponsor"), [gaby]) is None


# --- Nevada: special session committees -----------------------------------------------------------


def test_the_special_session_committee_sponsors_are_committees() -> None:
    committees = nv_committees()
    seats = roster("nv", *NV83)
    path = K305 / "nv_nelis" / "36th2025Special"
    for name, (key, org) in COMMITTEE_SPONSORS.items():
        (sponsor,) = overview(path, key).sponsors
        assert sponsor.name_raw == name
        assert match_sponsor(SponsorName("k", name, "primary", sponsor.chamber_id), seats) is None
        # The bill's origin chamber does not decide: the name's own chamber word does.
        assert pick_committee(name, committees, "nv-upper") == org
        assert pick_committee(name, committees, "nv-lower") == org
    # Without its chamber word the name is not taken for a special committee.
    assert pick_committee("Health and Wellness", committees, "nv-lower") is None
    # A name whose committee is stored as it is still links as before.
    assert (
        pick_committee("Assembly Health and Human Services", committees, "nv-lower")
        == "ocd-organization/6df9cd59-8316-4494-af50-3bfe97fdf2ba"
    )


# --- Tennessee ------------------------------------------------------------------------------------


def test_a_tennessee_bill_s_one_primary_sponsor_is_in_its_origin_chamber() -> None:
    expected = {
        ("Johnson", "tn-lower", GA114): GLORIA,
        ("Johnson", "tn-upper", GA114): JACK,
        ("Powers", "tn-lower", GA114): DENNIS_POWERS,
        ("Powers", "tn-upper", GA114): BILL_POWERS,
        ("Stevens", "tn-lower", GA114): ROBERT_STEVENS,
        ("Stevens", "tn-upper", GA114): JOHN_STEVENS,
        ("White", "tn-lower", GA114): MARK_WHITE,
        ("White", "tn-upper", GA114): DAWN_WHITE,
        ("Reeves", "tn-lower", GA114): LEE_REEVES,
        ("Reeves", "tn-upper", GA114): SHANE_REEVES,
        ("Johnson", "tn-upper", GA113): JACK,
        ("Beck", "tn-lower", GA113): BILL_BECK,
        # Gloria and Curtis Johnson both sat in the 113th House: nothing chooses.
        ("Johnson", "tn-lower", GA113): None,
    }
    assert {k: tn(*k) for k in expected} == expected


def test_two_tennessee_primaries_with_nothing_to_choose_link_neither() -> None:
    seats = roster("tn", *GA114)
    names = [
        SponsorName("j", "Johnson", "primary", None, None, "tn-lower"),
        SponsorName("p", "Powers", "primary", None, None, "tn-lower"),
    ]
    # Either may be the companion's sponsor: Gloria Johnson and Bill Powers, or Jack Johnson
    # and Dennis Powers.
    assert match_sponsors(names, seats) == {}


def test_a_companion_s_sponsor_known_in_the_other_chamber_leaves_the_origin_to_decide() -> None:
    seats = roster("tn", *GA114)
    # A House bill: Yager sits only in the Senate, so he is the companion's sponsor and "Powers"
    # is the bill's own, in the House.
    names = [
        SponsorName("y", "Yager", "primary", None, None, "tn-lower"),
        SponsorName("p", "Powers", "primary", None, None, "tn-lower"),
    ]
    assert match_sponsors(names, seats) == {"y": YAGER, "p": DENNIS_POWERS}
    # The same when Yager's row is already linked.
    one = [SponsorName("p", "Powers", "primary", None, None, "tn-lower")]
    assert match_sponsors(one, seats, taken=[(YAGER, "primary")]) == {"p": DENNIS_POWERS}
    # Lamberth sits in the House, the origin: "Powers" may be the Senate companion's sponsor.
    names[0] = SponsorName("l", "Lamberth", "primary", None, None, "tn-lower")
    assert match_sponsors(names, seats) == {"l": LAMBERTH}
    # A removed primary is not another primary.
    names[0] = SponsorName("l", "Lamberth", "primary", None, None, "tn-lower", removed=True)
    assert match_sponsors(names, seats) == {"l": LAMBERTH, "p": DENNIS_POWERS}


# --- the database: the relink ---------------------------------------------------------------------

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k305_test"
NV = "ocd-jurisdiction/country:us/state:nv/government"
TN = "ocd-jurisdiction/country:us/state:tn/government"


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
        ensure_state(c, "nv")
        ensure_state(c, "tn")
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def import_people(conn: Any, state: str, tmp: Path) -> None:
    run = Run(conn, "openstates-people", "backfill", NV if state == "nv" else TN, commit_every=None)
    raws = [
        record_raw(
            conn,
            DirStore(tmp),
            run.id,
            "openstates-people",
            f"{PEOPLE}{state}/{p.name}",
            p.read_bytes(),
        )
        for p in sorted((K305 / "people" / state).glob("*.yml"))
    ]
    importer_for(state, today=TODAY)(conn, run, raws)
    run.finish()
    assert run.errors == []
    conn.commit()


def session(conn: Any, jurisdiction: str, identifier: str, span: tuple[date, date]) -> str:
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s) returning id::text",
        jurisdiction,
        identifier,
        identifier,
        *span,
    )
    return str(sid)


@pytest.fixture(scope="module")
def nv83(conn: Any, tmp_path_factory: pytest.TempPathFactory) -> str:
    """Nevada's members and its 83rd session. Both database tests need them, and CI may run each
    on its own worker, so neither may count on the other having made them."""
    import_people(conn, "nv", tmp_path_factory.mktemp("nv"))
    sid = session(conn, NV, "83", NV83)
    conn.commit()
    return sid


def bill(
    conn: Any,
    jurisdiction: str,
    sid: str,
    bill_type: str,
    number: int,
    origin: str,
    sponsors: list[str],
) -> str:
    ((bid,),) = query(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, classification, stage, content_hash, changed_at)"
        " values (%s, %s, %s, %s, %s, %s, 'A bill', '{bill}', 'introduced', '\\x00', now())"
        " returning id::text",
        jurisdiction,
        sid,
        origin,
        bill_type,
        number,
        f"{bill_type} {number}",
    )
    for i, name in enumerate(sponsors):
        query(
            conn,
            "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
            " values (%s, %s, 'primary', %s)",
            bid,
            name,
            i,
        )
    return str(bid)


def stored(conn: Any, bill_id: str) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select s.name_raw, s.entity, p.ocd_person_id, c.source_key from core.bill_sponsors s"
        " left join core.people p on p.id = s.person_id"
        " left join core.committees c on c.id = s.committee_id"
        " where s.bill_id = %s order by s.ordinal",
        bill_id,
    )


def events(conn: Any) -> int:
    return int(query(conn, "select count(*) from core.bill_events")[0][0])


def test_the_relink_links_the_stored_rows_and_writes_no_event(
    conn: Any, nv83: str, tmp_path: Path
) -> None:
    import_people(conn, "tn", tmp_path / "tn")
    for c in nv_committees():
        query(
            conn,
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            NV,
            c.chamber_id,
            c.name,
            c.committee_id,
        )
    special = session(conn, NV, "2025Special36", (date(2025, 11, 13), date(2025, 11, 22)))
    ga114 = session(conn, TN, "114", GA114)
    nv_bill = bill(conn, NV, nv83, "SB", 1, "nv-upper", [NICKNAME, MOJIBAKE])
    committee_bills = {
        name: bill(
            conn,
            NV,
            special,
            "AB" if name.startswith("Assembly") else "SB",
            i + 1,
            "nv-lower" if name.startswith("Assembly") else "nv-upper",
            [name],
        )
        for i, (name, _) in enumerate(COMMITTEE_SPONSORS.items())
    }
    tn_one = bill(conn, TN, ga114, "SB", 100, "tn-upper", ["Johnson"])
    tn_two = bill(conn, TN, ga114, "HB", 100, "tn-lower", ["Johnson", "Powers"])
    before = events(conn)
    cur = conn.cursor()
    counts = link_bill_sponsors(cur, [nv_bill, tn_one, tn_two, *committee_bills.values()])
    conn.commit()
    assert counts == {"sponsors_linked": 3, "sponsors_to_committees": 6, "sponsors_classed": 0}
    assert stored(conn, nv_bill) == [
        (NICKNAME, "person", SHELLY, None),
        (MOJIBAKE, "person", ONEILL, None),
    ]
    for name, (_, org) in COMMITTEE_SPONSORS.items():
        assert stored(conn, committee_bills[name]) == [(name, "committee", None, org)]
    assert stored(conn, tn_one) == [("Johnson", "person", JACK, None)]
    assert stored(conn, tn_two) == [
        ("Johnson", "person", None, None),
        ("Powers", "person", None, None),
    ]
    assert events(conn) == before


def test_a_repaired_name_over_a_stored_mis_decoded_row_writes_no_event(
    conn: Any, nv83: str, tmp_path: Path
) -> None:
    """An Open States read after the deploy and before the relink: the reader now gives "PK
    O’Neill" where the stored row has the mis-decoded name and no person."""
    store = LocalRawStore(tmp_path / "raw")

    def snap(title: str) -> BillSnapshot:
        return BillSnapshot(
            source="openstates",
            source_key="ocd-bill/k305-nv-ab-2",
            jurisdiction_id=NV,
            session_identifier="83",
            bill_type="AB",
            base_number=2,
            identifier="AB 2",
            origin_chamber_id="nv-lower",
            title=title,
            introduced_on=date(2025, 2, 3),
            actions=(
                ActionSnap(
                    acted_on=date(2025, 2, 3),
                    chamber_id="nv-lower",
                    description="Read first time.",
                    classification=("introduction",),
                ),
            ),
            sponsors=sponsor_snaps(
                _Chambers(JURISDICTIONS["nv"], {}), [("b", MOJIBAKE, True, None, None)]
            ),
        )

    def write(s: BillSnapshot) -> tuple[Any, int]:
        run_id = start_run(conn, s.source, s.jurisdiction_id, "live")
        raw = RawObject(
            RawRef(s.source, s.source_key),
            (
                RawPart(
                    name="body",
                    url=f"test://{s.source}/{s.source_key}",
                    fetched_at=datetime.now(UTC),
                    http_status=200,
                    media_type="application/json",
                    body=f"k305 {s.title}".encode(),
                ),
            ),
        )
        raw_id = store_raw(conn, store, run_id, raw)["body"]
        conn.commit()
        result = commit_snapshot(
            conn,
            s,
            run_id=run_id,
            run_kind="live",
            raw_object_id=raw_id,
            timezone="America/Los_Angeles",
        )
        return result, run_id

    first, _ = write(snap("Before"))
    # The row as it was stored before the repair: the mis-decoded name, no person.
    query(
        conn,
        "update core.bill_sponsors set name_raw = %s, person_id = null where bill_id = %s",
        MOJIBAKE,
        first.bill_id,
    )
    ((row_id,),) = query(
        conn, "select id::text from core.bill_sponsors where bill_id = %s", first.bill_id
    )
    result, run_id = write(snap("After"))
    rows = query(
        conn,
        "select s.id::text, p.ocd_person_id, s.removed_on from core.bill_sponsors s"
        " left join core.people p on p.id = s.person_id where s.bill_id = %s",
        result.bill_id,
    )
    assert rows == [(row_id, ONEILL, None)]  # the stored row, linked in place
    assert query(
        conn,
        "select count(*) from core.bill_events where run_id = %s and type = 'sponsor.changed'",
        run_id,
    ) == [(0,)]
