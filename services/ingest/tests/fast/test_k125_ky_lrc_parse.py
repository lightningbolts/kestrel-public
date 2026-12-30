"""K-125 Kentucky Legislative Record parsers (decision 0238), on fixtures recorded once from
`apps.legislature.ky.gov/record/26rs/` (tests/fixtures/ky_lrc). No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ky_lrc.parse import (
    LOWER,
    UPPER,
    ShapeChanged,
    li_actions,
    listed_bills,
    parse_bill_page,
    parse_proceedings,
    parse_vote_history,
    session_code,
    snapshot,
)
from kestrel_ingest.pipeline.commit import counts_match

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ky_lrc"
BILLS = ("hb1", "hb311", "hb826", "hb869", "sb197", "sb261", "hr139", "hcr137")
WITH_VOTES = ("hb1", "hb311", "hb826", "hb869", "sb197", "sb261")


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def page(bill: str):  # type: ignore[no-untyped-def]
    return parse_bill_page(fixture(f"{bill}.html"), "26RS", f"{bill}.html")


def votes(bill: str):  # type: ignore[no-untyped-def]
    return parse_vote_history(fixture(f"{bill}-vote_history.pdf"), "26RS")


def test_session_code() -> None:
    assert session_code("2026RS") == "26RS"
    assert session_code("2024SS") == "24SS"
    with pytest.raises(ValueError):
        session_code("2025-2026")


def test_proceedings_pages() -> None:
    house = parse_proceedings(fixture("proceedings_House.html"))
    senate = parse_proceedings(fixture("proceedings_Senate.html"))
    assert house.chamber_id == LOWER and senate.chamber_id == UPPER
    assert house.updated == "11/16/2026 9:31 AM"
    assert (len(house.lines), len(house.pages)) == (163, 74)
    assert len(senate.pages) == 132
    first = house.lines[0]
    assert (first.heading, first.page) == ("Introduced", "hr139.html")
    passed = [x.page for x in house.lines if x.heading == "Passed"]
    assert "hb869.html" in passed or "hb869.html" in house.pages
    for bill in BILLS[1:]:
        assert f"{bill}.html" in house.pages


def test_the_digest_ignores_the_compile_stamp() -> None:
    body = fixture("proceedings_House.html")
    restamped = body.replace(b"11/16/2026 9:31 AM", b"11/17/2026 2:30 AM")
    a, b = parse_proceedings(body), parse_proceedings(restamped)
    assert a.digest == b.digest and a.updated != b.updated
    fewer = body.replace(b'<span><a href="hr141.html">141</a></span>', b"", 1)
    assert parse_proceedings(fewer).digest != a.digest


def test_bill_lists() -> None:
    assert len(listed_bills(fixture("house_bills.html"))) == 939
    house = listed_bills(fixture("house_bills.html"))
    assert house[:3] == ["hb1.html", "hb2.html", "hb3.html"]
    resolutions = listed_bills(fixture("senate_resolutions.html"))
    assert len(resolutions) == 303  # 264 SR, 24 SJR, 15 SCR
    assert {p.rstrip("0123456789.html") for p in resolutions} == {"sr", "sjr", "scr"}
    assert len(listed_bills(fixture("senate_bills.html"))) == 354
    assert len(listed_bills(fixture("house_resolutions.html"))) == 141


def test_hb1_snapshot() -> None:
    parsed = page("hb1")
    snap = snapshot(parsed, session_identifier="2026RS", code="26RS", votes=votes("hb1"))
    assert snap.source_key == "26RS/HB 1" and snap.identifier == "HB 1"
    assert (snap.bill_type, snap.base_number, snap.origin_chamber_id) == ("HB", 1, LOWER)
    assert (
        snap.title == "AN ACT implementing the federal education opportunity program in Kentucky."
    )
    assert snap.introduced_on == date(2026, 2, 19)
    assert snap.session_law_cite == "2026 Ky. Acts ch. 4"
    assert [s.name_raw for s in snap.sponsors[:2]] == ["K. Moser", "T. Roberts"]
    assert snap.sponsors[0].kind == "primary" and snap.sponsors[1].kind == "cosponsor"
    assert len(snap.sponsors) == 19
    assert "Taxation" in snap.subjects
    assert [v.source_version_key for v in snap.versions] == ["acts", "bill", "orig_bill"]
    assert len(snap.actions) == 45
    by_text = {(a.acted_on, a.description): a for a in snap.actions}
    passed = by_text[(date(2026, 2, 24), "3rd reading, passed 79-17 with Committee Substitute (1)")]
    assert passed.chamber_id == LOWER and set(passed.classification) == {"reading-3", "passage"}
    received = by_text[(date(2026, 2, 25), "received in Senate")]
    assert received.chamber_id == UPPER and received.classification == ("receipt",)
    # After "received in Senate", an action with no chamber mark is the Senate's.
    assert by_text[(date(2026, 2, 25), "1st reading")].chamber_id == UPPER
    assert by_text[(date(2026, 3, 13), "Vetoed")].actor == "executive"
    # The tally after "veto overridden" is the override, not a second passage.
    assert by_text[(date(2026, 3, 16), "passed 77-14-1")].classification == ()
    assert by_text[(date(2026, 3, 16), "veto overridden")].classification == (
        "veto-override-passage",
    )
    referral = by_text[(date(2026, 2, 19), "to Appropriations & Revenue (H)")]
    assert referral.committee_ref == "Appropriations & Revenue"
    assert by_text[(date(2026, 2, 19), "to Committee on Committees (H)")].committee_ref is None


def test_one_sponsor_and_resolutions() -> None:
    assert page("sb261").sponsors == ("R. Stivers",)
    hr = snapshot(page("hr139"), session_identifier="2026RS", code="26RS")
    assert hr.simple_resolution and hr.classification == ("resolution",)
    assert hr.actions[-1].description == "adopted by voice vote"
    assert hr.actions[-1].classification == ("passage",)
    hcr = snapshot(page("hcr137"), session_identifier="2026RS", code="26RS")
    assert not hcr.simple_resolution and hcr.classification == ("concurrent resolution",)


def test_li_text_nodes_are_separate_actions() -> None:
    # The Open States reading: li/text() | li/strong/text(), each stripped.
    assert li_actions("<strong>3rd reading, passed 79-17 </strong>") == [
        "3rd reading, passed 79-17"
    ]
    assert li_actions("received in House <strong>passed 33-5</strong>") == [
        "received in House",
        "passed 33-5",
    ]
    assert li_actions("Governor&#39;s veto <em>x</em>") == ["Governor's veto"]


def test_hb1_roll_calls() -> None:
    found = votes("hb1")
    assert [v.source_key for v in found] == [
        "26RS/H/RCS132",
        "26RS/H/RCS133",
        "26RS/H/RCS134",
        "26RS/S/RSN3863",
        "26RS/H/RCS255",
        "26RS/S/RSN3943",
    ]
    passage = found[2]
    assert passage.chamber_id == LOWER and passage.voted_on == date(2026, 2, 24)
    assert passage.voted_at is not None and passage.voted_at.hour == 15
    assert passage.motion == "Pass (HB 1)" and passage.motion_kind == "passage"
    assert passage.result == "pass" and passage.threshold == "majority_elected"
    assert passage.reported_counts == {"yea": 79, "nay": 17, "abstain": 1, "not voting": 3}
    names = {c.name_raw: c.position for c in passage.casts}
    assert names["Huff T"] == "aye" and names["Tackett Laferty"] == "nay"
    assert names["Banta"] == "present" and names["Chester-Burton"] == "not_voting"
    assert found[1].motion == "Suspend the Rules (HB 1 HFA 6)" and found[1].result == "fail"
    senate = found[3]
    assert senate.chamber_id == UPPER and len(senate.casts) == 38
    assert found[5].motion_kind == "override"


@pytest.mark.parametrize("bill", WITH_VOTES)
def test_vote_sums(bill: str) -> None:
    """AGENTS.md section 6: for every roll call, casts by position equal the reported counts."""
    found = votes(bill)
    assert found
    for vote in found:
        assert not vote.count_failed, vote.source_key
        assert counts_match(vote) is True, vote.source_key
        assert len(vote.casts) == (100 if vote.chamber_id == LOWER else 38)


def test_the_title_on_the_roll_call_line_is_not_the_amendment() -> None:
    assert votes("hb311")[0].motion == "Pass (HB 311)"


def test_a_changed_page_stops_the_parse() -> None:
    with pytest.raises(ShapeChanged):
        parse_bill_page(b"<html><body>Maintenance</body></html>", "26RS", "hb1.html")
    with pytest.raises(ShapeChanged):
        parse_proceedings(b"<html><h3>Something else</h3></html>")
    broken = fixture("hb1.html").replace(b"<th>Title</th>", b"<th>Name</th>")
    with pytest.raises(ShapeChanged):
        parse_bill_page(broken, "26RS", "hb1.html")
