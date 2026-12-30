"""K-316 (decision 0389): one bill per carried-over bill in Oklahoma, Hawaii, New Hampshire, and
Virginia, from Open States and from each state's fast adapter.

The Open States rows are built here in the shape of the 2026-11 `os` schema
(tests/fixtures/openstates/os_tables.sql); ids are made up. Each state files one bill in two
yearly Open States sessions, as production shows (Oklahoma HB 1816 in "2025" and "2026"). Texas
special sessions and Illinois's 103rd and 104th General Assemblies are different legislatures
and stay two bills.
"""

from __future__ import annotations

import gzip
import json
import os
import time
import uuid
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.hi_capitol.parse import parse_measure
from kestrel_ingest.adapters.nh_gencourt.parse import FILES, Dump, parse_dump
from kestrel_ingest.adapters.ok_okhouse.live import bill_session
from kestrel_ingest.adapters.ok_okhouse.parse import parse_roll_call
from kestrel_ingest.adapters.va_lis.parse import parse_bills_csv, parse_history, snapshot
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.numbering import (
    OsSession,
    key_session,
    numbering_session,
    year_key_session,
)

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k316_test"
FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)
NOW = "2026-11-01T00:00:00+00:00"


def _uuid(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "k316/" + "/".join(parts)))


class OsRows:
    """Rows for the `os` tables, built per state."""

    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def state(self, abbr: str, sessions: list[tuple[str, str, str, str, str]]) -> None:
        j = JURISDICTIONS[abbr]
        self.rows["opencivicdata_jurisdiction"].append(
            {
                "created_at": NOW,
                "updated_at": NOW,
                "extras": {},
                "id": j.id,
                "name": abbr.upper(),
                "url": "https://example.test",
                "classification": "government",
                "division_id": f"ocd-division/country:us/state:{abbr}",
                "latest_bill_update": NOW,
                "latest_people_update": NOW,
            }
        )
        for ident, name, cls, start, end in sessions:
            self.rows["opencivicdata_legislativesession"].append(
                {
                    "id": _uuid(abbr, "session", ident),
                    "identifier": ident,
                    "name": name,
                    "classification": cls,
                    "start_date": start,
                    "end_date": end,
                    "jurisdiction_id": j.id,
                    "active": False,
                }
            )
        for org, cls, parent in (
            ("legislature", "legislature", None),
            ("lower", "lower", "legislature"),
            ("upper", "upper", "legislature"),
        ):
            self.rows["opencivicdata_organization"].append(
                {
                    "created_at": NOW,
                    "updated_at": NOW,
                    "extras": {},
                    "id": f"ocd-organization/{_uuid(abbr, org)}",
                    "name": org.title(),
                    "classification": cls,
                    "jurisdiction_id": j.id,
                    "parent_id": f"ocd-organization/{_uuid(abbr, parent)}" if parent else None,
                    "links": [],
                    "sources": [],
                    "other_names": [],
                }
            )

    def bill(
        self,
        abbr: str,
        session: str,
        identifier: str,
        title: str,
        actions: list[tuple[str, str]],
        votes: list[tuple[str, str, int, int]] = (),  # type: ignore[assignment]
    ) -> str:
        chamber = "upper" if identifier.startswith("S") else "lower"
        org = f"ocd-organization/{_uuid(abbr, chamber)}"
        bill_id = f"ocd-bill/{_uuid(abbr, session, identifier)}"
        session_id = _uuid(abbr, "session", session)
        self.rows["opencivicdata_bill"].append(
            {
                "created_at": NOW,
                "updated_at": NOW,
                "extras": {},
                "id": bill_id,
                "identifier": identifier,
                "title": title,
                "classification": ["bill"],
                "subject": [],
                "from_organization_id": org,
                "legislative_session_id": session_id,
                "first_action_date": actions[0][0],
                "latest_action_date": actions[-1][0],
                "latest_action_description": actions[-1][1],
                "latest_passage_date": "",
                "citations": [],
            }
        )
        for n, (on, text) in enumerate(actions):
            self.rows["opencivicdata_billaction"].append(
                {
                    "id": _uuid(bill_id, "action", str(n)),
                    "description": text,
                    "date": on,
                    "classification": [],
                    "order": n,
                    "bill_id": bill_id,
                    "organization_id": org,
                }
            )
        for n, (on, motion, ayes, nays) in enumerate(votes):
            vote_id = f"ocd-vote/{_uuid(bill_id, 'vote', str(n))}"
            self.rows["opencivicdata_voteevent"].append(
                {
                    "created_at": NOW,
                    "updated_at": NOW,
                    "extras": {},
                    "id": vote_id,
                    "identifier": "",
                    "motion_text": motion,
                    "motion_classification": ["passage"],
                    "start_date": on,
                    "result": "pass",
                    "bill_id": bill_id,
                    "bill_action_id": None,
                    "legislative_session_id": session_id,
                    "organization_id": org,
                    "order": n,
                    "dedupe_key": None,
                }
            )
            for option, value in (("yes", ayes), ("no", nays)):
                self.rows["opencivicdata_votecount"].append(
                    {
                        "id": _uuid(vote_id, option),
                        "option": option,
                        "value": value,
                        "vote_event_id": vote_id,
                    }
                )
        return bill_id


HB_1816 = "An Act relating to public finance"
HB_1370 = "An Act relating to schools"
INTRO = ("2025-02-03", "First Reading")
REFER = ("2025-02-04", "Second Reading referred to Appropriations and Budget")
THIRD = ("2026-03-02", "Third Reading, Measure passed")
VOTE = ("2026-03-02", "THIRD READING", 70, 25)


def fixture_rows() -> dict[str, list[dict[str, Any]]]:
    os_rows = OsRows()
    os_rows.state(
        "ok",
        [
            ("2025", "2025 Regular Session", "primary", "2025-02-03", "2025-05-30"),
            ("2026", "2026 Regular Session", "primary", "2026-02-02", "2026-05-29"),
            ("2025S1", "2025 First Special Session", "special", "2025-06-10", "2025-06-12"),
        ],
    )
    # Open States lists HB 1816 under both years with the same history; the 2026 copy has more.
    os_rows.bill("ok", "2025", "HB 1816", HB_1816, [INTRO, REFER, THIRD], [VOTE])
    os_rows.bill("ok", "2026", "HB 1816", HB_1816, [INTRO, REFER, THIRD], [VOTE])
    os_rows.bill("ok", "2025", "HB 1370", HB_1370, [INTRO])
    os_rows.bill("ok", "2026", "HB 1370", HB_1370, [INTRO, ("2026-05-14", "Fourth Reading")])
    os_rows.bill("ok", "2026", "HB 3021", "A new 2026 bill", [("2026-02-02", "First Reading")])
    # A special session numbers its own bills.
    os_rows.bill("ok", "2025S1", "HB 1", "A special session bill", [("2025-06-10", "Read")])
    os_rows.state(
        "hi",
        [
            ("2025", "2025 Regular Session", "primary", "2025-01-15", "2025-05-02"),
            ("2026", "2026 Regular Session", "primary", "2026-01-21", "2026-05-08"),
        ],
    )
    hi_intro = ("2025-01-17", "Introduced and Pass First Reading.")
    os_rows.bill("hi", "2025", "HB 328", "RELATING TO SCHOOL MEALS.", [hi_intro])
    os_rows.bill("hi", "2026", "HB 328", "RELATING TO SCHOOL MEALS.", [hi_intro])
    # Hawaii numbers resolutions per year: HCR 4 of 2025 and HCR 4 of 2026 are two measures.
    os_rows.bill("hi", "2025", "HCR 4", "REQUESTING A STUDY.", [("2025-01-23", "Offered.")])
    os_rows.bill("hi", "2026", "HCR 4", "URGING THE GOVERNOR.", [("2026-01-23", "Offered.")])
    os_rows.state(
        "nh",
        [
            ("2025", "2025 Regular Session", "primary", "2025-01-01", "2025-12-31"),
            ("2026", "2026 Regular Session", "primary", "2026-01-01", "2026-12-31"),
        ],
    )
    nh = [("2025-01-08", "Introduced 01/08/2025 and referred to Health")]
    title = "allowing alternative treatment centers to operate for-profit."
    os_rows.bill("nh", "2025", "HB 54", title, nh)
    os_rows.bill("nh", "2026", "HB 54", title, [*nh, ("2026-01-07", "Retained Bill")])
    os_rows.state(
        "va",
        [
            ("2026", "2026 Regular Session", "primary", "2026-01-14", "2026-04-22"),
            ("2027", "2027 Regular Session", "primary", "2027-01-13", "2027-04-30"),
        ],
    )
    va = [("2026-01-09", "Prefiled and ordered printed")]
    os_rows.bill("va", "2026", "HB 68", "Firearms; carrying.", va)
    os_rows.bill("va", "2027", "HB 68", "Firearms; carrying.", [*va, ("2026-07-21", "Continued")])
    os_rows.state(
        "tx",
        [
            ("89", "89th Legislature", "primary", "2025-01-14", "2025-06-02"),
            ("891", "89th Legislature, 1st Called Session", "special", "2025-07-21", "2025-08-19"),
        ],
    )
    os_rows.bill("tx", "89", "HB 1", "General appropriations.", [("2025-01-14", "Filed")])
    os_rows.bill("tx", "891", "HB 1", "General appropriations.", [("2025-07-21", "Filed")])
    os_rows.state(
        "il",
        [
            ("103rd", "103rd Regular Session", "primary", "2023-01-11", "2025-01-07"),
            ("104th", "104th Regular Session", "primary", "2025-01-08", "2027-01-12"),
        ],
    )
    os_rows.bill("il", "103rd", "HB 1", "Approp-State Treasurer.", [("2023-01-12", "Filed")])
    os_rows.bill("il", "104th", "HB 1", "Approp-State Treasurer.", [("2025-01-09", "Filed")])
    return os_rows.rows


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


def query(sql: str, *params: Any) -> list[tuple[Any, ...]]:
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return [tuple(r) for r in cur.fetchall()]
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
        for table, records in fixture_rows().items():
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


@pytest.fixture(scope="module")
def loaded(db: None) -> dict[str, dict[str, Any]]:
    return {s: run_backfill(s) for s in ("ok", "hi", "nh", "va", "tx", "il")}


def bills(abbr: str, identifier: str) -> list[tuple[str, str]]:
    """(bill id, session identifier) of every stored bill with that identifier."""
    return [
        (str(r[0]), str(r[1]))
        for r in query(
            "select b.id, s.identifier from core.bills b join core.sessions s"
            " on s.id = b.session_id where b.jurisdiction_id = %s and b.identifier = %s"
            " order by s.identifier",
            JURISDICTIONS[abbr].id,
            identifier,
        )
    ]


def sessions(abbr: str) -> dict[str, tuple[str | None, bool, str]]:
    """identifier -> (parent identifier, bill_numbering, kind)."""
    return {
        str(r[0]): (r[1], bool(r[2]), str(r[3]))
        for r in query(
            "select s.identifier, p.identifier, s.bill_numbering, s.kind from core.sessions s"
            " left join core.sessions p on p.id = s.parent_id where s.jurisdiction_id = %s",
            JURISDICTIONS[abbr].id,
        )
    }


# --- the rule ----------------------------------------------------------------------------------


def _os(identifier: str, cls: str = "primary", name: str = "") -> OsSession:
    return OsSession(identifier, name or f"{identifier} Regular Session", cls, "", "")


@pytest.mark.parametrize(
    ("abbr", "identifier", "expected"),
    [
        ("ok", "2025", "2025-2026"),
        ("ok", "2026", "2025-2026"),
        ("hi", "2026", "2025-2026"),
        ("nh", "2025", "2025-2026"),
        ("va", "2024", "2024-2025"),
        ("va", "2025", "2024-2025"),
        ("va", "2026", "2026-2027"),
        ("va", "2027", "2026-2027"),
    ],
)
def test_each_year_maps_to_its_term(abbr: str, identifier: str, expected: str) -> None:
    n = numbering_session(abbr, _os(identifier))
    assert (n.identifier, n.kind) == (expected, "biennium")


def test_special_sessions_keep_their_own_numbering() -> None:
    assert numbering_session("ok", _os("2025S1", "special")).identifier == "2025S1"
    special = _os("2026S1", "primary", "2026 Special Session I")
    assert numbering_session("va", special).identifier == "2026S1"


def test_only_the_checked_types_share_the_term() -> None:
    assert key_session("hi", "2025-2026", "2026", "HB") == "2025-2026"
    assert key_session("hi", "2025-2026", "2026", "HCR") == "2026"
    assert year_key_session("hi", 2026, "SR") == "2026"
    assert year_key_session("nh", 2026, "CACR") == "2025-2026"
    assert year_key_session("va", 2027, "HJ") == "2026-2027"
    assert key_session("tx", "891", "891", "HB") == "891"  # no term rule


# --- Open States -------------------------------------------------------------------------------


def test_open_states_writes_one_bill_per_carried_over_bill(
    loaded: dict[str, dict[str, Any]],
) -> None:
    for abbr, identifier, term in (
        ("ok", "HB 1816", "2025-2026"),
        ("ok", "HB 1370", "2025-2026"),
        ("hi", "HB 328", "2025-2026"),
        ("nh", "HB 54", "2025-2026"),
        ("va", "HB 68", "2026-2027"),
    ):
        assert [s for _, s in bills(abbr, identifier)] == [term], (abbr, identifier)
        assert loaded[abbr]["status"] == "succeeded", loaded[abbr]
    assert [s for _, s in bills("ok", "HB 3021")] == ["2025-2026"]
    assert [s for _, s in bills("ok", "HB 1")] == ["2025S1"]


def test_the_years_are_children_of_the_term(loaded: dict[str, dict[str, Any]]) -> None:
    ok = sessions("ok")
    assert ok["2025-2026"] == (None, True, "biennium")
    # A year still numbers the types outside the term's (decision 0389).
    assert ok["2025"] == ("2025-2026", True, "regular")
    assert ok["2026"] == ("2025-2026", True, "regular")
    assert ok["2025S1"] == (None, True, "special")
    assert sessions("va")["2027"] == ("2026-2027", True, "regular")
    assert sessions("hi")["2026"][0] == "2025-2026"


def test_shared_history_and_roll_calls_are_kept_once(loaded: dict[str, dict[str, Any]]) -> None:
    ((bill_id, _),) = bills("ok", "HB 1816")
    (actions,) = query(
        "select count(*) from core.bill_actions where bill_id = %s and removed_at is null",
        bill_id,
    )
    (votes,) = query(
        "select count(*) from core.votes where bill_id = %s and removed_at is null", bill_id
    )
    assert (actions[0], votes[0]) == (3, 1)
    (ids,) = query("select count(*) from core.bill_source_ids where bill_id = %s", bill_id)
    assert ids[0] == 2  # both Open States copies point at the one bill


def test_hawaii_resolutions_stay_one_per_year(loaded: dict[str, dict[str, Any]]) -> None:
    assert [s for _, s in bills("hi", "HCR 4")] == ["2025", "2026"]


def test_other_legislatures_stay_two_bills(loaded: dict[str, dict[str, Any]]) -> None:
    assert [s for _, s in bills("tx", "HB 1")] == ["89", "891"]
    assert [s for _, s in bills("il", "HB 1")] == ["103rd", "104th"]


def test_a_second_load_changes_nothing(loaded: dict[str, dict[str, Any]]) -> None:
    again = run_backfill("ok")
    assert again["unchanged"] == again["bills"]
    assert [s for _, s in bills("ok", "HB 1816")] == ["2025-2026"]


# --- the fast adapters -------------------------------------------------------------------------


def test_the_oklahoma_roll_call_finds_the_open_states_bill(
    loaded: dict[str, dict[str, Any]],
) -> None:
    body = gzip.decompress((FIXTURES / "ok_okhouse" / "60LEG" / "OKH01968.TXT.gz").read_bytes())
    roll = parse_roll_call(body)
    assert (roll.measure, roll.voted_at.year) == ("HB1370", 2026)
    conn = connect("kestrel_normalizer")
    try:
        assert bill_session(conn, roll, "HB", 1370) == "2025-2026"
    finally:
        conn.close()
    assert bills("ok", "HB 1370")[0][1] == "2025-2026"


def test_the_hawaii_adapter_keys_bills_by_the_term() -> None:
    def page(name: str) -> bytes:
        return gzip.decompress((FIXTURES / "hi_capitol" / f"measure-{name}.html.gz").read_bytes())

    hb = parse_measure(page("HB328"), "HB", 328, 2026)
    hcr = parse_measure(page("HCR4"), "HCR", 4, 2026)
    assert (hb.session_identifier, hcr.session_identifier) == ("2025-2026", "2026")
    assert hb.source_key == "2026/HB 328"  # the adapter's own key is unchanged


def test_the_new_hampshire_adapter_keys_bills_by_the_term() -> None:
    files = {
        n: gzip.decompress((FIXTURES / "nh_gencourt" / f"{f}.gz").read_bytes())
        for n, f in FILES.items()
    }
    snaps = {s.identifier: s for s in parse_dump(Dump(files))}
    assert snaps["HB 54"].session_identifier == "2025-2026"
    assert snaps["HB 1000"].session_identifier == "2025-2026"


def test_the_virginia_adapter_keys_bills_by_the_term() -> None:
    root = FIXTURES / "va_lis"
    rows = parse_bills_csv(gzip.decompress((root / "bills-20271.csv.gz").read_bytes()))
    events = parse_history(200, gzip.decompress((root / "events-98700-20271.json.gz").read_bytes()))
    assert events is not None
    snap = snapshot("20271", rows["HB68"], events)
    assert (snap.identifier, snap.session_identifier) == ("HB 68", "2026-2027")
