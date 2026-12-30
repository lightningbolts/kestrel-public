"""K-120 ALISON parsing, on responses recorded once from the real API (rule 14).

The fixtures (tests/fixtures/al_alison, README there) hold Alabama's whole 2026 First Special
Session, four 2026 Regular Session bills with their roll calls inside, the session list, the
committee meetings and agendas of May 2026, and one live change list, all recorded from
alaleg.gov on 2026-12-03 (K-400, decision 0459). Checked here: each recorded bill parses into
the expected snapshot (`expected-snapshots.json`), the history wording maps to Open Civic Data
classes, roll calls say Aye and Nay and their casts sum to the counts, sessions map to Open
States's identifiers, bills keep their identity across sessions, and an answer of an unknown
shape raises `ShapeChanged`.

Since K-432 (decision 0490) the session list, the meetings and the agendas come from the
Legislature's REST API, and the change list asks for no meetings; those tests read the REST
fixtures. The snapshots here are still made from the GraphQL `alBills` answers recorded on
2026-12-03, which held every field: `test_k432_al_rest_api.py` proves the REST path makes the
same ones.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.adapters.al_alison import rest
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import BillSnapshot

from fast.al_fake import (
    ALL_BILLS,
    FIXTURES,
    FakeAlison,
    recorded,
    recorded_json,
    rest_agendas,
    rest_meetings,
)

SS1 = p.AlSession(
    "2026SS1", "2026s1", "2026 First Special Session", "special",
    date(2026, 5, 1), date(2026, 6, 16), False, False,
)  # fmt: skip
RS = p.AlSession(
    "2026RS", "2026rs", "2026 Regular Session", "regular",
    date(2026, 1, 13), date(2026, 4, 9), True, True,
)  # fmt: skip
RS_BILLS = ["HB1", "HJR1", "HR1", "SB361"]
TODAY = date(2026, 11, 26)


def bills(session: p.AlSession, numbers: list[str]) -> list[BillSnapshot]:
    body = recorded("alBills", {"session": session.abbreviation, "bills": numbers})
    batch = p.parse_bills(body)
    return [
        p.bill_snapshot(
            session,
            batch.instruments[n],
            batch.histories.get(n, []),
            batch.agenda.get(n, []),
            {},
            TODAY,
        )
        for n in sorted(batch.instruments)
    ]


def view(snap: BillSnapshot) -> dict[str, Any]:
    """The parts of a snapshot the expected file pins down."""
    return {
        "source_key": snap.source_key,
        "session": snap.session_identifier,
        "identifier": snap.identifier,
        "origin": snap.origin_chamber_id,
        "title": snap.title,
        "classification": list(snap.classification),
        "introduced_on": str(snap.introduced_on),
        "effective_on": str(snap.effective_on) if snap.effective_on else None,
        "law": snap.session_law_cite,
        "simple_resolution": snap.simple_resolution,
        "session_ended": snap.session_ended,
        "sponsors": [s.name_raw for s in snap.sponsors],
        "versions": [v.source_version_key for v in snap.versions],
        "actions": [
            [str(a.acted_on), a.chamber_id, a.actor, a.description, list(a.classification)]
            for a in snap.actions
        ],
    }


def all_views() -> list[dict[str, Any]]:
    return [view(s) for s in bills(SS1, ALL_BILLS) + bills(RS, RS_BILLS)]


def test_each_recorded_bill_parses_into_its_expected_snapshot() -> None:
    expected = json.loads((FIXTURES / "expected-snapshots.json").read_text())
    assert all_views() == expected


def test_the_special_session_bills() -> None:
    by_id = {s.identifier: s for s in bills(SS1, ALL_BILLS)}
    assert sorted(by_id) == [
        "HB 1", "HJR 1", "HR 2", "HR 3", "SB 1", "SB 2", "SB 3", "SJR 2", "SR 1",
    ]  # fmt: skip
    hb1 = by_id["HB 1"]
    assert hb1.session_law_cite == "Act 2026-612" and hb1.session_ended
    assert [a.classification for a in hb1.actions if a.description == "Enacted"] == [
        ("became-law",)
    ]
    assert by_id["HR 2"].simple_resolution and not by_id["SJR 2"].simple_resolution
    assert by_id["SJR 2"].classification == ("resolution",)


def test_sb361_concurrence_amendments_and_law() -> None:
    sb361 = next(s for s in bills(RS, RS_BILLS) if s.identifier == "SB 361")
    classes = Counter(c for a in sb361.actions for c in a.classification)
    assert classes["concurrence"] == 1
    assert classes["amendment-introduction"] >= 10
    assert classes["amendment-passage"] >= 5
    assert classes["executive-receipt"] == 1 and classes["became-law"] == 1
    assert sb361.session_law_cite == "Act 2026-427"
    assert sb361.effective_on == date(2026, 10, 1)
    assert [v.source_version_key for v in sb361.versions] == ["int", "enr"]
    dates = [a.acted_on for a in sb361.actions]
    assert dates == sorted(dates), "actions run oldest first"
    referral = sb361.actions[0]
    assert referral.classification == ("introduction", "reading-1", "referral-committee")


def test_a_prefiled_bill_is_filed_first() -> None:
    hb1 = next(s for s in bills(RS, RS_BILLS) if s.identifier == "HB 1")
    first = hb1.actions[0]
    assert (first.acted_on, first.description, first.classification) == (
        date(2025, 6, 25),
        "Filed",
        ("filing",),
    )
    assert hb1.introduced_on == date(2026, 1, 13)


@pytest.mark.parametrize(
    ("matter", "kind", "amendment", "classes"),
    [
        ("Read for the first time and referred to the House Committee on Rules", "B", None,
         ("introduction", "reading-1", "referral-committee")),
        ("Reported Out of Committee House of Origin", "B", None, ("committee-passage",)),
        ("Read for the Second Time and placed on the Calendar", "B", None, ("reading-2",)),
        ("Motion to Read a Third Time and Pass - Adopted Roll Call 7", "B", None,
         ("reading-3", "passage")),
        ("Motion to Read a Third Time and Pass as Amended - Lost Roll Call 9", "B", None,
         ("reading-3", "failure")),
        ("Motion to Adopt - Adopted Roll Call 1279", "B", "QNUHL51-1", ("amendment-passage",)),
        ("Coleman motion to Adopt - Lost Roll Call 4", "B", "NRAR1TT-1", ("amendment-failure",)),
        ("Pringle motion to Adopt - Adopted Voice Vote", "R", None, ("passage",)),
        ("Lovvorn Motion to Suspend Rules and Concur In and Adopt - Adopted Voice Vote", "R",
         None, ("passage",)),
        ("Motion to Adopt - Adopted Roll Call 1", "B", None, ()),
        ("Faulkner 1st Amendment Offered", "B", "QNUHL51-1", ("amendment-introduction",)),
        ("Gudger motion to Concur In and Adopt House Amendment - Adopted Roll Call 1267", "B",
         None, ("concurrence",)),
        ("Delivered to Governor", "B", None, ("executive-receipt",)),
        ("Signed by Governor", "B", None, ("executive-signature",)),
        ("Pocket Vote", "B", None, ("executive-veto",)),
        ("Enacted", "B", None, ("became-law",)),
        ("Indefinitely Postponed", "B", None, ("failure",)),
        ("Motion to Add Cosponsor - Adopted Roll Call 226", "B", None, ()),
    ],
)  # fmt: skip
def test_history_wording(
    matter: str, kind: str, amendment: str | None, classes: tuple[str, ...]
) -> None:
    assert p.classify(matter, kind, amendment) == classes


def roll(session: str, body: str, number: int, bill: str) -> p.RollCall:
    numbers = ALL_BILLS if session == "2026SS1" else RS_BILLS
    found = p.stored_roll_call(
        recorded("alBills", {"session": session, "bills": numbers}), body, number, bill
    )
    assert found is not None
    return found


def every_roll_call() -> list[tuple[str, str, Any, p.RollCall | None]]:
    out = []
    for session, numbers in (("2026SS1", ALL_BILLS), ("2026RS", RS_BILLS)):
        batch = p.parse_bills(recorded("alBills", {"session": session, "bills": numbers}))
        for number, rows in batch.histories.items():
            out += [(session, number, r, p.roll_of(r)) for r in p.roll_call_rows(rows)]
    return out


def test_every_recorded_roll_call_sums_and_says_aye_and_nay() -> None:
    calls = every_roll_call()
    # The special session's 10 roll call rows (SB 1 lists Senate 4 twice), HB 1's four and
    # SB 361's eighteen.
    assert len(calls) == 32
    for session, number, row, r in calls:
        assert r is not None, (session, number, row["rollCallNbr"])
        by_position: Counter[str] = Counter(pos for _, pos in r.casts)
        assert {k: by_position.get(k, 0) for k in r.counts} == r.counts, row
        assert set(r.counts) == {"aye", "nay", "present", "not_voting"}
        assert len(r.casts) == sum(r.counts.values())
        if row["body"] == "Senate":
            assert len(r.casts) == 35
        elif number != "HB1" or session == "2026SS1":
            assert len(r.casts) == 105
        # The row's totals are the roll call's.
        assert (row["yeas"], row["nays"]) == (r.counts["aye"], r.counts["nay"])


def test_a_roll_call_matches_its_history_row() -> None:
    batch = p.parse_bills(recorded("alBills", {"session": "2026RS", "bills": RS_BILLS}))
    rows = {(r["body"], r["rollCallNbr"]): r for r in p.roll_call_rows(batch.histories["SB361"])}
    concur = p.vote_snap(
        "2026RS", rows[("Senate", 1267)], roll("2026RS", "Senate", 1267, "SB361"), "B"
    )
    assert concur.motion_kind == "concurrence" and concur.result == "pass"
    assert concur.reported_counts == {"aye": 17, "nay": 1, "present": 0, "not_voting": 17}
    assert concur.source_key == "al-alison:2026RS:Senate:1267:SB361"
    assert concur.day_seq == 1267
    assert counts_match(concur) is True
    passage = p.vote_snap(
        "2026RS", rows[("House", 1280)], roll("2026RS", "House", 1280, "SB361"), "B"
    )
    assert (passage.motion_kind, passage.voted_on, passage.chamber_id) == (
        "passage",
        date(2026, 4, 8),
        "al-lower",
    )
    amendment = p.vote_snap(
        "2026RS", rows[("House", 1279)], roll("2026RS", "House", 1279, "SB361"), "B"
    )
    assert amendment.motion_kind == "amendment"
    # The House's roll call 1267 is another vote than the Senate's 1267.
    assert rows[("House", 1267)]["yeas"] == 81


def test_a_roll_call_that_disagrees_with_its_history_row_is_refused() -> None:
    batch = p.parse_bills(recorded("alBills", {"session": "2026RS", "bills": RS_BILLS}))
    row = next(r for r in p.roll_call_rows(batch.histories["SB361"]) if r["rollCallNbr"] == 857)
    with pytest.raises(ValueError, match="history says 29-1"):
        p.vote_snap("2026RS", {**row, "yeas": 29}, roll("2026RS", "Senate", 857, "SB361"), "B")


def test_vote_codes() -> None:
    r = roll("2026SS1", "House", 3, "SB1")
    assert Counter(pos for _, pos in r.casts) == {"aye": 75, "nay": 29, "not_voting": 1}
    assert p.POSITIONS == {"Y": "aye", "N": "nay", "A": "present", "P": "not_voting"}
    # A voice vote names no roll call.
    batch = p.parse_bills(recorded("alBills", {"session": "2026SS1", "bills": ALL_BILLS}))
    voice = [r for rows in batch.histories.values() for r in rows if "Voice Vote" in r["matter"]]
    assert voice and not p.roll_call_rows(voice)


# --- sessions ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("abbreviation", "name", "identifier"),
    [
        ("2026RS", "2026 Regular Session", "2026rs"),
        ("2026SS1", "2026 First Special Session", "2026s1"),
        ("2023SS", "2023 First Special Session", "2023s1"),
        ("2023SS2", "2023 Second Special Session", "2023s2"),
        ("2021SS", "Second Special Session 2021", "2021s2"),
        ("20014S", "Fourth Special Session 2001", "2001s4"),
        ("1997FS", "Special Session 1997", "1997s1"),
        ("2027OS", "2027 Organizational Session", None),
        ("2026OS", "**Orgs Test**", None),
        ("2026OS2", "Orgtest", None),
    ],
)
def test_session_identifiers(abbreviation: str, name: str, identifier: str | None) -> None:
    assert p.core_identifier(abbreviation, name) == identifier


def test_the_sessions_watched() -> None:
    sessions = rest.parse_sessions(recorded("GET", {"path": "sessions"}), TODAY)
    ids = [s.identifier for s in sessions]
    assert len(ids) == len(set(ids)), "two ALISON sessions map to one core session"
    ss1 = next(s for s in sessions if s.abbreviation == "2026SS1")
    assert (ss1.start, ss1.end) == (date(2026, 5, 1), date(2026, 6, 16))  # Central days
    # The site flags 2026RS current. REST has no prefile flag: the 2027 Regular Session, not
    # ended and still ahead, is the one taking prefiled bills (decision 0490).
    assert [s.abbreviation for s in p.watched(sessions, TODAY)] == ["2026RS", "2027RS"]
    # The site's test sessions are never read (decision 0459).
    assert not {"2026OS", "2026OS2"} & {s.abbreviation for s in sessions}
    assert [s.abbreviation for s in p.watched(sessions, date(2027, 2, 2))] == ["2026RS", "2027RS"]


def test_bill_identity_across_sessions() -> None:
    regular = next(s for s in bills(RS, RS_BILLS) if s.identifier == "HB 1")
    special = next(s for s in bills(SS1, ALL_BILLS) if s.identifier == "HB 1")
    assert (regular.session_identifier, special.session_identifier) == ("2026rs", "2026s1")
    assert regular.source_key != special.source_key
    assert (regular.bill_type, regular.base_number) == ("HB", 1)


# --- the change list and agendas ----------------------------------------------------------------


# The change list asks for no meetings since K-432 (decision 0490): they come from REST.
CHANGES = {"session": "2026SS1", "since": "2026-05-11", "afterId": "34395402", "limit": 1000}


def test_the_recorded_change_list() -> None:
    found = p.parse_changes(recorded("alChanges", CHANGES), 1000)
    histories = found.histories("2026SS1", "2026-05-11")
    assert [(r["instrumentNbr"], r["matter"]) for r in histories] == [("SB1", "Enacted")]
    assert found.new_bills == [("34398283", "HR3")]
    # The test server filters the recorded session the way ALISON did.
    fake = json.loads(FakeAlison(date(2026, 12, 3)).answer("alChanges", CHANGES))["data"]
    real = recorded_json("alChanges", CHANGES)["data"]
    assert fake["changed"] == real["changed"] and fake["newBills"] == real["newBills"]


def test_agendas_and_hearings() -> None:
    listed = rest.parse_meetings(json.dumps(rest_meetings()).encode(), date(2026, 5, 4))
    meetings = {m.id: m for m in listed.meetings}
    assert sorted(meetings) == ["2416", "2417", "2418", "2419", "2420"]  # each one's linxId
    assert meetings["2416"].site_id == "2868"
    assert listed.custom == 1  # the meeting made on the site, with no linxId, is not read
    items = rest.parse_agendas(json.dumps(rest_agendas()).encode(), meetings)
    assert [(a.meeting_id, a.bill) for a in items] == [
        ("2416", "SB1"), ("2417", "HB1"), ("2418", "SJR2"), ("2419", "HB1"), ("2420", "SB1"),
    ]  # fmt: skip
    agenda = p.agenda_by_bill(items, "2026SS1")
    (h1, h2) = p.hearings(agenda["SB1"], meetings)
    assert h1.source_key == "al-alison/meeting/2416" and h1.chamber_id == "al-upper"
    assert h1.committee_name == "Fiscal Responsibility and Economic Development"
    assert h1.starts_at == datetime(2026, 5, 5, 14, 0, tzinfo=UTC)
    assert h2.chamber_id == "al-lower"


# --- unknown shapes -------------------------------------------------------------------------------


def _body(doc: Any) -> bytes:
    return json.dumps(doc).encode()


def test_unknown_shapes_stop_the_parser() -> None:
    good = recorded_json("alChanges", CHANGES)
    with pytest.raises(p.ShapeChanged, match="GraphQL errors"):
        p.parse_changes(_body({"errors": [{"message": "Cannot query field"}], "data": None}))
    with pytest.raises(p.ShapeChanged, match="not a list of rows"):
        p.parse_changes(_body({"data": {**good["data"], "changed": None}}))
    cut = json.loads(json.dumps(good))
    cut["data"]["newBills"]["count"] = 2
    with pytest.raises(p.ShapeChanged, match="gave 1 of 2 rows"):
        p.parse_changes(_body(cut))
    gone = json.loads(json.dumps(good))
    del gone["data"]["changed"]["data"][0]["history"][0]["calendarDate"]
    with pytest.raises(p.ShapeChanged, match="`calendarDate` is missing"):
        p.parse_changes(_body(gone))
    typed = json.loads(json.dumps(good))
    typed["data"]["newBills"]["data"][0]["id"] = 34398283
    with pytest.raises(p.ShapeChanged, match="`id` is int"):
        p.parse_changes(_body(typed))
    bills = recorded_json("alBillParts", {"session": "2026SS1", "bills": ALL_BILLS})
    coded = json.loads(json.dumps(bills))
    hb1 = next(i for i in coded["data"]["instruments"]["data"] if i["instrumentNbr"] == "HB1")
    row = next(r for r in hb1["history"] if r["rollCallNbr"] == 2)
    row["voteSummary"]["votes"][0]["vote"] = "X"
    with pytest.raises(p.ShapeChanged, match="unknown vote code"):
        p.parse_bills(_body(coded))
    # The roll call responses stored before the move are still read (the recount, K-361).
    with pytest.raises(p.ShapeChanged, match="unknown vote code"):
        p.parse_roll_call(_body({"data": {"rollCallVotes": {
            "yeas": 1, "nays": 0, "abstains": 0, "passes": 0,
            "votes": [{"memberName": "Smith", "vote": "X"}]}}}))  # fmt: skip
    with pytest.raises(p.ShapeChanged, match="unknown Alabama bill number"):
        p.bill_number("HCR1")
    assert p.parse_roll_call(_body({"data": {"rollCallVotes": None}})) is None


def test_a_confirmation_is_not_a_bill() -> None:
    """SCF13 is a Senate confirmation of an appointee (type CF), recorded from the 2026 Regular
    Session (K-199, decision 0285). It is not a bill; a bad bill number still stops the parser."""
    path = "instruments/2026RS/SCF13"
    scf = rest.parse_instrument(recorded("GET", {"path": path}), "2026RS", "SCF13")
    assert scf["instrumentType"] == "CF" and not p.is_bill(scf)
    listed = rest.parse_instruments(recorded("GET", {"path": "instruments/2026SS1"}), "2026SS1")
    assert sorted(listed) == ALL_BILLS and all(p.is_bill(i) for i in listed.values())
    with pytest.raises(p.ShapeChanged, match="unknown Alabama bill number 'HBX1'"):
        p.bill_number("HBX1")


def test_the_request_is_the_same_bytes_each_time() -> None:
    a = q.request_body("alBillParts", {"session": "2026SS1", "bills": ["HB1"]})
    b = q.request_body("alBillParts", {"bills": ["HB1"], "session": "2026SS1"})
    assert a == b
    assert json.loads(a)["query"] == q.QUERIES["alBillParts"]
    assert all("mutation" not in text for text in q.QUERIES.values())
