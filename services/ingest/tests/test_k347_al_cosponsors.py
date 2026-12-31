"""K-347 Alabama cosponsors from ALISON (decision 0418; K-400, decision 0459).

Fixtures, recorded once from alaleg.gov on 2026-12-03 (rule 14; tests/fixtures/al_alison/
README.md): the 2026 Regular Session's HB 1 (`alBills`), with its prime sponsor and cosponsors
inside, each with its ALISON member id, full name and chamber, and its four roll calls. HB 1's
prime sponsor is Barbara Boyd (member 100513, no longer active), printed "Boyd (B)" on the new
site and "Boyd" on the old one; its 14 cosponsors come in family-name order, from Prince
Chestnut (100549) to Pebblin W. Warren (100564).

The database story: HB 1 is stored as the adapter stored it before K-347, with its prime
sponsor only, printed "Boyd". `--backfill 2026RS` reads the session again as a backfill: the
cosponsors are written, matched to the seeded people, with no events, and the prime sponsor's
row stays as it was. The next live run finds nothing to write. No test calls the live source.
"""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from fast.al_fake import brief, parts_of, recorded, recorded_json
from fast.kit import Unrecorded, count, run_events, run_kind
from kestrel_ingest.adapters.al_alison import live, rest
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

SESSION = "2026RS"
# The recorded Regular Session bills; HB 1 is the one these tests read.
RS_BILLS = {"session": SESSION, "bills": ["HB1", "HJR1", "HR1", "SB361"]}
COSPONSOR_IDS = [
    "100549",
    "100552",
    "202327",
    "100566",
    "100565",
    "110693",
    "100539",
    "100550",
    "100581",
    "120242",
    "111050",
    "202321",
    "202326",
    "100564",
]
COSPONSORS = [
    "Prince Chestnut",
    "Chris England",
    "Phillip Ensler",
    "Berry Forte",
    "Jeremy Gray",
    "Kenyatté Hassell",
    "Rolanda Hollis",
    "Thomas Jackson",
    "Sam Jones",
    "Marilyn Lands",
    "Patrice McClammy",
    "Ontario Tillman",
    "Curtis Travis",
    "Pebblin W. Warren",
]


def hb1_doc() -> dict[str, Any]:
    """The recorded `alBills` answer, with HB 1 alone."""
    doc = recorded_json("alBills", RS_BILLS)
    rows = [i for i in doc["data"]["instruments"]["data"] if i["instrumentNbr"] == "HB1"]
    doc["data"]["instruments"] = {"data": rows, "count": 1}
    return doc


def hb1_body() -> bytes:
    return json.dumps(hb1_doc()).encode()


@pytest.fixture
def scratch() -> Iterator[str]:
    """A scratch database copied from the migrated one."""
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(scratch: str) -> Iterator[Any]:
    """The scratch database, as the normalizer."""
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Any) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def session() -> p.AlSession:
    # The session list comes from the REST API since K-432 (decision 0490).
    found = rest.parse_sessions(recorded("GET", {"path": "sessions"}), date(2026, 12, 1))
    return next(s for s in found if s.abbreviation == SESSION)


def hb1_snapshot(body: bytes | None = None, stored_primary: str | None = None) -> Any:
    batch = p.parse_bills(body or hb1_body())
    instrument = batch.instruments["HB1"]
    return p.bill_snapshot(
        session(),
        instrument,
        batch.histories["HB1"],
        [],
        {},
        datetime(2026, 12, 1).date(),
        stored_primary,
    )


# --- the parser, no database ---------------------------------------------------------------------


def test_the_recorded_bill_names_its_sponsor_and_cosponsors_by_member_id() -> None:
    batch = p.parse_bills(hb1_body())
    primary, cosponsors = p.sponsor_ids(batch.instruments["HB1"])
    assert primary == "100513"
    assert cosponsors == COSPONSOR_IDS


def test_the_recorded_bill_names_every_member() -> None:
    instrument = p.parse_bills(hb1_body()).instruments["HB1"]
    assert instrument["sponsor"]["fullName"] == "Barbara Boyd"
    found = p.members_of(instrument)
    assert list(found) == COSPONSOR_IDS
    assert found["100564"] == p.Member("100564", "House", "Pebblin W. Warren")
    # A member no longer active has no chamber on the new site.
    assert found["202327"] == p.Member("202327", None, "Phillip Ensler")


def test_hb1_has_one_primary_and_its_cosponsors_in_source_order() -> None:
    # The name stored before the move, a printed form of the same member, is kept, so the
    # stored row stays as it is (decision 0459).
    snap = hb1_snapshot(stored_primary="Boyd")
    primary = snap.sponsors[0]
    assert (primary.name_raw, primary.kind, primary.ordinal) == ("Boyd", "primary", 0)
    assert primary.source_member_id == "100513" and primary.chamber_id == "al-lower"
    rest = snap.sponsors[1:]
    assert [s.name_raw for s in rest] == COSPONSORS
    assert {s.kind for s in rest} == {"cosponsor"}
    assert [s.ordinal for s in rest] == list(range(1, 15))
    assert [s.source_member_id for s in rest] == COSPONSOR_IDS
    assert {s.chamber_id for s in rest} == {"al-lower"}
    # A new bill takes the printed name the new site gives; a stored name of another member
    # does not stand in for it.
    assert hb1_snapshot().sponsors[0].name_raw == "Boyd (B)"
    assert hb1_snapshot(stored_primary="Smitherman").sponsors[0].name_raw == "Boyd (B)"


def test_a_member_with_no_name_is_counted_not_stored() -> None:
    doc = hb1_doc()
    hb1 = doc["data"]["instruments"]["data"][0]
    next(c for c in hb1["cosponsors"] if c["id"] == 202327)["fullName"] = None
    body = json.dumps(doc).encode()
    names = [s.name_raw for s in hb1_snapshot(body).sponsors]
    assert "Phillip Ensler" not in names and len(names) == 14
    instrument = p.parse_bills(body).instruments["HB1"]
    assert p.unknown_cosponsors(instrument) == ["202327"]


def test_a_bill_with_no_sponsor_has_no_sponsor_rows() -> None:
    """A bill the site names no member for (the old `sponsor` text was empty) writes none."""
    doc = hb1_doc()
    doc["data"]["instruments"]["data"][0].update(sponsor=None, cosponsors=[])
    batch = p.parse_bills(json.dumps(doc).encode())
    assert p.sponsor_ids(batch.instruments["HB1"]) == (None, [])
    assert hb1_snapshot(json.dumps(doc).encode()).sponsors == ()


def _with(**fields: Any) -> bytes:
    doc = hb1_doc()
    doc["data"]["instruments"]["data"][0].update(**fields)
    return json.dumps(doc).encode()


@pytest.mark.parametrize(
    "fields",
    [
        # A string where ALISON sends a number.
        {"sponsor": {"id": "100513", "fullName": "Barbara Boyd", "lastNameFirstInitial": "Boyd",
                     "body": "House"}},
        {"cosponsors": "100566,Forte"},
        {"cosponsors": [100566]},
        {"cosponsors": [{"id": 0, "fullName": "Nobody", "body": "House"}]},
    ],
)  # fmt: skip
def test_an_unknown_id_shape_stops_the_parser(fields: dict[str, Any]) -> None:
    with pytest.raises(p.ShapeChanged):
        p.parse_bills(_with(**fields))


def test_a_repeated_id_or_the_primary_among_the_cosponsors_is_listed_once() -> None:
    def member(i: int) -> dict[str, Any]:
        return {"id": i, "fullName": f"Member {i}", "body": "House"}

    cosponsors = [member(100566), member(100513), member(100566), member(100564)]
    batch = p.parse_bills(_with(cosponsors=cosponsors))
    assert p.sponsor_ids(batch.instruments["HB1"]) == ("100513", ["100566", "100564"])


# --- the runs, against a scratch database --------------------------------------------------------


class FakeRegular:
    """ALISON's 2026 Regular Session as a one-bill session: HB 1 as recorded. With `old`, the
    bill comes as the adapter stored it before K-347 and before the move: its prime sponsor
    printed "Boyd", and no cosponsors. Since K-432 the session list, the bill's own fields and
    the meetings come from the REST API (decision 0490); every session there but the current one
    is marked ended, so only 2026RS is watched, and no meeting lies ahead in December."""

    def __init__(self, *, old: bool = False) -> None:
        self.old = old
        self.operations: list[str] = []

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        assert headers == q.HEADERS
        doc = json.loads(body)
        operation, variables = doc["operationName"], doc["variables"]
        assert doc["query"] == q.QUERIES[operation], "the query text is not the module's"
        self.operations.append(operation)
        return Response(url, 200, "application/json", self.answer(operation, variables), None, None)

    def get(self, url: str) -> Response:
        path = url[len(rest.BASE) + 1 :]
        self.operations.append(f"GET /{path}")
        hb1 = json.loads(recorded("GET", {"path": "instruments/2026RS/HB1"}))
        if path == "sessions":
            doc = json.loads(recorded("GET", {"path": "sessions"}))
            for r in doc:
                r["ended"] = True
            out: Any = doc
        elif path in ("meetings", "agendas"):
            out = []
        elif path == f"instruments/{SESSION}":
            out = [hb1]
        elif path == f"instruments/{SESSION}/HB1":
            out = hb1
        else:
            raise Unrecorded(path)
        return Response(url, 200, "application/json", json.dumps(out).encode(), None, None)

    def close(self) -> None:
        pass

    def bills(self) -> dict[str, Any]:
        data: dict[str, Any] = copy.deepcopy(hb1_doc()["data"])
        if self.old:
            for i in data["instruments"]["data"]:
                i["sponsor"]["lastNameFirstInitial"] = "Boyd"
                i["cosponsors"] = []
        return data

    def answer(self, operation: str, v: dict[str, Any]) -> bytes:
        def page(rows: list[dict[str, Any]], offset: int = 0) -> dict[str, Any]:
            return {"data": rows[offset : offset + v["limit"]], "count": len(rows)}

        assert v.get("session", SESSION) == SESSION, v
        data = self.bills()
        instruments = data["instruments"]["data"]
        short = [{"id": i["id"], "instrumentNbr": i["instrumentNbr"]} for i in instruments]
        if operation == "alBillParts":
            assert v["bills"] == ["HB1"]
            parts = [parts_of(i) for i in instruments]
            out = {"instruments": {"data": parts, "count": len(parts)}}
            return json.dumps({"data": out}).encode()
        if operation == "alChanges":
            changed = [
                {
                    "id": i["id"],
                    "instrumentNbr": i["instrumentNbr"],
                    "history": [brief(r) for r in i["history"]],
                }
                for i in instruments
                if max(r["calendarDate"] for r in i["history"]) >= v["since"]
            ]
            new = [r for r in short if int(r["id"]) > int(v["afterId"])]
            out = {"changed": page(changed), "newBills": page(new)}
            return json.dumps({"data": out}).encode()
        raise Unrecorded(operation)


def central(day: int, hour: int) -> datetime:
    """A Central standard time instant in December 2026."""
    return datetime(2026, 12, day, hour, tzinfo=UTC) + timedelta(hours=6)


def seed_people(conn: Any) -> dict[str, str]:
    """The prime sponsor and the 14 cosponsors as House members of the 2026 session."""
    ensure_state(conn, "al")
    cur = conn.cursor()
    out: dict[str, str] = {}
    for full in ["Barbara Boyd", *COSPONSORS]:
        parts = full.split()
        cur.execute(
            "insert into core.people (full_name, given_name, family_name, sort_name)"
            " values (%s, %s, %s, %s) returning id::text",
            (full, parts[0], parts[-1], f"{parts[-1]}, {parts[0]}"),
        )
        pid = cur.fetchone()[0]
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, 'al-lower', 'Democratic', '2022-11-09')",
            (pid,),
        )
        out[full] = pid
    conn.commit()
    return out


def sponsor_rows(conn: Any) -> list[tuple[str, str, int, str | None, Any]]:
    cur = conn.cursor()
    cur.execute(
        "select s.name_raw, s.kind, s.ordinal, s.person_id::text, s.removed_on"
        " from core.bill_sponsors s join core.bills b on b.id = s.bill_id"
        " where b.jurisdiction_id = %s and b.bill_type = 'HB' and b.base_number = 1"
        " order by s.ordinal",
        (p.AL,),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def deliveries(scratch_db: str) -> int:
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(
        host=wa_db.HOST, database=scratch_db, user="kestrel", password="kestrel"
    )
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


def test_a_backfill_adds_the_cosponsors_silently_and_the_live_run_writes_nothing(
    conn: Any,
    store: LocalRawStore,
    scratch: str,
) -> None:
    people = seed_people(conn)
    # The session as stored before K-347: the first run's silent backfill, prime sponsor only.
    first = live.run_live(conn, FakeRegular(old=True), store, now=central(1, 9))
    assert first is not None and first.status == "succeeded", first and first.errors
    assert run_kind(conn, first.run_id) == "backfill"
    before = sponsor_rows(conn)
    assert before == [("Boyd", "primary", 0, people["Barbara Boyd"], None)]
    events_before = count(conn, "select count(*) from core.bill_events")

    # `--backfill 2026RS`, the same day: it starts though the run is not due.
    fake = FakeRegular()
    result = live.run_live(
        conn, fake, store, now=central(1, 9) + timedelta(minutes=2), reload=SESSION
    )
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events_before
    assert deliveries(scratch) == 0
    # The bill list and the bill's fields from REST, what REST lacks from GraphQL, then the
    # meetings ahead for its hearings: none in December, so no agenda is read.
    assert fake.operations == [f"GET /instruments/{SESSION}", "alBillParts", "GET /meetings"]
    rows = sponsor_rows(conn)
    assert rows[0] == before[0]  # the prime sponsor's row as it was
    assert [(r[0], r[1], r[2]) for r in rows[1:]] == [
        (name, "cosponsor", i) for i, name in enumerate(COSPONSORS, start=1)
    ]
    assert [r[3] for r in rows[1:]] == [people[name] for name in COSPONSORS]
    assert all(r[4] is None for r in rows)
    value = dict(load_cursor(conn, p.SOURCE, p.AL).value)
    conn.commit()
    assert value["reload"] == {}

    # The next live run over the same fixture: the day's sweep sees no change, and writes nothing.
    fake = FakeRegular()
    after = live.run_live(conn, fake, store, now=central(2, 12))
    assert after is not None and after.status == "succeeded", after and after.errors
    assert run_kind(conn, after.run_id) == "live"
    assert run_events(conn, after.run_id) == []
    assert "alBillParts" not in fake.operations
    assert sponsor_rows(conn) == rows

    # Read HB 1 again anyway: the bill is unchanged, with no event.
    value = dict(load_cursor(conn, p.SOURCE, p.AL).value)
    value["state"][SESSION]["retry"] = ["HB1"]
    value.pop("checked_at", None)
    save_cursor(conn, p.SOURCE, p.AL, Cursor(value))
    conn.commit()
    again = live.run_live(conn, FakeRegular(), store, now=central(2, 12) + timedelta(minutes=2))
    assert again is not None and again.status == "succeeded", again and again.errors
    assert again.counts["unchanged"] == 1 and again.counts["changed"] == 0
    assert run_events(conn, again.run_id) == []
    assert sponsor_rows(conn) == rows
    assert deliveries(scratch) == 0


def test_backfill_of_a_session_alison_does_not_list_is_logged(
    conn: Any, store: LocalRawStore
) -> None:
    live.run_live(conn, FakeRegular(old=True), store, now=central(1, 9))
    result = live.run_live(conn, FakeRegular(), store, now=central(1, 10), reload="2031RS")
    assert result is not None and result.status == "partial"
    assert result.errors == [{"ref": "2031RS", "error": "ALISON lists no such session"}]
    value = dict(load_cursor(conn, p.SOURCE, p.AL).value)
    conn.commit()
    assert value["reload"] == {}


def test_the_command_line_takes_one_session() -> None:
    assert live.main(["--backfill"]) == 2
    assert live.main(["--backfill", "2026RS", "extra"]) == 2
