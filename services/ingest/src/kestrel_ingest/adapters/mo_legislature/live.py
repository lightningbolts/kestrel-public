"""The Missouri live runner (K-126, decisions 0149, 0151 and the K-126 decision).

    python -m kestrel_ingest.adapters.mo_legislature.live

Cron starts it every 2 minutes under `flock -n`. Each start, in session:

1. **The Senate change list.** One request each for today's and yesterday's Senate
   `DailyActions` page (Central time). A page whose bytes are unchanged is not stored again. On a
   changed page, each bill whose action text for that day differs from the last read is
   re-read: a Senate bill from its three Senate pages (1 request per second), a House bill from
   its House XML (first in the House queue).
2. **The House lists**, at most every 30 minutes (the House's own rule): the bill list, the daily
   calendar and the hearing list, each a conditional GET. New bills on the list, the bills on a
   calendar that changed in the last day (`WATCH_FOR`), and the bills at today's hearings join
   the House queue (K-290).
3. **The House queue**, for at most `HOUSE_BUDGET` seconds a start (about 4 bills at the House's
   20 second `Crawl-delay`, so about 120 bills an hour).

**A Senate outage** (K-399, decision 0458). A Senate day page that does not answer (an HTTP
error, a timeout) is logged in the run's errors with its URL and its held state is kept, so the
next start reads it again; the start goes on to the other day and the House half, and ends
`partial`. While a Senate day page fails, no Senate bill is read that start: the bills a page
named as changed are held in `retry` with their attempts as they were, so an outage uses up no
bill's `MAX_ATTEMPTS`. A Senate page that answers with a changed shape still fails the start.
A prefiled bill the Senate has not numbered yet (card 0, link `SB`) is left out and counted as
`unnumbered`; it is read once it has a number.

A House bill is read with the validators of its last committed read: a 304 stores and writes
nothing (decision 0368). Each fetch is stored raw (rule 3) before it is parsed, and each bill
is committed in its own transaction through the normalizer (`pipeline.commit`), so an
unchanged bill writes nothing (rule 4). A bill that fails is retried on the next starts, up
to `MAX_ATTEMPTS`.

The first start, with no cursor, is a backfill (rule 5): no events and no deliveries. It reads
both bill lists and then every bill, `BACKFILL_BUDGET` seconds a start, saving its place, so a
stopped backfill resumes. The House half is slow (about 2,100 bills at 20 seconds, about 12 hours).
The first live start after it alerts only on real differences.

Out of session, the runner runs once a day (decision 0149, section 1).

The session followed is the newest Missouri regular session in `core.sessions` that has
convened, or that the Senate has posted ahead (K-250, decision 0325). Each start asks the Senate
for next year's bill list (`BillList?year=2027`) at most once an hour, and the House's when the
Senate's lists nothing; once one lists a bill, the year gets its `core.sessions` row and the
next start reads it whole as a backfill (rule 5), from its first prefiled bill on December 1,
not when Open States adds it. While the new session has not convened, a list the other chamber
has not posted yet counts as empty: its bills come in through the live House list.
"""

from __future__ import annotations

import hashlib
import sys
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature import hearings
from kestrel_ingest.adapters.mo_legislature.endpoints import MO, SOURCE, TZ
from kestrel_ingest.adapters.mo_legislature.parse import (
    BillRef,
    NotFound,
    ShapeChanged,
    bill_ref,
    parse_calendar,
    parse_daily,
    parse_hearings,
    parse_house_bill,
    parse_house_list,
    parse_senate_bill,
    parse_senate_list,
    source_key,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.fast.sessions import due_probe, ensure_session, has_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

HOUSE_EVERY = timedelta(minutes=30)  # the House asks for no poll more often than this
WATCH_FOR = timedelta(days=1)  # calendar bills are re-read this long after the calendar changed
HOUSE_BUDGET = 90.0  # seconds of House bill reads a live start
BACKFILL_BUDGET = 270.0  # seconds of bill reads a backfill start
MAX_ATTEMPTS = 5
SAVE_EVERY = 10  # bills between saved progress


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


@dataclass
class State:
    """The cursor (`ingest.cursors` row of `mo-legislature`)."""

    year: int | None = None
    # The unfinished backfill: the Senate bills ([type, number, Senate id]) and House bills
    # ([type, number]) still to read. None once it is done.
    backfill: dict[str, list[list[Any]]] | None = None
    days: dict[str, dict[str, str]] = field(default_factory=dict)  # day -> bill -> sha of its text
    senate_ids: dict[str, int] = field(default_factory=dict)  # 'SB 835' -> 417
    house_queue: list[str] = field(default_factory=list)  # House bills to read, in order
    house_bills: list[str] = field(default_factory=list)  # every House bill on the list
    calendar: list[str] = field(default_factory=list)  # House bills on the daily calendar
    hearings: list[str] = field(default_factory=list)  # House bills at today's hearings
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)  # bill -> attempts, quiet
    house_at: str | None = None  # when the House lists were last read
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    # K-290: each House bill's ETag and Last-Modified from its last committed 200 ('HB 1740' ->
    # {'etag': ...}), so an unchanged bill answers 304 and is neither stored nor committed.
    house_tags: dict[str, dict[str, str]] = field(default_factory=dict)
    calendar_sha: str | None = None  # the calendar's bytes as last read
    calendar_at: str | None = None  # when the calendar last changed
    hearings_day: str | None = None  # the day `hearings` was parsed for
    checked_at: str | None = None
    posted: list[int] = field(default_factory=list)  # years the Senate or House posted ahead
    probed: dict[str, str] = field(default_factory=dict)  # year -> last probe with no bills
    fresh: bool = False  # a new year whose backfill has not read its lists yet

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in value.items() if k in known})

    def dump(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    def new_year(self, year: int) -> None:
        """A new regular session: its bills start from nothing (the old year's stay stored)."""
        self.year = year
        self.backfill = None  # an unfinished backfill of the old year starts over on the new one
        self.days, self.senate_ids, self.house_queue, self.house_bills = {}, {}, [], []
        self.calendar, self.hearings, self.retry = [], [], {}
        self.house_at, self.validators, self.house_tags = None, {}, {}
        self.calendar_sha = self.calendar_at = self.hearings_day = None
        self.fresh = True  # its first read is a backfill: no events (rule 5)


def followed(
    conn: Any, today: date, posted: list[int]
) -> tuple[int, date | None, date | None] | None:
    """(year, start, end) of the newest Missouri regular session that has convened (or has no
    date), or that a chamber has posted ahead."""
    cur = conn.cursor()
    cur.execute(
        "select identifier::int, start_date, end_date from core.sessions"
        " where jurisdiction_id = %s and identifier ~ '^[0-9]{4}$'"
        " and (start_date is null or start_date <= %s or identifier = any(%s))"
        " order by identifier desc limit 1",
        (MO, today, [str(y) for y in posted]),
    )
    row = cur.fetchone()
    conn.commit()
    return None if row is None else (int(row[0]), row[1], row[2])


def _lists_bills(client: Any, url: str, parse: Callable[[bytes], Any]) -> RawPart | None:
    """The list's part when it lists at least one bill, else None (not posted, or empty)."""
    resp = client.get(url)
    if resp.status != 200:
        return None
    part = fast.part_of("list", resp)
    try:
        parse(resp.body)
    except (NotFound, ShapeChanged):
        return None
    return part


def discover(ctx: RunContext, state: State, year: int) -> int | None:
    """Next year's session, once the Senate's (else the House's) bill list for it lists a
    bill: its row is made and the year returned. Asked no sooner than an hour after a probe
    that found none."""
    nxt = year + 1
    if nxt in state.posted or not due_probe(state.probed, str(nxt), ctx.now):
        return None
    for name, url, parse in (
        ("senate-list", ep.senate_list_url(nxt), parse_senate_list),
        ("house-list", ep.house_list_url(nxt), parse_house_list),
    ):
        part = _lists_bills(ctx.client, url, parse)
        if part is not None:
            ctx.sink(RawObject(RawRef(SOURCE, f"{nxt}/{name}"), (part,)))
            break
    else:
        state.probed[str(nxt)] = ctx.now.isoformat()
        ctx.counts["sessions_not_posted"] += 1
        return None
    state.probed.pop(str(nxt), None)
    ensure_state(ctx.conn, "mo")
    identifier, title, start, end = ep.regular_session(nxt)
    if ensure_session(ctx.conn, MO, identifier, title, "regular", start, end):
        ctx.counts["sessions_created"] += 1
    state.posted = sorted({*state.posted, nxt})
    return nxt


class Cycle:
    """One start's work, inside an open run."""

    def __init__(
        self,
        ctx: RunContext,
        state: State,
        year: int,
        clock: Callable[[], float],
        prefiling: bool = False,
    ) -> None:
        self.ctx = ctx
        self.state = state
        self.year = year
        self.clock = clock
        self.prefiling = prefiling  # the session has not convened
        self.senate_down = False  # a Senate day page failed to fetch this start (K-399)

    # --- one bill ---------------------------------------------------------------------------

    def _commit(self, raw: RawObject, snap_of: Callable[[], BillSnapshot], quiet: bool) -> None:
        ids = self.ctx.sink(raw)
        snap = snap_of()
        kind: RunKind = "backfill" if quiet or self.ctx.kind == "backfill" else "live"
        done = commit_snapshot(
            self.ctx.conn,
            snap,
            run_id=self.ctx.run_id,
            run_kind=kind,
            raw_object_id=next(iter(ids.values())),
            timezone=TZ,
        )
        self.ctx.counts["changed" if done.changed else "unchanged"] += 1
        self.ctx.counts["events"] += done.recorded

    def read_bill(self, ref: BillRef) -> bool:
        """Fetch, store, parse and commit one bill. A failure is logged and kept for a retry;
        a bill the backfill failed is written quietly when it succeeds."""
        held = self.state.retry.get(ref.identifier, {})
        quiet = bool(held.get("quiet")) or self.ctx.kind == "backfill"
        try:
            if ref.senate:
                self._senate(ref, quiet)
            else:
                self._house(ref, quiet)
        except Exception as e:  # one bad bill must not stop the run
            self.ctx.conn.rollback()
            attempts = int(held.get("attempts", 0)) + 1
            note = f"{type(e).__name__}: {e}"
            if attempts >= MAX_ATTEMPTS:
                self.state.retry.pop(ref.identifier, None)
                note += f" (dropped after {attempts} attempts)"
            else:
                self.state.retry[ref.identifier] = {"attempts": attempts, "quiet": quiet}
            self.ctx.errors.append({"ref": ref.identifier, "error": note})
            return False
        self.state.retry.pop(ref.identifier, None)
        return True

    def _senate(self, ref: BillRef, quiet: bool) -> None:
        bill_id = self.state.senate_ids.get(ref.identifier)
        if bill_id is None:
            raise LookupError(f"no Senate bill id for {ref.identifier}")
        client, y = self.ctx.client, self.year
        parts = (
            fast.get_part(client, "page", ep.senate_bill_url(y, bill_id)),
            fast.get_part(
                client, "actions", ep.senate_actions_url(y, bill_id, ref.bill_type, ref.number)
            ),
            fast.get_part(client, "text", ep.senate_text_url(y, bill_id)),
        )
        raw = RawObject(RawRef(SOURCE, source_key(y, ref)), parts)
        self._commit(
            raw,
            lambda: parse_senate_bill(y, ref, parts[0].body, parts[1].body, parts[2].body),
            quiet,
        )
        self.ctx.counts["senate_bills"] += 1

    def _house(self, ref: BillRef, quiet: bool) -> None:
        """A conditional GET with the validators of the bill's last committed read: a 304 is
        the bill as committed, so nothing is stored or written (rules 3 and 4). The new
        validators are kept only once the commit succeeded, so a failed bill is read whole."""
        url = ep.house_bill_url(self.year, ref.bill_type, ref.number)
        held = self.state.house_tags.get(ref.identifier)
        validators = {url: held} if held else {}
        part = fast.fetch_if_changed(self.ctx.client, "bill", url, validators)
        if part is None:
            self.ctx.counts["house_unchanged"] += 1
            return
        raw = RawObject(RawRef(SOURCE, source_key(self.year, ref)), (part,))
        self._commit(raw, lambda: parse_house_bill(self.year, ref, part.body), quiet)
        if url in validators:
            self.state.house_tags[ref.identifier] = validators[url]
        else:
            self.state.house_tags.pop(ref.identifier, None)
        self.ctx.counts["house_bills"] += 1

    def save(self) -> None:
        save_cursor(self.ctx.conn, SOURCE, MO, Cursor(self.state.dump()))

    # --- the backfill -----------------------------------------------------------------------

    def _store(self, key: str, part: RawPart) -> None:
        self.ctx.sink(RawObject(RawRef(SOURCE, f"{self.year}/{key}"), (part,)))

    def _ahead(self, parse: Callable[[bytes], Any], body: bytes, empty: Any) -> Any:
        """A bill list, parsed. Before the session convenes one chamber may not have posted
        its list yet (the House serves its error page): that list counts as empty."""
        try:
            return parse(body)
        except (NotFound, ShapeChanged):
            if not self.prefiling:
                raise
            self.ctx.counts["lists_not_posted"] += 1
            return empty

    def backfill(self, budget: float) -> None:
        state = self.state
        if state.backfill is None:
            senate = fast.get_part(self.ctx.client, "senate-list", ep.senate_list_url(self.year))
            self._store("senate-list", senate)
            house = fast.get_part(self.ctx.client, "house-list", ep.house_list_url(self.year))
            self._store("house-list", house)
            listed = self._ahead(parse_senate_list, senate.body, [])
            house_refs, other = self._ahead(parse_house_list, house.body, ([], []))
            if not listed and not house_refs:
                raise ShapeChanged("neither chamber lists a bill")
            self.ctx.counts["not_bills"] += len(other)
            state.senate_ids.update({r.identifier: i for r, i in listed})
            state.house_bills = sorted(r.identifier for r in house_refs)
            state.backfill = {
                "senate": [[r.bill_type, r.number] for r, _ in listed],
                "house": [[r.bill_type, r.number] for r in house_refs],
            }
            state.fresh = False
            self.save()
        start = self.clock()
        done = 0
        for half in ("senate", "house"):
            todo = state.backfill[half]
            while todo and self.clock() - start < budget:
                bill_type, number = todo[0]
                self.read_bill(BillRef(str(bill_type), int(number)))
                todo.pop(0)
                done += 1
                if done % SAVE_EVERY == 0:
                    self.save()
        if not state.backfill["senate"] and not state.backfill["house"]:
            state.backfill = None
            self.ctx.counts["backfill_done"] = 1

    # --- a live start -----------------------------------------------------------------------

    def senate_days(self, today: date) -> list[BillRef]:
        """Read today's and yesterday's Senate action lists. Returns the bills whose text for
        the day changed, Senate and House bills alike."""
        changed: list[BillRef] = []
        days = [today - timedelta(days=1), today]
        for day in days:
            url = ep.daily_actions_url(day, self.year)
            try:
                part = fast.get_part(self.ctx.client, "daily", url)
            except (fast.FetchFailed, urllib.error.URLError, TimeoutError, ConnectionError) as e:
                # K-399: the Senate is down. The day's held state stays, so the next start
                # reads the page again; the other day's page and the House half go on.
                self.senate_down = True
                self.ctx.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                self.ctx.counts["days_failed"] += 1
                continue
            held = self.state.days.get(day.isoformat(), {})
            sha = _sha(part.body)
            if held.get("_page") == sha:
                self.ctx.counts["days_unchanged"] += 1
                continue
            self._store(f"daily/{day:%Y%m%d}", part)
            fresh: dict[str, str] = {"_page": sha}
            cards = parse_daily(part.body)
            self.ctx.counts["unnumbered"] += cards.unnumbered
            for card in cards:
                key = card.ref.identifier
                text = _sha("\n".join(card.actions).encode())
                fresh[key] = text
                if card.senate_id is not None:
                    self.state.senate_ids[key] = card.senate_id
                if held.get(key) != text and card.ref not in changed:
                    changed.append(card.ref)
            self.state.days[day.isoformat()] = fresh
            self.ctx.counts["days_changed"] += 1
        keep = {d.isoformat() for d in days}
        self.state.days = {k: v for k, v in self.state.days.items() if k in keep}
        return changed

    def house_lists(self, now: datetime, today: date) -> list[str]:
        """Every 30 minutes: the bill list, the calendar and the hearings, each a conditional
        GET. Returns the House bills to queue: new ones, then the watched ones."""
        state = self.state
        if state.house_at and now - datetime.fromisoformat(state.house_at) < HOUSE_EVERY:
            return []
        state.house_at = now.isoformat()
        out: list[str] = []
        lists = (
            ("house-list", ep.house_list_url(self.year)),
            ("house-calendar", ep.house_calendar_url(self.year)),
            ("house-hearings", ep.house_hearings_url(self.year)),
        )
        day = today.isoformat()
        for name, url in lists:
            if name == "house-hearings" and state.hearings_day != day:
                # The bills at today's hearings come from parsing the list on the day, so the
                # first read of a day is whole even when the list itself has not changed.
                state.validators.pop(url, None)
            part = fast.fetch_if_changed(self.ctx.client, name, url, state.validators)
            if part is None:
                self.ctx.counts["lists_unchanged"] += 1
                continue
            self._store(name, part)
            try:
                if name == "house-list":
                    refs, other = parse_house_list(part.body)
                    self.ctx.counts["not_bills"] += len(other)
                    known = set(state.house_bills)
                    out += [r.identifier for r in refs if r.identifier not in known]
                    state.house_bills = sorted(r.identifier for r in refs)
                elif name == "house-calendar":
                    state.calendar = [r.identifier for r in parse_calendar(part.body)]
                    if _sha(part.body) != state.calendar_sha:
                        state.calendar_sha, state.calendar_at = _sha(part.body), now.isoformat()
                else:
                    state.hearings = [r.identifier for r in parse_hearings(part.body, {today})]
                    state.hearings_day = day
            except NotFound:  # not published yet (a new session's lists)
                state.validators.pop(url, None)
                self.ctx.counts["lists_missing"] += 1
        # An unchanged calendar still names bills whose own files change every hour, so its
        # bills are read again (a 304 when unchanged) for WATCH_FOR after the calendar changed.
        # A calendar that has not changed for longer (the veto session's, read in November) is
        # an old one: its bills are not re-read. Hearing bills only on the hearing day.
        current = (
            bool(state.calendar_at)
            and now - datetime.fromisoformat(str(state.calendar_at)) < WATCH_FOR
        )
        watched = (state.calendar if current else []) + (
            state.hearings if state.hearings_day == day else []
        )
        if not current and state.calendar:
            self.ctx.counts["calendar_stale"] += 1
        for bill in watched:
            if not bill.startswith("S") and bill not in out:
                out.append(bill)
        return out

    def live(self, now: datetime, today: date, house_budget: float) -> None:
        state = self.state
        changed = self.senate_days(today)
        senate = [r for r in changed if r.senate]
        front = [r.identifier for r in changed if not r.senate]
        for key in list(state.retry):
            ref = bill_ref(key)
            if ref.senate:
                if ref not in senate:
                    senate.append(ref)
            elif key not in front:
                front.append(key)
        if self.senate_down:
            # K-399: no Senate bill is read while a Senate day page fails, so an outage does
            # not use up a bill's attempts. A bill a page named as changed is held for the next
            # start (its attempts as they were); held bills stay held.
            for ref in senate:
                self.state.retry.setdefault(ref.identifier, {"attempts": 0, "quiet": False})
            self.ctx.counts["senate_deferred"] += len(senate)
            senate = []
        for ref in senate:
            self.read_bill(ref)
        queued = front + [b for b in state.house_queue if b not in front]
        queued += [b for b in self.house_lists(now, today) if b not in queued]
        start = self.clock()
        while queued and self.clock() - start < house_budget:
            self.read_bill(bill_ref(queued.pop(0)))
        state.house_queue = queued
        self.ctx.counts["house_queue"] = len(queued)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    house_budget: float = HOUSE_BUDGET,
    backfill_budget: float = BACKFILL_BUDGET,
    note: Callable[[int], None] | None = None,
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    value = load_cursor(conn, SOURCE, MO).value
    state = State.load(value)
    session = fast.in_session(conn, MO, today) or fast.prefiling(conn, MO, today)
    found = followed(conn, today, state.posted)
    year = found[0] if found else ep.session_year(today)
    if note is not None:
        note(year)  # the poll probe reads the Senate's daily pages of this session
    prefiling = bool(found and found[1] and found[1] > today)
    if value and state.year is not None and state.year != year:
        state.new_year(year)  # a new session: read whole, silently
    backfill_open = not value or state.backfill is not None or state.fresh
    due = fast.is_due(
        has_cursor=bool(value),
        backfill_open=backfill_open,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("mo-legislature"),
    )
    if not due:
        return None
    kind: RunKind = "backfill" if backfill_open else "live"

    def work(ctx: RunContext) -> None:
        if not has_session(ctx.conn, MO, str(year)):
            # No Missouri session at all yet (Open States seeds the first one).
            ctx.errors.append({"ref": str(year), "error": f"no core.sessions row for MO {year}"})
            return
        if state.year != year:
            state.new_year(year)
        # The next session is looked for once this one has adjourned: Missouri takes prefiled
        # bills from December 1, after the May sine die.
        ended = bool(found and found[2] and found[2] < today)
        nxt = discover(ctx, state, year) if kind == "live" and ended else None
        if nxt is not None:  # the next start reads the new session whole, as a backfill
            state.new_year(nxt)
            state.checked_at = now.isoformat()
            save_cursor(ctx.conn, SOURCE, MO, Cursor(state.dump()))
            return
        cycle = Cycle(ctx, state, year, clock, prefiling)
        if kind == "backfill":
            cycle.backfill(backfill_budget)
        else:
            cycle.live(now, today, house_budget)
        state.checked_at = now.isoformat()
        cycle.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=MO,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


class DailyActionsProbe:
    """The cheap check of poll mode (K-762, decision 0726): today's and yesterday's Senate
    `DailyActions` pages, the first request a live run makes and its change list, with the
    last SHA-256 of each kept in memory. The Senate sends no validators, so a quiet poll costs
    the two pages. A new local day is a change even before its page exists, so a sitting that
    starts early is seen at the first probe after midnight. The session year comes from the run,
    which resolves it from `core.sessions` and its own helper (decision 0678)."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.year: int | None = None
        self.day: date | None = None

    def note(self, year: int) -> None:
        self.year = year

    def __call__(self, client: Fetcher) -> bool:
        if self.year is None:
            return False
        today = fast.local_today(self._now(), TZ)
        changed = self.day is not None and today != self.day
        self.day = today
        urls = [ep.daily_actions_url(day, self.year) for day in (today - timedelta(days=1), today)]
        return self.state.changed(client, urls) or changed


def main(argv: list[str]) -> int:
    probe = DailyActionsProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.mo_legislature.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store, note=probe.note)
        ),
        probe=probe,
        jurisdiction_id=MO,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
