"""The Bills Passed lists of legislature.vermont.gov (K-156, decision 0246).

The page `/bill/passed/<year>` is an empty shell. Its three tables fill in the browser from
`/bill/loadBillsPassed/<year>/house`, `/senate` and `/both`, which answer JSON. robots.txt does
not disallow that path (it disallows `loadBillDetailedStatus`, `loadBillRollCalls`,
`loadBillRollCallDetails` and `loadBillsIntroduced`). Each row is a bill one chamber passed:

    {"ChamberCode": "H", "SortMeetingDate": "4/17/2026", "BillNumber": "H.955",
     "Title": "An act relating to ...", "ActNo": "170", "ActLink": "Documents/...", ...}

`SortMeetingDate` is the day that chamber passed it, in Vermont's own time (rule 7);
`ChamberCode` is the bill's chamber of origin. The House list holds Senate bills the House passed
too, and the other way round. An empty list is `{"data": ""}`.

The site documents none of this, so the parser checks the shape and raises `ShapeChanged` rather
than guess (decision 0149, section 1, rule 9).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from kestrel_ingest.adapters.vt_legislature.parse import BASE, BillRef, parse_bill

SOURCE = "vt-legislature-milestones"  # ingest.runs.adapter, ingest.cursors and the hint source
LISTS = {"house": "vt-lower", "senate": "vt-upper"}  # list -> the chamber that passed the bill
CHAMBER_NAME = {"vt-lower": "House", "vt-upper": "Senate"}
_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_UNDOTTED = re.compile(r"^([A-Z]+)\.\s*(\d+)$")  # 'PR.3', a proposal of amendment


class ShapeChanged(Exception):
    """The list no longer looks as recorded: stop instead of writing bad rows."""


def passed_url(year: int, which: str) -> str:
    return f"{BASE}/bill/loadBillsPassed/{year}/{which}"


@dataclass(frozen=True)
class Passed:
    bill: BillRef
    number: str  # the site's own 'H.955'
    chamber_id: str  # the chamber that passed it
    acted_on: date
    act: str | None  # the act number once the bill is law

    @property
    def description(self) -> str:
        return f"Passed the {CHAMBER_NAME[self.chamber_id]}"

    @property
    def source_ref(self) -> str:
        return f"{self.chamber_id}:{self.number}"


def _date(text: str) -> date:
    m = _DATE.match(text.strip())
    if m is None:
        raise ShapeChanged(f"SortMeetingDate {text!r} is not M/D/YYYY")
    return date(int(m[3]), int(m[1]), int(m[2]))


def bill_of(number: str) -> BillRef | None:
    """'H.955' -> H 955, 'J.R.S.56' -> JRS 56, and 'PR.3' -> PR 3: the type is the letters
    without their dots, as Open States splits the number."""
    m = _UNDOTTED.match(number)
    return BillRef(m[1], int(m[2])) if m else parse_bill(number)


def parse_passed(body: bytes, which: str) -> list[Passed]:
    """Every row of one list. A row with no bill number we can read is a changed shape."""
    if which not in LISTS:
        raise ValueError(which)
    try:
        doc: Any = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    if not isinstance(doc, dict) or "data" not in doc:
        raise ShapeChanged("no 'data' key")
    rows = doc["data"]
    if rows == "" or rows is None:
        return []
    if not isinstance(rows, list):
        raise ShapeChanged("'data' is not a list")
    out: list[Passed] = []
    for row in rows:
        if not isinstance(row, dict) or not {"BillNumber", "SortMeetingDate"} <= set(row):
            raise ShapeChanged(f"a row without BillNumber or SortMeetingDate: {row!r}"[:200])
        number = str(row["BillNumber"]).strip()
        bill = bill_of(number)
        if bill is None:
            raise ShapeChanged(f"bill number {number!r}")
        act = str(row.get("ActNo") or "").strip() or None
        out.append(Passed(bill, number, LISTS[which], _date(str(row["SortMeetingDate"])), act))
    return out
