"""New York Assembly public hearings (K-510, decision 0560).

The Assembly publishes its standing committees' public hearing calendar at
`nyassembly.gov/leg/?sh=hear`, and every committee keeps a hearings page at
`nyassembly.gov/comm/?id=<id>&sec=hearings` back to its first hearing. Each hearing has a notice
page that embeds the official PDF notice with the date, time, place, subject and purpose. The
Senate's standing committee meetings come from the Open Legislation agendas API through
`senate_meetings` (K-546, decision 0600); every call needs the legislature-issued key (decision
0045), and a missing key skips only that part.

No notice names a bill; a hearing's subject is its one agenda line. A hearing that leaves the
calendar while still ahead is cancelled (`cancel_missing_meetings`). A committee page shows a
video link for a hearing that happened, which is the source saying it was held.
"""

from __future__ import annotations

import html
import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.ny_nysenate.parse import NY, SOURCE, TZ, session_identifier
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import volatile
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

CALENDAR_URL = "https://nyassembly.gov/leg/?sh=hear"
COMMITTEE_LIST_URL = "https://nyassembly.gov/comm/"
COMMITTEE_URL = "https://nyassembly.gov/comm/?id={committee}&sec=hearings"
STORY_URL = "https://nyassembly.gov/comm/?id={committee}&sec=story&story={story}"
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
MEDIA = "text/html"
PDF_MEDIA = "application/pdf"
ZONE = ZoneInfo(TZ)

_BLOCK = re.compile(r'<ul class="hrg-info-list" id="hrg-(\d+)">(.*?)</ul>', re.S)
_DATE = re.compile(r'<li class="hrg-date">\s*<span>(.*?)</span>', re.S)
_COMMITTEE = re.compile(r'<div class="comm-txt">(.*?)</div>', re.S)
_TITLE = re.compile(r'<div class="hrg-txt cal-text">\s*(.*?)\s*(?:<div|</li>)', re.S)
_LOCATION = re.compile(r'<div class="loca-txt cal-text">(.*?)</div>', re.S)
_TIME = re.compile(r'<div class="time-txt cal-text">(.*?)</div>', re.S)
_STORY = re.compile(r'href="/comm/\?id=(\d+)[^"]*story=(\d+)"')
_HEADER = re.compile(r'<div id="hdr-date">(.*?)</div>', re.S)
_COMMITTEE_LINK = re.compile(r'<a href="\?id=(\d+)"[^>]*>(.*?)</a>', re.S)
_COMMITTEE_HEARING = re.compile(
    r'<section class="hrg-info"><h4>(.*?)</h4>'
    r'<div class="comm-hrg-date">(.*?)</div>(.*?)</section>',
    re.S,
)
_VIDEO = re.compile(r'class="comm-hrg-video"')
_PDF = re.compile(r'(?:src|href)="([^"]+\.pdf[^"]*)"', re.I)
_PDF_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\s*([AP])\.?M\.?", re.I)
_PDF_DATE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\s+(\d{1,2}),\s*(\d{4})\b"
)
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_MONTH_NAMES = {v: k for k, v in _MONTHS.items()}


@dataclass(frozen=True)
class BillRef:
    """The bill identity `commit_meeting` joins on (rule 6). New York's key is its print number."""

    bill_type: str
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"


@dataclass(frozen=True)
class Item:
    bill: BillRef | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    source_key: str
    session_identifier: str
    chamber_id: str | None
    committee_name: str | None
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]
    committee_code: str | None = None


@dataclass(frozen=True)
class HearingRef:
    """One row of a committee's hearings page."""

    source_key: str
    story_id: str
    committee_id: str
    committee_name: str
    title: str
    held_on: date
    held: bool
    story_url: str


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _committee_name(text: str) -> str:
    """'Joint -- Assembly Standing Committee on Codes' -> 'Codes'."""
    name = _clean(text)
    name = re.sub(r"^Joint\s*--\s*", "", name, flags=re.I)
    name = re.sub(r"^Assembly\s+", "", name, flags=re.I)
    name = re.sub(r"^(?:Standing\s+)?Committee\s+on\s+", "", name, flags=re.I)
    name = re.sub(r"^Committee\s+", "", name, flags=re.I)
    return name.strip()


def _clock(text: str) -> time:
    text = _clean(text).upper().replace(".", "")
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(AM|PM)", text)
    if not m:
        return time(0, 0)
    hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
    if half == "PM" and hour != 12:
        hour += 12
    if half == "AM" and hour == 12:
        hour = 0
    return time(hour, minute)


def _day(text: str, header: date) -> date:
    """A calendar date ('Nov. 30') in the year that keeps it nearest the page's own date."""
    m = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,\s*(\d{4}))?", _clean(text))
    if not m:
        return header
    month = _MONTHS.get(m[1][:3].lower())
    if month is None:
        return header
    if m[3]:
        return date(int(m[3]), month, int(m[2]))
    found = date(header.year, month, int(m[2]))
    if (header - found).days > 180:
        found = date(header.year + 1, month, int(m[2]))
    return found


def _session(day: date) -> str:
    return session_identifier(day.year)


def parse_calendar(body: bytes, header: date) -> list[HearingRef]:
    """The Assembly's public hearing calendar: the upcoming hearings, one block each."""
    text = body.decode("utf-8", "replace")
    head = _HEADER.search(text)
    if head is not None:
        m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", _clean(head[1]))
        if m and _MONTHS.get(m[1][:3].lower()):
            header = date(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]))
    found: list[HearingRef] = []
    for _number, block in _BLOCK.findall(text):
        story = _STORY.search(block)
        if story is None:
            continue
        date_text = _DATE.search(block)
        day = _day(date_text[1], header) if date_text else header
        title_text = _TITLE.search(block)
        title = _clean(title_text[1]) if title_text else "Public hearing"
        names = [_committee_name(name) for name in _COMMITTEE.findall(block)]
        names = [name for name in names if name]
        committee = names[0] if names else "Assembly"
        found.append(
            HearingRef(
                source_key=f"{PREFIX}story:{story[2]}",
                story_id=story[2],
                committee_id=story[1],
                committee_name=committee,
                title=title,
                held_on=day,
                held=False,
                story_url=STORY_URL.format(committee=story[1], story=story[2]),
            )
        )
    return found


def parse_committees(body: bytes) -> list[tuple[str, str]]:
    """(id, name) for every committee and subcommittee linked from the committee list."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for identifier, name in _COMMITTEE_LINK.findall(body.decode("utf-8", "replace")):
        if identifier in seen:
            continue
        clean = _committee_name(name)
        if not clean:
            continue
        seen.add(identifier)
        out.append((identifier, clean))
    return out


def parse_committee_hearings(
    body: bytes, committee_id: str, committee_name: str
) -> list[HearingRef]:
    """Every hearing a committee's own page still lists, newest first."""
    text = body.decode("utf-8", "replace")
    found: list[HearingRef] = []
    for title, day_text, tail in _COMMITTEE_HEARING.findall(text):
        story = re.search(r"story=(\d+)", tail)
        if story is None:
            continue
        day = _day(day_text, date(1970, 1, 1))
        held = bool(_VIDEO.search(tail))
        found.append(
            HearingRef(
                source_key=f"{PREFIX}story:{story[1]}",
                story_id=story[1],
                committee_id=committee_id,
                committee_name=committee_name,
                title=_clean(title),
                held_on=day,
                held=held,
                story_url=STORY_URL.format(committee=committee_id, story=story[1]),
            )
        )
    return found


def notice_pdf(body: bytes) -> tuple[str | None, date | None, time | None, str | None]:
    """(subject, day, time, place) from a hearing notice PDF."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        lines = []
        for page in reader.pages:
            lines.extend((page.extract_text() or "").splitlines())
    except Exception:  # noqa: BLE001 - a broken PDF is a logged parse failure, not a guess
        return None, None, None, None
    text = "\n".join(lines)
    subject = None
    m = re.search(r"^\s*SUBJECT:\s*(.+?)(?:\n\s*\n|\n\s*PURPOSE:)", text, re.M | re.S)
    if m:
        subject = _clean(m[1])
    day = None
    m = _PDF_DATE.search(text)
    if m:
        day = date(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]))
    clock = None
    m = _PDF_TIME.search(text)
    if m:
        hour, minute, half = int(m[1]), int(m[2]), m[3].upper()
        if half == "P" and hour != 12:
            hour += 12
        if half == "A" and hour == 12:
            hour = 0
        clock = time(hour, minute)
    place = None
    if m:
        after = text[m.end() :]
        after = re.split(r"\bORAL TESTIMONY\b", after, maxsplit=1, flags=re.I)[0]
        place_lines = [line.strip() for line in after.splitlines() if line.strip()]
        if place_lines:
            # The first lines after the time are the room and address; a hearing with no
            # address keeps the room line alone.
            place = ", ".join(place_lines[:4])
    return subject, day, clock, place


def _story_pdf(body: bytes) -> str | None:
    m = _PDF.search(body.decode("utf-8", "replace"))
    if m is None:
        return None
    url = m[1].replace("&amp;", "&")
    if url.startswith("//"):
        return f"https:{url}"
    if url.startswith("/"):
        return f"https://nyassembly.gov{url}"
    return url


def meeting(ref: HearingRef, pdf: bytes) -> Meeting:
    subject, day, clock, place = notice_pdf(pdf)
    starts_on = day or ref.held_on
    starts_at = datetime.combine(starts_on, clock or time(0, 0), ZONE)
    title = ref.title or subject or "Public hearing"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session(starts_on),
        chamber_id=None,  # an Assembly standing committee is the lower house
        committee_name=ref.committee_name,
        kind="committee",
        starts_at=starts_at,
        location=place,
        status="held" if ref.held else "scheduled",
        agenda_url=ref.story_url,
        title=title,
        items=(),
    )


def commit(
    cur: Any, meeting: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    counts = commit_meeting(
        cur,
        meeting,
        jurisdiction_id=NY,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )
    return counts


def _ref(ref: HearingRef) -> RawRef:
    return RawRef(HEARINGS_SOURCE, f"story/{ref.story_id}")


def _read_one(
    ctx: RunContext, ref: HearingRef, live: bool, previous: str | None = None
) -> tuple[bool, str | None]:
    """Read a hearing's notice page and PDF, store both raw only when they changed (rule 4),
    and commit it. Returns (ok, the digest of what was read)."""
    try:
        story = fast.get_part(ctx.client, "story", ref.story_url)
        pdf_url = _story_pdf(story.body)
        if pdf_url is None:
            raise fast.FetchFailed(f"{ref.story_url}: no notice PDF")
        pdf = fast.get_part(ctx.client, "notice", pdf_url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return False, previous
    stamp = f"{story.sha256.hex()}:{pdf.sha256.hex()}"
    if previous == stamp:
        return True, stamp
    ids = ctx.sink(RawObject(_ref(ref), (story, pdf)))
    try:
        found = meeting(ref, pdf.body)
        for name, n in commit(ctx.conn.cursor(), found, ids["notice"], ctx.run_id, live).items():
            ctx.counts[name] += n
        ctx.conn.commit()
    except Exception as e:  # noqa: BLE001 - one bad notice is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
        return False, previous
    return True, stamp


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "calendar": value.get("calendar"),
        "seen": dict(value.get("seen") or {}),
        "files": dict(value.get("files") or {}),
        "committees": value.get("committees"),
        "page": value.get("page"),
        "at": int(value.get("at") or 0),
        "entry": int(value.get("entry") or 0),
        "checked_at": value.get("checked_at"),
    }


def run_live(ctx: RunContext, *, today: date) -> None:
    """The upcoming hearing step inside the NY adapter's live run."""
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, NY).value)
    live = ctx.kind == "live" and state["calendar"] is not None
    try:
        part = fast.get_part(ctx.client, "calendar", CALENDAR_URL)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/calendar", "error": str(e)})
        return
    # Compared without the stylesheets' random ?v= (decision 0975).
    if not volatile.unchanged(HEARINGS_SOURCE, part.body, state["calendar"]):
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "calendar"), (part,)))
        state["calendar"] = volatile.digest(HEARINGS_SOURCE, part.body)
    found = parse_calendar(part.body, today)
    for ref in found:
        ok, stamp = _read_one(ctx, ref, live, state["files"].get(ref.source_key))
        if ok:
            state["files"][ref.source_key] = stamp
            state["seen"][ref.source_key] = ref.story_id
            ctx.counts["hearings_read"] += 1
    if found:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present={ref.source_key for ref in found},
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, NY, Cursor(state))
    from kestrel_ingest.adapters.ny_nysenate import senate_meetings

    senate_meetings.run_live(ctx, today=today)


def run_backfill(ctx: RunContext, *, floors: date) -> None:
    """Every hearing the Assembly still lists for each committee, from `floors` on."""
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, NY).value)
    if state["committees"] is None:
        try:
            listing = fast.get_part(ctx.client, "committees", COMMITTEE_LIST_URL)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": "hearings/committees", "error": str(e)})
            return
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "committees"), (listing,)))
        state["committees"] = parse_committees(listing.body)
        state["at"] = 0
        state["entry"] = 0
        save_cursor(ctx.conn, HEARINGS_SOURCE, NY, Cursor(state))
    committees = state["committees"] or []
    while state["at"] < len(committees):
        committee_id, committee_name = committees[state["at"]]
        if state["entry"] == 0:
            try:
                page = fast.get_part(
                    ctx.client, "committee", COMMITTEE_URL.format(committee=committee_id)
                )
            except fast.FetchFailed as e:
                ctx.conn.rollback()
                ctx.errors.append({"ref": f"committee/{committee_id}", "error": str(e)})
                state["at"] += 1
                state["entry"] = 0
                save_cursor(ctx.conn, HEARINGS_SOURCE, NY, Cursor(state))
                continue
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"committee/{committee_id}"), (page,)))
            state["page"] = [
                (r.source_key, r.story_id, r.title, r.held_on.isoformat(), r.held, r.story_url)
                for r in parse_committee_hearings(page.body, committee_id, committee_name)
            ]
        page_rows = state.get("page") or []
        while state["entry"] < len(page_rows):
            key, story_id, title, day, held, story_url = page_rows[state["entry"]]
            if date.fromisoformat(day) >= floors:
                ref = HearingRef(
                    source_key=key,
                    story_id=story_id,
                    committee_id=committee_id,
                    committee_name=committee_name,
                    title=title,
                    held_on=date.fromisoformat(day),
                    held=held,
                    story_url=story_url,
                )
                exists = ctx.conn.cursor()
                exists.execute("select 1 from core.hearings where source_key = %s", (key,))
                if exists.fetchone() is None and _read_one(ctx, ref, False)[0]:
                    ctx.counts["hearings_read"] += 1
            state["entry"] += 1
            save_cursor(ctx.conn, HEARINGS_SOURCE, NY, Cursor(state))
        state["at"] += 1
        state["entry"] = 0
        state.pop("page", None)
        save_cursor(ctx.conn, HEARINGS_SOURCE, NY, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, NY, Cursor(state))
    from kestrel_ingest.adapters.ny_nysenate import senate_meetings

    senate_meetings.run_backfill(ctx, floors=floors, today=ctx.today)


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
    floors: date,
) -> Any:
    """One hearing run of its own, for a start where the bill run is skipped (no key)."""
    session = kind == "live"

    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx, floors=floors)
        else:
            run_live(ctx, today=today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=NY,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    """The hearing step on its own, for a start where NY has no bill-run key."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, NY).value
    session = fast.in_session(conn, NY, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ny-nysenate"),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    return run_cycle(conn, client, store, kind=kind, now=now, today=today, floors=date(2025, 1, 1))


def run_hearings_backfill(
    conn: Any, client: Any, store: Any, *, now: datetime | None = None
) -> Any:
    now = now or datetime.now(UTC)
    today = now.astimezone(ZoneInfo(TZ)).date()
    return run_cycle(
        conn, client, store, kind="backfill", now=now, today=today, floors=date(2025, 1, 1)
    )
