"""Parse the House Clerk floor summary (K-106, decision 0153).

`https://clerk.house.gov/floor/<YYYYMMDD>.xml` is one file per legislative day, rewritten through
the day. Each `floor_action` carries the BILLSTATUS action code (`act-id`), the time to the
second (`action_time/@for-search`, Eastern), the bill it is on (`action_item`, when there is one),
and the Clerk's text, for example

    On motion to suspend the rules and pass the bill Agreed to by the Yeas and Nays:
    (2/3 required): 401 - 0 (Roll no. 327).
    On passage Passed by the Yeas and Nays: 392 - 18 (Roll no. 323).

BILLSTATUS copies its "House floor actions" rows from the Clerk, so `pipeline.early.floor_kind`
reads both: an action that names an outcome on the bill itself (passage, adoption, the motion to
recommit, agreeing to the Senate's amendment or a conference report) becomes a `Hint`.
Amendments, the previous question, motions to reconsider or table, debate, and adjournment are
skipped. A vote's roll call number comes from its link (`vote.asp?year=2026&rollnumber=327`).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime

from kestrel_ingest.congress.identity import CongressBillId, parse_congress_bill_id
from kestrel_ingest.pipeline.early import floor_kind

SOURCE = "us-house-floor"
SOURCE_LABEL = "House Clerk floor summary"
BASE = "https://clerk.house.gov/floor"

_ROLL = re.compile(r"year=(\d{4})&(?:amp;)?rollnumber=(\d+)", re.I)


def floor_url(day: date) -> str:
    return f"{BASE}/{day:%Y%m%d}.xml"


@dataclass(frozen=True)
class FloorAction:
    unique_id: str
    act_id: str
    acted_at: datetime  # Eastern wall time, naive, as the Clerk prints it
    item: str | None  # 'H.R. 7934', or None for an action on no bill
    description: str  # the Clerk's text, links reduced to their words
    rolls: tuple[tuple[int, int], ...]  # (year, roll number) the action links to

    @property
    def acted_on(self) -> date:
        return self.acted_at.date()


@dataclass(frozen=True)
class FloorDay:
    day: date  # the legislative day the file is named for
    congress: int
    session: int
    finished: bool  # the Clerk marks the day finished after adjournment
    actions: tuple[FloorAction, ...]  # oldest first

    @property
    def rolls(self) -> tuple[tuple[int, int], ...]:
        return tuple(sorted({r for a in self.actions for r in a.rolls}))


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
    unique_id: str  # the Clerk's id of the action


def _text(el: ET.Element | None) -> str:
    return "" if el is None else " ".join("".join(el.itertext()).split())


def _when(raw: str) -> datetime:
    return datetime.strptime(raw, "%Y%m%dT%H:%M:%S")


def parse_floor(xml: bytes) -> FloorDay:
    root = ET.fromstring(xml)
    if root.tag != "legislative_activity":
        raise ValueError(f"not a House floor summary: <{root.tag}>")
    day_el = root.find("legislative_day")
    congress_el = root.find("legislative_congress")
    if day_el is None or congress_el is None:
        raise ValueError("a floor summary with no legislative day or Congress")
    raw_day = day_el.get("date", "")
    day = date(int(raw_day[:4]), int(raw_day[4:6]), int(raw_day[6:8]))
    actions = []
    for el in root.iter("floor_action"):
        time_el = el.find("action_time")
        stamp = time_el.get("for-search") if time_el is not None else None
        if not stamp:
            continue
        desc_el = el.find("action_description")
        raw_desc = "" if desc_el is None else ET.tostring(desc_el, encoding="unicode")
        item = (el.findtext("action_item") or "").strip() or None
        actions.append(
            FloorAction(
                unique_id=el.get("unique-id", ""),
                act_id=el.get("act-id", ""),
                acted_at=_when(stamp),
                item=item,
                description=_text(desc_el),
                rolls=tuple((int(y), int(n)) for y, n in _ROLL.findall(raw_desc)),
            )
        )
    actions.sort(key=lambda a: (a.acted_at, a.unique_id))
    finished = (root.findtext("floor_actions/legislative_day_finished") or "").strip() == "Yes"
    return FloorDay(
        day=day,
        congress=int(congress_el.get("congress", "0")),
        session=int(congress_el.get("session", "0")),
        finished=finished,
        actions=tuple(actions),
    )


def _bill(item: str | None) -> CongressBillId | None:
    if not item:
        return None
    try:
        return parse_congress_bill_id(item)
    except ValueError:
        return None


def hints(floor: FloorDay) -> list[Hint]:
    """The day's results on bills, oldest first. Two results of one kind on one bill share a
    hint row; the later one wins (decision 0152)."""
    out = []
    for action in floor.actions:
        bill = _bill(action.item)
        if bill is None:
            continue
        kind = floor_kind(action.description, ())
        if kind is None:
            continue
        out.append(
            Hint(
                bill=bill,
                congress=floor.congress,
                acted_on=action.acted_on,
                family=kind.family,
                prevailed=kind.prevailed,
                yeas=kind.yeas,
                nays=kind.nays,
                description=action.description,
                unique_id=action.unique_id,
            )
        )
    return out
