"""The Idaho Legislature fast adapter's live runner (K-155, spec sections 2 and 5, decision 0245).

    python -m kestrel_ingest.adapters.id_legislature.live
    python -m kestrel_ingest.adapters.id_legislature.live --backfill 2026 [--dry-run]

Cron starts it every 15 minutes under `flock -n` (infra/cron/crontab). It reads the Idaho
Legislature's own pages (`endpoints`) and is Idaho's primary source; the Open States runner stays
as the backstop and only fills what this adapter lacks (decision 0014). Each start does one of:

* **Backfill.** With no cursor, the run lists every measure of the tracked sessions and reads
  each one's page as a backfill run: no events and no deliveries (AGENTS.md rule 5). Progress is
  saved every `BACKFILL_CHUNK` measures, so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live', so events fire), on every start while a dated Idaho
  `core.sessions` row covers today; out of session at the idle pace (5 minutes, `fast.is_due`).

The tracked sessions are Idaho's `core.sessions` rows named by a year ('2026') from this year or
last year: the Governor acts on a bill for days after sine die. The Open States backstop creates
each row with its dates. Extraordinary sessions stay with Open States.

A live run reads each tracked year's status list page, one request of about 3.5 MB. The page has
no ETag and no Last-Modified, and its WordPress frame changes on every request (a nonce and the
time), so the runner hashes only the measure table (`table_digest`). When the table is the one
it last stored, nothing is stored and nothing is parsed (rule 4). Otherwise the page is stored raw
(rule 3), then parsed, and each measure whose row (status, mark, short title) changed, or is new,
has its page read (one request). The statuses change when the day's journals post, so most
polls of a session day cost one request.

A status does not move for every action ('Retained on calendar' on third reading), so each run
also re-reads a few measures (`ROTATE_IN_SESSION`, or `ROTATE_OUT_OF_SESSION` between sessions):
first those whose row changed in the last `LOOKBACK`, then those of a session open today, the
longest unread first. Between sessions the runner starts every 5 minutes (decision 0461), so the
rotation leaves out every measure already read that Mountain day: the day's first starts read
each measure once, and the others cost the lists alone (K-1198, decision 0974). On December 31 the
measures of the year about to leave the tracked sessions are rotated all day, because no later day
reads them. A measure that fails stays in `retry`, and a run retries at most
`RETRY_PER_RUN` of them, fewest attempts first.

Each measure page read is reduced to a digest of what the parser reads (`parse.page_digest`).
When it is the digest of the page last committed for that measure, the page is neither stored nor
parsed nor committed (rule 4), as with the list's measure table: a rotated measure that did not
change costs its one request and no database work (K-274, decision 0352). In session, the list of
a tracked year whose session is not open today (last year's, during this year's session) is read
once a day.

**A session read again** (`--backfill <session>`, K-365, decision 0435). Every measure of one
tracked session that the cursor's list holds is read again as a `backfill` run, through the same
resumable path as the first run: no events and no deliveries (rule 5), progress saved every
`BACKFILL_CHUNK` measures, one request a second, each page stored before it is parsed (rule 3).
It fills what a newer parser reads from pages whose digest did not move, such as the floor
sponsors of K-364 (decision 0434): a page whose digest is the one last committed is committed
again (the opposite of a live run). A page whose digest moved since the last commit holds news,
so it is left unread for the live run, which records its events. The list is not read, and the
cursor keeps its lists, table digests, check time and queues, so the next live run neither
alerts on what the backfill wrote nor reads it again for that. The backfill's place is kept in
the cursor: a stopped run, or cron's next start, goes on with it as a backfill until every
measure is read. `--dry-run` prints the measures it would read, from the cursor, and fetches
nothing. Run it under the live job's lock (decision 0435).

Every bill goes through the shared committer (`pipeline.runner.run_refs`), which stores each
payload with an `ingest.raw_objects` row before it parses it. When a page's shape is not the one
`parse` knows, the run stops as failed with that error and saves no cursor.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.id_legislature import endpoints, hearings
from kestrel_ingest.adapters.id_legislature.parse import (
    ID,
    SOURCE,
    TZ,
    ListRow,
    ShapeChanged,
    page_digest,
    parse_bill,
    parse_list,
)
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK = timedelta(days=3)  # a measure whose row changed this recently is rotated first
ROTATE_IN_SESSION = 10  # measures re-read on each in-session run whatever the list says
ROTATE_OUT_OF_SESSION = 50  # and between sessions, of those not read yet that local day
RETRY_LIMIT = 10  # runs a failing measure is retried before the run reports it and drops it
RETRY_PER_RUN = 10  # failed measures a run retries (each queue); the rest wait for the next run
BACKFILL_CHUNK = 25  # measures between saved backfill progress
_YEAR = re.compile(r"^\d{4}$")
_TABLE_START = b'<table class="mini-data-table">'
_TABLE_END = b"Subject Index"

Bill = tuple[int, str]  # (year, 'H0500')


class BackfillRefused(Exception):
    """`--backfill` cannot start: no cursor, a session not tracked, or another backfill open."""


def bill_key(bill: Bill) -> str:
    return f"{bill[0]}/{bill[1]}"


def parse_key(key: str) -> Bill:
    year, number = key.split("/", 1)
    return int(year), number


def row_digest(row: ListRow) -> str:
    text = "\x1f".join((row.status, row.mark, row.title))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def table_digest(body: bytes) -> str:
    """SHA-256 of the measure table alone: the page's frame changes on every request."""
    start = body.find(_TABLE_START)
    end = body.find(_TABLE_END, start + 1)
    if start < 0 or end < 0:
        raise ShapeChanged("status list: the measure table's bounds were not found")
    return hashlib.sha256(body[start:end]).hexdigest()


@dataclass
class State:
    """The cursor (ingest.cursors), as one object."""

    # year -> measure number -> [digest of its list row, local day the row last changed ('' when
    # only a backfill has seen it)]
    lists: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    tables: dict[str, str] = field(default_factory=dict)  # year -> table_digest last stored
    fetched: dict[str, str] = field(default_factory=dict)  # bill key -> last read (UTC ISO)
    pages: dict[str, str] = field(default_factory=dict)  # bill key -> page_digest last committed
    listed_on: dict[str, str] = field(default_factory=dict)  # year -> local day its list was read
    retry: dict[str, int] = field(default_factory=dict)  # bill key -> failed runs
    # Measures whose backfill chunk failed: retried as a backfill, so their history stays silent.
    quiet: dict[str, int] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None  # {'bills': [keys], 'done': n}
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            lists={
                y: {n: list(v) for n, v in rows.items()}
                for y, rows in (value.get("lists") or {}).items()
            },
            tables=dict(value.get("tables") or {}),
            fetched=dict(value.get("fetched") or {}),
            pages=dict(value.get("pages") or {}),
            listed_on=dict(value.get("listed_on") or {}),
            retry={k: int(v) for k, v in (value.get("retry") or {}).items()},
            quiet={k: int(v) for k, v in (value.get("quiet") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "lists": self.lists,
                "tables": self.tables,
                "fetched": self.fetched,
                "pages": self.pages,
                "listed_on": self.listed_on,
                "retry": self.retry,
                "quiet": self.quiet,
                "backfill": self.backfill,
                "checked_at": self.checked_at,
            }
        )

    def keep_years(self, years: Iterable[int]) -> None:
        """Forget the sessions no longer tracked."""
        kept = {str(y) for y in years}
        self.lists = {y: v for y, v in self.lists.items() if y in kept}
        self.tables = {y: v for y, v in self.tables.items() if y in kept}
        self.listed_on = {y: v for y, v in self.listed_on.items() if y in kept}
        for queue in (self.fetched, self.pages, self.retry, self.quiet):
            for key in [k for k in queue if k.split("/")[0] not in kept]:
                del queue[key]


def backfill_plan(state: State, year: int) -> list[str]:
    """The measures `--backfill <year>` reads: every one of that year the cursor's list holds."""
    rows = state.lists.get(str(year))
    if not rows:
        raise BackfillRefused(
            f"session {year} is not tracked (the tracked sessions: {sorted(state.lists)})"
        )
    return [bill_key((year, number)) for number in sorted(rows)]


def tracked_years(conn: Any, today: date) -> list[int]:
    """Idaho's core.sessions rows named by a year, from this year or last year."""
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (ID,))
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return sorted(int(s) for s in rows if _YEAR.match(s) and int(s) >= today.year - 1)


def leaves_tomorrow(year: int, today: date) -> bool:
    """Whether today is the last day `tracked_years` holds this year: December 31 of the next."""
    return year < (today + timedelta(days=1)).year - 1


def open_years(conn: Any, today: date) -> set[int]:
    """The tracked years whose dated core.sessions row covers today."""
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s"
        " and start_date <= %s and (end_date is null or end_date >= %s)",
        (ID, today, today),
    )
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return {int(s) for s in rows if _YEAR.match(s)}


class BillAdapter:
    """Fetches and parses one measure's page per ref, for `run_refs`."""

    name = SOURCE
    jurisdictions = [ID]

    def __init__(self, client: Fetcher) -> None:
        self.client = client
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, bill: Bill) -> RawRef:
        return RawRef(SOURCE, bill_key(bill), {"year": bill[0], "number": bill[1]})

    def fetch(self, ref: RawRef) -> RawObject:
        year, number = int(ref.params["year"]), str(ref.params["number"])
        return RawObject(ref, (fast.get_part(self.client, "bill", endpoints.bill(year, number)),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        params = raw.ref.params
        return [parse_bill(raw.part("bill").body, int(params["year"]), str(params["number"]))]


class _HeldAdapter(BillAdapter):
    """Hands `run_refs` the page `_Run.commit` already fetched and digested."""

    def __init__(self, client: Fetcher, held: dict[str, tuple[RawObject, str]]) -> None:
        super().__init__(client)
        self.held = held

    def read(self, ref: RawRef) -> RawObject:
        return super().fetch(ref)

    def fetch(self, ref: RawRef) -> RawObject:
        return self.held[ref.key][0]


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, ID, today)


@dataclass
class _Run(RunContext):
    """The shared run context with Idaho's cursor."""

    state: State = field(default_factory=State)
    years: list[int] = field(default_factory=list)
    open: set[int] = field(default_factory=set)
    rotate: int = ROTATE_IN_SESSION

    def once_a_day(self, year: int) -> bool:
        """Whether the rotation reads this year's measures once a local day (decision 0974):
        between sessions, except on the last day the year is tracked."""
        return not self.session and not leaves_tomorrow(year, self.today)

    def commit(self, kind: RunKind, bills: Iterable[Bill], *, reread: bool = False) -> set[Bill]:
        """Fetch, store, parse and commit these measures. Returns the ones that failed. A page
        whose digest is the one last committed for its measure is not stored, parsed or
        committed (rule 4). With `reread` (`--backfill`), the other way round: such a page is
        committed again, and a page whose digest moved is left for the live run, with its read
        time and digest as they were. A page of an unknown shape stops the run."""
        wanted = sorted(set(bills))
        if not wanted:
            return set()
        held: dict[str, tuple[RawObject, str]] = {}
        adapter = _HeldAdapter(self.client, held)
        lost: list[dict[str, str]] = []
        left: set[Bill] = set()

        def changed() -> Iterable[RawRef]:
            """Each measure's page, fetched one at a time: only a changed page goes on."""
            for bill in wanted:
                ref = adapter.ref(bill)
                try:
                    raw = adapter.read(ref)
                except Exception as e:  # one bad fetch must not stop the run
                    lost.append({"ref": ref.key, "error": f"{type(e).__name__}: {e}"})
                    continue
                digest = page_digest(raw.part("bill").body)
                last = self.state.pages.get(ref.key)
                if reread and last is not None and last != digest:
                    self.counts["pages_changed"] += 1
                    left.add(bill)
                    continue
                if not reread and last == digest:
                    self.counts["pages_unchanged"] += 1
                    continue
                held[ref.key] = (raw, digest)
                yield ref

        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, changed(), timezone=TZ)
        for k, v in result.counts.items():
            if k != "skipped":
                self.counts[k] += v
        shape = [e for e in result.errors if e["error"].startswith(ShapeChanged.__name__)]
        if shape:
            raise ShapeChanged(f"{shape[0]['ref']}: {shape[0]['error']}")
        errors = lost + result.errors
        self.errors.extend(errors)
        failed = {parse_key(e["ref"]) for e in errors}
        stamp = self.now.isoformat()
        for bill in wanted:
            key = bill_key(bill)
            if bill in failed and kind == "live" and self.once_a_day(bill[0]):
                # Not read after all today: the rotation comes back to it once its retries run
                # out. Its digest stays, as the page last committed (decision 0974).
                self.state.fetched.pop(key, None)
            if bill in failed or bill in left:
                continue
            self.state.fetched[key] = stamp
            if key in held:
                self.state.pages[key] = held[key][1]
        return failed

    def read_year(self, year: int, *, everything: bool) -> set[Bill]:
        """Read a year's status list and return the measures whose row changed (all of them
        when `everything`). An unchanged measure table stores and returns nothing."""
        url = endpoints.status_list(year)
        part = fast.get_part(self.client, f"list-{year}", url)
        digest = table_digest(part.body)
        if not everything and self.state.tables.get(str(year)) == digest:
            self.counts["list_unchanged"] += 1
            return set()
        day = self.today.isoformat()
        self.sink(RawObject(RawRef(SOURCE, f"{year}/list/{day}"), (part,)))  # raw first
        rows = parse_list(part.body)
        held = self.state.lists.setdefault(str(year), {})
        changed: set[Bill] = set()
        for row in rows:
            digest_row = row_digest(row)
            old = held.get(row.number)
            if everything or old is None or old[0] != digest_row:
                changed.add((year, row.number))
                # A backfill marks no change day: its rows are not news for the rotation.
                held[row.number] = [digest_row, "" if everything else day]
        self.state.tables[str(year)] = digest
        self.counts["listed"] += len(rows)
        self.counts["list_changed"] += 0 if everything else len(changed)
        return changed

    def rotation(self, skip: set[Bill]) -> list[Bill]:
        """The measures to re-read: recently changed first, then those of a session open today,
        then the rest, the longest unread first in each group. Between sessions a measure read
        since local midnight has had its read of the day, and a failed one waits behind the
        others, so that failures cannot take every place (decision 0974). A measure whose
        backfill failed is left to the quiet queue, so its history stays silent (rule 5). A year
        on its last tracked day follows neither daily rule."""
        recent = (self.today - LOOKBACK).isoformat()
        midnight = datetime.combine(self.today, time.min, ZoneInfo(TZ))
        candidates = []
        for year in self.years:
            for number, (_, changed_on) in self.state.lists.get(str(year), {}).items():
                bill = (year, number)
                if bill in skip:
                    continue
                key = bill_key(bill)
                if not self.session and key in self.state.quiet:
                    continue
                read = self.state.fetched.get(key, "")
                if self.once_a_day(year) and read and datetime.fromisoformat(read) >= midnight:
                    self.counts["read_today"] += 1
                    continue
                last = self.once_a_day(year) and key in self.state.retry
                candidates.append((last, changed_on < recent, year not in self.open, read, bill))
        return [c[-1] for c in sorted(candidates)[: self.rotate]]

    def due(self, queue: dict[str, int], skip: set[Bill]) -> set[Bill]:
        """At most RETRY_PER_RUN of a failed queue, fewest attempts first, then by key."""
        keys = sorted((n, k) for k, n in queue.items() if parse_key(k) not in skip)
        self.counts["retries_waiting"] += max(0, len(keys) - RETRY_PER_RUN)
        return {parse_key(k) for _, k in keys[:RETRY_PER_RUN]}

    def list_due(self, year: int) -> bool:
        """In session, a year whose session is not open today has its list read once a day."""
        if not self.session or year in self.open:
            return True
        return self.state.listed_on.get(str(year)) != self.today.isoformat()

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            bills: set[Bill] = set()
            for year in self.years:
                bills |= self.read_year(year, everything=True)
            state.backfill = {"bills": [bill_key(b) for b in sorted(bills)], "done": 0}
            save_cursor(self.conn, SOURCE, ID, state.cursor())
        todo = [parse_key(k) for k in state.backfill["bills"]]
        done = int(state.backfill["done"])
        # `--backfill <session>`: the run's errors name a measure that failed; it is not queued,
        # because the quiet queue's live-style read would skip its unchanged page.
        reread = state.backfill.get("reload") is not None
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for bill in self.commit("backfill", chunk, reread=reread):
                if not reread:
                    state.quiet[bill_key(bill)] = 1
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, ID, state.cursor())
        state.backfill = None

    def live(self) -> None:
        state = self.state
        wanted: set[Bill] = set()
        for year in self.years:
            if not self.list_due(year):
                self.counts["list_not_due"] += 1
                continue
            # A year first tracked after the backfill is read in full, so its new bills alert.
            wanted |= self.read_year(year, everything=False)
            state.listed_on[str(year)] = self.today.isoformat()
        retry = self.due(state.retry, wanted)
        quiet = self.due(state.quiet, wanted | {parse_key(k) for k in state.retry})
        rotated = set(self.rotation(wanted | retry | quiet))
        self.counts["bills"] = len(wanted | retry | quiet)
        self.counts["rotated"] = len(rotated)
        failed = self.commit("live", wanted | retry | rotated)
        failed_quiet = self.commit("backfill", quiet)
        for queue, done, bad in (
            (state.retry, wanted | retry | rotated, failed),
            (state.quiet, quiet, failed_quiet),
        ):
            for bill in done - bad:
                queue.pop(bill_key(bill), None)
            for bill in bad:
                key = bill_key(bill)
                queue[key] = queue.get(key, 0) + 1
                if queue[key] >= RETRY_LIMIT:
                    queue.pop(key)
                    self.errors.append({"ref": key, "error": f"gave up after {RETRY_LIMIT} runs"})
        for bill in wanted:  # a live read of a quiet measure settles it
            state.quiet.pop(bill_key(bill), None)
        self.counts["retry"] = len(state.retry) + len(state.quiet)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    rotate: int | None = None,
    backfill: int | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `rotate` sets how many measures are re-read whatever the list says (default by session).
    `backfill` (a session's year) reads that session's measures again as a backfill run
    (`--backfill`); it raises `BackfillRefused` before any run starts when it cannot."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, ID).value
    state = State.load(cursor)
    session = in_session(conn, today)
    years = tracked_years(conn, today)
    if backfill is not None:
        plan_backfill(state, has_cursor=bool(cursor), years=years, year=backfill)
    elif not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("id-legislature"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    # A `--backfill` run (or its resumption) leaves the live schedule's check time alone.
    reread = state.backfill is not None and state.backfill.get("reload") is not None
    opened = open_years(conn, today) & set(years)
    state.keep_years(years)
    if rotate is None:
        rotate = ROTATE_IN_SESSION if session else ROTATE_OUT_OF_SESSION

    def make_context(
        conn: Any,
        client: CountingClient,
        store: RawStore,
        run_id: int,
        kind: RunKind,
        now: datetime,
        today: date,
        session: bool,
    ) -> _Run:
        return _Run(
            conn,
            client,
            store,
            run_id,
            kind,
            now,
            today,
            session,
            state=state,
            years=years,
            open=opened,
            rotate=rotate,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        if not reread:
            state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, ID, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=ID,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def plan_backfill(state: State, *, has_cursor: bool, years: list[int], year: int) -> None:
    """Open the `--backfill <year>` backfill in `state`, or go on with the same one."""
    if not has_cursor:
        raise BackfillRefused("no cursor: the first run backfills every measure already")
    if year not in years:
        raise BackfillRefused(f"session {year} is not tracked (the tracked sessions: {years})")
    open_ = state.backfill
    if open_ is not None:
        if open_.get("reload") == str(year):
            return  # a stopped `--backfill` of the same session: go on with it
        raise BackfillRefused(f"another backfill is unfinished: {open_.get('reload') or 'first'}")
    state.backfill = {"bills": backfill_plan(state, year), "done": 0, "reload": str(year)}


MODULE = "kestrel_ingest.adapters.id_legislature.live"
USAGE = f"usage: python -m {MODULE} [--backfill <session year> [--dry-run]]"


def _connect() -> Any:
    return connect(fast.normalizer_url())


def dry_run(year: int) -> int:
    """`--backfill <year> --dry-run`: print the measures the backfill would read, from the
    cursor. No request, no run, no write."""
    conn = _connect()
    try:
        cursor = load_cursor(conn, SOURCE, ID).value
        state = State.load(cursor)
        today = fast.local_today(datetime.now(UTC), TZ)
        years = tracked_years(conn, today)
        state.keep_years(years)
        open_ = state.backfill
        plan_backfill(state, has_cursor=bool(cursor), years=years, year=year)
    except BackfillRefused as e:
        print(f"{SOURCE}: --backfill {year} refused: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    assert state.backfill is not None
    plan = list(state.backfill["bills"])
    left = plan[int(state.backfill["done"]) :]
    resumed = " (resumes the open one)" if open_ is not None else ""
    print(f"{SOURCE}: --backfill {year} would read {len(left)} of {len(plan)} measures{resumed}")
    for key in left:
        print(f"  {key}")
    return 0


def _run_live(conn: Any, client: Any, store: Any, *, backfill: int | None = None) -> Any:
    result = run_live(conn, client, store, backfill=backfill)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


# K-762 (decision 0726): no poll probe. The status table is 3.58 MB with no validators, and the
# page carries a WordPress nonce, so the raw SHA differs anyway; a probe would download the
# table every time.
def main(argv: list[str]) -> int:
    year: int | None = None
    if argv[:1] == ["--backfill"]:
        if (
            len(argv) not in (2, 3)
            or not _YEAR.match(argv[1])
            or argv[2:] not in ([], ["--dry-run"])
        ):
            print(USAGE, file=sys.stderr)
            return 2
        year = int(argv[1])
        if argv[2:]:
            return dry_run(year)
        argv = []
    elif argv:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        return fast.main(
            argv,
            source=SOURCE,
            module=MODULE,
            run=lambda conn, client, store: _run_live(conn, client, store, backfill=year),
        )
    except BackfillRefused as e:
        print(f"{SOURCE}: --backfill {year} refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
