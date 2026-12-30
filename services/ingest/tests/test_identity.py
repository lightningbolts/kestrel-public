"""Bill identity (AGENTS.md rule 6, spec section 5).

The key is jurisdiction, two-year session, chamber, and base number. Washington prefixes are
version labels, not parts of the key.
"""

import pytest
from kestrel_ingest.identity import WA, BillKey, parse_wa_bill_id, wa_biennium, wa_bill_key


def test_essb_and_sb_are_one_bill() -> None:
    assert wa_bill_key("ESSB 5001", 2025) == wa_bill_key("SB 5001", 2025)


def test_same_number_in_two_bienniums_is_two_bills() -> None:
    assert wa_bill_key("HB 1000", 2025) != wa_bill_key("HB 1000", 2027)


def test_bill_carries_over_within_a_biennium() -> None:
    assert wa_bill_key("HB 1000", 2025) == wa_bill_key("2SHB 1000", 2026)


def test_key_fields() -> None:
    assert wa_bill_key("E2SSB 5002", 2026) == BillKey(
        jurisdiction_id=WA,
        session_identifier="2025-2026",
        chamber_id="wa-upper",
        bill_type="SB",
        base_number=5002,
    )


@pytest.mark.parametrize(
    ("raw", "bill_type", "number", "label", "engrossed", "substitute"),
    [
        ("HB 1000", "HB", 1000, "HB", 0, 0),
        ("SB 5001", "SB", 5001, "SB", 0, 0),
        ("SHB 1000", "HB", 1000, "SHB", 0, 1),
        ("2SHB 1000", "HB", 1000, "2SHB", 0, 2),
        ("EHB 1000", "HB", 1000, "EHB", 1, 0),
        ("ESHB 1000", "HB", 1000, "ESHB", 1, 1),
        ("ESSB 5001", "SB", 5001, "ESSB", 1, 1),
        ("E2SSB 5002", "SB", 5002, "E2SSB", 1, 2),
        ("2E2SHB 1003", "HB", 1003, "2E2SHB", 2, 2),
        ("SSB 5004", "SB", 5004, "SSB", 0, 1),
        ("HJM 4000", "HJM", 4000, "HJM", 0, 0),
        ("SHJM 4001", "HJM", 4001, "SHJM", 0, 1),
        ("SJR 8200", "SJR", 8200, "SJR", 0, 0),
        ("ESJR 8201", "SJR", 8201, "ESJR", 1, 0),
        ("HCR 4400", "HCR", 4400, "HCR", 0, 0),
        ("SR 8600", "SR", 8600, "SR", 0, 0),
        ("SGA 9001", "SGA", 9001, "SGA", 0, 0),
        ("essb5001", "SB", 5001, "ESSB", 1, 1),
        ("  ESSB   5001 ", "SB", 5001, "ESSB", 1, 1),
    ],
)
def test_prefix_parser(
    raw: str, bill_type: str, number: int, label: str, engrossed: int, substitute: int
) -> None:
    parsed = parse_wa_bill_id(raw)
    assert parsed.bill_type == bill_type
    assert parsed.base_number == number
    assert parsed.version_label == label
    assert (parsed.engrossed, parsed.substitute) == (engrossed, substitute)
    assert parsed.identifier == f"{bill_type} {number}"


@pytest.mark.parametrize("raw", ["", "HB", "1000", "XB 1000", "HB 10a", "SS 5001", "HB 0"])
def test_prefix_parser_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_wa_bill_id(raw)


@pytest.mark.parametrize(
    ("year", "biennium"), [(2025, "2025-2026"), (2026, "2025-2026"), (2027, "2027-2028")]
)
def test_biennium(year: int, biennium: str) -> None:
    assert wa_biennium(year) == biennium
