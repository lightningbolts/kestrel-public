"""K-115 Georgia parser: bills, sessions, and roll calls from the recorded fixtures (rule 14).

The fixtures were recorded once from `www.legis.ga.gov/api` on 2026-11-28 (fast/ga_fake.py).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.ga_legis import api
from kestrel_ingest.adapters.ga_legis import parse as p
from kestrel_ingest.pipeline.commit import counts_match

from fast.ga_fake import recorded, recorded_json, vote_ids

NY = ZoneInfo("America/New_York")


def detail(lid: int) -> p.Detail:
    return p.parse_detail(recorded(f"detail-{lid}"))


def actions(lid: int) -> list[tuple[Any, ...]]:
    return [
        (a.acted_on, a.chamber_id, a.actor, a.description, a.classification, a.committee_ref)
        for a in detail(lid).snapshot.actions
    ]


# --- sessions --------------------------------------------------------------------------------


def test_sessions_map_to_open_states_identifiers() -> None:
    found = {s.id: s for s in p.parse_sessions(recorded("sessions"))}
    regular, special = found[1033], found[1034]
    assert (regular.library, regular.identifier, regular.kind, regular.current) == (
        "20252026",
        "2025_26",
        "biennium",
        True,
    )
    assert (special.library, special.identifier, special.kind, special.current) == (
        "2026EX",
        "2026_ss",
        "special",
        False,
    )
    assert p.session_identifier("2027EX2") is None  # a form not yet seen: not guessed


# --- bills (rule 6 identity, rule 7 dates) ----------------------------------------------------


def test_an_enacted_house_bill() -> None:
    snap = detail(69285).snapshot
    assert (snap.source, snap.source_key, snap.identifier) == ("ga-legis", "20252026/HB 5", "HB 5")
    assert (snap.jurisdiction_id, snap.session_identifier) == (p.GA, "2025_26")
    assert (snap.bill_type, snap.base_number, snap.origin_chamber_id) == ("HB", 5, p.LOWER)
    assert snap.title.startswith("Decatur County; board of commissioners")
    assert snap.description is not None and snap.description.startswith("A BILL to be entitled")
    assert snap.classification == ("bill",)
    assert snap.introduced_on == date(2025, 1, 13)
    assert snap.effective_on == date(2025, 5, 13)  # 'Effective Date' is a date, not an action
    assert snap.session_law_cite == "Act 132"
    assert snap.simple_resolution is False
    lower, upper = p.LOWER, p.UPPER
    assert actions(69285) == [
        (date(2025, 1, 13), lower, "chamber", "House Hopper", ("introduction",), None),
        (
            date(2025, 1, 14),
            lower,
            "chamber",
            "House First Readers",
            ("reading-1",),
            "Intragovernmental Coordination",
        ),
        (date(2025, 1, 15), lower, "chamber", "House Second Readers", ("reading-2",), None),
        (
            date(2025, 2, 5),
            lower,
            "chamber",
            "House Committee Favorably Reported",
            ("committee-passage-favorable",),
            None,
        ),
        (date(2025, 2, 5), lower, "chamber", "House Third Readers", ("reading-3",), None),
        (date(2025, 2, 5), lower, "chamber", "House Passed/Adopted", ("passage",), None),
        (
            date(2025, 2, 6),
            upper,
            "chamber",
            "Senate Read and Referred",
            ("referral-committee",),
            "State and Local Governmental Operations",
        ),
        (
            date(2025, 2, 12),
            upper,
            "chamber",
            "Senate Committee Favorably Reported",
            ("committee-passage-favorable",),
            None,
        ),
        (date(2025, 2, 12), upper, "chamber", "Senate Passed/Adopted", ("passage",), None),
        (
            date(2025, 4, 7),
            lower,
            "chamber",
            "House Sent to Governor",
            ("executive-receipt",),
            None,
        ),
        (
            date(2025, 5, 13),
            lower,
            "chamber",
            "House Date Signed by Governor",
            ("executive-signature",),
            None,
        ),
        (date(2025, 5, 13), None, "executive", "Act 132", ("became-law",), None),
    ]
    assert [(v.source_version_key, v.version_label, v.url) for v in snap.versions] == [
        ("229820", "Local Ad", "http://www.legis.ga.gov/Legislation/20252026/229820.pdf"),
        ("229747", "LC 47 3159/a", "http://www.legis.ga.gov/Legislation/20252026/229747.pdf"),
        ("232370", "HB 5/AP*", "http://www.legis.ga.gov/Legislation/20252026/232370.pdf"),
    ]
    assert [
        (s.name_raw, s.kind, s.ordinal, s.source_member_id, s.chamber_id) for s in snap.sponsors
    ] == [("Joe Campbell", "primary", 1, "4970", p.LOWER)]


def test_a_vetoed_bill() -> None:
    snap = detail(73462).snapshot
    assert snap.identifier == "HB 1409" and snap.session_law_cite is None
    tail = actions(73462)[-4:]
    assert tail == [
        (
            date(2026, 4, 2),
            p.LOWER,
            "chamber",
            "House Agreed Senate Amend or Sub",
            ("concurrence",),
            None,
        ),
        (
            date(2026, 4, 10),
            p.LOWER,
            "chamber",
            "House Sent to Governor",
            ("executive-receipt",),
            None,
        ),
        (
            date(2026, 5, 12),
            p.LOWER,
            "chamber",
            "House Date Vetoed by Governor",
            ("executive-veto",),
            None,
        ),
        (date(2026, 5, 12), None, "executive", "Veto V7", (), None),
    ]
    assert [s.kind for s in snap.sponsors] == ["primary"] + ["cosponsor"] * 6
    assert snap.versions[-1].version_label == "HB 1409/AP*"


def test_a_late_status_line_keeps_its_georgia_date() -> None:
    """'Veto V7' is stamped 23:59:59 local time; stored as the local date, never UTC's next day
    (rule 7)."""
    raw = recorded_json("detail-73462")
    assert raw["statusHistory"][0] == {"date": "2026-05-12T23:59:59", "name": "Veto V7"}
    assert detail(73462).snapshot.actions[-1].acted_on == date(2026, 5, 12)


def test_one_chamber_resolutions_are_simple() -> None:
    house, senate = detail(69262).snapshot, detail(69267).snapshot
    assert (house.identifier, house.classification, house.simple_resolution) == (
        "HR 1",
        ("resolution",),
        True,
    )
    assert (senate.identifier, senate.origin_chamber_id, senate.simple_resolution) == (
        "SR 1",
        p.UPPER,
        True,
    )
    assert [a.classification for a in senate.actions] == [("introduction",), ("passage",)]


def test_every_recorded_bill_parses() -> None:
    from fast.ga_fake import detail_ids

    found = {detail(i).snapshot.identifier for i in detail_ids()}
    assert found == {
        "HR 1", "SR 1", "HB 1", "HB 2", "HB 3", "HB 5", "SB 33", "HB 651",
        "SB 359", "SB 430", "SB 447", "HB 1409", "SB 609", "SB 618", "SB 625",
    }  # fmt: skip


def test_a_missing_field_is_a_shape_change() -> None:
    raw = recorded_json("detail-69285")
    del raw["statusHistory"]
    with pytest.raises(api.ShapeChanged, match="statusHistory"):
        p.parse_detail(json.dumps(raw).encode())
    page = recorded_json("search-0")
    del page["results"][0]["status"]
    with pytest.raises(api.ShapeChanged, match="status"):
        p.parse_search(json.dumps(page).encode())
    vote = recorded_json("vote-26581")
    vote["votes"][0]["memberVoted"] = 9
    with pytest.raises(api.ShapeChanged, match="memberVoted"):
        p.parse_vote_detail(json.dumps(vote).encode())


# --- search pages ----------------------------------------------------------------------------


def test_search_rows_and_the_empty_page() -> None:
    rows = p.parse_search(recorded("search-0"))
    assert len(rows) == 250
    first = rows[0]
    assert (first.legislation_id, first.status_on) == (69281, date(2025, 1, 15))
    assert len(first.marker) == 16
    assert p.parse_search(recorded("search-22")) == []  # the site's 204 past the last page
    edited = recorded_json("search-0")
    edited["results"][0]["status"] = "House Third Readers"
    assert p.parse_search(json.dumps(edited).encode())[0].marker != first.marker
    assert p.parse_search(json.dumps(edited).encode())[1].marker == rows[1].marker


# --- roll calls (rule 9) ---------------------------------------------------------------------


def test_vote_list_counts_and_times() -> None:
    house = {v.id: v for v in p.parse_vote_list(recorded("vote-list-House"))}
    assert len(house) == 880
    v = house[26581]
    assert v.caption == "Agree to Senate Substitute"
    assert v.voted_at == datetime(2026, 4, 3, 0, 53, tzinfo=NY)
    assert v.counts == {"aye": 155, "nay": 12, "not_voting": 11, "excused": 2}


def test_every_recorded_roll_call_sums_to_its_counts() -> None:
    listed = {
        v.id: v for n in ("House", "Senate") for v in p.parse_vote_list(recorded(f"vote-list-{n}"))
    }
    for vid in vote_ids():
        roll = p.parse_vote_detail(recorded(f"vote-{vid}"))
        assert roll.measures, vid
        for m in roll.measures:
            casts = [(n, pos, mid, None) for n, pos, mid in roll.casts]
            snap = p.vote_snap(listed[vid], p.LOWER, m.library, m, casts)
            assert counts_match(snap) is True, vid
            assert {c.position for c in snap.casts} <= {"aye", "nay", "not_voting", "excused"}


def test_a_local_calendar_is_one_roll_call_on_each_bill() -> None:
    roll = p.parse_vote_detail(recorded("vote-26547"))
    assert [(m.library, m.bill_type, m.number) for m in roll.measures] == [
        ("20252026", "SB", 609),
        ("20252026", "SB", 625),
        ("20252026", "SB", 618),
        ("20252026", "SB", 622),
    ]
    keys = {p.vote_key("20252026", 26547, m) for m in roll.measures}
    assert len(keys) == 4 and "ga-legis-votes:20252026:26547:SB609" in keys
    listed = {v.id: v for v in p.parse_vote_list(recorded("vote-list-House"))}[26547]
    snap = p.vote_snap(listed, p.LOWER, "20252026", roll.measures[0], [])
    assert (snap.voted_on, snap.motion_kind, snap.direction) == (date(2026, 4, 2), "passage", 1)


def test_a_special_session_measure_drops_its_suffix() -> None:
    """K-296: '2026EX' roll calls print 'SR 1EX'; the bill is SR 1 of the special session.
    Recorded 2026-11-30 into fixtures/ga_legis/special/."""
    for vid, want in ((26649, ("2026EX", "SR", 1)), (26653, ("2026EX", "HR", 2))):
        roll = p.parse_vote_detail(recorded(f"special/vote-{vid}"))
        assert [(m.library, m.bill_type, m.number) for m in roll.measures] == [want]
        assert roll.casts and {pos for _, pos, _ in roll.casts} <= set(p.VOTED.values())
        assert p.vote_key("2026EX", vid, roll.measures[0]) == (
            f"ga-legis-votes:2026EX:{vid}:{want[1]}{want[2]}"
        )
    # The suffix on a regular session's library is not a shape we know.
    vote = recorded_json("special/vote-26649")
    vote["legislation"][0]["library"] = "20252026"
    with pytest.raises(api.ShapeChanged, match="SR 1EX"):
        p.parse_vote_detail(json.dumps(vote).encode())


def test_cast_names_and_motions() -> None:
    assert p.cast_name("ADESANYA, 43RD") == ("ADESANYA", "43")
    assert p.cast_name("ALBERS, 56TH") == ("ALBERS", "56")
    assert p.cast_name("SPEAKER") == ("SPEAKER", None)
    assert p.motion_kind("Agree to Senate Substitute") == "concurrence"
    assert p.motion_kind("AGREE TO HOUSE SUBSTITUTE") == "concurrence"
    assert p.motion_kind("Local Calendar") == "passage"
    assert p.motion_kind("Passage") == "passage"
    roll = p.parse_vote_detail(recorded("vote-26581"))
    assert roll.casts[0] == ("ADESANYA, 43RD", "aye", "5025")
