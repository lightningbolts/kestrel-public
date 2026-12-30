"""Parse the House floor schedule and the House and Senate committee meeting lists (K-113,
decision 0253).

Three official sources, none with a key:

* **Bills This Week** (`docs.house.gov/floor`): one XML file a week, named by the week's Monday,
  `Download.aspx?file=/billsthisweek/<YYYYMMDD>/<YYYYMMDD>.xml`. Each `floor-item` names one
  measure in `legis-num` ("H.R. 2332", "S. 3296 ", "Senate Amendment to H.R. 4624") under a
  category ("Items that may be considered under suspension of the rules"). A dropped item keeps
  its row with a `remove-date`.
* **House committee meetings** (`docs.house.gov/Committee`): one RSS feed per committee,
  `RSS.ashx?Code=<code>`, newest change first. Each item's `guid` is the meeting's EventID, its
  `pubDate` moves when the meeting is edited, and its `enclosure` is the meeting XML. The meeting
  XML gives the date, time, room, status (`S`cheduled, `R`escheduled, `P`ostponed, `C`ancelled),
  and one `meeting-document type="BR"` per measure on the agenda. The document's `legis-num` is
  sometimes the bill number and sometimes only an ordinal, so the bill comes from the
  description's own citation ("H.R. 11142 – Stop Insider Trading Act") or the govinfo file name
  (`BILLS-119hr2347eas`).
* **Senate committee hearings** (`senate.gov/general/committee_schedules/hearings.xml`): one
  list of the coming meetings, each with an `identifier`, a `last_update`, the committee code,
  and the `matter` text. Measures are named in `AssociatedDocument` rows and in the matter text
  ("S.5289, to protect ..."); nominations (`PN`) are skipped.

Every time the House and the Senate print is Eastern and has no offset, so the parser attaches
`America/New_York` (rule 7).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from typing import Literal
from zoneinfo import ZoneInfo

from kestrel_ingest.congress.identity import CongressBillId, parse_congress_bill_id

SOURCE = "us-schedules"
TZ = "America/New_York"
EASTERN = ZoneInfo(TZ)

DOCS = "https://docs.house.gov"
SENATE_URL = "https://www.senate.gov/general/committee_schedules/hearings.xml"

# The House committees with a meeting feed, from docs.house.gov/Committee/Committees.aspx
# (119th Congress). A new Congress may add a code; a feed that stops answering is logged.
HOUSE_COMMITTEES: tuple[str, ...] = (
    "AG00", "AP00", "AS00", "BA00", "BU00", "ED00", "FA00", "GO00", "HA00", "HM00", "IF00",
    "IG00", "II00", "JU00", "PW00", "QJ00", "RU00", "SM00", "SO00", "SY00", "VR00", "WM00",
    "ZS00",
)  # fmt: skip

ItemKind = Literal["public_hearing", "executive_action", "work_session", "other"]
Status = Literal["scheduled", "changed", "cancelled", "held"]


class ShapeChanged(ValueError):
    """The source's format is not what the parser knows. The run logs it and writes nothing for
    that payload, rather than bad rows."""


def week_url(monday: date) -> str:
    d = f"{monday:%Y%m%d}"
    return f"{DOCS}/floor/Download.aspx?file=/billsthisweek/{d}/{d}.xml"


def week_page(monday: date) -> str:
    return f"{DOCS}/floor/Default.aspx?date={monday:%Y-%m-%d}"


def feed_url(code: str) -> str:
    return f"{DOCS}/Committee/RSS.ashx?Code={code}"


def meeting_page(event_id: str) -> str:
    return f"{DOCS}/Committee/Calendar/ByEvent.aspx?EventID={event_id}"


def mondays(today: date) -> tuple[date, date]:
    """This week's Monday and the next one. Bills This Week names every week by its Monday."""
    monday = today - timedelta(days=today.weekday())
    return monday, monday + timedelta(days=7)


def congress_of(day: date) -> int:
    """The Congress sitting on `day`: a Congress starts on January 3 of an odd year."""
    year = day.year
    if year % 2 == 1 and day.month == 1 and day.day < 3:
        year -= 1
    return (year - 1789) // 2 + 1


# --- bill citations ----------------------------------------------------------------------------

_CITE = re.compile(
    r"(?<![A-Za-z.])(?P<type>H\.\s?J\.\s?Res\.|S\.\s?J\.\s?Res\.|H\.\s?Con\.\s?Res\.|"
    r"S\.\s?Con\.\s?Res\.|H\.\s?Res\.|S\.\s?Res\.|H\.\s?R\.|S\.)\s?(?P<number>[1-9]\d*)\b",
    re.I,
)
_GOVINFO = re.compile(r"BILLS-(?P<congress>\d{3})(?P<type>hr|hres|hjres|hconres|s|sres|sjres|"
                      r"sconres)(?P<number>[1-9]\d*)[a-z]", re.I)  # fmt: skip


def cites(text: str) -> list[CongressBillId]:
    """Every measure `text` names, in order, each once."""
    out: list[CongressBillId] = []
    for m in _CITE.finditer(text or ""):
        bill = parse_congress_bill_id(f"{m['type']}{m['number']}")
        if bill not in out:
            out.append(bill)
    return out


CLAUSE_MAX = 300


def clauses(text: str) -> dict[CongressBillId, str]:
    """Each measure `text` names, with its own clause: from its citation to the next one
    ("S.5289, to protect the right to the free exercise of religion"). A clause that names two
    measures ("S.4103, and H.R.2709, bills to improve ...") goes to both."""
    found = list(_CITE.finditer(text or ""))
    out: dict[CongressBillId, str] = {}
    pending: list[CongressBillId] = []
    for i, m in enumerate(found):
        bill = parse_congress_bill_id(f"{m['type']}{m['number']}")
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        clause = re.sub(
            r"[\s,;]*(?:\band|\band the nominations? of)?[\s,;]*$", "", text[m.start() : end]
        )
        if len(clause) > CLAUSE_MAX:  # a clause that runs on into a list of nominees
            clause = clause[:CLAUSE_MAX].rsplit(" ", 1)[0].rstrip(" ,;") + " …"
        if clause == m[0] and i + 1 < len(found):  # "S.4103, and" names only the bill
            pending.append(bill)
            continue
        for b in (*pending, bill):
            out.setdefault(b, clause.strip())
        pending = []
    for b in pending:
        out.setdefault(b, b.identifier)
    return out


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def _child(el: ET.Element, tag: str) -> str:
    return _clean(el.findtext(tag))


def _xml(body: bytes, root_tag: str) -> ET.Element:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ShapeChanged(f"not XML: {e}") from e
    if root.tag != root_tag:
        raise ShapeChanged(f"expected <{root_tag}>, found <{root.tag}>")
    return root


# --- one meeting, from any of the three sources -------------------------------------------------


@dataclass(frozen=True)
class Item:
    bill: CongressBillId | None  # None when the line names no measure Kestrel can key
    item_kind: ItemKind
    description: str
    removed: bool = False  # Bills This Week keeps a dropped item with its remove-date


@dataclass(frozen=True)
class Meeting:
    """One row of core.hearings and its agenda."""

    source_key: str  # 'us-schedules:house-floor:2026-11-30', ':house:119598', ':senate:338904'
    congress: int
    chamber_id: str | None  # 'us-lower', 'us-upper'
    committee_code: str | None  # govinfo's system code: 'hsag22', 'ssfr00'
    committee_name: str | None
    kind: Literal["committee", "floor", "other"]
    starts_at: datetime  # aware, Eastern
    location: str | None
    status: Status
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]

    @property
    def session_identifier(self) -> str:
        return str(self.congress)


# --- Bills This Week ---------------------------------------------------------------------------


def parse_week(body: bytes) -> Meeting:
    root = _xml(body, "floorschedule")
    try:
        monday = date.fromisoformat(root.get("week-date") or "")
        congress = int(root.get("congress-num") or "")
    except ValueError as e:
        raise ShapeChanged(f"floorschedule without week-date or congress-num: {e}") from e
    items: list[Item] = []
    for category in root.iter("category"):
        heading = _clean(category.get("type"))
        for fi in category.iter("floor-item"):
            legis = _child(fi, "legis-num")
            text = _child(fi, "floor-text")
            found = cites(legis)
            items.append(
                Item(
                    bill=found[0] if found else None,
                    item_kind="other",
                    description=" – ".join(p for p in (legis, text) if p)
                    + (f" ({heading})" if heading else ""),
                    removed=bool(_clean(fi.get("remove-date"))),
                )
            )
    return Meeting(
        source_key=f"{SOURCE}:house-floor:{monday.isoformat()}",
        congress=congress,
        chamber_id="us-lower",
        committee_code=None,
        committee_name=None,
        kind="floor",
        starts_at=datetime.combine(monday, time(0), EASTERN),
        location="House floor",
        status="scheduled",
        agenda_url=week_page(monday),
        title=f"House floor, week of {monday:%b} {monday.day}, {monday.year}",
        items=tuple(items),
    )


# --- House committee feeds and meetings ---------------------------------------------------------


@dataclass(frozen=True)
class FeedItem:
    event_id: str
    published: str  # the pubDate as printed; it moves when the meeting is edited
    xml_url: str
    meeting_on: date | None  # from the XML's path, /YYYYMMDD/; None when the path lacks it


_PATH_DAY = re.compile(r"/(\d{8})/\d+/")


def parse_feed(body: bytes) -> list[FeedItem]:
    root = _xml(body, "rss")
    out: list[FeedItem] = []
    for it in root.iter("item"):
        guid = _child(it, "guid")
        enclosure = it.find("enclosure")
        url = enclosure.get("url", "") if enclosure is not None else ""
        if not guid or not url:
            continue
        url = re.sub(r"^http://", "https://", url)  # the http address answers 301 to https
        m = _PATH_DAY.search(url)
        day = None
        if m:
            raw = m[1]
            day = date(int(raw[:4]), int(raw[4:6]), int(raw[6:]))
        out.append(FeedItem(guid, _child(it, "pubDate"), url, day))
    return out


def feed_time(published: str) -> datetime | None:
    try:
        return parsedate_to_datetime(published)
    except (TypeError, ValueError):
        return None


HOUSE_STATUS: dict[str, Status] = {
    "S": "scheduled",
    "R": "changed",  # rescheduled: a new date or time
    "P": "cancelled",  # postponed, with no new date
    "C": "cancelled",
}


def _house_committee(details: ET.Element) -> tuple[str | None, str | None]:
    """The first subcommittee, else the first committee: its govinfo code and name. The XML's
    `AG22` is govinfo's `hsag22`."""
    for path in ("subcommittees/committee-name", "committees/committee-name"):
        el = details.find(path)
        if el is not None and el.get("id"):
            return f"hs{el.get('id', '').lower()}", _clean(el.text) or None
    return None, None


def parse_meeting(body: bytes, event_id: str) -> Meeting:
    root = _xml(body, "committee-meeting")
    details = root.find("meeting-details")
    if details is None:
        raise ShapeChanged("committee-meeting without meeting-details")
    raw_status = _child(root, "current-status")
    if raw_status not in HOUSE_STATUS:
        raise ShapeChanged(f"unknown House meeting status {raw_status!r}")
    try:
        congress = int(root.get("congress-num") or "")
        day = date.fromisoformat(_clean(details.findtext("meeting-date/calendar-date")))
    except ValueError as e:
        raise ShapeChanged(f"meeting without a congress or a date: {e}") from e
    start = _clean(details.findtext("meeting-date/start-time"))
    at = time.fromisoformat(start) if start else time(0)
    room = " ".join(
        p
        for p in (
            _clean(details.findtext("meeting-location/capitol-complex/room")),
            _clean(details.findtext("meeting-location/capitol-complex/building")),
        )
        if p
    ) or _clean(details.findtext("meeting-location/other-location"))
    code, name = _house_committee(details)
    markup = root.get("meeting-type") == "HMKP"
    items: list[Item] = []
    for doc in root.iter("meeting-document"):
        if doc.get("type") != "BR" or _clean(doc.get("remove-date")):
            continue
        description = _child(doc, "description")
        if description.startswith("::"):
            continue  # a report or a print about the measure above it
        found = cites(description)
        bill = found[0] if found else None
        if bill is None:
            for f in doc.iter("file"):
                m = _GOVINFO.search(f.get("doc-url", ""))
                if m and int(m["congress"]) == congress:
                    bill = parse_congress_bill_id(f"{m['type']}{m['number']}")
                    break
        if bill is not None and any(i.bill == bill for i in items):
            continue
        items.append(Item(bill, "executive_action" if markup else "other", description))
    return Meeting(
        source_key=f"{SOURCE}:house:{event_id}",
        congress=congress,
        chamber_id="us-lower",
        committee_code=code,
        committee_name=name,
        kind="committee",
        starts_at=datetime.combine(day, at, EASTERN),
        location=room or None,
        status=HOUSE_STATUS[raw_status],
        agenda_url=meeting_page(event_id),
        title=_child(details, "meeting-title"),
        items=tuple(items),
    )


# --- Senate hearings ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SenateMeeting:
    identifier: str
    last_update: str
    meeting: Meeting


_BILL_PREFIX = re.compile(r"^(S|HR|H\.R\.|SRES|SJRES|SCONRES|HRES|HJRES|HCONRES)$", re.I)
_CANCELLED = re.compile(r"\b(?:cancell?ed|postponed)\b", re.I)


def parse_senate(body: bytes) -> list[SenateMeeting]:
    root = _xml(body, "css_meetings_scheduled")
    out: list[SenateMeeting] = []
    for m in root.iter("meeting"):
        identifier = _child(m, "identifier")
        if not identifier:
            continue  # the "No committee hearings scheduled" row for a day with none
        try:
            day = date.fromisoformat(_child(m, "date_iso_8601"))
        except ValueError as e:
            raise ShapeChanged(f"Senate meeting {identifier} without a date: {e}") from e
        raw_time = _child(m, "time_iso_8601")
        at = time.fromisoformat(raw_time) if raw_time else time(0)
        matter = _child(m, "matter")
        kind = _child(m, "type")
        business = "business" in kind.lower()
        congress = congress_of(day)
        bills: list[CongressBillId] = []
        said: dict[CongressBillId, str] = clauses(matter)
        for doc in m.iter("AssociatedDocument"):
            prefix = doc.get("document_prefix", "")
            if not _BILL_PREFIX.match(prefix) or doc.get("congress") not in (None, str(congress)):
                continue
            try:
                bill = parse_congress_bill_id(f"{prefix}{doc.get('document_num', '')}")
            except ValueError:
                continue
            if bill not in bills:
                bills.append(bill)
                said.setdefault(bill, _clean(doc.get("document_description")) or bill.identifier)
        for bill in cites(matter):
            if bill not in bills:
                bills.append(bill)
        code = _child(m, "cmte_code").lower() or None
        items = tuple(Item(b, "executive_action" if business else "other", said[b]) for b in bills)
        meeting = Meeting(
            source_key=f"{SOURCE}:senate:{identifier}",
            congress=congress,
            chamber_id="us-upper",
            committee_code=code,
            committee_name=_child(m, "committee") or None,
            kind="committee",
            starts_at=datetime.combine(day, at, EASTERN),
            location=_child(m, "room") or None,
            status="cancelled" if _CANCELLED.search(matter) else "scheduled",
            agenda_url=None,
            title=f"{kind}: {matter}" if kind else matter,
            items=items,
        )
        out.append(SenateMeeting(identifier, _child(m, "last_update"), meeting))
    return out
