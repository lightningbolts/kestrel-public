"""New Mexico committee hearings into core.hearings (K-515, decision 0565).

The Legislature's own committee schedules are the source. The session archive at
`nmlegis.gov/Calendar/Session_Archive?Year=YYYY` lists each day's House and Senate schedule of
committee hearings (`hSchedMMDDYY.pdf`, `sSchedMMDDYY.pdf`). One schedule names the committee,
the meeting date, time and room, and every measure the committee hears. The archive goes back
to the 2025 session.

* **Live** (`step`), called from the fast adapter's own run after its bills: read the current
  year's archive, then the newest published schedule of each chamber. Every meeting the schedule
  holds is committed; a meeting still ahead that leaves the newest schedule is cancelled by the
  shared helper. A past meeting keeps its row and its status.
* **Backfill** (`hearings_backfill`): every schedule PDF in the 2025 and later archives, silent
  and resumable (decision 0565).

A live run reads several schedules, and one meeting is listed on each of them until it is held,
each time under that schedule's URL. It is committed once a run, from the newest schedule that
lists it (K-1200, decision 0975): it was committed from each in turn, older first, so its row was
rewritten on every run and ended as the newest schedule's anyway. The session is ensured once a run.

Times are Mountain (rule 7). Every payload is stored raw before it is parsed (rule 3). Bills are
linked by identity (rule 6); a measure Kestrel does not hold keeps its printed identifier as a
loose line. No individual's name is stored from an agenda (rule 11).
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.nm_nmlegis.listing import NM, SOURCE, TZ
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult

HOST = "https://www.nmlegis.gov"
ARCHIVE = f"{HOST}/Calendar/Session_Archive"
PREFIX = f"{SOURCE}:hearing:"
MOUNTAIN = ZoneInfo(TZ)
CHAMBERS = {"House": "nm-lower", "Senate": "nm-upper"}
SINCE = 2025
LIVE_LOOKBACK = 3  # schedules read by a live run: the newest and the three before it

_DATE = re.compile(
    r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+"
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2}),\s*(\d{4})\s*-\s*(\d{1,2})\s*:\s*(\d{2})\s*([ap]m)",
    re.I,
)
_SCHEDULE = re.compile(r'href="(/Agendas/Standing/([hs])Sched(\d{6})\.pdf)"', re.I)
_BILL = re.compile(
    r"^\s*\*?\s*(?:CS\s*/\s*)?(?:/a\s*)?"
    r"(HB|SB|HJR|SJR|HJM|SJM|HCR|SCR|HM|SM|HR|SR)\s*(\d+)\b",
    re.I,
)
_CHAIR = re.compile(r"\b(?:CHAIR|CHAIRMAN|CHAIRWOMAN)\s*$", re.I)
_COMMITTEE = re.compile(r"\bCOMMITTEE\b", re.I)


class ShapeChanged(ValueError):
    """A schedule changed shape: stop rather than write bad rows."""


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
    chamber_id: str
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
        return str(self.starts_at.year)

    @property
    def committee_code(self) -> None:
        return None


def archive_url(year: int) -> str:
    return f"{ARCHIVE}?Year={year}"


def schedule_url(side: str, day: date) -> str:
    prefix = "h" if side == "House" else "s"
    return f"{HOST}/Agendas/Standing/{prefix}Sched{day:%m%d%y}.pdf"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _lines(body: bytes) -> list[str]:
    reader = pypdf.PdfReader(io.BytesIO(body))
    out: list[str] = []
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            said = " ".join(line.split())
            if said:
                out.append(said)
    return out


def _heading(lines: list[str], at: int) -> str | None:
    """The committee heading at `at`, joined through its wrapped chair line."""
    if not _COMMITTEE.search(lines[at]):
        return None
    parts = [lines[at]]
    # A long heading wraps before its chair: '... COMMITTEE - D. WONDA JOHNSON,' then
    # 'CHAIRWOMAN', or '... COMMITTEE - LINDA' / 'SERRATO,' / 'CHAIR'.
    following = at + 1
    while following < len(lines) and not _CHAIR.search(parts[-1]) and len(parts) < 4:
        if _DATE.match(lines[following]) or _BILL.match(lines[following]):
            break
        parts.append(lines[following])
        following += 1
    return " ".join(parts)


def _committee(heading: str) -> str:
    said = _COMMITTEE.split(heading, maxsplit=1)[0]
    said = re.sub(r"^(?:HOUSE|SENATE)\s+", "", said.strip(), flags=re.I)
    said = re.sub(r"\s+", " ", said).strip(" -")
    if said.isupper():
        said = said.title()
    return said


def _moment(day: date, hour: int, minute: int, half: str) -> datetime:
    return datetime(
        day.year,
        day.month,
        day.day,
        hour % 12 + (12 if half.lower() == "pm" else 0),
        minute,
        tzinfo=MOUNTAIN,
    )


def _bill(line: str) -> Bill | None:
    found = _BILL.match(line)
    if found is None:
        return None
    raw_type = found[1].upper()
    number = int(found[2])
    return Bill(raw_type, number, f"{raw_type} {number}")


def parse(body: bytes, *, chamber: str, url: str) -> list[Meeting]:
    lines = _lines(body)
    if not any("COMMITTEE" in line.upper() for line in lines):
        raise ShapeChanged("the New Mexico schedule changed shape")
    found: dict[str, Meeting] = {}
    committee: str | None = None
    current: Meeting | None = None
    pending = "scheduled"
    for i, line in enumerate(lines):
        if _COMMITTEE.search(line) and "SCHEDULE OF COMMITTEE" not in line.upper():
            heading = _heading(lines, i)
            if heading is not None:
                committee = _committee(heading)
        if _bill(line) is None:
            if re.search(r"\brevised\b", line, re.I):
                pending = "changed"
            elif re.search(r"\bcancell?ed\b", line, re.I):
                pending = "cancelled"
        when = _DATE.match(line)
        if when is not None and committee:
            try:
                day = date(
                    int(when[3]), datetime.strptime(when[1][:3].title(), "%b").month, int(when[2])
                )
            except ValueError:
                continue
            moment = _moment(day, int(when[4]), int(when[5]), when[6])
            room = re.search(r"\bRoom\s+([A-Za-z0-9 -]+)", line, re.I)
            current = Meeting(
                key=f"{day:%Y%m%d}:{moment:%H%M}:{_slug(committee)}",
                chamber_id=CHAMBERS[chamber],
                committee_name=committee,
                kind="committee",
                starts_at=moment,
                location=room[1].strip() if room else None,
                status=pending,
                agenda_url=url,
                title=f"{committee} hearing",
                items=(),
            )
            found[current.key] = current
            pending = "scheduled"
            continue
        if current is None:
            continue
        bill = _bill(line)
        if bill is not None:
            current = _with_item(current, Item(bill, "public_hearing", bill.identifier))
            found[current.key] = current
        room = re.search(r"\bRoom\s+([A-Za-z0-9 -]+)", line, re.I)
        if room is not None and current.location is None:
            current = _with_location(current, room[1].strip())
            found[current.key] = current
    return list(found.values())


def _with_item(meeting: Meeting, item: Item) -> Meeting:
    if any(
        i.bill and item.bill and i.bill.identifier == item.bill.identifier for i in meeting.items
    ):
        return meeting
    return Meeting(
        meeting.key,
        meeting.chamber_id,
        meeting.committee_name,
        meeting.kind,
        meeting.starts_at,
        meeting.location,
        meeting.status,
        meeting.agenda_url,
        meeting.title,
        meeting.items + (item,),
    )


def _with_status(meeting: Meeting, status: str) -> Meeting:
    rank = {"scheduled": 0, "changed": 1, "cancelled": 2}
    if rank[status] <= rank[meeting.status]:
        return meeting
    return Meeting(
        meeting.key,
        meeting.chamber_id,
        meeting.committee_name,
        meeting.kind,
        meeting.starts_at,
        meeting.location,
        status,
        meeting.agenda_url,
        meeting.title,
        meeting.items,
    )


def _with_location(meeting: Meeting, location: str) -> Meeting:
    return Meeting(
        meeting.key,
        meeting.chamber_id,
        meeting.committee_name,
        meeting.kind,
        meeting.starts_at,
        location or None,
        meeting.status,
        meeting.agenda_url,
        meeting.title,
        meeting.items,
    )


def archive_links(body: bytes) -> dict[date, dict[str, str]]:
    """Per schedule day, its House and Senate schedule URLs."""
    text = body.decode("utf-8", "replace")
    out: dict[date, dict[str, str]] = {}
    for found in _SCHEDULE.finditer(text):
        try:
            day = datetime.strptime(found[3], "%m%d%y").date()
        except ValueError:
            continue
        chamber = "House" if found[2].lower() == "h" else "Senate"
        out.setdefault(day, {})[chamber] = f"{HOST}{found[1]}"
    return out


def ensure_session(conn: Any, year: int) -> None:
    ensure_state(conn, "nm")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (NM, str(year), f"{year} Regular Session"),
    )
    conn.commit()


def _commit(
    ctx: RunContext,
    meeting: Meeting,
    raw_id: int | None,
    *,
    live: bool,
    ensured: set[int] | None = None,
) -> None:
    """Commit one meeting. `ensured` holds the years whose session this run already ensured."""
    year = meeting.starts_at.year
    if ensured is None or year not in ensured:
        ensure_session(ctx.conn, year)
        if ensured is not None:
            ensured.add(year)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=NM,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _read_schedule(
    ctx: RunContext,
    chamber: str,
    url: str,
    day: date,
    *,
    live: bool,
    done: set[str] | None = None,
    ensured: set[int] | None = None,
) -> tuple[set[str], bool]:
    """Read and commit one schedule. A meeting in `done` was committed this run from a newer
    schedule and is left as it is."""
    ref = f"hearings/{chamber.lower()}/{day.isoformat()}"
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return set(), False
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return set(), False
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("schedule", part),)))["schedule"]
    try:
        meetings = parse(part.body, chamber=chamber, url=url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return set(), False
    # A schedule that prints one meeting twice ends as its last printing, as before.
    printed = meetings if done is None else {m.source_key: m for m in meetings}.values()
    for meeting in printed:
        if done is not None:
            if meeting.source_key in done:
                ctx.counts["hearings_listed_again"] += 1
                continue
            done.add(meeting.source_key)
        _commit(ctx, meeting, raw_id, live=live, ensured=ensured)
    ctx.counts["hearings_seen"] += len(meetings)
    return {m.source_key for m in meetings}, True


def _archive(ctx: RunContext, year: int) -> dict[date, dict[str, str]] | None:
    ref = f"archive/{year}"
    try:
        part = ctx.client.get(archive_url(year))
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return None
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return None
    ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("archive", part),)))
    return archive_links(part.body)


def _cancel(ctx: RunContext, present: set[str]) -> None:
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


def step(ctx: RunContext, *, live: bool, lookback: int = LIVE_LOOKBACK) -> None:
    """Read the newest schedule of each chamber. The caller's run is open."""
    links = _archive(ctx, ctx.today.year)
    if not links:
        return
    published = sorted(day for day in links if day <= ctx.today)[-lookback:]
    present: set[str] = set()
    complete = True
    done: set[str] = set()
    ensured: set[int] = set()
    for day in reversed(published):  # newest first: its version of a meeting stands
        for chamber, url in reversed(links[day].items()):
            found, ok = _read_schedule(
                ctx, chamber, url, day, live=live, done=done, ensured=ensured
            )
            present |= found
            complete = complete and ok
    if live and complete and present:
        _cancel(ctx, present)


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
    session = fast.in_session(conn, NM, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=NM,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
