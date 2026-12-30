"""Bill identity (AGENTS.md rule 6, spec section 5).

A bill's key is its jurisdiction, its two-year session, its chamber, and its base number. The
key also carries the bill type, because schema.sql makes (session_id, bill_type, base_number)
unique: Congress numbers each type on its own (H.R. 1 and H.Res. 1 are two bills). In
Washington each chamber numbers all its measures from one sequence, so the type adds nothing
there but does no harm.

Washington prefixes (S, 2S, E, ES, E2S, and so on) are version labels, not parts of the key:
ESSB 5001 and SB 5001 are one bill. Numbers restart each biennium: HB 1000 of 2025 and HB 1000
of 2027 are two bills.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

WA = "ocd-jurisdiction/country:us/state:wa/government"
CA = "ocd-jurisdiction/country:us/state:ca/government"
MS = "ocd-jurisdiction/country:us/state:ms/government"  # the K-124 fast adapter
ND = "ocd-jurisdiction/country:us/state:nd/government"

# Washington measure types and the chamber that numbers them.
WA_BILL_TYPES = {
    "HB": "wa-lower",  # House Bill
    "HJM": "wa-lower",  # House Joint Memorial
    "HJR": "wa-lower",  # House Joint Resolution
    "HCR": "wa-lower",  # House Concurrent Resolution
    "HR": "wa-lower",  # House Resolution
    "SB": "wa-upper",  # Senate Bill
    "SJM": "wa-upper",  # Senate Joint Memorial
    "SJR": "wa-upper",  # Senate Joint Resolution
    "SCR": "wa-upper",  # Senate Concurrent Resolution
    "SR": "wa-upper",  # Senate Resolution
    "SGA": "wa-upper",  # Senate Gubernatorial Appointment
}

# [n]E = (nth) engrossed, [n]S = (nth) substitute, then the type: E2SSB, 2SHB, ESHB, SB.
_TYPES = "|".join(sorted(WA_BILL_TYPES, key=len, reverse=True))
_WA_ID = re.compile(
    rf"^(?P<eng>(?P<eng_n>[2-9])?E)?(?P<sub>(?P<sub_n>[2-9])?S)?(?P<type>{_TYPES})\s*(?P<num>[1-9]\d*)$"
)


@dataclass(frozen=True)
class BillKey:
    jurisdiction_id: str
    session_identifier: str  # core.sessions.identifier of the numbering session: '2025-2026', '119'
    chamber_id: str
    bill_type: str
    base_number: int


@dataclass(frozen=True)
class WaBillId:
    bill_type: str  # 'SB'
    base_number: int  # 5001
    version_label: str  # 'ESSB', as the source wrote it, in upper case
    engrossed: int  # 0 = not engrossed, 1 = engrossed, 2 = second engrossed, ...
    substitute: int  # 0 = original text, 1 = substitute, 2 = second substitute, ...

    @property
    def chamber_id(self) -> str:
        return WA_BILL_TYPES[self.bill_type]

    @property
    def identifier(self) -> str:
        """Display form without the version prefix, for core.bills.identifier: 'SB 5001'."""
        return f"{self.bill_type} {self.base_number}"


def parse_wa_bill_id(raw: str) -> WaBillId:
    """Split a Washington bill id such as 'E2SSB 5002' into its key parts and version label."""
    text = " ".join(raw.split()).upper()
    match = _WA_ID.match(text)
    if not match:
        raise ValueError(f"not a Washington bill id: {raw!r}")
    eng, sub = match["eng"], match["sub"]
    return WaBillId(
        bill_type=match["type"],
        base_number=int(match["num"]),
        version_label=f"{eng or ''}{sub or ''}{match['type']}",
        engrossed=0 if not eng else int(match["eng_n"] or 1),
        substitute=0 if not sub else int(match["sub_n"] or 1),
    )


def wa_biennium(year: int) -> str:
    """The Washington biennium a calendar year belongs to. Bienniums start in odd years."""
    start = year if year % 2 == 1 else year - 1
    return f"{start}-{start + 1}"


def wa_bill_key(raw: str, year: int) -> BillKey:
    """The key of a Washington bill id seen in a given session year."""
    parsed = parse_wa_bill_id(raw)
    return BillKey(
        jurisdiction_id=WA,
        session_identifier=wa_biennium(year),
        chamber_id=parsed.chamber_id,
        bill_type=parsed.bill_type,
        base_number=parsed.base_number,
    )
