"""K-145 Hawaii parser fixtures: the recorded status reports and measure pages (rule 14)."""

from __future__ import annotations

from datetime import date

import pytest
from kestrel_ingest.adapters.hi_capitol.parse import (
    HI,
    NotAMeasure,
    classify,
    committee_votes,
    names,
    parse_measure,
    parse_report,
    senate_floor_vote,
)
from kestrel_ingest.pipeline.commit import counts_match

from fast.hi_fixtures import measure_page, read

# Rows in each recorded report ("N records returned"), November 2026.
REPORT_ROWS = {"hb": 1260, "sb": 1677, "hr": 216, "hcr": 209, "sr": 195, "scr": 203}


@pytest.mark.parametrize("measure_type", sorted(REPORT_ROWS))
def test_each_report_parses_every_row(measure_type: str) -> None:
    rows = parse_report(read(f"report-{measure_type}"))
    assert len(rows) == REPORT_ROWS[measure_type]
    assert {r.measure_type for r in rows} == {measure_type.upper()}
    assert len({r.key for r in rows}) == len(rows)  # one row per measure
    assert all(r.chamber in ("H", "S", "D") and r.status_on and r.status for r in rows)


def test_a_report_row_holds_the_current_status_line() -> None:
    rows = {r.key: r for r in parse_report(read("report-sb"))}
    assert rows["SB99"].line == (
        "SB99 SD1 HD1 CD1",
        "H",
        "6/9/2026",
        "Act 113, on 06/08/2026 (Gov. Msg. No. 1213).",
    )
    assert rows["SB3262"].line[1:] == ("H", "7/15/2026", "Vetoed (Gov. Msg. No. 1369).")


def test_a_cut_off_report_is_refused() -> None:
    body = read("report-hr").replace(b"216 records returned", b"217 records returned")
    with pytest.raises(ValueError, match="217 records"):
        parse_report(body)
    with pytest.raises(ValueError, match="not a status report"):
        parse_report(b"<html><body>Sorry, you have been blocked</body></html>")


def test_an_enacted_bill() -> None:
    snap = parse_measure(measure_page("SB99"), "SB", 99, 2026)
    assert (snap.jurisdiction_id, snap.session_identifier) == (HI, "2025-2026")
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("SB", 99, "SB 99")
    assert snap.source_key == "2026/SB 99"
    assert snap.origin_chamber_id == "hi-upper"
    assert snap.title == "RELATING TO GOVERNMENT."
    assert snap.subjects[:3] == ("DLE", "ERS", "Retirees")
    assert snap.classification == ("bill",)
    assert snap.introduced_on == date(2025, 1, 15)
    assert len(snap.actions) == 53
    first, last = snap.actions[0], snap.actions[-1]
    assert (first.acted_on, first.description, first.classification) == (
        date(2025, 1, 8),
        "Pending Introduction.",
        ("filing",),
    )
    assert (last.acted_on, last.chamber_id, last.classification) == (
        date(2026, 6, 9),
        "hi-lower",
        ("executive-signature",),
    )
    carried = next(a for a in snap.actions if a.description.startswith("Carried over"))
    assert (carried.chamber_id, carried.actor) == (None, "other")  # 'D', Data Systems
    assert [v.source_version_key for v in snap.versions] == [
        "SB99_CD1",
        "SB99_HD1",
        "SB99_SD1",
        "SB99",
    ]
    assert snap.versions[0].url == (
        "https://data.capitol.hawaii.gov/sessions/session2026/bills/SB99_CD1_.HTM"
    )
    assert [s.name_raw for s in snap.sponsors][:2] == ["ELEFANTE", "AQUINO"]
    assert snap.sponsors[0].kind == "primary" and snap.sponsors[1].kind == "cosponsor"
    assert len(snap.votes) == 8


def test_every_committee_vote_adds_up() -> None:
    """Vote sums (AGENTS.md section 6): every committee vote's named members match its counts.
    A Senate floor vote names only its noes and excused, so it carries counts and no casts."""
    total = 0
    for key in ("HB328", "HB472", "HCR4", "HR3", "SB278", "SB3262", "SB99", "SCR20"):
        t = key.rstrip("0123456789")
        snap = parse_measure(measure_page(key), t, int(key[len(t) :]), 2026)
        for vote in snap.votes:
            total += 1
            if vote.motion_kind == "committee":
                assert counts_match(vote) is True, (key, vote.motion)
            else:
                assert vote.casts == () and vote.chamber_id == "hi-upper"
        assert len({v.source_key for v in snap.votes}) == len(snap.votes)
    assert total == 32


def test_a_house_committee_vote_with_reservations() -> None:
    snap = parse_measure(measure_page("HR3"), "HR", 3, 2026)
    (vote,) = snap.votes
    assert vote.day_seq == 5
    assert vote.reported_counts == {"aye": 7, "nay": 0, "excused": 2}
    assert vote.chamber_id == "hi-lower" and vote.voted_on == date(2026, 3, 27)
    ayes = [c.name_raw for c in vote.casts if c.position == "aye"]
    assert len(ayes) == 7 and "Shimizu" in ayes  # the aye with reservations
    assert snap.simple_resolution and snap.classification == ("resolution",)


def test_names_keep_an_initial_with_its_name() -> None:
    assert names("Representative(s) Tarnas, Kitagawa, Lee, M.") == ["Tarnas", "Kitagawa", "Lee, M."]
    assert names("Senator(s) Dela Cruz, Lee, C., Wakai") == ["Dela Cruz", "Lee, C.", "Wakai"]
    assert names("none") == [] and names(" none ") == []


def test_a_senate_committee_vote_line() -> None:
    text = (
        "The committee(s) on  JDC recommend(s) that the measure be PASSED, WITH AMENDMENTS.  "
        "The votes in JDC were as follows: 4 Aye(s): Senator(s) Rhoads, Gabbard, Chang, Awa; "
        "Aye(s) with reservations: none ; 0 No(es): none; and 1 Excused: Senator(s) San "
        "Buenaventura."
    )
    (vote,) = committee_votes(" ".join(text.split()), "S", date(2025, 3, 27), "k", 1)
    assert vote.reported_counts == {"aye": 4, "nay": 0, "excused": 1}
    assert [c.name_raw for c in vote.casts if c.position == "excused"] == ["San Buenaventura"]
    assert vote.result == "pass" and vote.motion_kind == "committee"
    assert vote.source_key == "k:2025-03-27:S:JDC:1"


def test_floor_votes() -> None:
    senate = senate_floor_vote(
        "Report adopted; Passed Third Reading. Ayes, 24; Aye(s) with reservations: none . "
        "Noes, 0 (none). Excused, 1 (Senator(s) Gabbard). Transmitted to House.",
        "S",
        date(2026, 2, 24),
        "k",
        1,
    )
    assert senate is not None
    assert senate.reported_counts == {"aye": 24, "nay": 0, "excused": 1}
    assert senate.result == "pass" and senate.motion_kind == "passage"
    # The House prints no aye count, so its floor votes stay actions.
    assert (
        senate_floor_vote(
            "Passed Third Reading with none voting aye with reservations; none voting no (0) "
            "and none excused (0).",
            "H",
            date(2026, 4, 14),
            "k",
            1,
        )
        is None
    )


@pytest.mark.parametrize(
    ("text", "classes"),
    [
        ("Introduced and passed First Reading.", ("introduction", "reading-1")),
        ("Pass First Reading", ("reading-1",)),
        ("Referred to LAB, FIN, referral sheet 15", ("referral-committee",)),
        ("Re-Referred to TRS, JDC.", ("referral-committee",)),
        ("The committee on HHS deferred the measure.", ("deferral",)),
        ("The committee(s) on LAB recommend(s) that the measure be deferred.", ("deferral",)),
        ("Senate disagrees with House amendments.", ()),
        ("Senate agrees with House amendments.", ("concurrence",)),
        ("Received from Senate (Sen. Com. No. 6) in amended form (SD 1).", ("receipt",)),
        ("Passed Final Reading, as amended (CD 1).", ("passage",)),
        ("Resolution adopted in final form.", ("passage",)),
        ("Enrolled to Governor.", ("executive-receipt",)),
        ("Vetoed (Gov. Msg. No. 1369).", ("executive-veto",)),
        ("Act 113, on 06/08/2026 (Gov. Msg. No. 1213).", ("executive-signature",)),
        ("Notice of intent to veto (Gov. Msg. No. 1264)", ()),
    ],
)
def test_classify(text: str, classes: tuple[str, ...]) -> None:
    assert classify(text) == classes


def test_a_page_with_another_measure_is_refused() -> None:
    with pytest.raises(NotAMeasure):
        parse_measure(measure_page("SB99"), "SB", 100, 2026)
    with pytest.raises(NotAMeasure):
        parse_measure(b"<html></html>", "SB", 99, 2026)
