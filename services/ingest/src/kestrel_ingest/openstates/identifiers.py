"""Open States bill identifiers to the shared bill key (kestrel_ingest.identity.BillKey).

Open States writes identifiers as letters, a space, and a number: 'HB 1234', 'SJR 3', 'A 1',
'LB 12'. The letters are the bill type. Washington goes through the Washington parser, so an
Open States 'HB 1000' and the fast adapter's '2SHB 1000' give the same key. The District of
Columbia puts the council period before the number ('B 26-0001'); the period is the session,
so it is dropped. Four more state forms are read (decision 0144), each checked against the
whole 2026-11 dump:

- Florida letters its special sessions (2026D) and writes the letter after the number:
  'HB 1D' is HB 1 of session 2026D. The letter must be the session's own last letter.
- Nebraska's 'LB 1001A' is the appropriation bill that goes with LB 1001, a separate bill, and
  'LR 10CA' is a constitutional amendment resolution. The suffix joins the bill type (LBA,
  LRCA), so LB 1001 and LB 1001A stay two bills.
- Michigan letters its joint resolutions: 'HJR A' to 'HJR Z', then 'HJR AA', 'HJR BB'. The
  letters give the number (A is 1, Z is 26, AA is 27, BB is 28).
- Missouri's substitutes ('SS SB 914', 'SS# 2 SB 1233', 'HCS SS# 2 SB 1233') are versions of
  the bill they name, like Washington's prefixes (rule 6), so they key to SB 914 or SB 1233.

Decision 0387 reads the older forms the 2026-11 dump still holds, each to the key the state's
fast adapter writes for the same bill:

- Colorado writes the year and session letter before the number: 'HB 17-1186' (2017A),
  'HB 20B-1009' (2020B). They are the session, so they must match the numbering session
  ('2017A', '2020B'; no letter is the regular session, A) and drop out, as co_leg does.
- Utah (to 2020) and Vermont (2017-2018) put periods in the bill type: 'H.B. 8', 'J.R.S. 7'.
  The periods drop out (HB 8, JRS 7), the form Open States uses from the next session on.
- Georgia's special sessions write 'HB 5EX'. EX names the session (ga_legis reads 'SR 1EX' of
  library 2026EX as SR 1 of 2026_ss), so it is read only in a '_ss' session and dropped.

Drafts are not bills: they carry no bill type, chamber, actions, or votes. They raise
NotABill and are counted, not stored: Iowa's Legislative Services Bureau drafts ('5362DP',
'5544XD'), Nevada's bill draft requests ('BDR 14-353', 'BDR S -421', 'BDR 72'), and Wyoming's
Legislative Service Office drafts ('27LSO-0052'). Anything else is rejected and counted,
never guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kestrel_ingest.identity import BillKey, parse_wa_bill_id

_GENERIC = re.compile(r"^(?P<type>[A-Z]+(?: [A-Z]+)*) ?0*(?P<num>[1-9]\d*)$")
_DC = re.compile(r"^(?P<type>[A-Z]+) ?\d{2}-0*(?P<num>[1-9]\d*)$")
_FL_SPECIAL = re.compile(r"^(?P<type>[A-Z]+) ?0*(?P<num>[1-9]\d*)(?P<letter>[A-Z])$")
_NE_SUFFIX = re.compile(r"^(?P<type>LB|LR) ?0*(?P<num>[1-9]\d*)(?P<suffix>A|CA)$")
_MI_LETTERED = re.compile(r"^(?P<type>[HS]JR) (?P<letters>(?P<letter>[A-Z])(?P=letter)*)$")
_MO_SUBSTITUTE = re.compile(r"^(?:[HS]CS )?SS(?:# ?\d+)? (?P<type>SB|SJR) ?0*(?P<num>[1-9]\d*)$")
_IA_DRAFT = re.compile(r"^\d+[A-Z]{2}$")
_CO_YEARED = re.compile(r"^(?P<type>[A-Z]+) ?(?P<yy>\d{2})(?P<letter>[A-Z]?)-0*(?P<num>[1-9]\d*)$")
_CO_SESSION = re.compile(r"^\d{2}(?P<yy>\d{2})(?P<letter>[A-Z])$")
_DOTTED = re.compile(r"^(?P<type>(?:[A-Z]{1,3}\.)+) ?0*(?P<num>[1-9]\d*)$")
_GA_SPECIAL = re.compile(r"^(?P<type>HB|HR|SB|SR) ?0*(?P<num>[1-9]\d*)EX$")
# Drafts by state: Iowa's in _IA_DRAFT, Nevada's bill draft requests, Wyoming's LSO numbers.
_DRAFTS = {
    "nv": re.compile(r"^BDR [A-Z0-9 -]+$"),
    "wy": re.compile(r"^\d+LSO-\d+$"),
}


class NotABill(ValueError):
    """An Open States row that is not a bill (an Iowa, Nevada, or Wyoming draft): counted, not
    an error."""


@dataclass(frozen=True)
class OsBillId:
    bill_type: str
    base_number: int
    identifier: str  # display form for core.bills.identifier
    chamber_id: str | None  # set when the identifier itself fixes the chamber (Washington)
    substitute: bool = False  # a version of another bill (Missouri's 'SS SB 914')


def parse_openstates_identifier(abbr: str, raw: str, session: str = "") -> OsBillId:
    """`session` is the numbering session's identifier; Florida's special letters need it."""
    text = " ".join(raw.split()).upper()
    if abbr == "wa":
        wa = parse_wa_bill_id(text)
        return OsBillId(wa.bill_type, wa.base_number, wa.identifier, wa.chamber_id)
    draft = _DRAFTS.get(abbr)
    if draft is not None and draft.match(text):
        raise NotABill(f"{abbr} draft, not a bill: {raw!r}")
    special = _state_form(abbr, text, session.upper())
    if special is not None:
        return special
    match = (_DC if abbr == "dc" else _GENERIC).match(text)
    if not match:
        if abbr == "ia" and _IA_DRAFT.match(text):
            raise NotABill(f"Iowa draft, not a bill: {raw!r}")
        raise ValueError(f"not an Open States bill identifier for {abbr}: {raw!r}")
    bill_type = match["type"].replace(" ", "")
    number = int(match["num"])
    return OsBillId(bill_type, number, f"{bill_type} {number}", None)


def _state_form(abbr: str, text: str, session: str) -> OsBillId | None:
    if abbr == "fl":
        m = _FL_SPECIAL.match(text)
        if m and session[-1:] == m["letter"]:
            number = int(m["num"])
            return OsBillId(m["type"], number, f"{m['type']} {number}{m['letter']}", None)
    elif abbr == "ne":
        m = _NE_SUFFIX.match(text)
        if m:
            number = int(m["num"])
            return OsBillId(
                m["type"] + m["suffix"], number, f"{m['type']} {number}{m['suffix']}", None
            )
    elif abbr == "mi":
        m = _MI_LETTERED.match(text)
        if m:
            letters = m["letters"]
            number = 26 * (len(letters) - 1) + ord(letters[0]) - ord("A") + 1
            return OsBillId(m["type"], number, f"{m['type']} {letters}", None)
    elif abbr == "mo":
        m = _MO_SUBSTITUTE.match(text)
        if m:
            number = int(m["num"])
            return OsBillId(m["type"], number, f"{m['type']} {number}", None, substitute=True)
    elif abbr == "co":
        m, s = _CO_YEARED.match(text), _CO_SESSION.match(session)
        if m and s and m["yy"] == s["yy"] and (m["letter"] or "A") == s["letter"]:
            return _plain(m["type"], m["num"])
    elif abbr in ("ut", "vt"):
        m = _DOTTED.match(text)
        if m:
            return _plain(m["type"].replace(".", ""), m["num"])
    elif abbr == "ga":
        m = _GA_SPECIAL.match(text)
        if m and session.endswith("_SS"):
            return _plain(m["type"], m["num"])
    return None


def _plain(bill_type: str, num: str) -> OsBillId:
    number = int(num)
    return OsBillId(bill_type, number, f"{bill_type} {number}", None)


def openstates_bill_key(
    jurisdiction_id: str,
    abbr: str,
    numbering_identifier: str,
    origin_chamber_id: str | None,
    raw: str,
) -> tuple[BillKey, OsBillId]:
    parsed = parse_openstates_identifier(abbr, raw, numbering_identifier)
    chamber_id = parsed.chamber_id or origin_chamber_id
    if chamber_id is None:
        raise ValueError(f"no origin chamber for {abbr} {raw!r}")
    key = BillKey(
        jurisdiction_id=jurisdiction_id,
        session_identifier=numbering_identifier,
        chamber_id=chamber_id,
        bill_type=parsed.bill_type,
        base_number=parsed.base_number,
    )
    return key, parsed
