"""K-134 Louisiana parsers on fixtures recorded once from the real site (rule 14).

`tests/fixtures/la_legis/README.md` says what each file is. `expected/snapshots.json` holds the
normalized snapshot of every fixture bill; it was written by `--update` below and read by hand
against the pages. Never regenerate it without reading the diff.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import date, datetime

import pytest
from kestrel_ingest.adapters.la_legis import endpoints
from kestrel_ingest.adapters.la_legis.parse import (
    LA,
    NotABill,
    bill_numbers,
    classify,
    daily_bills,
    floor_vote,
    floor_vote_links,
    parse_bill,
    parse_bill_page,
    parse_docs_page,
    parse_vote_pdf,
    settled,
)
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import normalize

from fast import la_fixtures as fx

EXPECTED = fx.FIXTURES / "expected" / "snapshots.json"


def snapshots() -> dict[str, object]:
    docs = fx.votes()
    out: dict[str, object] = {}
    for bill in fx.BILLS:
        url = endpoints.bill_info(fx.CODE, bill)
        snap = normalize(parse_bill(fx.SESSION, fx.page(bill), url, docs))
        out[bill] = json.loads(snap.model_dump_json())
    return out


def test_every_fixture_bill_matches_its_snapshot() -> None:
    got = snapshots()
    if os.environ.get("KESTREL_UPDATE_SNAPSHOTS") == "la_legis":
        EXPECTED.parent.mkdir(exist_ok=True)
        EXPECTED.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
    assert got == json.loads(EXPECTED.read_text())


def test_the_session_codes() -> None:
    assert endpoints.session_code("2026") == "26RS"
    assert endpoints.session_code("2025s1") == "251ES"
    assert endpoints.session_code("2024s3") == "243ES"
    assert endpoints.session_code("2025-2026") is None


def test_the_bill_list_comes_from_the_type_list() -> None:
    bills = bill_numbers(fx.body("search-26RS.html.gz"))
    # HB 1259, HCR 120, HR 410, HSR 2, SB 525, SCR 89 and SR 211: the 2026 session's bills.
    assert len(bills) == 1259 + 120 + 410 + 2 + 525 + 89 + 211 == 2616
    assert bills[0] == "HB1" and "HB1259" in bills and "HB1260" not in bills
    assert "HSR2" in bills and "SR211" in bills
    assert not any(b.startswith("ACT") for b in bills)  # Acts are not instruments
    assert bill_numbers(fx.search_cut()) == fx.BILLS


def test_the_daily_pdfs_name_their_bills() -> None:
    house = daily_bills(fx.body("daily-26RS-h0512.pdf"))
    senate = daily_bills(fx.body("daily-26RS-s0512.pdf"))
    assert len(house) == 417 and house[:3] == ["HB4", "HB29", "HB39"]
    assert len(senate) == 367 and senate[:2] == ["SB1", "SB2"]
    assert len(set(house)) == len(house)  # each bill once
    # Each chamber's PDF names the other chamber's bills it acted on too.
    assert "SB1" in house


def test_a_bill_page() -> None:
    url = endpoints.bill_info(fx.CODE, "HB1")
    page = parse_bill_page(fx.page("HB1"), url)
    assert page.bill_id == "HB1" and page.session_name == "2026 Regular Session"
    assert page.title.startswith("APPROPRIATIONS: Provides for the ordinary operating expenses")
    assert page.instrument == "249908" and page.author == "Jack McFarland"
    assert page.truncated == set()
    assert len(page.history) == 24
    assert page.history[0].month_day == "06/18" and page.history[-1].text == "Prefiled."
    assert [link.label for link in page.menus["Text"]] == [
        "HB1 Act 3",
        "HB1 Enrolled",
        "HB1 Engrossed",
        "HB1 Original",
    ]
    assert settled(page)  # 'Effective date: 07/01/2026.' ends it


def test_a_number_with_no_bill_is_not_a_bill() -> None:
    url = endpoints.bill_info(fx.CODE, "HB9999")
    with pytest.raises(NotABill, match="HB9999"):
        parse_bill_page(fx.body("page-26RS-HB9999.html.gz"), url)


def test_a_floor_vote_pdf_and_its_sums() -> None:
    vote = parse_vote_pdf(fx.body("vote-1477014.pdf"))
    assert vote.voted_at == datetime.fromisoformat("2026-05-26T17:57:34-05:00")
    assert vote.counts == {"aye": 38, "nay": 0, "absent": 1}
    # Names come row by row across the three columns.
    assert [c.name_raw for c in vote.casts][:2] == ["Mr. President", "Fesi"]
    assert "Abraham" in {c.name_raw for c in vote.casts}
    # The three-column roll: one row of three names is three casts, not one.
    three = parse_vote_pdf(fx.body("vote-1479002.pdf"))
    assert [c.name_raw for c in three.casts if c.position == "absent"] == [
        "Bagley",
        "Bayham",
        "Carpenter",
    ]


def test_every_recorded_roll_call_adds_up() -> None:
    """Vote sums (AGENTS.md section 6): casts by position equal the printed totals."""
    docs = fx.votes()
    checked = 0
    for bill in fx.BILLS:
        url = endpoints.bill_info(fx.CODE, bill)
        for vote in parse_bill(fx.SESSION, fx.page(bill), url, docs).votes:
            assert counts_match(vote) is True, (bill, vote.source_key)
            assert Counter(c.position for c in vote.casts) == Counter(vote.reported_counts)
            checked += 1
    assert checked == 13


def test_the_full_vote_list_reads_like_the_menu() -> None:
    """The BillDocs list puts a comma after the bill ('House Vote on HB 1, FINAL PASSAGE'); the
    menu drops it. Both give one motion, so a bill whose menu grows past 20 keeps its keys."""
    url = endpoints.bill_info(fx.CODE, "HB1")
    page = parse_bill_page(fx.page("HB1"), url)
    docs_url = endpoints.bill_docs("249908", "votes")
    listed = parse_docs_page(fx.body("docs-249908-votes.html.gz"), docs_url)
    menu = floor_vote_links(page, {})
    page.truncated.add("Votes")
    full = floor_vote_links(page, {docs_url: fx.body("docs-249908-votes.html.gz")})
    assert len(listed) == 5 and [x.url for x in full] == [x.url for x in menu]
    pdfs = fx.votes()
    assert [floor_vote("2026", x, pdfs[x.url]).motion for x in full] == [
        floor_vote("2026", x, pdfs[x.url]).motion for x in menu
    ]


def test_a_snapshot_keys_and_dates() -> None:
    url = endpoints.bill_info(fx.CODE, "HB4")
    snap = parse_bill(fx.SESSION, fx.page("HB4"), url, fx.votes())
    assert snap.jurisdiction_id == LA and snap.session_identifier == "2026"
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HB", 4, "HB 4")
    assert snap.origin_chamber_id == "la-lower" and snap.classification == ("bill",)
    # Dates take the session's year (rule 7: the legislative day, no time).
    assert snap.actions[0].acted_on == date(2026, 1, 12)
    assert snap.actions[0].description == "Prefiled."
    passage = [a for a in snap.actions if "passage" in a.classification]
    assert passage and passage[0].acted_on == date(2026, 5, 13)
    referral = [a for a in snap.actions if a.committee_ref]
    assert referral and referral[0].committee_ref == "House and Governmental Affairs"
    (vote,) = snap.votes
    assert vote.source_key == "la-legis:2026:vote:1472453"
    assert (vote.motion, vote.motion_kind, vote.result) == ("FINAL PASSAGE", "passage", "pass")
    assert vote.reported_counts == {"aye": 64, "nay": 32, "absent": 9}


def test_action_classes() -> None:
    assert classify("Prefiled.") == ("filing",)
    assert classify(
        "Read third time by title, roll called on final passage, yeas 104, nays 0. Finally"
        " passed, title adopted, ordered to the Senate."
    ) == ("reading-3", "passage")
    assert classify("Signed by the Governor. Becomes Act No. 220.") == (
        "executive-signature",
        "became-law",
    )
    assert classify("Read second time by title and referred to the Committee on Finance.") == (
        "reading-2",
        "referral-committee",
    )
    assert classify("Withdrawn from the files of the House.") == ("withdrawal",)
