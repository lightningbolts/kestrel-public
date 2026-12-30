"""K-114 Ohio SOLAR API parser on recorded fixtures (rule 14), and the shared day-bill helper
(decision 0151). No database, no network."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest
from kestrel_ingest.adapters.oh_solar.parse import (
    ShapeChanged,
    agenda_meetings,
    calendar_docs,
    calendar_numbers,
    ga_dates,
    ga_of,
    general_assembly,
    listing_revnos,
    member_names,
    named_numbers,
    parse_bill,
    session_identifier,
    session_name,
)
from kestrel_ingest.fast.agenda import DayBills
from kestrel_ingest.openstates.identifiers import openstates_bill_key
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import BillSnapshot

from fast.oh_solar_kit import BILLS, DAY, GA, fixture, rows

NAMES = member_names(fixture("legislators.json"))


def bill(number: str, **parts: bytes) -> BillSnapshot:
    raw = RawObject(
        RawRef("oh-solar", f"{GA}/{number}", {"number": number}),
        tuple(
            RawPart(p, f"https://x/{p}", datetime.now(UTC), 200, "application/json", body)
            for p, body in (
                (p, parts.get(p, fixture(f"{number}-{p}.json")))
                for p in ("versions", "actions", "meetings")
            )
        ),
    )
    return parse_bill(
        raw, ga=GA, names=NAMES, today=date(2026, 11, 26), session_end=date(2026, 12, 31)
    )


# --- names in calendars and agendas ---------------------------------------------------------


def test_bill_names_in_calendar_and_agenda_text() -> None:
    text = (
        "Am. Sub. H. B. No. 96 – Representative Stewart\nS. C. R. No. 11, H. J. R. No. 2,"
        " H. R. No. 349, Sub. S. B. No. 321, and Am. H.\nB. No. 463; again H. B. No. 96."
        " John Weimer - State Board of Emergency Medical, Fire, and Transportation Services"
    )
    assert named_numbers(text) == ["hb96", "scr11", "hjr2", "hr349", "sb321", "hb463"]


def test_the_days_floor_calendars() -> None:
    house = calendar_numbers(fixture("house_calendar_11182026_02.pdf"))
    assert len(house) == 34 and "hb405" in house and "hcr44" in house
    senate = calendar_numbers(fixture("senate_calendar_11182026_01.pdf"))
    rules = calendar_numbers(fixture("rules_calendar_11182026_01.pdf"))
    assert sorted(senate) == sorted(rules) and "sr69" in senate and len(senate) == 15
    docs = calendar_docs(fixture("calendars-senate.json"), DAY)
    assert [d.rsplit("/", 2)[-2] for d, _ in docs] == [
        "senate_calendar_11182026_01",
        "rules_calendar_11182026_01",
    ]
    assert calendar_docs(fixture("calendars-house.json"), date(2026, 11, 26)) == []


def test_the_days_committee_agendas() -> None:
    house = agenda_meetings(fixture("meetings-house-2026-11-18.json"), DAY)
    assert len(house) == 11  # the 23 later meetings in the list are for other days
    assert ("cmte_h_agriculture_1_2026-11-18-1130_1528", "1368540", ["hb992", "sb120"]) in house
    # A cancelled meeting's agenda is not polled.
    meetings = rows("meetings-senate-2026-11-18.json")
    meetings[0] = {**meetings[0], "meeting_date": DAY.isoformat(), "canceled": True}
    senate = agenda_meetings(json.dumps(meetings).encode(), DAY)
    assert meetings[0]["meeting_id"] not in [m for m, _, _ in senate]


def test_the_general_assembly_and_its_session() -> None:
    listing = rows("assemblies.json")
    assert ga_of(listing, date(2026, 11, 18)) == GA
    # Before the 137th is listed, the newest started one stays.
    assert ga_of(listing, date(2027, 1, 2)) == GA
    assert ga_dates(listing, GA) == (date(2025, 1, 6), date(2026, 12, 31))
    assert session_identifier(GA) == "136"
    assert session_name(GA, date(2025, 1, 6), date(2026, 12, 31)) == (
        "136th General Assembly (2025-2026)"
    )
    with pytest.raises(ValueError):
        session_identifier("general_assembly_135_special_1")


def test_the_general_assembly_follows_the_biennium() -> None:
    """A date picks the assembly, so a new year needs no code change (decision 0678)."""
    assert general_assembly(date(2025, 12, 31)) == 136
    assert general_assembly(date(2026, 1, 1)) == 136
    assert general_assembly(date(2026, 12, 31)) == 136
    assert general_assembly(date(2027, 1, 1)) == 137


def test_the_legislation_list() -> None:
    revnos = listing_revnos(fixture("legislation.json"))
    assert len(revnos) == 2688
    assert revnos["sb120"] == 1218823 and revnos["hb1043"] > 0
    assert len(NAMES) == 142 and NAMES["rep_king_angela_1"] == "Angela N. King"


# --- one bill --------------------------------------------------------------------------------


def test_every_recorded_bill_parses_and_its_roll_calls_add_up() -> None:
    for number in BILLS:
        snap = bill(number)
        assert snap.session_identifier == "136" and snap.source_key == f"{GA}/{number}"
        for vote in snap.votes:
            assert counts_match(vote) is True, (number, vote.source_key)
            # Every member id is a known legislator's name, never the raw id.
            assert all(c.name_raw != c.source_member_id for c in vote.casts), number


def test_bill_identity_matches_open_states() -> None:
    """Rule 6: SOLAR's 'sb120' and Open States' 'SB 120' in session '136' are one bill."""
    for number, os_id in (
        ("sb120", "SB 120"),
        ("hcr21", "HCR 21"),
        ("hjr2", "HJR 2"),
        ("hr1", "HR 1"),
    ):
        snap = bill(number)
        key, _ = openstates_bill_key(
            snap.jurisdiction_id, "oh", "136", snap.origin_chamber_id, os_id
        )
        assert (key.bill_type, key.base_number, key.chamber_id) == (
            snap.bill_type,
            snap.base_number,
            snap.origin_chamber_id,
        )
        assert snap.identifier == os_id


def test_sb120_committee_votes_versions_and_hearings() -> None:
    snap = bill("sb120")
    assert snap.identifier == "SB 120" and snap.origin_chamber_id == "oh-upper"
    assert snap.title == "Establish the Urban Farmer Youth Initiative Pilot Program"
    assert snap.description is not None and snap.description.startswith("To amend sections 3781.06")
    assert [v.source_version_key for v in snap.versions] == [
        "sb120/00_IN",
        "sb120/01_RS",
        "sb120/02_PS",
        "sb120/03_RH",
    ]
    assert snap.versions[-1].version_label == "As Reported by the House Agriculture Committee"
    assert snap.versions[-1].url.endswith("/legislation/sb120/03_RH/pdf/")
    assert [
        (a.acted_on.isoformat(), a.chamber_id, a.description, a.classification)
        for a in snap.actions
    ] == [
        ("2025-02-25", "oh-upper", "Introduced", ("introduction",)),
        ("2025-02-26", "oh-upper", "Refer to Committee: Finance", ("referral-committee",)),
        ("2026-05-20", "oh-upper", "Reported - Amended", ("committee-passage",)),
        ("2026-06-03", "oh-upper", "Passed", ("passage",)),
        ("2026-06-04", "oh-lower", "Introduced", ("introduction",)),
        ("2026-06-09", "oh-lower", "Refer to Committee: Agriculture", ("referral-committee",)),
        # 7:03 PM Eastern on November 24 is November 25 in UTC: the Ohio date is kept (rule 7).
        (
            "2026-11-24",
            "oh-lower",
            "Reported - Re-referred to Rules and Reference",
            ("referral-committee",),
        ),
    ]
    report = snap.votes[-1]
    assert report.motion_kind == "committee" and report.threshold == "majority_committee"
    assert report.committee_source_key == "oh-solar/cmte_h_agriculture_1"
    assert report.reported_counts == {"aye": 13, "nay": 0} and report.result == "pass"
    assert report.voted_on == date(2026, 11, 24)
    passage = [v for v in snap.votes if v.motion_kind == "passage"]
    assert len(passage) == 1 and passage[0].chamber_id == "oh-upper"
    assert passage[0].reported_counts == {"aye": 31, "nay": 0}
    assert {c.source_key for c in snap.committees} == {
        "oh-solar/cmte_h_agriculture_1",
        "oh-solar/cmte_s_finance_1",
    }
    cancelled = [h for h in snap.hearings if h.status == "cancelled"]
    assert [h.starts_at.isoformat() for h in cancelled] == ["2026-01-27T14:00:00-05:00"]
    assert snap.sponsors[0].kind == "primary" and snap.sponsors[0].chamber_id == "oh-upper"


def test_hb96_enactment_line_item_veto_and_overrides() -> None:
    snap = bill("hb96")
    classes = [a.classification for a in snap.actions]
    assert ("executive-veto-line-item",) in classes
    assert classes.count(("veto-override-passage",)) == 2
    signed = [a for a in snap.actions if a.actor == "executive"]
    assert [(a.acted_on, a.description, a.chamber_id) for a in signed] == [
        (date(2025, 6, 30), "Signed by the Governor", None)
    ]
    overrides = [v for v in snap.votes if v.motion_kind == "override"]
    assert [v.reported_counts for v in overrides] == [
        {"aye": 61, "nay": 28},
        {"aye": 21, "nay": 11},
    ]
    assert all(v.threshold == "three_fifths_elected" for v in overrides)
    refused = [v for v in snap.votes if v.motion == "Refused to concur in Senate amendments"]
    assert refused[0].result == "fail" and refused[0].reported_counts == {"aye": 1, "nay": 85}
    assert snap.effective_on == date(2025, 6, 30)


def test_resolutions() -> None:
    hr1 = bill("hr1")
    assert hr1.simple_resolution and hr1.classification == ("resolution",)
    assert hr1.actions[0].classification == ("introduction", "passage")
    hcr = bill("hcr21")
    assert not hcr.simple_resolution and hcr.classification == ("concurrent resolution",)
    assert bill("hjr2").classification == ("joint resolution",)


def test_a_changed_payload_shape_stops_the_parse() -> None:
    actions = rows("sb120-actions.json")
    del actions[0]["occurred"]
    with pytest.raises(ShapeChanged, match="occurred"):
        bill("sb120", actions=json.dumps(actions).encode())
    with pytest.raises(ShapeChanged):
        bill("sb120", versions=b'{"detail": "Not found."}')


# --- the shared day-bill helper ----------------------------------------------------------------


def test_day_bills_reads_a_document_only_when_it_changes() -> None:
    reads: list[str] = []

    def reader(key: str, bills: list[str]):  # type: ignore[no-untyped-def]
        def read() -> list[str]:
            reads.append(key)
            return bills

        return read

    day = DayBills(None, DAY)
    day.doc("calendar:a", "1", reader("a", ["hb405", "sb1"]))
    day.doc("meeting:b", "7", reader("b", ["sb120"]))
    assert day.bills() == {"hb405", "sb1", "sb120"} and day.read == 2
    cached = day.value()

    again = DayBills(cached, DAY)
    again.doc("calendar:a", "1", reader("a", ["never read"]))
    again.doc("meeting:b", "8", reader("b", ["sb120", "hb992"]))  # a revised agenda
    assert again.bills() == {"hb405", "sb1", "sb120", "hb992"} and reads == ["a", "b", "b"]
    # A document not seen today drops out; the next day starts empty.
    assert set(again.value()["docs"]) == {"calendar:a", "meeting:b"}
    tomorrow = DayBills(again.value(), date(2026, 11, 19))
    assert tomorrow.bills() == set()


def test_day_bills_keeps_a_document_that_fails_to_read() -> None:
    day = DayBills(None, DAY)
    day.doc("calendar:a", "1", lambda: ["hb405"])

    def broken() -> list[str]:
        raise OSError("timed out")

    later = DayBills(day.value(), DAY)
    later.doc("calendar:a", "2", broken)
    later.doc("calendar:new", "1", broken)
    assert later.bills() == {"hb405"}
    assert [e["ref"] for e in later.errors] == ["calendar:a", "calendar:new"]
