"""Congress bill identity (AGENTS.md rule 6): the type is part of the key."""

import pytest
from kestrel_ingest.congress.identity import (
    congress_bill_key,
    parse_congress_bill_id,
    parse_source_key,
    source_key,
)


@pytest.mark.parametrize(
    ("raw", "bill_type", "number"),
    [
        ("H.R. 3427", "HR", 3427),
        ("HR3427", "HR", 3427),
        ("h.res.5", "HRES", 5),
        ("H. Res. 5", "HRES", 5),
        ("S. Con. Res. 3", "SCONRES", 3),
        ("S.J.Res. 9", "SJRES", 9),
        ("HJRES106", "HJRES", 106),
        ("S. 1", "S", 1),
    ],
)
def test_parse(raw: str, bill_type: str, number: int) -> None:
    bill = parse_congress_bill_id(raw)
    assert (bill.bill_type, bill.base_number) == (bill_type, number)


@pytest.mark.parametrize("raw", ["", "HB 1000", "H.R. 0", "H.R.", "XR 5"])
def test_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_congress_bill_id(raw)


def test_hr_and_hres_are_two_bills() -> None:
    assert congress_bill_key("H.R. 5", 119) != congress_bill_key("H.Res. 5", 119)


def test_same_number_in_two_congresses_is_two_bills() -> None:
    assert congress_bill_key("H.R. 1", 118) != congress_bill_key("H.R. 1", 119)


def test_spellings_of_one_bill_agree() -> None:
    assert congress_bill_key("H.R. 3427", 119) == congress_bill_key("hr3427", 119)


def test_key_fields() -> None:
    key = congress_bill_key("S.J.Res. 9", 118)
    assert key.session_identifier == "118"
    assert key.chamber_id == "us-upper"
    assert key.bill_type == "SJRES"


def test_display_and_source_key() -> None:
    bill = parse_congress_bill_id("hres 991")
    assert bill.identifier == "H.Res. 991"
    assert bill.is_simple_resolution
    assert source_key(119, bill) == "us-119-hres-991"
    assert parse_source_key("us-119-hres-991") == (119, bill)
