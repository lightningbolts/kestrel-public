"""K-122: the Colorado parsers on pages recorded once from leg.colorado.gov (rule 14).

The expected snapshots (`fixtures/co_leg/expected-*.json`) were written from these parsers and
checked by hand against the bill pages: every history line, version, sponsor, and vote.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date

import pytest
from kestrel_ingest.adapters.co_leg import parse
from kestrel_ingest.adapters.co_leg.adapter import snapshot
from kestrel_ingest.pipeline.commit import counts_match

from .co_leg_fixtures import FIXTURES, MEMORIAL, body, raw_bill, recorded_bills

TODAY = date(2026, 11, 26)


@pytest.mark.parametrize("bill_id", ["HB26-1116", "SB25B-001", "SJM26-001"])
def test_bill_pages_parse_to_their_snapshots(bill_id: str) -> None:
    snap = snapshot(raw_bill(bill_id), TODAY)
    expected = json.loads((FIXTURES / f"expected-{bill_id}.json").read_text())
    assert snap.model_dump(mode="json") == expected


def test_the_search_is_the_change_list() -> None:
    url = parse.search_url(["2026 Regular Session"], 1, MEMORIAL)
    page = parse.parse_search(body(url))
    assert page.total == 6
    assert [r.bill_id for r in page.rows] == [
        "SJM26-003",
        "SJM26-002",
        "SJM26-001",
        "SM26-001",
        "HM26-1002",
        "HM26-1001",
    ]
    assert page.rows[1] == parse.Listed(
        "SJM26-002", "2026 Regular Session", date(2026, 5, 20), "Introduced In House - Assigned to"
    )
    # The session filter lists the sessions that have measures of the other filters' kinds
    # (here memorials, which the 2025 extraordinary session had none of), newest first.
    assert page.sessions[:3] == (
        "2026 Regular Session",
        "2025 Regular Session",
        "2024 Regular Session",
    )


def test_the_newest_year_is_watched() -> None:
    from kestrel_ingest.adapters.co_leg.live import watched

    assert watched(("2026 Regular Session", "2025 Extraordinary Session")) == [
        "2026 Regular Session"
    ]
    assert watched(
        ("2025 Extraordinary Session", "2025 Regular Session", "2024 Regular Session")
    ) == [
        "2025 Extraordinary Session",
        "2025 Regular Session",
    ]


def test_bill_identity() -> None:
    """Rule 6: the year and session letter pick the session; the number is the base number."""
    regular = parse.parse_bill_id("HB26-1116")
    extra = parse.parse_bill_id("SB25B-001")
    assert (regular.session_identifier, regular.identifier, regular.chamber_id) == (
        "2026A",
        "HB 1116",
        "co-lower",
    )
    assert (extra.session_identifier, extra.identifier, extra.chamber_id) == (
        "2025B",
        "SB 1",
        "co-upper",
    )
    with pytest.raises(parse.ShapeChanged):
        parse.parse_bill_id("HB 1116")


def test_regular_session_dates() -> None:
    assert parse.regular_session_dates(2026) == (date(2026, 1, 14), date(2026, 5, 13))
    assert parse.regular_session_dates(2027) == (date(2027, 1, 13), date(2027, 5, 12))


def test_every_recorded_roll_call_adds_up() -> None:
    """Vote sums: the members' votes by position equal the page's counts, on every recorded
    floor and committee roll call, with the Senate's second 'President' row and vacant seats
    left out."""
    checked = 0
    for bill_id in recorded_bills():
        for vote in snapshot(raw_bill(bill_id), TODAY).votes:
            if vote.record_kind == "voice":
                assert vote.casts == () and vote.reported_counts == {}
                continue
            assert counts_match(vote) is True, (bill_id, vote.source_key)
            tally = Counter(c.position for c in vote.casts)
            assert {k: v for k, v in vote.reported_counts.items() if v} == dict(tally)
            checked += 1
    # K-122: 17 vote pages, one of them a voice vote. K-254 added HB26-1325: 17 more, nine of
    # them voice votes.
    assert checked == 16 + 8


def test_a_committee_voice_vote() -> None:
    url = "https://leg.colorado.gov/committee_meeting_hearing_items/29718/votes/44240"
    vote, committee = parse.parse_committee_vote(body(url), url)
    assert committee == "House Health & Human Services"
    assert vote is not None
    assert (vote.record_kind, vote.motion_kind, vote.result) == ("voice", "amendment", "pass")


def test_senate_rule_17_counts_are_kept() -> None:
    url = "https://leg.colorado.gov/bill_votes/29130"
    vote = parse.parse_floor_vote(body(url), url, "HB")
    assert vote.reported_counts == {
        "aye": 33,
        "nay": 2,
        "absent": 0,
        "excused": 0,
        "not_voting": 0,
        "present": 0,
    }
    assert len(vote.casts) == 35
    assert "President" not in {c.name_raw for c in vote.casts}


def test_versions_are_listed_not_fetched() -> None:
    snap = snapshot(raw_bill("HB26-1116"), TODAY)
    assert [v.version_label for v in snap.versions] == [
        "Introduced",
        "Engrossed",
        "Reengrossed",
        "Revised",
        "Rerevised",
        "Final Act",
        "Signed Act",
    ]
    assert all("/bill_files/" in v.url and v.url.endswith("/download") for v in snap.versions)


def test_a_changed_page_shape_stops_the_parser() -> None:
    with pytest.raises(parse.ShapeChanged):
        parse.parse_search(b"<html><body>Maintenance</body></html>")
    page = body(parse.parse_bill_id("HB26-1116").url).replace(b"bill-detail-bill-number-tag", b"x")
    with pytest.raises(parse.ShapeChanged):
        parse.bill_links(page)


def test_form_tokens_do_not_change_the_page_digest() -> None:
    url = parse.search_url(["2026 Regular Session"], 1, MEMORIAL)
    page = body(url)
    other = page.replace(b'name="csrf-token" content="', b'name="csrf-token" content="zz', 1)
    assert other != page
    assert parse.stable_digest(other) == parse.stable_digest(page)
    assert parse.stable_digest(page.replace(b"SJM26-003", b"SJM26-004")) != parse.stable_digest(
        page
    )
