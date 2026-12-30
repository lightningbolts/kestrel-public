"""Parse the Senate LIS daily floor activity file (K-151, decision 0244).

`https://www.senate.gov/legislative/LIS/floor_activity/<MM_DD_YYYY>_Senate_Floor.xml` is one file
per legislative day, posted by the Secretary of the Senate's Legislative Information System the
next business morning (about 8:45 to 9:40 AM Eastern) and sometimes edited later. From 2026 the
files sit at the folder root; files through 2025 sit in a year folder. A day with no file
redirects to senate.gov's "file not found" page, which answers 200 with HTML.

The root `daily_senate_floor_activity` holds the Congress, the session, the day
(`date_iso_8601`), and sections. Each `document` in a section is a measure (`docnum`
'H.R. 2347') or a nomination ('PN1272-4'), with one `document_status_text` per action, in
floor order, for example

    Passed Senate with an amendment by Yea-Nay Vote. 62 - 33. Record Vote Number: 270
    Failed of passage in Senate by Yea-Nay Vote. 48 - 51. Record Vote Number: 269
    Cloture on the measure invoked in Senate by Yea-Nay Vote. 65 - 31. Record Vote Number: 268

BILLSTATUS copies its Senate floor rows from LIS, so `pipeline.early.floor_kind` reads both. A
status line that names an outcome on the measure itself becomes a `Hint`. Amendments (nested
`document type="amendment_to_docnum"`), nominations, and procedural lines are skipped.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date

from kestrel_ingest.congress.identity import CongressBillId, parse_congress_bill_id
from kestrel_ingest.pipeline.early import floor_kind

SOURCE = "us-senate-floor"
SOURCE_LABEL = "Senate floor activity file"
BASE = "https://www.senate.gov/legislative/LIS/floor_activity"
ROOT = "daily_senate_floor_activity"


def floor_url(day: date) -> str:
    """The day's file. From 2026 at the folder root (decision 0151); earlier in a year folder."""
    folder = BASE if day.year >= 2026 else f"{BASE}/{day.year}"
    return f"{folder}/{day:%m_%d_%Y}_Senate_Floor.xml"


def is_floor_file(body: bytes) -> bool:
    """A real floor file, not the "file not found" page senate.gov redirects a missing day to."""
    head = body[:400].lstrip()
    return head.startswith(b"<?xml") and f"<{ROOT}".encode() in head


@dataclass(frozen=True)
class StatusLine:
    bill: CongressBillId
    ordinal: int  # the line's place in the file, from 1
    description: str  # the status text, spaces collapsed
    vote_number: int | None  # the Senate record vote, when there was one


@dataclass(frozen=True)
class FloorDay:
    day: date  # the legislative day (`date_iso_8601`, Eastern)
    congress: int
    session: int
    last_updated: str | None  # LIS's own edit time, '2026-11-20T09:32-05:00'
    lines: tuple[StatusLine, ...]  # every status line on a measure, in file order

    @property
    def votes(self) -> tuple[int, ...]:
        return tuple(sorted({v.vote_number for v in self.lines if v.vote_number is not None}))


@dataclass(frozen=True)
class Hint:
    bill: CongressBillId
    congress: int
    acted_on: date
    family: str
    prevailed: bool
    yeas: int | None
    nays: int | None
    description: str
    unique_id: str  # '<day>:<bill type><number>:<ordinal>', the line's place in the file


def _text(el: ET.Element | None) -> str:
    return "" if el is None else " ".join("".join(el.itertext()).split())


def _bill(doc: ET.Element) -> CongressBillId | None:
    """The measure from `docnum` ('H.R. 2347', 'S.Res. 952'). `document_prefix` is not the
    BILLSTATUS type code (S. 3589 carries `SN`, S.Res. 952 `SE`), so it is not used."""
    try:
        return parse_congress_bill_id(doc.findtext("docnum") or "")
    except ValueError:
        return None  # a nomination (PN1272-4), a treaty, or an amendment


def parse_floor(xml: bytes) -> FloorDay:
    if not is_floor_file(xml):
        raise ValueError("not a Senate floor activity file")
    root = ET.fromstring(xml)
    if root.tag != ROOT:
        raise ValueError(f"not a Senate floor activity file: <{root.tag}>")
    raw_day = (root.findtext("date_iso_8601") or "").strip()
    if not raw_day:
        raise ValueError("a floor activity file with no date")
    lines: list[StatusLine] = []
    # Only a section's own documents: an amendment is a nested document, and its status lines
    # are `amendment_status_text`, so a measure's lines never include an amendment's.
    for section in root.iter("section"):
        for doc in section.findall("document"):
            bill = _bill(doc)
            if bill is None:
                continue
            for status in doc.findall("document_status_text"):
                vote = (status.findtext("vote_number") or "").strip()
                lines.append(
                    StatusLine(
                        bill=bill,
                        ordinal=len(lines) + 1,
                        description=_text(status),
                        vote_number=int(vote) if vote.isdigit() else None,
                    )
                )
    return FloorDay(
        day=date.fromisoformat(raw_day),
        congress=int((root.findtext("congress") or "0").strip()),
        session=int((root.findtext("session") or "0").strip()),
        last_updated=(root.findtext("last_updated") or "").strip() or None,
        lines=tuple(lines),
    )


def hints(floor: FloorDay) -> list[Hint]:
    """The day's results on measures, in file order. Two results of one kind on one bill share a
    hint row; the later one wins (decision 0152)."""
    out = []
    for line in floor.lines:
        kind = floor_kind(line.description, ())
        if kind is None:
            continue
        out.append(
            Hint(
                bill=line.bill,
                congress=floor.congress,
                acted_on=floor.day,
                family=kind.family,
                prevailed=kind.prevailed,
                yeas=kind.yeas,
                nays=kind.nays,
                description=line.description,
                unique_id=f"{floor.day.isoformat()}:{line.bill.bill_type}{line.bill.base_number}"
                f":{line.ordinal}",
            )
        )
    return out
