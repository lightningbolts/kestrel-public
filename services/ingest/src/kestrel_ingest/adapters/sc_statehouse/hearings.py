"""South Carolina committee meetings and agendas (K-512, decision 0562).

The Legislative Services Agency publishes the House and Senate meeting schedules at
`www.scstatehouse.gov/meetings.php?chamber=H` and `?chamber=S`. Each page gives a week; the
`archiveweek` number walks back (`1` is last week) and `-1` is next week. A meeting row names the
time, room and committee, and links the agenda PDF (`/agendas/126h16284.pdf`). The agenda PDF
names the measures (H. 4805, S. 695), which are linked by bill identity.

The page also lists room reservations that are not committee hearings ("Legislative Group:
Rep. ...", "SC Teen Pact"). Only a row with an agenda PDF is a hearing: the official notice is
what makes it one, and it is also the only row whose subject Kestrel can describe without
copying a person's name.

`archiveweek` does not always count from the current week: all day Monday, and on Saturday from
4:30 PM, the site counts from the next one, so `1` is this week, and past the last posted week it
repeats that week. The live step therefore goes by the week a page's heading names, not by the
number it asked for, and reads one page further back when the count is a week ahead (K-1214,
decision 0982).

The live step reads two weeks ahead, the current week and the week behind; the backfill walks
`archiveweek` from the current week back to January 2025, a few weeks a run. Source keys carry
the week the meeting falls in, not the week of the page that listed it: a week's page can also
list the next week's meetings, and keying by the page stored one meeting twice (K-620, decision
0645). A live run cancels a meeting still ahead only when no page it read lists it, and cancels
nothing when a page failed. A past meeting keeps the status the source gives it: the source does
not say it was held.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.sc_statehouse import parse
from kestrel_ingest.adapters.sc_statehouse.parse import SC
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SOURCE = parse.SOURCE
TZ = parse.TZ
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
WWW = parse.WWW
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
LIVE_WEEKS = (-2, -1, 0, 1)
CHAMBERS = ("H", "S")
BATCH = 8  # archive weeks a backfill run reads before it saves and stops
MAX_WEEK = 260  # the archive does not go back this far; a stop for a bad source

_DAY = re.compile(
    r'<span style="font-weight:bold;\s*text-decoration:underline;">([^<]+)</span>', re.I
)
_ENTRY = re.compile(r'<li style="margin:5px 0 15px[^"]*">(.*?)</li>', re.S | re.I)
_AGENDA = re.compile(r'href="/agendas/([0-9a-z]+)\.pdf"', re.I)
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.I)
_WEEK = re.compile(r"Week of ([A-Za-z]+ \d{1,2}, \d{4})")
_BILL = re.compile(r"\b([HS])\s*[.:]\s*([1-9]\d{0,4})\b")
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


@dataclass(frozen=True)
class HearingRef:
    week: date  # the Monday of the page's week
    stem: str  # the agenda PDF name, '126h16284'
    committee: str
    chamber_id: str | None
    day: date
    starts_at: datetime
    location: str | None
    time_text: str
    status: str
    agenda_url: str

    @property
    def source_key(self) -> str:
        # The meeting's own week, so the two pages that list one meeting give it one key (K-620).
        return f"{PREFIX}{monday(self.day).isoformat()}:{self.stem}"


@dataclass(frozen=True)
class Item:
    bill: parse.BillRef | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    source_key: str
    session_identifier: str
    chamber_id: str | None
    committee_code: str | None
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_of(today: date, seq: int) -> date:
    """The Monday an `archiveweek` number names, relative to `today`'s week. A positive number
    walks back; a negative one walks forward (`-1` is next week)."""
    return monday(today) - timedelta(days=7 * seq)


def page_url(chamber: str, week: int = 0) -> str:
    if week == 0:
        return f"{WWW}/meetings.php?chamber={chamber}"
    return f"{WWW}/meetings.php?chamber={chamber}&archiveweek={week}"


def agenda_url(stem: str) -> str:
    return f"{WWW}/agendas/{stem}.pdf"


def _week_start(body: bytes) -> date:
    m = _WEEK.search(body.decode("utf-8", "replace"))
    if m is None:
        raise parse.ShapeChanged("a meeting page with no week heading")
    parts = m[1].replace(",", "").split()
    return date(int(parts[2]), _MONTHS[parts[0][:3]], int(parts[1]))


def _chamber(stem: str, page_chamber: str) -> str | None:
    marker = stem[3:4].lower()  # '126h...', '126s...', '126j...'
    if marker == "h":
        return "sc-lower"
    if marker == "s":
        return "sc-upper"
    if marker == "j":
        return None
    return parse.CHAMBERS.get(page_chamber)


def _status(entry: str) -> str:
    low = " ".join(entry.lower().split())
    if "cancel" in low:
        return "cancelled"
    if "changed" in low:
        return "changed"
    return "scheduled"


def parse_page(body: bytes, page_chamber: str) -> list[HearingRef]:
    """The hearing rows of one chamber's week page: those that link an agenda PDF."""
    text = body.decode("utf-8", "replace")
    week = _week_start(body)
    out: list[HearingRef] = []
    days = [(m.start(), m[1]) for m in _DAY.finditer(text)]
    if not days:
        raise parse.ShapeChanged("a meeting page with no day headings")
    for entry in _ENTRY.finditer(text):
        block = entry[1]
        agenda = _AGENDA.search(block)
        if agenda is None:
            continue
        day_text = ""
        for start, raw in days:
            if start > entry.start():
                break
            day_text = raw
        parts = day_text.replace(",", "").split()
        if len(parts) == 4:  # 'Monday December 14 2026'
            parts = parts[1:]
        if len(parts) != 3 or parts[0][:3] not in _MONTHS:
            continue
        day = date(int(parts[2]), _MONTHS[parts[0][:3]], int(parts[1]))
        plain = re.sub(r"<[^>]+>", " ", block)
        plain = " ".join(re.sub(r"<[^>]+>", " ", plain).split())
        # TIME -- ROOM -- COMMITTEE, up to the first revision line.
        head = re.split(
            r"\s*(?:REVISIONS:|Agenda Available|Archive Broadcast|Live Broadcast)",
            plain,
            maxsplit=1,
        )[0]
        pieces = [p.strip(" -") for p in head.split("--")]
        if len(pieces) < 3:
            continue
        time_text, location, committee = pieces[0], pieces[1], " -- ".join(pieces[2:]).strip()
        committee = re.split(r"\s+on\s+(?=[HS]\s*[.:]\s*\d)", committee)[0].strip()
        if not committee:
            continue
        clock = _TIME.search(time_text)
        at = time(0, 0)
        if clock is not None:
            hour, minute, half = int(clock[1]), int(clock[2]), clock[3].lower()
            if half == "p" and hour != 12:
                hour += 12
            if half == "a" and hour == 12:
                hour = 0
            at = time(hour, minute)
        stem = agenda[1].lower()
        out.append(
            HearingRef(
                week=week,
                stem=stem,
                committee=committee,
                chamber_id=_chamber(stem, page_chamber),
                day=day,
                starts_at=datetime.combine(day, at, ZONE),
                location=location or None,
                time_text=time_text if clock is None else "",
                status=_status(block),
                agenda_url=agenda_url(stem),
            )
        )
    return out


def agenda_items(body: bytes) -> tuple[Item, ...]:
    """The measures an agenda PDF names, each once, in the PDF's order."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:  # noqa: BLE001 - a broken PDF is a logged failure, not a guess
        return ()
    out: list[Item] = []
    seen: set[str] = set()
    for letter, number in _BILL.findall(text):
        code = f"{letter.upper()} {int(number)}"
        if code in seen:
            continue
        seen.add(code)
        bill = parse.BillRef(letter.upper(), int(number))
        out.append(Item(bill=bill, item_kind="public_hearing", description=bill.identifier))
    return tuple(out)


def meeting(ref: HearingRef, items: tuple[Item, ...]) -> Meeting:
    title = ref.committee
    if ref.time_text:
        title = f"{title} ({ref.time_text})"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=parse.session_identifier(parse.session_year(ref.day)),
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=ref.committee,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=ref.status,
        agenda_url=ref.agenda_url,
        title=title,
        items=items,
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "weeks": dict(value.get("weeks") or {}),
        "agendas": dict(value.get("agendas") or {}),
        "next_week": int(value.get("next_week") or 0),
        "checked_at": value.get("checked_at"),
    }


def _read_agenda(ctx: RunContext, ref: HearingRef, state: dict[str, Any]) -> tuple[Item, ...]:
    previous = state["agendas"].get(ref.stem)
    try:
        part = fast.get_part(ctx.client, "agenda", ref.agenda_url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return ()
    sha = part.sha256.hex()
    if previous != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"agenda/{ref.stem}"), (part,)))
        state["agendas"][ref.stem] = sha
    return agenda_items(part.body)


def _commit(
    ctx: RunContext,
    refs: list[HearingRef],
    state: dict[str, Any],
    *,
    live: bool,
) -> None:
    for ref in refs:
        items = _read_agenda(ctx, ref, state)
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting(ref, items),
            jurisdiction_id=SC,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()


def _read_page(
    ctx: RunContext,
    chamber: str,
    seq: int,
    state: dict[str, Any],
    today: date,
    *,
    drift: int,
    read: set[date] | None = None,
) -> tuple[date, list[HearingRef]] | None:
    """One chamber's page: the Monday its heading names and its hearings, or None if it failed.
    The heading may be up to `drift` weeks from the week `seq` should name. A page whose bytes did
    not change is not stored again (rule 4). `read` are the weeks this run already has from the
    chamber: the site's second page of one week differs in its links, so it has its own hash."""
    expected = week_of(today, seq)
    try:
        part = fast.get_part(ctx.client, f"meetings-{chamber}-{seq}", page_url(chamber, seq))
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": f"hearings/{chamber}/{seq}", "error": str(e)})
        return None
    try:
        week = _week_start(part.body)
        if week != monday(week) or abs(week - expected) > timedelta(weeks=drift):
            raise parse.ShapeChanged(f"asked for the week of {expected}, got {week}")
        page = parse_page(part.body, chamber)
    except Exception as e:  # noqa: BLE001 - one bad page is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": f"hearings/{chamber}/{seq}", "error": f"{type(e).__name__}: {e}"})
        return None
    key = f"{chamber}/{week.isoformat()}" + ("/again" if week in (read or ()) else "")
    sha = part.sha256.hex()
    if state["weeks"].get(key) != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"week/{key}"), (part,)))
        state["weeks"][key] = sha
    return week, page


def _read_week(ctx: RunContext, seq: int, state: dict[str, Any], today: date) -> date | None:
    """The backfill's step: read both chambers' page for one archive week and commit its meetings.
    Returns its Monday, or None if a page failed or names another week: the walk keeps its place
    by the number, so it waits for a day on which the number means what it should."""
    found: list[HearingRef] = []
    for chamber in CHAMBERS:
        page = _read_page(ctx, chamber, seq, state, today, drift=0)
        if page is None:
            return None
        found += page[1]
    _commit(ctx, list({ref.source_key: ref for ref in found}.values()), state, live=False)
    return week_of(today, seq)


def _cancel_missing(ctx: RunContext, weeks: list[date], seen: set[str], *, live: bool) -> None:
    """Cancel a meeting still ahead in a week just read that no page of this run listed. A row
    stored before K-620 under the week of the page that listed it is present while its agenda is
    listed, so the change of key never reads as a cancellation."""
    stems = {key.rsplit(":", 1)[1] for key in seen}
    present = seen | {f"{PREFIX}{week.isoformat()}:{stem}" for week in weeks for stem in stems}
    for week in weeks:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=f"{PREFIX}{week.isoformat()}:",
            present=present,
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()


def run_live(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, SC).value)
    live = ctx.kind == "live" and bool(state["weeks"])
    found: dict[str, HearingRef] = {}
    read: dict[str, set[date]] = {chamber: set() for chamber in CHAMBERS}
    failed = False
    for chamber in CHAMBERS:
        seqs = list(LIVE_WEEKS)
        for seq in seqs:
            page = _read_page(ctx, chamber, seq, state, today, drift=1, read=read[chamber])
            if page is None:
                failed = True
                continue
            week, refs = page
            read[chamber].add(week)
            found.update((ref.source_key, ref) for ref in refs)
            if seq == LIVE_WEEKS[-1] and week > week_of(today, seq):
                seqs.append(seq + 1)  # the count is a week ahead: the week behind is one further
    _commit(ctx, list(found.values()), state, live=live)
    seen = set(found)
    # A week is known in full only from both chambers' pages.
    weeks = sorted(set.intersection(*read.values()))
    # A page that failed may have listed a meeting of another week; cancel nothing on a guess.
    if live and not failed:
        _cancel_missing(ctx, weeks, seen, live=live)
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, SC, Cursor(state))


def run_backfill(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, SC).value)
    seq = state["next_week"]
    read = 0
    while seq <= MAX_WEEK and read < BATCH:
        week = _read_week(ctx, seq, state, today)
        if week is None:
            save_cursor(ctx.conn, HEARINGS_SOURCE, SC, Cursor(state))
            return
        read += 1
        seq += 1
        state["next_week"] = seq
        save_cursor(ctx.conn, HEARINGS_SOURCE, SC, Cursor(state))
        if week + timedelta(days=6) < FLOOR:
            break
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, SC, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    session = kind == "live"

    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx, today)
        else:
            run_live(ctx, today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=SC,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, SC).value
    session = fast.in_session(conn, SC, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every(SOURCE),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    return run_cycle(conn, client, store, kind=kind, now=now, today=today)


def run_hearings_backfill(
    conn: Any, client: Any, store: Any, *, now: datetime | None = None
) -> Any:
    now = now or datetime.now(UTC)
    today = now.astimezone(ZONE).date()
    return run_cycle(conn, client, store, kind="backfill", now=now, today=today)
