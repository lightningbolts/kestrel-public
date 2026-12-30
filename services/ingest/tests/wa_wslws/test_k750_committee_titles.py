"""K-750: Washington committee titles from each committee's leg.wa.gov page (decision 0714).

WSLWS's committee members list names no chair, so the roster reads the titles from the
committee page the Legislature publishes. These tests parse the recorded pages; the database
side (titles stored, replaced, and kept on a page without titles) is in test_k15_votes, which
loads the roster once for the module.
"""

from __future__ import annotations

import gzip
from collections import Counter

from kestrel_ingest.adapters.wa_wslws.roster import (
    committee_member_names,
    match_titles,
    parse_committee_titles,
)
from kestrel_ingest.pipeline.committee_seats import seat_role

from .conftest import FIXTURES

ROSTER = FIXTURES / "roster"


def _page(agency: str, acronym: str) -> bytes:
    return gzip.decompress((ROSTER / f"{agency}-page-{acronym}.html.gz").read_bytes())


def _seated(agency: str, acronym: str) -> list[tuple[str, str, str]]:
    return committee_member_names((ROSTER / f"{agency}-committee-{acronym}.xml").read_bytes())


def test_house_page_titles() -> None:
    assert parse_committee_titles(_page("house", "AGNR")) == [
        ("chair", "Reeves, Kristine"),
        ("vice_chair", "Morgan, Melanie"),
        ("ranking", "Dent, Tom"),
        ("assistant_ranking", "Engell, Andrew"),
    ]


def test_senate_ways_and_means_has_a_title_per_budget() -> None:
    """'Vice Chair, Operating' and 'Ranking Member, Capital' keep their role, not the budget."""
    assert parse_committee_titles(_page("senate", "WM")) == [
        ("chair", "Robinson, June"),
        ("vice_chair", "Stanford, Derek"),
        ("vice_chair", "Trudeau, Yasmin"),
        ("vice_chair", "Frame, Noel"),
        ("ranking", "Gildon, Chris"),
        ("assistant_ranking", "Torres, Nikki"),
        ("ranking", "Schoesler, Mark"),
        ("assistant_ranking", "Dozier, Perry"),
    ]


def test_every_recorded_committee_has_one_chair_who_is_seated() -> None:
    pages = sorted(ROSTER.glob("*-page-*.html.gz"))
    assert len(pages) == 34
    for path in pages:
        agency, _, acronym = path.name.removesuffix(".html.gz").partition("-page-")
        titles = parse_committee_titles(_page(agency, acronym))
        matched = match_titles(titles, _seated(agency, acronym))
        assert len(matched) == len(titles), path.name
        assert Counter(r for r, _ in matched)["chair"] == 1, path.name


def test_a_page_without_the_officer_table_gives_no_titles() -> None:
    assert parse_committee_titles(b"<html><body><h1>Not found</h1></body></html>") == []


def test_titles_match_by_full_name_then_by_a_unique_last_name() -> None:
    seated = [("1", "Smith", "Ann"), ("2", "Smith", "Bob"), ("3", "Orcutt", "Edward")]
    titles = [("chair", "Smith, Bob"), ("ranking", "Orcutt, Ed"), ("vice_chair", "Smith, Cal")]
    # Orcutt is the only seated Orcutt; 'Smith, Cal' matches no one and two Smiths: skipped.
    assert match_titles(titles, seated) == [("chair", "2"), ("ranking", "3")]


def test_minority_spokesperson_and_party_lead_are_ranking() -> None:
    """Illinois's 'Republican Spokesperson' and Minnesota's DFL lead, as openstates/people
    prints them, are their committees' ranking minority members."""
    assert seat_role("Republican Spokesperson") == "ranking"
    assert seat_role("Democratic–Farmer–Labor Party Lead") == "ranking"
    assert seat_role("Lead Co-Chair") == "chair"
    assert seat_role("portavoz") == "member"
