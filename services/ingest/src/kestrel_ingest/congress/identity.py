"""Congress bill identifiers (AGENTS.md rule 6, decision 0002 point 7).

Congress numbers each measure type on its own, so the type is part of the key: H.R. 1 and
H.Res. 1 are two bills. Numbers restart each Congress: H.R. 1 of the 118th and H.R. 1 of the
119th are two bills.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.identity import BillKey

# BILLSTATUS type code -> (chamber, display prefix, Open Civic Data classification)
TYPES: dict[str, tuple[str, str, str]] = {
    "HR": ("us-lower", "H.R.", "bill"),
    "S": ("us-upper", "S.", "bill"),
    "HJRES": ("us-lower", "H.J.Res.", "joint resolution"),
    "SJRES": ("us-upper", "S.J.Res.", "joint resolution"),
    "HCONRES": ("us-lower", "H.Con.Res.", "concurrent resolution"),
    "SCONRES": ("us-upper", "S.Con.Res.", "concurrent resolution"),
    "HRES": ("us-lower", "H.Res.", "resolution"),
    "SRES": ("us-upper", "S.Res.", "resolution"),
}
_ID = re.compile(rf"^({'|'.join(sorted(TYPES, key=len, reverse=True))})([1-9]\d*)$")
_SOURCE_KEY = re.compile(r"^us-([1-9]\d*)-([a-z]+)-([1-9]\d*)$")


@dataclass(frozen=True)
class CongressBillId:
    bill_type: str  # 'HR', 'HRES', ...
    base_number: int

    @property
    def chamber_id(self) -> str:
        return TYPES[self.bill_type][0]

    @property
    def identifier(self) -> str:
        """Display form for core.bills.identifier: 'H.R. 3427', 'H.Res. 5'."""
        return f"{TYPES[self.bill_type][1]} {self.base_number}"

    @property
    def classification(self) -> str:
        return TYPES[self.bill_type][2]

    @property
    def is_simple_resolution(self) -> bool:
        return self.bill_type in ("HRES", "SRES")


def parse_congress_bill_id(raw: str) -> CongressBillId:
    """Parse 'H.R. 3427', 'HR 3427', 'h.res.5', 'S. Con. Res. 3', or a BILLSTATUS type code
    followed by the number."""
    text = re.sub(r"[.\s]", "", raw).upper()
    match = _ID.match(text)
    if not match:
        raise ValueError(f"not a Congress bill id: {raw!r}")
    return CongressBillId(match[1], int(match[2]))


def source_key(congress: int, bill: CongressBillId) -> str:
    """The govinfo source key, as in spec section 4: 'us-119-hr-3427'."""
    return f"us-{congress}-{bill.bill_type.lower()}-{bill.base_number}"


def parse_source_key(key: str) -> tuple[int, CongressBillId]:
    match = _SOURCE_KEY.match(key)
    if not match:
        raise ValueError(f"not a Congress source key: {key!r}")
    return int(match[1]), parse_congress_bill_id(f"{match[2]}{match[3]}")


def congress_bill_key(raw: str, congress: int) -> BillKey:
    if congress < 1:
        raise ValueError(f"bad Congress number: {congress}")
    bill = parse_congress_bill_id(raw)
    return BillKey(
        jurisdiction_id=US,
        session_identifier=str(congress),
        chamber_id=bill.chamber_id,
        bill_type=bill.bill_type,
        base_number=bill.base_number,
    )
