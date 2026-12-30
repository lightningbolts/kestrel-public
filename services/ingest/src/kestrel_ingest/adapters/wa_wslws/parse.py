"""Parse WSLWS XML payloads into a BillSnapshot (spec section 5, step 2).

WSLWS publishes local Pacific times with no offset ('2026-02-12T00:00:00'). The parser
attaches America/Los_Angeles and takes legislative dates through
kestrel_ingest.dates.legislative_date (AGENTS.md rule 7).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.history import LOWER, UPPER, Line, annotate, merge
from kestrel_ingest.adapters.wa_wslws.votes import parse_roll_calls
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.identity import WA, parse_wa_bill_id
from kestrel_ingest.snapshot import (
    BillSnapshot,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "wa-wslws"
TZ = "America/Los_Angeles"
_ZONE = ZoneInfo(TZ)
_NS = {"w": endpoints.NS}
_NO_DATE = "0001-01-01T00:00:00"

AGENCY_CHAMBER = {"House": LOWER, "Senate": UPPER}

# ShortLegislationType -> Open Civic Data bill classification.
CLASSIFICATION = {
    "B": "bill",
    "R": "resolution",
    "CR": "concurrent resolution",
    "JR": "joint resolution",
    "JM": "joint memorial",
    "GA": "appointment",
}


class NotABill(Exception):
    """A measure the adapter does not store as a bill (initiatives, decision 0003)."""


def local_time(text: str) -> datetime:
    """A WSLWS timestamp, which is Pacific local time without an offset."""
    return datetime.fromisoformat(text).replace(tzinfo=_ZONE)


def local_date(text: str) -> date:
    return legislative_date(local_time(text), TZ)


def _text(el: ET.Element, path: str) -> str:
    found = el.find(path, _NS)
    return (found.text or "").strip() if found is not None and found.text else ""


def biennium_identifier(biennium: str) -> str:
    """'2025-26' -> '2025-2026', the core.sessions identifier."""
    start = int(biennium[:4])
    return f"{start}-{start + 1}"


def _history_lines(xml: bytes) -> list[list[Line]]:
    blocks: list[list[Line]] = []
    last_id = None
    for el in ET.fromstring(xml).findall("w:LegislativeStatus", _NS):
        bill_id = _text(el, "w:BillId")
        if bill_id != last_id:
            blocks.append([])
            last_id = bill_id
        blocks[-1].append(
            Line(
                local_date(_text(el, "w:ActionDate")), " ".join(_text(el, "w:HistoryLine").split())
            )
        )
    return blocks


def _effective_and_chapter(lines: list[Line]) -> tuple[date | None, str | None]:
    effective = chapter = None
    for line in lines:
        if m := re.match(r"^Effective date (\d{1,2})/(\d{1,2})/(\d{4})", line.text):
            effective = date(int(m[3]), int(m[1]), int(m[2]))
        if m := re.match(r"^Chapter (\d+), (\d{4}) Laws", line.text):
            chapter = f"Chapter {m[1]}, Laws of {m[2]}"
    return effective, chapter


def _versions(xml: bytes, number: int) -> list[VersionSnap]:
    versions = []
    name_re = re.compile(rf"^{number}(?![0-9])")
    for el in ET.fromstring(xml).findall("w:LegislativeDocument", _NS):
        name = _text(el, "w:Name")
        if not name_re.match(name):
            continue  # namedLike is a prefix match: 1710 also finds 17100
        url = _text(el, "w:PdfUrl") or _text(el, "w:HtmUrl")
        created = _text(el, "w:PdfCreateDate") or _text(el, "w:HtmCreateDate")
        versions.append(
            VersionSnap(
                source_version_key=name,
                version_label=_text(el, "w:ShortFriendlyName") or name,
                note=_text(el, "w:LongFriendlyName") or None,
                version_date=local_date(created) if created and created != _NO_DATE else None,
                url=url,
                media_type="application/pdf" if url.lower().endswith(".pdf") else "text/html",
            )
        )
    return versions


def _sponsors(xml: bytes) -> list[SponsorSnap]:
    sponsors = []
    for el in ET.fromstring(xml).findall("w:Sponsor", _NS):
        kind = {"Primary": "primary", "Secondary": "cosponsor"}.get(
            _text(el, "w:Type"), "cosponsor"
        )
        sponsors.append(
            SponsorSnap(
                name_raw=_text(el, "w:Name"),
                kind=kind,  # type: ignore[arg-type]
                ordinal=int(_text(el, "w:Order") or 0),
                # The same Id every roll call carries as MemberId (roster.py).
                source_member_id=_text(el, "w:Id") or None,
                chamber_id=AGENCY_CHAMBER.get(_text(el, "w:Agency")),
            )
        )
    return sponsors


_ITEM_KIND = {
    "Public": "public_hearing",
    "Executive": "executive_action",
    "Work Session": "work_session",
}


def _hearings(xml: bytes) -> list[HearingSnap]:
    by_agenda: dict[str, dict[str, object]] = {}
    for el in ET.fromstring(xml).findall("w:Hearing", _NS):
        meeting = el.find("w:CommitteeMeeting", _NS)
        if meeting is None:
            continue
        agenda = _text(meeting, "w:AgendaId")
        committee = meeting.find("w:Committees/w:Committee", _NS)
        agency = _text(meeting, "w:Agency")
        entry = by_agenda.setdefault(
            agenda,
            {
                "source_key": f"{SOURCE}:agenda:{agenda}",
                "chamber_id": AGENCY_CHAMBER.get(agency),
                "committee_source_key": f"{SOURCE}:committee:{_text(committee, 'w:Id')}"
                if committee is not None
                else None,
                "committee_name": _text(committee, "w:LongName") if committee is not None else None,
                "kind": "joint_committee" if agency == "Joint" else "committee",
                "starts_at": local_time(_text(meeting, "w:Date")),
                "location": ", ".join(
                    p for p in (_text(meeting, "w:Room"), _text(meeting, "w:Building")) if p
                )
                or None,
                "status": "cancelled" if _text(meeting, "w:Cancelled") == "true" else "scheduled",
                "items": [],
            },
        )
        items = entry["items"]
        assert isinstance(items, list)
        items.append(
            HearingItemSnap(
                item_kind=_ITEM_KIND.get(_text(el, "w:HearingType"), "other"),  # type: ignore[arg-type]
                description=_text(el, "w:HearingTypeDescription") or None,
            )
        )
    return [HearingSnap.model_validate(h) for h in by_agenda.values()]


def parse_bill(parts: Mapping[str, bytes], biennium: str) -> BillSnapshot:
    """One bill from its payloads: legislation, history, sponsors, rollcalls, hearings,
    documents. Raises NotABill for an initiative."""
    leg = ET.fromstring(parts["legislation"]).findall("w:Legislation", _NS)
    if not leg:
        raise ValueError("legislation payload has no Legislation element")
    first, latest = leg[0], leg[-1]
    first_id = _text(first, "w:BillId")
    if _text(first, "w:ShortLegislationType/w:ShortLegislationType") == "I":
        raise NotABill(first_id)
    bill = parse_wa_bill_id(first_id)
    origin = AGENCY_CHAMBER.get(_text(first, "w:OriginalAgency"))
    lines = merge(_history_lines(parts["history"]))
    effective, chapter = _effective_and_chapter(lines)
    introduced = _text(first, "w:IntroducedDate")
    short_type = _text(first, "w:ShortLegislationType/w:ShortLegislationType")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{biennium}/{bill.identifier}",
        jurisdiction_id=WA,
        session_identifier=biennium_identifier(biennium),
        bill_type=bill.bill_type,
        base_number=bill.base_number,
        identifier=bill.identifier,
        origin_chamber_id=origin,
        title=_text(latest, "w:LongDescription") or _text(latest, "w:ShortDescription") or first_id,
        short_title=_text(latest, "w:ShortDescription") or None,
        description=_text(latest, "w:LegalTitle") or None,
        classification=(CLASSIFICATION.get(short_type, "bill"),),
        introduced_on=local_date(introduced) if introduced and introduced != _NO_DATE else None,
        effective_on=effective,
        session_law_cite=chapter,
        actions=tuple(annotate(lines, origin)),
        versions=tuple(_versions(parts["documents"], bill.base_number))
        if "documents" in parts
        else (),
        sponsors=tuple(_sponsors(parts["sponsors"])),
        votes=tuple(parse_roll_calls(parts["rollcalls"], biennium, bill.bill_type)),
        hearings=tuple(_hearings(parts["hearings"])),
    )


def current_biennium(today: date) -> str:
    """'2025-26' for 2025 and 2026. From December of an even year, the next biennium: bills
    for it are prefiled in December."""
    start = today.year if today.year % 2 else today.year - 1
    if today.year % 2 == 0 and today.month == 12:
        start = today.year + 1
    return f"{start}-{(start + 1) % 100:02d}"
