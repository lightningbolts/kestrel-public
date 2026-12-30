"""K-143: the Delaware parsers, on pages and JSON recorded once from legis.delaware.gov (rule 14).
No database."""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest
from kestrel_ingest.adapters.de_legis import parse
from kestrel_ingest.adapters.de_legis.family import fetch_family
from kestrel_ingest.pipeline.adapter import RawRef
from kestrel_ingest.pipeline.commit import counts_match

from .de_fixtures import body, index, site

SB27, HB151, HS2_HB151 = 141740, 142172, 143093


def family(legislation_id: int, day: date | None = None) -> parse.BillSnapshot:
    raw = fetch_family(site(day), RawRef(parse.SOURCE, str(legislation_id), {"id": legislation_id}))
    snap = parse.family_snapshot(raw)
    assert snap is not None
    return snap


# --- change lists -------------------------------------------------------------------------------


def test_the_rss_page_names_eight_stage_feeds_and_they_are_empty_between_assemblies() -> None:
    links = parse.feed_links(body("GET", parse.RSS_PAGE))
    assert [u.rsplit("/", 1)[1] for u in links] == [
        "IntroducedLegislation",
        "CommitteeLegislation",
        "OutofCommitteeLegislation",
        "InLieuLegislation",
        "StrickenLegislation",
        "HousePassedLegislation",
        "SenatePassedLegislation",
        "GovernorSignedLegislation",
    ]
    # Recorded on 2026-11-27, between the 153rd and 154th General Assemblies.
    for url in links:
        assert parse.feed_changes(url, body("GET", url)) == []


def test_the_all_legislation_page_names_the_current_assembly() -> None:
    assert parse.current_ga(body("GET", parse.ALL_PAGE)) == 154
    total, bills = parse.all_legislation(body("POST", parse.all_legislation_url(154, 1)))
    assert (total, bills) == (0, [])
    total, bills = parse.all_legislation(body("POST", parse.all_legislation_url(153, 1)))
    assert total == 1964
    assert [b.display for b in bills][:3] == ["HB 500", "HB 481", "HB 480"]
    # An amended bill shows its amendments ('HB 472 w/ HA 1') and is still the bill (K-493).
    assert len(bills) == 20
    assert all(b.display.split(" w/ ")[0] == b.code.identifier for b in bills)


def test_a_daily_record_lists_its_bills_and_its_committees() -> None:
    record = parse.daily_record(body("GET", parse.daily_url(date(2026, 1, 14))))
    assert [(c.key, c.display) for c in record.changes] == [
        ("daily-Introduced:142771", "SA 1 to SB 27"),
        ("daily-PassedSenate:141740", "SB 27 w/ SA 2 + HA 1"),
        ("daily-PassedSenate:142617", "SB 191"),
        ("daily-PassedSenate:142774", "SA 2 to SB 27"),
    ]
    assert record.reports == [632, 635, 644, 647, 648, 652, 661]
    assert record.assignments == [636, 638]
    reported = parse.committee_changes(
        "report", 647, body("POST", parse.committee_url("report", 647, date(2026, 1, 14)))
    )
    assert [(c.key, c.display) for c in reported] == [("report-647:142445", "SB 179")]


def test_a_day_with_no_activity_has_an_empty_record() -> None:
    record = parse.daily_record(body("GET", parse.daily_url(date(2026, 1, 12))))
    assert record == parse.DailyRecord([], [], [])


def test_a_signature_moves_only_when_the_row_does() -> None:
    first = parse.daily_record(body("GET", parse.daily_url(date(2026, 1, 14)))).changes
    again = parse.daily_record(body("GET", parse.daily_url(date(2026, 1, 14)))).changes
    assert first == again
    row = {"LegislationId": 1, "LegislationDisplayText": "SB 1", "CurrentStatus": "Committee"}
    moved = {**row, "LegislationDisplayText": "SB 1 w/ SA 1"}
    a = parse._row_change("daily-PassedSenate", row)
    b = parse._row_change("daily-PassedSenate", moved)
    assert a is not None and b is not None and a.key == b.key and a.signature != b.signature


@pytest.mark.parametrize(
    ("display", "bill"),
    [
        ("SB 27 w/ SA 2 + HA 1", "SB 27"),
        ("HS 1 for HB 356", "HB 356"),
        ("HA 1 to HS 1 for HB 404", "HB 404"),
        ("SS 1 for SB 300 w/ SA 1 + HA 15, HA 16", "SB 300"),
        ("HCR 157", "HCR 157"),
        ("SJR 3", "SJR 3"),
        ("HR 21", "HR 21"),
    ],
)
def test_every_display_text_names_its_bill(display: str, bill: str) -> None:
    code = parse.base_code(display)
    assert code is not None and code.identifier == bill
    assert code.chamber_id == ("de-lower" if bill.startswith("H") else "de-upper")


def test_a_nomination_names_no_bill() -> None:
    assert parse.base_code("Zurn, Morgan T.") is None


# --- a bill -------------------------------------------------------------------------------------


def test_a_bill_page() -> None:
    page = parse.parse_bill_page(SB27, body("GET", parse.bill_url(SB27)))
    assert page.heading == "Senate Bill 27"
    assert (page.ga, page.introduced_on, page.parent_ids, page.substitute_ids) == (
        153,
        date(2025, 1, 3),
        (),
        (),
    )
    assert page.long_title == (
        "AN ACT TO AMEND TITLE 29 OF THE DELAWARE CODE RELATING TO THE OFFICE OF NEW AMERICANS."
    )
    assert page.volume_chapter == "85:535" and page.ga_ended and not page.is_amendment
    assert page.sponsors[0] == parse.Sponsor("Brown", "primary", "de-upper", None)
    assert parse.Sponsor("Ortega", "cosponsor", "de-lower", "24627") in page.sponsors
    assert [t.key for t in page.texts] == ["doc/141740/2", "engrossment/36863"]


def test_a_substitute_links_to_its_bill_and_back() -> None:
    bill = parse.parse_bill_page(HB151, body("GET", parse.bill_url(HB151)))
    sub = parse.parse_bill_page(HS2_HB151, body("GET", parse.bill_url(HS2_HB151)))
    assert sub.heading == "House Substitute 2 for House Bill 151"
    assert HS2_HB151 in bill.substitute_ids and sub.parent_ids == (HB151,)


def test_the_assembly_dates() -> None:
    assert parse.ga_years(153) == (2025, 2026)
    assert parse.ga_dates(153) == (date(2025, 1, 14), date(2026, 6, 30))
    assert parse.ga_dates(154) == (date(2027, 1, 12), date(2028, 6, 30))
    assert parse.ga_name(154) == "154th General Assembly (2027-2028)"


def test_a_snapshot_of_senate_bill_27() -> None:
    snap = family(SB27)
    assert (snap.source_key, snap.session_identifier, snap.identifier, snap.origin_chamber_id) == (
        "153/SB 27",
        "153",
        "SB 27",
        "de-upper",
    )
    assert snap.session_law_cite == "85 Del. Laws c. 535" and snap.session_ended
    kinds = [(a.acted_on.isoformat(), a.chamber_id, a.classification) for a in snap.actions]
    assert kinds[0] == ("2025-01-03", "de-upper", ("introduction", "referral-committee"))
    assert ("2026-01-14", "de-upper", ("passage",)) in kinds
    assert ("2026-06-25", "de-lower", ("passage",)) in kinds
    # The Senate's second vote agrees to the House amendment.
    assert ("2026-06-30", "de-upper", ("concurrence",)) in kinds
    assert kinds[-1] == ("2026-09-30", None, ("executive-signature",))
    assert [a.committee_ref for a in snap.actions if a.actor == "committee"] == [
        "Elections & Government Affairs",
        "Finance",
        "Administration",
        "Appropriations",
    ]
    votes = [
        (v.voted_on.isoformat(), v.chamber_id, v.motion, v.motion_kind, v.result, v.reported_counts)
        for v in snap.votes
    ]
    assert votes == [
        ("2026-01-14", "de-upper", "Passed By Senate", "passage", "pass", {"yes": 21}),
        (
            "2026-06-25",
            "de-lower",
            "Passed By House",
            "passage",
            "pass",
            {"yes": 34, "no": 2, "absent": 5},
        ),
        ("2026-06-30", "de-upper", "Passed By Senate", "concurrence", "pass", {"yes": 21}),
    ]
    assert Counter(c.position for c in snap.votes[1].casts) == {"aye": 34, "nay": 2, "absent": 5}
    assert all(v.threshold == "majority_elected" for v in snap.votes)


def test_a_bill_and_its_substitute_are_one_bill() -> None:
    """HB 151's own history holds HS 2's actions with HS 2's name in front; HS 2's roll calls are
    the bill's."""
    snap = family(HS2_HB151)  # started from the substitute: the walk up finds the bill
    assert snap.source_key == "153/HB 151" and snap.introduced_on == date(2025, 5, 1)
    kinds = {a.description: a.classification for a in snap.actions}
    assert kinds["Substituted in House by HS 2 for HB 151"] == ("substitution",)
    assert kinds["HS 2 for HB 151 - Passed By House. Votes: 28 YES 13 NO"] == ("passage",)
    assert kinds["HS 2 for HB 151 - Signed by Governor"] == ("executive-signature",)
    assert [v.motion for v in snap.votes] == [
        "HS 2 for HB 151 - Passed By House",
        "HS 2 for HB 151 - Passed By Senate",
    ]
    assert {v.source_version_key for v in snap.versions} >= {
        f"doc/{HB151}/2",
        f"doc/{HS2_HB151}/2",
    }
    # The substitute's text and sponsors are the bill's now.
    assert snap.title.startswith("AN ACT")


def test_every_recorded_bill_parses_and_its_roll_calls_add_up() -> None:
    """Vote sums (AGENTS.md section 6): for every recorded roll call, the casts by position equal
    the counts the site printed."""
    pages = sorted(
        int(k.rsplit("=", 1)[1]) for k in index() if k.startswith(f"GET {parse.BASE}/BillDetail?")
    )
    seen: set[int] = set()
    bills: set[str] = set()
    rolls = 0
    replay = site()
    for lid in pages:
        if lid in seen:
            continue
        raw = fetch_family(replay, RawRef(parse.SOURCE, str(lid), {"id": lid}))
        seen |= {int(p.name.split("/", 1)[1]) for p in raw.parts if p.name.startswith("page/")}
        snap = parse.family_snapshot(raw)
        assert snap is not None
        if snap.source_key in bills:  # an amendment links up to its bill, not the bill down
            continue
        bills.add(snap.source_key)
        for vote in snap.votes:
            if vote.record_kind == "voice":  # no totals and no names (SCR 124, roll 57673)
                assert not vote.casts and not vote.reported_counts
                continue
            assert counts_match(vote) is True, (snap.identifier, vote.source_key)
            rolls += 1
    assert len(bills) >= 45
    assert rolls >= 60


def test_an_unknown_vote_code_is_not_guessed() -> None:
    with pytest.raises(ValueError, match="unknown Delaware vote code"):
        parse.parse_roll(
            b'{"Model":{"AssemblyMemberVotes":[{"ShortName":"A","SelectVoteTypeCode":"Q"}]}}'
        )


def test_the_site_answers_an_empty_body_for_a_bill_with_no_roll_calls() -> None:
    assert parse.parse_votes(b"") == []
