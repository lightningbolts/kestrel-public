"""Open States identifiers give the same BillKey as the other parsers (AGENTS.md rule 6)."""

import pytest
from kestrel_ingest.identity import WA, wa_bill_key
from kestrel_ingest.openstates.identifiers import (
    NotABill,
    openstates_bill_key,
    parse_openstates_identifier,
)
from kestrel_ingest.openstates.numbering import OsSession, last_year, numbering_session

NE = "ocd-jurisdiction/country:us/state:ne/government"


def wa_key(raw: str, year: int, cls: str = "primary"):  # type: ignore[no-untyped-def]
    session = OsSession(f"{year}", "", cls, f"{year}-01-13", f"{year}-03-12")
    numbering = numbering_session("wa", session).identifier
    return openstates_bill_key(WA, "wa", numbering, None, raw)[0]


def test_washington_matches_the_fast_adapter_key() -> None:
    assert wa_key("HB 1000", 2025) == wa_bill_key("2SHB 1000", 2026)
    assert wa_key("SB 5001", 2026) == wa_bill_key("ESSB 5001", 2025)


def test_washington_special_session_numbers_in_its_biennium() -> None:
    assert wa_key("HB 1000", 2025, "special") == wa_key("HB 1000", 2026)


def test_washington_bienniums_are_two_bills() -> None:
    assert wa_key("HB 1000", 2025) != wa_key("HB 1000", 2027)


@pytest.mark.parametrize(
    ("abbr", "raw", "bill_type", "number", "display"),
    [
        ("tx", "HB 1", "HB", 1, "HB 1"),
        ("ny", "A 1234", "A", 1234, "A 1234"),
        ("ny", "s  0042", "S", 42, "S 42"),
        ("ne", "LB 12", "LB", 12, "LB 12"),
        ("nj", "ACR 5", "ACR", 5, "ACR 5"),
        ("mn", "HF 2", "HF", 2, "HF 2"),
        ("ca", "AB 10", "AB", 10, "AB 10"),
        ("ma", "H 4000", "H", 4000, "H 4000"),
        ("dc", "B 26-0001", "B", 1, "B 1"),
    ],
)
def test_parser(abbr: str, raw: str, bill_type: str, number: int, display: str) -> None:
    parsed = parse_openstates_identifier(abbr, raw)
    assert (parsed.bill_type, parsed.base_number, parsed.identifier) == (
        bill_type,
        number,
        display,
    )


@pytest.mark.parametrize("raw", ["HB 12A", "HB", "1234", "HB 0", "HB-1", ""])
def test_parser_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_openstates_identifier("tx", raw)


# State forms from the 2026-11 Open States dump (decision 0144).
@pytest.mark.parametrize(
    ("abbr", "raw", "session", "bill_type", "number", "display"),
    [
        # Florida: a special session's letter follows the number.
        ("fl", "HB 1D", "2026D", "HB", 1, "HB 1D"),
        ("fl", "SB 2A", "2025A", "SB", 2, "SB 2A"),
        ("fl", "HJR 1F", "2026F", "HJR", 1, "HJR 1F"),
        # Nebraska: the A bill and the constitutional amendment are their own bills.
        ("ne", "LB 1001A", "109", "LBA", 1001, "LB 1001A"),
        ("ne", "LR 10CA", "109", "LRCA", 10, "LR 10CA"),
        ("ne", "LB 1001", "109", "LB", 1001, "LB 1001"),
        # Michigan: lettered joint resolutions.
        ("mi", "HJR A", "2025-2026", "HJR", 1, "HJR A"),
        ("mi", "SJR K", "2025-2026", "SJR", 11, "SJR K"),
        ("mi", "HJR Z", "2023-2024", "HJR", 26, "HJR Z"),
        ("mi", "HJR AA", "2023-2024", "HJR", 27, "HJR AA"),
        ("mi", "HJR OO", "2023-2024", "HJR", 41, "HJR OO"),
        ("mi", "HB 4001", "2025-2026", "HB", 4001, "HB 4001"),
        # Missouri: a substitute is a version of the bill it names.
        ("mo", "SS SB 914", "2026", "SB", 914, "SB 914"),
        ("mo", "SS# 2 SB 1233", "2026", "SB", 1233, "SB 1233"),
        ("mo", "HCS SS# 2 SB 1233", "2026", "SB", 1233, "SB 1233"),
        ("mo", "SS SJR 87", "2026", "SJR", 87, "SJR 87"),
    ],
)
def test_state_forms(
    abbr: str, raw: str, session: str, bill_type: str, number: int, display: str
) -> None:
    parsed = parse_openstates_identifier(abbr, raw, session)
    assert (parsed.bill_type, parsed.base_number, parsed.identifier) == (
        bill_type,
        number,
        display,
    )


def test_missouri_substitute_keys_to_its_bill() -> None:
    mo = "ocd-jurisdiction/country:us/state:mo/government"
    plain, parsed_plain = openstates_bill_key(mo, "mo", "2026", "mo-upper", "SB 1233")
    sub, parsed_sub = openstates_bill_key(mo, "mo", "2026", "mo-upper", "SS# 2 SB 1233")
    assert plain == sub
    assert (parsed_plain.substitute, parsed_sub.substitute) == (False, True)


def test_michigan_letters_never_collide() -> None:
    letters = [chr(c) * n for n in (1, 2, 3) for c in range(ord("A"), ord("Z") + 1)]
    numbers = [parse_openstates_identifier("mi", f"HJR {x}").base_number for x in letters]
    assert numbers == list(range(1, 79))


@pytest.mark.parametrize(
    ("abbr", "raw", "session"),
    [
        ("fl", "HB 1D", "2026"),  # a letter in a regular session
        ("fl", "HB 1D", "2026C"),  # not the session's letter
        ("ne", "LB 1B", "109"),
        ("mi", "HJR AB", "2025-2026"),  # Michigan doubles letters, never mixes them
        ("mi", "HB A", "2025-2026"),
        ("tx", "HJR A", "2025"),  # Michigan only
    ],
)
def test_state_forms_reject(abbr: str, raw: str, session: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_openstates_identifier(abbr, raw, session)
    assert not isinstance(caught.value, NotABill)


@pytest.mark.parametrize("raw", ["5362DP", "5544XD", "1291HH", "1234XS", "1001YH"])
def test_iowa_drafts_are_not_bills(raw: str) -> None:
    with pytest.raises(NotABill):
        parse_openstates_identifier("ia", raw, "2025-2026")
    with pytest.raises(ValueError) as caught:
        parse_openstates_identifier("tx", raw)
    assert not isinstance(caught.value, NotABill)


def test_origin_chamber_comes_from_the_organization() -> None:
    key, _ = openstates_bill_key(NE, "ne", "109", "ne-legislature", "LB 1")
    assert (key.chamber_id, key.bill_type, key.base_number) == ("ne-legislature", "LB", 1)
    with pytest.raises(ValueError, match="no origin chamber"):
        openstates_bill_key(NE, "ne", "109", None, "LB 1")


def test_other_states_number_per_open_states_session() -> None:
    regular = OsSession("2025", "2025 Regular", "primary", "2025-01-14", "2025-06-02")
    special = OsSession("891", "89th 1st Special", "special", "2025-07-21", "2025-08-19")
    assert numbering_session("tx", regular).identifier == "2025"
    assert numbering_session("tx", regular).kind == "regular"
    assert numbering_session("tx", special).kind == "special"


@pytest.mark.parametrize(
    ("session", "expected"),
    [
        (OsSession("2023-2024", "", "primary", "2023-01-09", "2024-03-07"), 2024),
        (OsSession("891", "", "special", "2025-07-21", ""), 2025),
        (OsSession("2025", "", "primary", "", ""), 2025),
        # Alaska's '27' and Tennessee's '106' in the 2026-11 dump give no year anywhere.
        (OsSession("27", "", "", "", ""), None),
    ],
)
def test_last_year(session: OsSession, expected: int | None) -> None:
    assert last_year(session) == expected


# K-96 (decision 0116): Open States leaves some special sessions unclassified or files them as
# primary. These are rows of the staging dump (2026-11).
@pytest.mark.parametrize(
    "session",
    [
        OsSession("2026_ss", "2026 Special Session", "", "2026-06-17", "2026-12-13"),  # GA
        OsSession("2025s1", "2025, First Special Session", "primary", "2025-06-08", "2025-12-31"),
        OsSession("2024S3", "2024 Third Special Session", "", "2024-01-29", "2024-01-30"),  # OK
        OsSession("2017SS2", "2017 Second Special Session", "", "2017-12-18", "2018-04-19"),  # OK
        # Pennsylvania's spans two years, so it would otherwise be a biennium.
        OsSession("2023-2024S1", "2023-2024 Special Session #1", "primary", "2023-01-09", ""),
        # Named special, no identifier pattern (Oregon, Virginia).
        OsSession("2018 Special Session", "2018 Special Session", "", "2018-05-21", "2018-05-21"),
        OsSession("2020specialI", "2020, 1st Special Session", "", "2020-08-18", "2020-11-09"),
        # Identifier pattern, no "special session" in the name (Missouri, Louisiana).
        OsSession(
            "2025S2", "2025 2nd Extraordinary Session", "primary", "2025-09-03", "2025-09-13"
        ),
        OsSession("2023s1", "2023 First Extraordinary Session", "primary", "2023-01-30", ""),
    ],
)
def test_unclassified_special_sessions_are_special(session: OsSession) -> None:
    numbering = numbering_session("xx", session)
    assert numbering.kind == "special"
    assert numbering.identifier == session.identifier  # the bill key does not change


@pytest.mark.parametrize(
    "session",
    [
        OsSession("2025_26", "2025-2026 Regular Session", "", "2025-01-13", "2026-04-02"),  # GA
        OsSession("2025-2026", "2025-2026 Regular Session", "primary", "2025-01-14", "2026-05-20"),
        OsSession("2024", "2024 Regular Session", "", "2024-02-05", "2024-05-31"),  # OK
        # Alabama's and Kentucky's regular sessions end in s or S, but not s and a number.
        OsSession("2025rs", "2025 Regular Session", "primary", "2025-02-04", "2025-05-15"),
        OsSession("2026RS", "2026 Regular Session", "primary", "2026-01-06", "2026-04-15"),
        OsSession("2015os", "2015 Organizational Session", "primary", "2015-01-13", "2015-01-14"),
    ],
    ids=["ga", "mn", "ok", "al", "ky", "al-os"],
)
def test_regular_sessions_stay_regular(session: OsSession) -> None:
    assert numbering_session("xx", session).kind in ("regular", "biennium")
