"""West Virginia committee schedules and agendas into core.hearings (K-516, decision 0566).

The Legislature's own site is the source. It publishes two kinds of meeting list:

* **Interim committees.** `wvlegislature.gov/committees/interims/intcomsched.cfm?day1=MM/DD/YYYY`
  answers one seven-day window: a day heading, then each meeting's convene and adjourn time,
  committee, location and a link to the committee's official agenda (`Agenda.cfm?recid=...`).
* **Standing committees.** During a session the House and Senate list every committee's recent
  and upcoming agendas on `house_com_agenda_all.cfm` and `senate_com_agenda_all.cfm`, with the
  date, time, room and the agenda text inline. Each committee's agenda page also keeps a
  "Previous Agendas" table of every meeting the Legislature still publishes, each row linking
  to the agenda itself. That table is the backfill.

An agenda page names the measures before the committee ("HB 4603", "SB 197", "Com Sub for
SB651"). Only the measure numbers are stored; the prose also names presenters and staff, and
rule 11 keeps people out of the tables.

* **Live** (`step`) reads two weeks of the interim schedule and the House and Senate recent
  agenda pages, commits every meeting, and marks a future meeting that leaves the list
  cancelled. Each meeting's agenda page is read for its measures.
* **Backfill** (`hearings_backfill`) walks the interim schedule back to January 2025 one week
  at a time, then each House and Senate committee's Previous Agendas table. It is silent,
  resumable and idempotent.

Times are Eastern (rule 7). Every payload is stored raw before it is parsed (rule 3). Bills are
linked by identity in the meeting's year session (rule 6); a measure Kestrel does not hold keeps
its printed identifier as a loose line.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult

SOURCE = "wv-wvlegis"
JURISDICTION = "ocd-jurisdiction/country:us/state:wv/government"
TZ = "America/New_York"
BASE = "https://www.wvlegislature.gov"
PREFIX = f"{SOURCE}:hearing:"
SINCE = date(2025, 1, 1)
LIVE_WEEKS = 2
EASTERN = ZoneInfo(TZ)

HOUSE_RECENT = f"{BASE}/committees/house/house_com_agenda_all.cfm"
SENATE_RECENT = f"{BASE}/committees/senate/senate_com_agenda_all.cfm"
HOUSE_MAIN = f"{BASE}/committees/house/main.cfm"
SENATE_MAIN = f"{BASE}/committees/senate/main.cfm"


class ShapeChanged(ValueError):
    """A page changed shape: log it and write nothing from it."""


@dataclass(frozen=True)
class Bill:
    bill_type: str
    base_number: int
    identifier: str


@dataclass(frozen=True)
class Item:
    bill: Bill | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    key: str
    chamber_id: str | None
    committee_name: str | None
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...] = ()

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"

    @property
    def session_identifier(self) -> str:
        # West Virginia numbers its sessions by year: the 2026 session is "2026".
        return str(self.starts_at.astimezone(EASTERN).year)

    @property
    def committee_code(self) -> None:
        return None


# --- text and fields ---------------------------------------------------------------------------

_CANCELLED = re.compile(r"\b(?:cancelled|canceled|postponed)\b", re.I)
_CHANGED = re.compile(
    r"\b(?:rescheduled|reschedules|revised|new\s+date|new\s+time|time\s+change|"
    r"date\s+change|location\s+change)\b",
    re.I,
)
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([AP])\.?\s*M\.?", re.I)
_BILL = re.compile(r"\b([HS])\.?\s*(B|JR|CR|R)\.?\s*0*(\d{1,4})\b")
_LONG_BILL = re.compile(
    r"\b(House|Senate)\s+(Bill|Joint\s+Resolution|Concurrent\s+Resolution|Resolution)"
    r"\s+0*(\d{1,4})\b",
    re.I,
)
_SLUG = re.compile(r"[^a-z0-9]+")


def _text(fragment: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment or "")).split())


def _plain(fragment: str | None) -> str:
    """The visible words of a whole page, without its scripts and styles."""
    cleaned = re.sub(r"<script.*?</script>", " ", fragment or "", flags=re.S | re.I)
    cleaned = re.sub(r"<style.*?</style>", " ", cleaned, flags=re.S | re.I)
    return _text(cleaned)


def _slug(name: str) -> str:
    return _SLUG.sub("-", name.lower()).strip("-")[:80]


def _time(text: str) -> tuple[int, int] | None:
    found = _TIME.search(text)
    if not found:
        return None
    hour = int(found[1]) % 12
    if found[3].upper() == "P":
        hour += 12
    return hour, int(found[2] or 0)


def _day(text: str) -> date | None:
    cleaned = " ".join(text.replace(",,", ",").split()).strip(" ,")
    for fmt in (
        "%A, %B %d, %Y",
        "%A, %B %d %Y",
        "%B %d, %Y",
        "%B %d %Y",
        "%m/%d/%Y",
        "%m/%d/%y",
    ):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _status(text: str, *, past: bool) -> str:
    if _CANCELLED.search(text):
        return "cancelled"
    if _CHANGED.search(text):
        return "changed"
    return "held" if past else "scheduled"


def _items(text: str) -> tuple[Item, ...]:
    seen: set[tuple[str, int]] = set()
    out: list[Item] = []
    for match in _BILL.finditer(text):
        bill_type = f"{match[1]}{match[2]}".upper()
        number = int(match[3])
        if (bill_type, number) in seen:
            continue
        seen.add((bill_type, number))
        identifier = f"{bill_type} {number}"
        out.append(Item(Bill(bill_type, number, identifier), "executive_action", identifier))
    for match in _LONG_BILL.finditer(text):
        chamber = "H" if match[1].lower() == "house" else "S"
        kind = {
            "BILL": "B",
            "JOINT RESOLUTION": "JR",
            "CONCURRENT RESOLUTION": "CR",
            "RESOLUTION": "R",
        }[" ".join(match[2].upper().split())]
        bill_type = chamber + kind
        number = int(match[3])
        if (bill_type, number) in seen:
            continue
        seen.add((bill_type, number))
        identifier = f"{bill_type} {number}"
        out.append(Item(Bill(bill_type, number, identifier), "executive_action", identifier))
    return tuple(out)


def _kind(chamber_id: str | None, committee: str) -> str:
    if chamber_id is None or "joint" in committee.lower():
        return "joint_committee"
    return "committee"


def _key(committee: str, moment: datetime) -> str:
    return f"{_slug(committee)}:{moment:%Y%m%d}:{moment:%H%M}"


# --- the interim schedule ----------------------------------------------------------------------

_HEADING = re.compile(r"<h2>(.*?)</h2>", re.S | re.I)
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r'<td[^>]*class="tdborder"[^>]*>(.*?)</td>', re.S | re.I)


def _href(raw: str) -> str:
    """A link from the page, unescaped and safe to request: the House archive links carry spaces
    in their query ("input=November 9, 2026"), which urllib refuses (K-565). Spaces become %20 and
    any other control character is dropped."""
    text = re.sub(r"[\x00-\x1f\x7f]+", "", html.unescape(raw)).strip()
    return text.replace(" ", "%20")


_COMMITTEE_LINK = re.compile(r'<a[^>]*href="committee\.cfm[^"]*"[^>]*>(.*?)</a>', re.S | re.I)
_AGENDA_LINK = re.compile(r'href="(Agenda\.cfm\?[^"]+)"', re.I)


def interim_url(day: date) -> str:
    return f"{BASE}/committees/interims/intcomsched.cfm?day1={day:%m/%d/%Y}"


def parse_interim(body: bytes) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "Interim Committee Schedule" not in text:
        raise ShapeChanged("the West Virginia interim schedule changed shape")
    out: list[Meeting] = []
    headings = list(_HEADING.finditer(text))
    for i, heading in enumerate(headings):
        day = _day(_text(heading[1]))
        if day is None:
            continue
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        block = text[heading.end() : end]
        for row in _ROW.finditer(block):
            cells = _CELL.findall(row[1])
            if len(cells) < 4:
                continue
            clock = _time(_text(cells[0]))
            if clock is None:
                continue
            link = _COMMITTEE_LINK.search(cells[2])
            committee = _text(link[1]) if link else _text(cells[2])
            committee = re.sub(r"\s*-\s*JOINT MEETING\s*$", "", committee, flags=re.I)
            if not committee:
                continue
            agenda = _AGENDA_LINK.search(cells[2])
            moment = datetime(day.year, day.month, day.day, clock[0], clock[1], tzinfo=EASTERN)
            agenda_url = f"{BASE}/committees/interims/{_href(agenda[1])}" if agenda else None
            out.append(
                Meeting(
                    key=_key(committee, moment),
                    chamber_id=None,
                    committee_name=committee,
                    kind="joint_committee",
                    starts_at=moment,
                    location=_text(cells[3]) or None,
                    status=_status(_text(row[1]), past=False),
                    agenda_url=agenda_url,
                    title=f"{committee} meeting",
                )
            )
    return out


# --- the recent agenda pages -------------------------------------------------------------------

_SECTION = re.compile(
    r'<div class="committee-section">(.*?)(?=<div class="committee-section">|</main>)',
    re.S | re.I,
)
_META = re.compile(r'<div class="agenda-meta">(.*?)</div>', re.S | re.I)
_STRONG = re.compile(r"<strong>(.*?)</strong>", re.S | re.I)
_BODY = re.compile(r'<div class="textcontainer"[^>]*>(.*?)</div>', re.S | re.I)
_HISTORY = re.compile(r'href="([^"]*com_agendas\.cfm[^"]*)"', re.I)


def _recent_meeting(block: str, chamber_id: str, as_of: datetime) -> Meeting | None:
    heading = re.search(r"<h2>(.*?)</h2>", block, re.S | re.I)
    meta = _META.search(block)
    if heading is None or meta is None:
        return None
    committee = _text(heading[1])
    strong = _STRONG.search(meta[1])
    day = _day(_text(strong[1])) if strong else None
    clock = _time(_text(meta[1]))
    if not committee or day is None or clock is None:
        return None
    moment = datetime(day.year, day.month, day.day, clock[0], clock[1], tzinfo=EASTERN)
    rest = _text(meta[1])
    if strong is not None:
        rest = _text(meta[1][strong.end() :])
    location = _TIME.sub("", rest).strip(" -") or None
    body = _BODY.search(block)
    agenda_text = _text(body[1]) if body else ""
    history = _HISTORY.search(block)
    folder = "house" if chamber_id == "wv-lower" else "senate"
    agenda_url = f"{BASE}/committees/{folder}/{_href(history[1])}" if history else None
    return Meeting(
        key=_key(committee, moment),
        chamber_id=chamber_id,
        committee_name=committee,
        kind=_kind(chamber_id, committee),
        starts_at=moment,
        location=location,
        status=_status(agenda_text + " " + rest, past=moment < as_of),
        agenda_url=agenda_url,
        title=f"{committee} meeting",
        items=_items(agenda_text),
    )


def parse_recent(body: bytes, chamber_id: str, as_of: datetime) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "Recent Agendas" not in text and "No committee agendas" not in text:
        raise ShapeChanged("the West Virginia recent agendas page changed shape")
    out: list[Meeting] = []
    for found in _SECTION.finditer(text):
        meeting = _recent_meeting(found[1], chamber_id, as_of)
        if meeting is not None:
            out.append(meeting)
    return out


# --- the previous agendas table ----------------------------------------------------------------

_ARCHIVE_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_ARCHIVE_CELL = re.compile(r'<td[^>]*class="tdborder"[^>]*>(.*?)</td>', re.S | re.I)
_ARCHIVE_LINK = re.compile(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)


def archive_url(chamber_id: str, code: str) -> str:
    if chamber_id == "wv-lower":
        return f"{BASE}/committees/house/house_com_agendas.cfm?chart={code}"
    return f"{BASE}/committees/senate/senate_com_agendas.cfm?Chart={code}"


def parse_archive(body: bytes, chamber_id: str, as_of: datetime) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "Previous Agendas" not in text:
        raise ShapeChanged("the West Virginia previous agendas page changed shape")
    out: list[Meeting] = []
    for row in _ARCHIVE_ROW.finditer(text):
        cells = _ARCHIVE_CELL.findall(row[1])
        if len(cells) < 4:
            continue
        link = _ARCHIVE_LINK.search(cells[0])
        day = _day(_text(link[2]) if link else _text(cells[0]))
        clock = _time(_text(cells[1]))
        committee = _text(cells[3])
        if day is None or clock is None or not committee:
            continue
        moment = datetime(day.year, day.month, day.day, clock[0], clock[1], tzinfo=EASTERN)
        href = _href(link[1]) if link else ""
        folder = "house" if chamber_id == "wv-lower" else "senate"
        out.append(
            Meeting(
                key=_key(committee, moment),
                chamber_id=chamber_id,
                committee_name=committee,
                kind=_kind(chamber_id, committee),
                starts_at=moment,
                location=_text(cells[2]) or None,
                status=_status(_text(row[1]), past=moment < as_of),
                agenda_url=f"{BASE}/committees/{folder}/{href}" if href else None,
                title=f"{committee} meeting",
            )
        )
    return out


def parse_agenda(body: bytes, meeting: Meeting) -> Meeting:
    """The agenda page's measures and status, merged into `meeting`."""
    text = body.decode("utf-8", "replace")
    if "Agenda" not in text:
        raise ShapeChanged("a West Virginia agenda page changed shape")
    plain = _plain(text)
    status = _status(plain, past=meeting.status == "held")
    return replace(meeting, status=status, items=_items(plain))


# --- committing --------------------------------------------------------------------------------


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool) -> None:
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=JURISDICTION,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _read(
    ctx: RunContext,
    url: str,
    ref: str,
    *,
    store: bool = True,
    pages: dict[str, str] | None = None,
) -> tuple[bytes | None, int | None]:
    try:
        part = fast.get_part(ctx.client, "page", url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return None, None
    sha = _sha(part.body)
    if pages is not None and pages.get(url) == sha:
        return part.body, None
    if pages is not None:
        pages[url] = sha
    raw_id = None
    if store:
        raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part,)))["page"]
    return part.body, raw_id


def _agenda(ctx: RunContext, meeting: Meeting, pages: dict[str, str] | None = None) -> Meeting:
    if not meeting.agenda_url:
        return meeting
    body, _ = _read(ctx, meeting.agenda_url, f"agenda/{_slug(meeting.key)}", pages=pages)
    if body is None:
        return meeting
    try:
        return parse_agenda(body, meeting)
    except ShapeChanged as e:
        ctx.errors.append({"ref": meeting.source_key, "error": str(e)})
        return meeting


def step(ctx: RunContext, *, live: bool, pages: dict[str, str] | None = None) -> None:
    """Read the live window's interim and standing committee agendas."""
    present: set[str] = set()
    complete = True
    read: list[Meeting] = []

    for chamber_id, url, ref in (
        ("wv-lower", HOUSE_RECENT, "recent/house"),
        ("wv-upper", SENATE_RECENT, "recent/senate"),
    ):
        body, raw_id = _read(ctx, url, ref, pages=pages)
        if body is None:
            complete = False
            continue
        try:
            meetings = parse_recent(body, chamber_id, ctx.now)
        except ShapeChanged as e:
            ctx.errors.append({"ref": ref, "error": str(e)})
            complete = False
            continue
        for meeting in meetings:
            _commit(ctx, meeting, raw_id, live=live)
            present.add(meeting.source_key)
        ctx.counts["recent_pages"] += 1
        read.extend(meetings)

    for week in range(LIVE_WEEKS):
        day = ctx.today + timedelta(days=7 * week)
        url = interim_url(day)
        body, raw_id = _read(ctx, url, f"interim/{day.isoformat()}", pages=pages)
        if body is None:
            complete = False
            continue
        try:
            meetings = parse_interim(body)
        except ShapeChanged as e:
            ctx.errors.append({"ref": f"interim/{day.isoformat()}", "error": str(e)})
            complete = False
            continue
        for meeting in meetings:
            with_items = _agenda(ctx, meeting, pages)
            _commit(ctx, with_items, raw_id, live=live)
            present.add(meeting.source_key)
        ctx.counts["interim_pages"] += 1
        read.extend(meetings)

    ctx.counts["meetings"] = len(read)
    if live and complete and present:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present=present,
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=True,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()


def run_live(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    idle_every: timedelta | None = None,
) -> RunResult | None:
    from kestrel_ingest.fast.registry import idle_every as registry_pace
    from kestrel_ingest.pipeline.runs import RunKind, load_cursor

    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, JURISDICTION).value
    session = fast.in_session(conn, JURISDICTION, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every or registry_pace(SOURCE),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    pages = {str(k): str(v) for k, v in (cursor.get("pages") or {}).items()}
    return fast.run_cycle(
        conn,
        client,
        store,
        source=SOURCE,
        jurisdiction_id=JURISDICTION,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _live_work(ctx, kind=kind, pages=pages),
    )


def _live_work(ctx: RunContext, *, kind: str, pages: dict[str, str]) -> None:
    step(ctx, live=kind == "live", pages=pages)
    from kestrel_ingest.pipeline.adapter import Cursor
    from kestrel_ingest.pipeline.runs import save_cursor

    save_cursor(
        ctx.conn,
        SOURCE,
        JURISDICTION,
        Cursor({"pages": pages, "checked_at": ctx.now.isoformat()}),
    )
