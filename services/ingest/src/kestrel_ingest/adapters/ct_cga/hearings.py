"""Connecticut committee meetings and public hearings into core.hearings (K-513, decision 0563).

The General Assembly's own Legislative Bulletin is the source. It is published as a PDF for each
session day (`cga.ct.gov/<year>/bul/pdf/<year>BUL<MMMDD>-R00-BUL.pdf`) and listed at
`cga.ct.gov/asp/menu/Clerkdoclist.asp?house=X&doc_type=bul`. The `COMMITTEE MEETINGS` section
prints each committee, date, time and room, with a leading `*` for a change; the `PUBLIC
HEARINGS` section prints the same for a hearing and then lists the measures on its `SUBJECT
MATTER` agenda (`S.B. No. 7`, `H.B. No. 5002`). The bulletin is free and keyless; its PDF paths
are allowed by robots.txt.

Connecticut's committees are joint, so the meeting has no chamber and `kind` is
`joint_committee` (a subcommittee work session is `work_session`).

* **Live** (`step`): read the bulletin list, and fetch the newest bulletin only when its URL has
  moved. A meeting still ahead in the bulletin's horizon that leaves the list is marked
  cancelled; a past meeting keeps its row.
* **Backfill** (`hearings_backfill`): every weekday's bulletin from January 2025, a 404 skipped,
  silent and resumable (rule 5).

Times are Eastern (rule 7). Every payload is stored raw before it is parsed (rule 3). A measure
Kestrel does not hold keeps its printed identifier as a loose line (rule 6). The bulletin prints
members' names in other sections and in the hearing notices; the parser reads only the committee,
date, time, room, subject and measure numbers, so no individual's name is stored (rule 11).
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from kestrel_ingest.adapters.ct_cga.parse import CT, SOURCE, TZ
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.http import RobotsDisallowed
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

BASE = "https://www.cga.ct.gov"
LIST_URL = f"{BASE}/asp/menu/Clerkdoclist.asp?house=X&doc_type=bul"
PREFIX = f"{SOURCE}:hearing:"
EASTERN = ZoneInfo(TZ)
KEY = f"{SOURCE}:hearings"
SMALL = {"and", "of", "the", "on", "for", "to", "in"}

_DAY = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
_DAY_UPPER = r"(?:MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)"
_DATE = r"[A-Z][a-z]+ \d{1,2}, \d{4}"
_DATE_UPPER = r"[A-Z]+ \d{1,2}, \d{4}"
_HEADER = r"[A-Z][A-Z '&\.\-/()]+?"
_TIME = r"\d{1,2}:\d{2}\s*[AP]\.?M\.?"

_NOTICE = re.compile(
    rf"(?P<star>\*)?(?P<header>{_HEADER})\s*:\s*The\s+.+?\s+will hold\s+(?:a|an)\s+"
    rf"(?P<subject>.*?)\s*(?P<kind>committee meeting|public hearing|work session|forum|meeting)\b"
    rf"(?:\s+to\s+[A-Za-z0-9 ]+?)?\s+on\s+(?P<day>{_DAY},\s+{_DATE})\s+"
    rf"at\s+(?P<time>{_TIME})\s+(?P<rest>.*?)"
    rf"(?=(?:(?<![A-Z])\*?{_HEADER}\s*:\s*The\s+)|\Z)",
    re.S,
)
_PUBLIC = re.compile(
    rf"(?P<star>\*)?(?P<header>{_HEADER})\n(?P<day>(?:{_DAY_UPPER}), {_DATE_UPPER})\n"
    r"The\s+.+?\s+will hold a public hearing on\s+.+?at\s+"
    r"(?P<time>[0-9:]+)\s*(?P<ampm>[AP]\.?M\.?).*?"
    r"(?P<body>.*?)(?=(?:\n\*?[A-Z][A-Z0-9 '&,\.\-/()]+\n(?:[A-Z]+, [A-Z]+ \d{1,2}, \d{4}))|\Z)",
    re.S,
)
_BILL = re.compile(r"(?:Proposed\s+)?([SH])\.([BJR])\.\s*No\.\s*(\d{1,5})", re.I)
_ROOM = re.compile(r"\bin\s+(Room [^.]*?)(?:\s+and\s+via|\s+via|\.|$)", re.I)
_DATE_LINE = re.compile(rf"^{_DAY_UPPER}, [A-Z]+ \d{{1,2}}, \d{{4}}\s+", re.I)
_LATEST = re.compile(r'href="(/20\d\d/bul/pdf/[^"]+\.pdf)"', re.I)


class ShapeChanged(ValueError):
    """The bulletin changed shape: stop rather than write bad rows."""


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
    year: str
    chamber_id: str | None
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"

    @property
    def session_identifier(self) -> str:
        return self.year

    @property
    def committee_code(self) -> None:
        return None


def bulletin_url(day: date) -> str:
    tag = f"{day.month:03d}{day.day:02d}"
    return f"{BASE}/{day.year}/bul/pdf/{day.year}BUL{tag}-R00-BUL.pdf"


def pdf_text(body: bytes) -> str:
    reader = PdfReader(io.BytesIO(body))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


_MONTHS = (
    "January February March April May June July August September October November December".split()
)
_MONTH_WORD = re.compile(r"(,\s*)([A-Za-z]+)(\s+\d)")


def _month(match: re.Match[str]) -> str:
    """The month word spelled out in full from its first three letters, so a bulletin's typo
    ("FEBURARY") still reads (K-572)."""
    word = match[2][:3].title()
    full = next((m for m in _MONTHS if m.startswith(word)), match[2])
    return f"{match[1]}{full}{match[3]}"


def _when(day: str, clock: str) -> datetime:
    said = f"{day} {clock}".replace(".", "").replace("  ", " ")
    said = _MONTH_WORD.sub(_month, said, count=1)
    moment = datetime.strptime(said, "%A, %B %d, %Y %I:%M %p")
    return moment.replace(tzinfo=EASTERN)


def _committee(header: str) -> str:
    name = _DATE_LINE.sub("", header.replace("*", "").strip()).strip()
    name = re.sub(r"\s+COMMITTEE$", "", name, flags=re.I)
    name = re.sub(r"^COMMITTEE ON\s+", "", name, flags=re.I)
    words = name.lower().split()
    return " ".join(w.capitalize() if i == 0 or w not in SMALL else w for i, w in enumerate(words))


def _slug(said: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", said.lower()).strip("-")


def _location(rest: str) -> str | None:
    found = _ROOM.search(rest)
    if found:
        return " ".join(found[1].split())
    if "via zoom" in rest.lower():
        return "via Zoom"
    return None


def _bills(fragment: str) -> tuple[Item, ...]:
    out: list[Item] = []
    seen: set[str] = set()
    for found in _BILL.finditer(fragment):
        bill_type = (found[1] + found[2]).upper()
        identifier = f"{bill_type} {int(found[3])}"
        if identifier in seen:
            continue
        seen.add(identifier)
        out.append(Item(Bill(bill_type, int(found[3]), identifier), "public_hearing", identifier))
    return tuple(out)


def _meeting(
    header: str,
    day: str,
    clock: str,
    *,
    star: bool = False,
    subject: str = "",
    kind: str = "committee meeting",
    rest: str = "",
    items: tuple[Item, ...] = (),
) -> Meeting | None:
    starts = _when(day, clock)
    committee = _committee(header)
    if not committee:
        return None
    detail = " ".join(subject.split())
    title = f"{committee} {detail}".strip() if detail else f"{committee} committee meeting"
    key = f"{_slug(committee)}:{starts:%Y%m%d}:{starts:%H%M}"
    if detail:
        key += f":{_slug(detail)[:40]}"
    return Meeting(
        key=key,
        year=str(starts.year),
        chamber_id=None,
        committee_name=committee,
        kind="work_session" if "work session" in kind.lower() else "joint_committee",
        starts_at=starts,
        location=_location(rest),
        status="changed" if star else "scheduled",
        agenda_url=None,
        title=title,
        items=items,
    )


def _section(text: str, start: str, end: str | None) -> str:
    at = text.find(start)
    if at < 0:
        return ""
    stop = len(text) if end is None else text.find(end, at + len(start))
    return text[at:] if stop < 0 else text[at:stop]


def parse_text(text: str, agenda_url: str | None = None) -> list[Meeting]:
    lines = "\n".join(" ".join(line.split()) for line in text.splitlines())
    out: list[Meeting] = []
    section = " ".join(_section(lines, "COMMITTEE MEETINGS", "PUBLIC HEARINGS").split())
    section = re.sub(rf"{_DAY_UPPER}, [A-Z]+ \d{{1,2}}, \d{{4}}", " ", section)
    section = " ".join(section.split())
    split = rf"(?<=\. )(?=\*?{_HEADER}\s*:\s*The\s+)"
    for chunk in re.split(split, section):
        found = _NOTICE.search(chunk)
        if found is None:
            continue
        if "immediately following" in chunk[: found.start("day")]:
            continue  # "immediately following a public hearing": that hearing is the row
        meeting = _meeting(
            found.group("header"),
            found.group("day"),
            found.group("time"),
            star=bool(found.group("star")),
            subject=found.group("subject"),
            kind=found.group("kind"),
            rest=found.group("rest"),
        )
        if meeting is not None:
            out.append(meeting)
    for found in _PUBLIC.finditer(_section(lines, "PUBLIC HEARINGS", None)):
        clock = f"{found.group('time')} {found.group('ampm').replace('.', '').upper()}"
        meeting = _meeting(
            found.group("header"),
            found.group("day"),
            clock,
            star=bool(found.group("star")),
            kind="public hearing",
            rest=found.group("body")[:400],
            items=_bills(found.group("body")),
        )
        if meeting is not None:
            out.append(meeting)
    if agenda_url is not None:
        out = [replace(m, agenda_url=agenda_url) for m in out]
    return out


def parse(body: bytes, agenda_url: str | None = None) -> list[Meeting]:
    try:
        text = pdf_text(body)
    except Exception as e:
        raise ShapeChanged(f"bulletin is not a readable PDF: {e}") from e
    if "COMMITTEE MEETINGS" not in text and "PUBLIC HEARINGS" not in text:
        raise ShapeChanged("the bulletin has neither a meetings nor a hearings section")
    return parse_text(text, agenda_url)


def latest_bulletin(body: bytes) -> str | None:
    found = _LATEST.search(body.decode("utf-8", "replace"))
    return f"{BASE}{found[1]}" if found else None


def ensure_session(conn: Any, identifier: str) -> None:
    ensure_state(conn, "ct")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true) on conflict do nothing",
        (CT, identifier, f"{identifier} Regular Session"),
    )
    conn.commit()


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool) -> None:
    ensure_session(ctx.conn, meeting.session_identifier)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=CT,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _fetch_pdf(ctx: RunContext, url: str) -> tuple[list[Meeting], int | None]:
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
        return [], None
    if part.status == 404:
        return [], None
    if part.status != 200:
        ctx.errors.append({"ref": url, "error": f"HTTP {part.status}"})
        return [], None
    ref = RawRef(SOURCE, url.rsplit("/", 1)[-1])
    raw_id = ctx.sink(RawObject(ref, (part_of("bulletin", part),)))["bulletin"]
    try:
        meetings = parse(part.body, url)
    except ShapeChanged as e:
        ctx.errors.append({"ref": url, "error": str(e)})
        return [], raw_id
    return meetings, raw_id


def _cancel(ctx: RunContext, meetings: list[Meeting], raw_id: int | None) -> None:
    if not meetings:
        return
    horizon = max(m.starts_at for m in meetings).date()
    cur = ctx.conn.cursor()
    cur.execute(
        "select max(starts_at) from core.hearings where source_key like %s and starts_at > %s",
        (f"{PREFIX}%", ctx.now),
    )
    latest = cur.fetchone()[0]
    ctx.conn.commit()
    if latest is not None and latest.date() > horizon:
        return  # a stored meeting beyond the bulletin's printed horizon is not listed yet
    counts = cancel_missing_meetings(
        cur,
        prefix=PREFIX,
        present={m.source_key for m in meetings},
        now=ctx.now,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=True,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read the latest listed bulletin or today's dated PDF when robots blocks the list."""
    value = dict(load_cursor(ctx.conn, KEY, CT).value)
    url: str | None
    try:
        listing = ctx.client.get(LIST_URL)
    except RobotsDisallowed:
        # The client refused the list before sending a request. PDFs have their own rules.
        url = bulletin_url(ctx.today)
    except Exception as e:
        ctx.errors.append({"ref": "bulletins", "error": f"{type(e).__name__}: {e}"})
        return
    else:
        if listing.status != 200:
            ctx.errors.append({"ref": "bulletins", "error": f"HTTP {listing.status}"})
            return
        ctx.sink(RawObject(RawRef(SOURCE, "bulletins"), (part_of("bulletins", listing),)))
        url = latest_bulletin(listing.body)
        if url is None:
            ctx.errors.append({"ref": "bulletins", "error": "no bulletin PDF on the list"})
            return
    if not force and value.get("latest") == url:
        ctx.counts["bulletin_unchanged"] += 1
        return
    meetings, raw_id = _fetch_pdf(ctx, url)
    if raw_id is None:
        return  # Not published yet (404) or not fetched: leave the cursor for a later run.
    for meeting in meetings:
        _commit(ctx, meeting, raw_id, live=live)
    ctx.counts["hearings_seen"] += len(meetings)
    ctx.counts["bulletin"] += 1
    if live:
        _cancel(ctx, meetings, raw_id)
    value["latest"] = url
    value["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, KEY, CT, Cursor(value))
    ctx.conn.commit()


def run_live(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    live: bool = True,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, CT, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=CT,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
