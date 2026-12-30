"""K-130 Minnesota bill actions: the parsers, on fixtures recorded once (rule 14).

The fixtures in tests/fixtures/mn_revisor were recorded on 2026-11-26 by
`kestrel_ingest.adapters.mn_legislature.revisor_record` from the House journal index and the
House journal of May 14, 2026, the Senate journal list and Senate journal of the same day, the
Revisor's Bill Status XML of every bill those journals name, and the API's answer for a bill
that does not exist. No test calls a live source.
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.mn_legislature.parse import BillRef, parse_journal_list
from kestrel_ingest.adapters.mn_legislature.revisor import (
    ShapeChanged,
    bill_url,
    bills_named,
    classify,
    house_journal_bills,
    is_bill,
    parse_bill,
    parse_house_journals,
    revisor_session,
    senate_journal_bills,
)
from kestrel_ingest.fast.registry import FAST_ADAPTERS
from kestrel_ingest.pipeline.precedence import primary_source, roll_call_source

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mn_revisor"
MN = "ocd-jurisdiction/country:us/state:mn/government"
REGULAR = revisor_session("2025-2026")
SPECIAL = revisor_session("2025s1")


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def bill(session: str, key: str) -> bytes:
    return fixture(f"bills/{session}/{key}.xml.gz")


def test_sessions_map_to_the_revisors_paths() -> None:
    assert REGULAR is not None and SPECIAL is not None
    assert (REGULAR.legislature, REGULAR.kind, REGULAR.years) == (94, 0, (2025, 2026))
    assert (SPECIAL.legislature, SPECIAL.kind, SPECIAL.years) == (94, 1, (2025,))
    assert revisor_session("2027-2028") is not None
    assert revisor_session("2026-2027") is None
    assert revisor_session("2026s1") == revisor_session("2026s1")
    assert bill_url(REGULAR, 2026, BillRef("HF", 4000)) == (
        "https://api.revisor.mn.gov/bills/v1/94/2026/0/HF/4000/"
    )


def test_a_bill_that_does_not_exist_is_an_error_page() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    assert manifest["files"]["missing.html.gz"]["status"] == 500
    assert not is_bill(500, fixture("missing.html.gz"))
    assert is_bill(200, bill("2025-2026", "HF0010"))


def test_every_recorded_bill_parses() -> None:
    files = sorted((FIXTURES / "bills").glob("*/*.xml.gz"))
    assert len(files) == 58
    for path in files:
        session = revisor_session(path.parent.name)
        assert session is not None
        snap = parse_bill(gzip.decompress(path.read_bytes()), session)
        assert snap.identifier == f"{path.name[:2]} {int(path.name[2:6])}"
        assert snap.actions, path.name
        days = [a.acted_on for a in snap.actions]
        assert days == sorted(days), path.name


def test_the_bill_snapshot() -> None:
    """HF 3521, a 2026 bill the governor signed on May 12, as stored."""
    assert REGULAR is not None
    snap = parse_bill(bill("2025-2026", "HF3521"), REGULAR)
    want = json.loads((FIXTURES / "snapshots" / "HF3521.json").read_text())
    assert json.loads(snap.model_dump_json()) == want


def test_descriptions_are_the_bill_pages_words() -> None:
    """Action text, committee, then detail, as the Revisor's bill page (and so Open States)
    shows them: the two sources' action hashes agree (rule 8)."""
    assert REGULAR is not None
    first = parse_bill(bill("2025-2026", "HF0010"), REGULAR).actions[0]
    assert first.description == (
        "Introduction and first reading, referred to Higher Education Finance and Policy"
    )
    assert first.committee_ref == "Higher Education Finance and Policy"
    assert first.acted_on == date(2025, 2, 6) and first.chamber_id == "mn-lower"
    authors = parse_bill(bill("2025-2026", "HF0010"), REGULAR).actions[1]
    assert authors.description.startswith("Authors added Duran; Perryman; Engen;")


def test_a_special_session_bill_through_the_governor() -> None:
    assert SPECIAL is not None
    snap = parse_bill(bill("2025s1", "HF0001"), SPECIAL)
    assert snap.session_identifier == "2025s1" and snap.source_key == "2025s1/HF 1"
    assert snap.session_law_cite == "Laws 2025, First Special Session chapter 2"
    assert snap.effective_on == date(2025, 6, 15)
    by_text = {a.description: a for a in snap.actions}
    # An undated action takes the date in its detail; the executive has no chamber.
    signed = by_text["Governor's action Approval 06/14/25"]
    assert signed.acted_on == date(2025, 6, 14)
    assert (signed.chamber_id, signed.actor) == (None, "executive")
    assert signed.classification == ("executive-signature",)
    assert by_text["Presented to Governor 06/12/2025"].classification == ("executive-receipt",)
    # The undated 'Chapter number' row is left out, as the bill page's is.
    assert not any(a.description.startswith("Chapter number") for a in snap.actions)
    # On one day, the origin chamber's actions come first.
    house_pass = next(i for i, a in enumerate(snap.actions) if a.description == "Bill was passed")
    senate_pass = next(
        i for i, a in enumerate(snap.actions) if a.description == "Third reading Passed"
    )
    assert house_pass < senate_pass
    sponsors = [(s.name_raw, s.kind, s.chamber_id) for s in snap.sponsors]
    assert sponsors[0] == ("Backer", "primary", "mn-lower")
    assert ("Rasmusson", "primary", "mn-upper") in sponsors


def test_a_bill_of_another_session_stops_the_parse() -> None:
    assert REGULAR is not None
    with pytest.raises(ShapeChanged):
        parse_bill(bill("2025s1", "HF0001"), REGULAR)
    with pytest.raises(ShapeChanged):
        parse_bill(fixture("missing.html.gz"), REGULAR)


@pytest.mark.parametrize(
    ("text", "classes"),
    [
        (
            "Introduction and first reading, referred to",
            ("introduction", "reading-1", "referral-committee"),
        ),  # noqa: E501
        (
            "Comm report: To pass as amended and re-refer to",
            ("committee-passage-favorable", "referral-committee"),
        ),  # noqa: E501
        ("Committee report, to adopt as amended", ("committee-passage-favorable",)),
        ("Third reading Passed as amended", ("reading-3", "passage")),
        ("Bill was passed as amended", ("passage",)),
        ("Senate adopted CC report and repassed bill", ("passage",)),
        ("Received from Senate", ("receipt",)),
        ("Senate file first reading, referred to", ("reading-1", "referral-committee")),
        ("Referred to Chief Clerk for comparison with", ()),
        ("Pursuant to Senate Concurrent Resolution No. 6, referred to", ("referral-committee",)),
        ("Presentment date", ("executive-receipt",)),
        ("Governor approval", ("executive-signature",)),
        ("Author added", ()),
        ("Special Order", ()),
    ],
)
def test_classes(text: str, classes: tuple[str, ...]) -> None:
    assert classify(text) == classes


def test_the_house_journal_index() -> None:
    journals = parse_house_journals(fixture("house/journals.html.gz"))
    assert len(journals) == 104
    assert journals[0].stem == "J0114001" and journals[0].day == date(2025, 1, 14)
    day = [j for j in journals if j.day == date(2026, 5, 14)]
    assert [(j.session, j.stem, j.url) for j in day] == [
        (
            "2025-2026",
            "J0514075",
            "https://www.house.mn.gov/cco/journals/2025-26/J0514075.htm",
        )
    ]


def test_the_bills_a_house_journal_names() -> None:
    named = house_journal_bills(fixture("house/J0514075.htm.gz"))
    assert len(named) == 32
    assert {BillRef("HF", 3521), BillRef("HF", 5144), BillRef("SF", 3891)} <= named


def test_the_bills_a_senate_journal_names() -> None:
    days = {j.stem: j for j in parse_journal_list(fixture("senate/journal-list.html.gz"))}
    assert days["20260514075"].session == "2025-2026"
    named = senate_journal_bills(fixture("senate/20260514075.pdf.gz"))
    assert len(named) == 26
    assert {BillRef("SF", 4171), BillRef("SF", 1714), BillRef("HF", 4074)} <= named


def test_bill_names_in_text() -> None:
    assert bills_named("H. F. Nos. 1, 2 and 3; S.F. No. 45: H.F. No. 4276 4074") == {
        BillRef("HF", 1),
        BillRef("HF", 2),
        BillRef("HF", 3),
        BillRef("SF", 45),
        BillRef("HF", 4276),
    }


def test_the_runner_owns_minnesota_bills_and_not_its_votes() -> None:
    entry = next(a for a in FAST_ADAPTERS if a.source == "mn-revisor")
    assert entry.module == "kestrel_ingest.adapters.mn_legislature.actions"
    assert entry.jurisdiction_id == MN and entry.in_session_only
    assert primary_source(MN) == "mn-revisor"
    assert roll_call_source(MN) == "mn-legislature"
