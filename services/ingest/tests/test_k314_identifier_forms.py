"""Decision 0387: the older Open States identifier forms, read to the fast adapters' keys.

Every identifier is from the 2026-11 Open States dump (fixtures/k314/identifiers.json). For each
state with a fast adapter, the Open States form and the fast adapter's own parse of the same
bill must give one BillKey (AGENTS.md rule 6).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from kestrel_ingest.adapters.co_leg import parse as co
from kestrel_ingest.adapters.ga_legis import parse as ga
from kestrel_ingest.adapters.ut_legislature import parse as ut
from kestrel_ingest.adapters.vt_legislature import parse as vt
from kestrel_ingest.identity import BillKey
from kestrel_ingest.openstates.identifiers import (
    NotABill,
    openstates_bill_key,
    parse_openstates_identifier,
)
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS

FIXTURE = json.loads((Path(__file__).parent / "fixtures/k314/identifiers.json").read_text())
BILLS: dict[str, list[list[str]]] = FIXTURE["bills"]

# Nevada's earlier-session bills taken up again ('AB 74-82' in session 83), Oklahoma's
# 'SB 318X' and 'SB 0': not settled from the source, so still rejected (decision 0387).
_NV_DRAFT = re.compile(r"^BDR ")


def _rows(abbr: str) -> list[tuple[str, str]]:
    return [(s, i) for s, i in BILLS[abbr]]


def _key(abbr: str, session: str, chamber: str, raw: str) -> tuple[BillKey, str]:
    key, parsed = openstates_bill_key(JURISDICTIONS[abbr].id, abbr, session, chamber, raw)
    return key, parsed.identifier


# --- the task's examples ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("abbr", "session", "raw", "bill_type", "number", "display"),
    [
        ("co", "2017A", "HB 17-1186", "HB", 1186, "HB 1186"),
        ("co", "2020B", "HB 20B-1009", "HB", 1009, "HB 1009"),
        ("co", "2020A", "SB 20-064", "SB", 64, "SB 64"),
        ("co", "2018A", "SJM 18-007", "SJM", 7, "SJM 7"),
        ("co", "2024A", "HB 24-1001", "HB", 1001, "HB 1001"),
        ("co", "2024B", "HB 24B-1001", "HB", 1001, "HB 1001"),
        ("ut", "2019", "H.B. 8", "HB", 8, "HB 8"),
        ("ut", "2019", "S.J.R. 3", "SJR", 3, "SJR 3"),
        ("ut", "2020S3", "H.B. 3001", "HB", 3001, "HB 3001"),
        ("ut", "2018S2", "S.R. 2001", "SR", 2001, "SR 2001"),
        ("vt", "2017-2018", "H. 241", "H", 241, "H 241"),
        ("vt", "2017-2018", "S. 3", "S", 3, "S 3"),
        ("vt", "2017-2018", "J.R.H. 4", "JRH", 4, "JRH 4"),
        ("vt", "2017-2018", "J.R.S. 7", "JRS", 7, "JRS 7"),
        ("vt", "2018ss1", "H.C.R. 5", "HCR", 5, "HCR 5"),
        ("ga", "2018_ss", "HB 5EX", "HB", 5, "HB 5"),
        ("ga", "2018_ss", "SR 1EX", "SR", 1, "SR 1"),
    ],
)
def test_examples_parse(
    abbr: str, session: str, raw: str, bill_type: str, number: int, display: str
) -> None:
    parsed = parse_openstates_identifier(abbr, raw, session)
    assert (parsed.bill_type, parsed.base_number, parsed.identifier) == (
        bill_type,
        number,
        display,
    )
    assert parsed.chamber_id is None and not parsed.substitute


@pytest.mark.parametrize(
    ("abbr", "session", "raw"),
    [
        ("nv", "84", "BDR 7-589"),
        ("nv", "84", "BDR S -47"),
        ("nv", "84", "BDR 72"),
        ("wy", "2027", "27LSO-0123"),
    ],
)
def test_drafts_are_not_bills(abbr: str, session: str, raw: str) -> None:
    with pytest.raises(NotABill):
        parse_openstates_identifier(abbr, raw, session)


@pytest.mark.parametrize(
    ("abbr", "session", "raw"),
    [
        ("nv", "83", "AB 74-82"),
        ("nv", "83", "SB 262-82"),
        ("nv", "82", "AB 65-2021"),
        ("nv", "81", "AJR 1-2020SPECIAL32"),
        ("ok", "2021", "SB 318X"),
        ("ok", "2023", "SB 0"),
    ],
)
def test_unsettled_forms_are_still_rejected(abbr: str, session: str, raw: str) -> None:
    with pytest.raises(ValueError, match="not an Open States bill identifier") as caught:
        parse_openstates_identifier(abbr, raw, session)
    assert not isinstance(caught.value, NotABill)


# --- the session must match the form ---------------------------------------------------------


@pytest.mark.parametrize(
    ("abbr", "session", "raw"),
    [
        ("co", "2018A", "HB 17-1186"),  # another year's number
        ("co", "2020A", "HB 20B-1009"),  # an extraordinary session's number in the regular one
        ("co", "2020B", "HB 20-1009"),  # and the reverse
        ("ga", "2017_18", "HB 5EX"),  # a special session's number in the regular session
        ("ga", "2018_ss", "HB 5X"),
        ("ut", "2019", "H.B.8.1"),
        ("wy", "2027", "BDR 7-589"),  # a Nevada draft form in another state
        ("co", "2026A", "LSO-0123"),
    ],
)
def test_forms_outside_their_session_or_state_are_rejected(
    abbr: str, session: str, raw: str
) -> None:
    with pytest.raises(ValueError) as caught:
        parse_openstates_identifier(abbr, raw, session)
    assert not isinstance(caught.value, NotABill)


# --- every recorded row, against the fast adapter --------------------------------------------


@pytest.mark.parametrize(("session", "raw"), _rows("co"))
def test_colorado_matches_co_leg(session: str, raw: str) -> None:
    bill = co.parse_bill_id(raw.replace(" ", ""))
    key, display = _key("co", session, bill.chamber_id, raw)
    assert key == BillKey(
        co.CO, bill.session_identifier, bill.chamber_id, bill.bill_type, bill.number
    )
    assert display == bill.identifier


def _ut_session_id(session: str) -> str:
    """Open States '2019' is the site's general session '2019GS'; '2020S3' is the same."""
    return f"{session}GS" if session.isdigit() else session


@pytest.mark.parametrize(("session", "raw"), _rows("ut"))
def test_utah_matches_ut_legislature(session: str, raw: str) -> None:
    letters, digits = raw.replace(" ", "").replace(".", " ").split()[:-1], raw.split()[-1]
    bill_type, base = ut.split_number(ut.bill_code("".join(letters), int(digits)))
    chamber = ut.CHAMBER[bill_type[0]]
    key, display = _key("ut", session, chamber, raw)
    assert key == BillKey(
        ut.UT, ut.session_identifier(_ut_session_id(session)), chamber, bill_type, base
    )
    assert display == f"{bill_type} {base}"


@pytest.mark.parametrize(("session", "raw"), _rows("vt"))
def test_vermont_matches_vt_legislature(session: str, raw: str) -> None:
    ref = vt.parse_bill(raw.replace(" ", ""))
    assert ref is not None
    parsed = parse_openstates_identifier("vt", raw, session)
    assert (parsed.bill_type, parsed.base_number) == (ref.bill_type, ref.number)


@pytest.mark.parametrize(("session", "raw"), _rows("ga"))
def test_georgia_matches_ga_legis(session: str, raw: str) -> None:
    m = ga._MEASURE.match(raw)
    assert m is not None and m[3] == "EX"
    library = f"{session[:4]}EX"
    assert ga.session_identifier(library) == session
    chamber = ga.CHAMBER[1 if m[1][0] == "H" else 2]
    key, display = _key("ga", session, chamber, raw)
    assert key == BillKey(ga.GA, session, chamber, m[1], int(m[2]))
    assert display == f"{m[1]} {int(m[2])}"


@pytest.mark.parametrize(("session", "raw"), _rows("nv") + _rows("wy"))
def test_nevada_and_wyoming_rows(session: str, raw: str) -> None:
    abbr = "wy" if "LSO" in raw else "nv"
    if abbr == "wy" or _NV_DRAFT.match(raw):
        with pytest.raises(NotABill):
            parse_openstates_identifier(abbr, raw, session)
    else:
        with pytest.raises(ValueError) as caught:
            parse_openstates_identifier(abbr, raw, session)
        assert not isinstance(caught.value, NotABill)


def test_fixture_covers_every_state() -> None:
    assert set(BILLS) == {"co", "ga", "nv", "ok", "ut", "vt", "wy"}
