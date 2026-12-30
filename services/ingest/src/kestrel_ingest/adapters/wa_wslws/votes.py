"""Washington roll calls (GetRollCalls) into VoteSnap rows. The mapping is decision 0003.

WSLWS gives the motion text, the counts, and each member's vote, but not the result. The
result is computed from the counts and the threshold the motion needs.

| Motion | motion_kind | direction | threshold |
| --- | --- | --- | --- |
| Any "Final Passage" motion | passage | +1 | majority_elected (two_thirds_elected for HJR, SJR) |
| "2105  Penner  Pg 7 Ln 26" (amendment, sponsor, page, line) | amendment | none | majority_voting |
| A veto override | override | +1 | two_thirds_present |
| Anything else | other | none | other (result left empty) |
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.history import LOWER, UPPER
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

_NS = {"w": endpoints.NS}
_ZONE_NAME = "America/Los_Angeles"
_ZONE = ZoneInfo(_ZONE_NAME)

AGENCY_CHAMBER = {"House": LOWER, "Senate": UPPER}
SEATS = {LOWER: 98, UPPER: 49}
TWO_THIRDS_TYPES = {"HJR", "SJR"}  # constitutional amendments, Article XXIII section 1

POSITION: dict[str, CastPosition] = {
    "Yea": "aye",
    "Yes": "aye",
    "Y": "aye",
    "Nay": "nay",
    "No": "nay",
    "N": "nay",
    "Absent": "absent",
    "Excused": "excused",
}
_COUNTS = {"YeaVotes": "aye", "NayVotes": "nay", "AbsentVotes": "absent", "ExcusedVotes": "excused"}

_AMENDMENT = re.compile(r"^\d+\s+\S.*\bPg\s+\d+\s+Ln\s+\d+")
_OVERRIDE = re.compile(r"veto", re.IGNORECASE)
_PASSAGE = re.compile(r"final passage", re.IGNORECASE)


def _text(el: ET.Element, path: str) -> str:
    found = el.find(path, _NS)
    return (found.text or "").strip() if found is not None else ""


def motion_rule(motion: str, bill_type: str) -> tuple[str, int | None, str]:
    """(motion_kind, direction, threshold) for a WSLWS motion."""
    if _OVERRIDE.search(motion):
        return "override", 1, "two_thirds_present"
    if _PASSAGE.search(motion):
        threshold = "two_thirds_elected" if bill_type in TWO_THIRDS_TYPES else "majority_elected"
        return "passage", 1, threshold
    if _AMENDMENT.match(motion):
        return "amendment", None, "majority_voting"
    return "other", None, "other"


def result(threshold: str, chamber_id: str, aye: int, nay: int) -> str | None:
    """pass or fail from the counts, or None when the threshold has no rule."""
    seats = SEATS[chamber_id]
    if threshold == "majority_elected":
        passed = aye * 2 > seats
    elif threshold == "two_thirds_elected":
        passed = aye * 3 >= seats * 2
    elif threshold == "majority_voting":
        passed = aye > nay
    elif threshold == "two_thirds_present":
        passed = aye * 3 >= (aye + nay) * 2
    else:
        return None
    return "pass" if passed else "fail"


def parse_roll_calls(xml: bytes, biennium: str, bill_type: str) -> list[VoteSnap]:
    votes = []
    for el in ET.fromstring(xml).findall("w:RollCall", _NS):
        agency = _text(el, "w:Agency")
        chamber = AGENCY_CHAMBER[agency]
        sequence = _text(el, "w:SequenceNumber")
        motion = " ".join(_text(el, "w:Motion").split())
        voted_on = legislative_date(
            datetime.fromisoformat(_text(el, "w:VoteDate")).replace(tzinfo=_ZONE), _ZONE_NAME
        )
        kind, direction, threshold = motion_rule(motion, bill_type)
        counts = {key: int(_text(el, f"w:{tag}/w:Count") or 0) for tag, key in _COUNTS.items()}
        casts = tuple(
            CastSnap(
                name_raw=_text(v, "w:Name"),
                position=POSITION[_text(v, "w:VOte")],
                source_member_id=_text(v, "w:MemberId") or None,
            )
            for v in el.findall("w:Votes/w:Vote", _NS)
        )
        votes.append(
            VoteSnap(
                source_key=f"wa-wslws:{biennium}:{agency}:{sequence}:{voted_on.isoformat()}",
                chamber_id=chamber,
                day_seq=int(sequence) if sequence else None,
                voted_on=voted_on,
                motion=motion,
                motion_kind=kind,  # type: ignore[arg-type]
                direction=direction,  # type: ignore[arg-type]
                threshold=threshold,  # type: ignore[arg-type]
                record_kind="roll_call",
                result=result(threshold, chamber, counts["aye"], counts["nay"]),  # type: ignore[arg-type]
                reported_counts=counts,
                casts=casts,
            )
        )
    return votes
