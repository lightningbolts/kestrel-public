"""The North Carolina fast adapter's live runner (K-112, decisions 0149, 0150 and 0159).

    python -m kestrel_ingest.adapters.nc_ncleg.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab, commented out until the
owner turns it on). Each start does one of:

* **Backfill.** With no cursor, the run reads both chambers' action feeds for the last few days
  (so the first live run knows which actions it has seen), then the session's bill list
  (LastActionByYear), and writes every bill as a backfill run: no events, no deliveries
  (rule 5). Progress is saved every `BACKFILL_CHUNK` bills, and a backfill run starts no new
  chunk after `BACKFILL_RUN_SECONDS`, so the next start resumes it (decision 0358).
* **Live run** (events fire) while a dated `core.sessions` row of North Carolina covers today;
  out of session, once a day (`fast.is_due`). In session, while a backfill is still open, every
  other start is a live run, so the first load does not hold live changes back for days. That
  live run skips the bills the backfill has not reached: the backfill writes them, silently.

A live run reads ChamberActionsByDay for the House and the Senate, from `LOOKBACK` days ago (or
the last day read, if earlier) to today: two requests. The feeds carry a date only, and a late
entry can carry an earlier date, so the window always re-reads the last few days, and the
cursor remembers every action id (the item guid) it has committed. A bill is fetched only when
the feed shows an action id the cursor has not seen, or when an earlier run failed it (at most
`RETRY_PER_RUN` retries a run). Two small extras catch what the feed does not show (decision
0358): a bill fetched for a new action is read once more `RECHECK_AFTER` later, for an edition
or roll call posted after its action, and a rotating sweep reads a few stored bills a run, sized
so that every bill is read about once a day.

The sweep reads a bill's page first (K-1213, decision 0983). The page names every action, edition
and roll call, and its bytes repeat exactly while the bill stands still, so a page with the SHA-256
of the bill's last committed read ends the bill there: no history request, nothing stored again (the
same bytes were stored when first read, rule 3). A changed page is read in full, and in full once
more by the next sweep (`SETTLE_READS`); every bill is read in full at least every `FULL_EVERY`.
Bills with a new action, rechecks and retries are always read in full.

A fetched bill costs its BillHistory feed (`webservices.ncleg.gov`, 1 request a second), its
bill page (`www.ncleg.gov`, the robots.txt `Crawl-delay` of 2 seconds), and each roll call
transcript the page lists that has not been read before. A transcript whose row on the bill page
(time, subject, counts, result) is unchanged is read back from the raw store instead of the site:
roll calls do not change once posted, and the bill page shows a correction as a changed row.

Every payload is stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every
bill goes through the shared committer (`pipeline.runner.run_refs`). Open States keeps running
for North Carolina as the backstop; this adapter is the state's primary source (decision 0014).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import bisect
import hashlib
import sys
import time
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.nc_ncleg import hearings, parse
from kestrel_ingest.adapters.nc_ncleg.parse import NC, SOURCE, TZ, BillRef
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK = timedelta(days=2)  # how far back each live run re-reads the action feeds
BACKFILL_CHUNK = 10  # bills between saved backfill progress
BACKFILL_RUN_SECONDS = 300.0  # a backfill run starts no new chunk after this (decision 0358)
MAX_ATTEMPTS = 6  # live runs a failing bill is retried before it is reported and dropped
RETRY_PER_RUN = 10  # failed bills a live run retries, fewest attempts first
RECHECK_AFTER = timedelta(hours=1)  # a bill with a new action is read once more this much later
RECHECK_PER_RUN = 10
SWEEP_EVERY = timedelta(days=1)  # the sweep reads every stored bill about this often
SWEEP_MAX = 12  # sweep bills a run, at most
PAGES_CURSOR = f"{SOURCE}:pages"  # each bill's last committed page, saved only when one moves
PAGES_VERSION = 1  # raise when the parser or the snapshot changes: every bill is read in full
SETTLE_READS = 1  # full sweep reads of a bill after its page last changed
FULL_EVERY = timedelta(days=7)  # the sweep reads a bill in full at least this often

# The day each regular session convened, from the General Assembly's own record: the House
# adopted its temporary rules (HR 1) on January 8, 2025, the first day of the 2025 session. A
# dated session is what tells the runner and the health page that North Carolina is in session.
# The 2025 session has not adjourned sine die (the General Assembly reconvenes through 2026), so
# it has no end date. The next session's row comes from Open States or a later entry here.
CONVENED: dict[int, date] = {2025: date(2025, 1, 8)}


def ensure_nc(conn: Any, year: int) -> None:
    """North Carolina, its chambers, and the session numbered by `year`, written only where no
    row exists yet (the Open States loader's own rows win)."""
    ensure_state(conn, "nc")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'biennium', true, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (NC, str(year), f"{year}-{year + 1} Session", CONVENED.get(year)),
    )
    conn.commit()


def _digest(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:16]


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('nc-ncleg', North Carolina), as JSON:

    * `year`: the session ('2025'), and `through`: the last day the action feeds were read to.
    * `seen`: every action id (feed guid) committed, with its date, for the feed window.
    * `rolls`: per transcript URL, a digest of its bill page row and the transcript's SHA-256,
      so an unchanged roll call is read from the raw store, not the site.
    * `retry`: per bill ('H34'), the runs that failed it and whether it failed in the backfill.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at`: the last finished run, and `last`: its kind ('backfill' or 'live').
    * `recheck`: per bill, when to read it once more after a new action (ISO time).
    * `sweep`: the last bill the rotating sweep read, and `credit`: the sweep bills owed so far
      (stored bills times the time since the last run, over `SWEEP_EVERY`).
    """

    year: int = 0
    through: str | None = None
    seen: dict[str, str] = field(default_factory=dict)
    rolls: dict[str, list[str]] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    last: str | None = None
    recheck: dict[str, str] = field(default_factory=dict)
    sweep: str | None = None
    credit: float = 0.0

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            year=int(value.get("year") or 0),
            through=value.get("through"),
            seen={str(k): str(v) for k, v in (value.get("seen") or {}).items()},
            rolls={str(k): list(v) for k, v in (value.get("rolls") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            last=value.get("last"),
            recheck={str(k): str(v) for k, v in (value.get("recheck") or {}).items()},
            sweep=value.get("sweep"),
            credit=float(value.get("credit") or 0.0),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "year": self.year,
            "through": self.through,
            "seen": self.seen,
            "rolls": self.rolls,
            "retry": self.retry,
            "checked_at": self.checked_at,
            "last": self.last,
            "recheck": self.recheck,
            "sweep": self.sweep,
            "credit": self.credit,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def _bill(code: str) -> BillRef:
    ref = parse.bill_ref(f"/BillLookUp/0000/{code}")
    if ref is None:
        raise ValueError(f"not a North Carolina bill id: {code!r}")
    return ref


# --- the adapter ---------------------------------------------------------------------------------


class NorthCarolinaAdapter:
    """One bill per ref: its history feed, its page, and its roll call transcripts. Reused
    transcripts (unchanged rows, see the module docstring) are read from `store` and kept out
    of the raw object, because they were not fetched again."""

    name = SOURCE
    jurisdictions = [NC]

    def __init__(self, client: Fetcher, year: int, rolls: dict[str, list[str]], store: Any) -> None:
        self.client = client
        self.year = year
        self.rolls = rolls
        self.store = store
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.reused: dict[str, dict[str, bytes]] = {}
        self.reads = 0  # transcripts read from the raw store instead of the site
        self.probed: dict[str, RawPart] = {}  # pages the sweep has read, for `fetch` to use
        self.read_pages: dict[str, str] = {}  # the page SHA-256 of each bill parsed, by code

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:  # the live runner picks refs
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, code: str) -> RawRef:
        return RawRef(SOURCE, f"{self.year}/{code}", {"year": self.year, "bill": code})

    def _get(self, name: str, url: str) -> RawPart:
        return fast.get_part(self.client, name, url)

    def _stored(self, url: str, row: parse.VoteRow) -> bytes | None:
        held = self.rolls.get(url)
        get = getattr(self.store, "get", None)
        if not held or held[0] != _digest(row) or get is None:
            return None
        try:
            body: bytes = get(object_key(SOURCE, bytes.fromhex(held[1])))
        except Exception:
            return None
        return body if hashlib.sha256(body).hexdigest() == held[1] else None

    def fetch(self, ref: RawRef) -> RawObject:
        year, bill = int(ref.params["year"]), _bill(ref.params["bill"])
        held = self.probed.pop(bill.code, None)
        parts = [
            self._get("history", parse.history_url(year, bill)),
            held if held is not None else self._get("page", parse.page_url(year, bill)),
        ]
        reused: dict[str, bytes] = {}
        for row in parse.bill_page(parts[1].body).votes:
            url = parse.roll_call_url(year, row.letter, row.number)
            body = self._stored(url, row)
            if body is not None:
                reused[url] = body
                self.reads += 1
                continue
            parts.append(self._get(f"roll {row.key}", url))
        self.reused[ref.key] = reused
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        year, bill = int(raw.ref.params["year"]), _bill(raw.ref.params["bill"])
        transcripts = dict(self.reused.pop(raw.ref.key, {}))
        transcripts.update({p.url: p.body for p in raw.parts if p.name.startswith("roll ")})
        page = raw.part("page").body
        try:
            snap = parse.snapshot(year, bill, raw.part("history").body, page, transcripts)
        except parse.NotABill as e:
            self.skipped.append(str(e))
            return []
        for row in parse.bill_page(page).votes:
            url = parse.roll_call_url(year, row.letter, row.number)
            if url in transcripts:
                self.rolls[url] = [_digest(row), hashlib.sha256(transcripts[url]).hexdigest()]
        self.read_pages[bill.code] = _page_print(page)
        return [snap]


# --- the pages -----------------------------------------------------------------------------------


def _page_print(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:32]


@dataclass
class Pages:
    """The last committed page of each bill (`PAGES_CURSOR`), by code: its SHA-256 (32 hex
    characters), the full reads it still owes, and the day it was last read in full."""

    year: int
    held: dict[str, tuple[str, int, str]] = field(default_factory=dict)
    moved: bool = False

    @classmethod
    def load(cls, conn: Any, year: int) -> Pages:
        value = load_cursor(conn, PAGES_CURSOR, NC).value
        if value.get("v") != PAGES_VERSION or value.get("year") != year:
            return cls(year)
        return cls(year, {str(k): (str(a), int(b), str(c)) for k, (a, b, c) in value["p"].items()})

    def save(self, conn: Any) -> None:
        if self.moved:
            value = {"v": PAGES_VERSION, "year": self.year, "p": self.held}
            save_cursor(conn, PAGES_CURSOR, NC, Cursor(value))
            self.moved = False

    def settled(self, code: str, body: bytes, today: date) -> bool:
        """The page is the one last committed, it owes no full read, and none is due."""
        held = self.held.get(code)
        return (
            held is not None
            and held[0] == _page_print(body)
            and held[1] <= 0
            and today - date.fromisoformat(held[2]) < FULL_EVERY
        )

    def committed(self, code: str, page: str, today: date) -> None:
        held = self.held.get(code)
        same = held is not None and held[0] == page
        owed = max(held[1] - 1, 0) if held is not None and same else SETTLE_READS
        self.held[code] = (page, owed, today.isoformat())
        self.moved = True

    def forget(self, code: str) -> None:
        self.moved |= self.held.pop(code, None) is not None


# --- the run -------------------------------------------------------------------------------------


def _feeds(ctx: RunContext, year: int, begin: date) -> list[parse.FeedAction]:
    """Both chambers' action feeds from `begin` to today, stored raw before they are read."""
    parts = tuple(
        fast.get_part(
            ctx.client,
            f"actions {letter}",
            parse.chamber_actions_url(year, letter, begin, ctx.today),
        )
        for letter in ("H", "S")
    )
    ctx.sink(RawObject(RawRef(SOURCE, f"{year}/actions/{begin}", {}), parts))
    return [a for p in parts for a in parse.chamber_actions(p.body)]


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    clock: Callable[[], float] = time.monotonic
    pages: Pages = field(default_factory=lambda: Pages(0))

    def adapter(self) -> NorthCarolinaAdapter:
        return NorthCarolinaAdapter(self.client, self.state.year, self.state.rolls, self.store)

    def commit(
        self, adapter: NorthCarolinaAdapter, kind: RunKind, codes: Collection[str]
    ) -> set[str]:
        """Fetch, store, parse, and commit these bills. Returns the bills that failed."""
        refs = [adapter.ref(c) for c in sorted(codes, key=lambda c: _bill(c))]
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["skipped"] = len(adapter.skipped)
        self.counts["rolls_from_store"] = adapter.reads
        self.errors.extend(result.errors)
        failed = {e["ref"].split("/", 1)[1] for e in result.errors}
        for code in codes:
            page = adapter.read_pages.pop(code, None)
            if page is None or code in failed:
                self.pages.forget(code)
            else:
                self.pages.committed(code, page, self.today)
        return failed

    def unmoved(self, adapter: NorthCarolinaAdapter, sweep: Iterable[str]) -> set[str]:
        """The sweep's bills whose page says that nothing changed. The other pages are kept for
        `fetch`; a page that fails here is asked for again there, which reports the failure."""
        out: set[str] = set()
        for code in sorted(sweep, key=lambda c: _bill(c)):
            try:
                part = adapter._get("page", parse.page_url(self.state.year, _bill(code)))
            except fast.FetchFailed:
                continue
            if self.pages.settled(code, part.body, self.today):
                out.add(code)
            else:
                adapter.probed[code] = part
        return out

    def window(self) -> date:
        begin = self.today - LOOKBACK
        if self.state.through is not None:
            begin = min(begin, date.fromisoformat(self.state.through))
        return begin

    def remember(self, actions: list[parse.FeedAction], failed: set[str]) -> None:
        """Keep the action ids of every bill that did not fail, within the next window."""
        keep_from = (self.today - LOOKBACK).isoformat()
        seen = {k: v for k, v in self.state.seen.items() if v >= keep_from}
        for a in actions:
            if a.bill.code not in failed:
                seen[a.action_id] = a.acted_on.isoformat()
        self.state.seen = seen
        self.state.through = self.today.isoformat()

    # --- backfill ----------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        started = self.clock()
        if state.backfill is None:
            actions = _feeds(self, state.year, self.window())
            part = fast.get_part(self.client, "listing", parse.listing_url(state.year))
            self.sink(RawObject(RawRef(SOURCE, f"{state.year}/listing", {}), (part,)))
            bills = [b.code for b in parse.listing(part.body)]
            self.remember(actions, set())
            state.backfill = {"bills": bills, "done": 0}
            save_cursor(self.conn, SOURCE, NC, state.cursor())
        adapter = self.adapter()
        todo = list(state.backfill["bills"])
        done = first = int(state.backfill["done"])
        while done < len(todo):
            if done > first and self.clock() - started >= BACKFILL_RUN_SECONDS:
                # The next start goes on from the saved cursor: a live run first, in session.
                self.counts["bills"] = done - first
                self.counts["backfill_left"] = len(todo) - done
                return
            chunk = todo[done : done + BACKFILL_CHUNK]
            for code in self.commit(adapter, "backfill", chunk):
                state.retry[code] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, NC, state.cursor())
        self.counts["bills"] = done - first
        state.backfill = None

    # --- live --------------------------------------------------------------------------------

    def stored(self) -> list[str]:
        """The session's bills this adapter has stored, in bill order: the sweep's rotation."""
        cur = self.conn.cursor()
        cur.execute(
            "select source_key from core.bill_source_ids where source = %s and source_key like %s",
            (SOURCE, f"{self.state.year}/%"),
        )
        refs = [parse.bill_ref(f"/BillLookUp/0000/{r[0].split('/', 1)[1]}") for r in cur]
        self.conn.commit()
        return [r.code for r in sorted(r for r in refs if r is not None)]

    def sweep(self, wanted: set[str]) -> list[str]:
        """The next bills of the rotation, as many as the time since the last run earns. A bill
        this run fetches anyway counts as swept."""
        state = self.state
        codes = self.stored()
        if state.checked_at is not None and codes:
            elapsed = self.now - datetime.fromisoformat(state.checked_at)
            owed = state.credit + len(codes) * max(elapsed / SWEEP_EVERY, 0.0)
            # A long gap owes one rotation at most, and a run reads `SWEEP_MAX` at most.
            state.credit = min(owed, float(min(SWEEP_MAX, len(codes))))
        n = min(int(state.credit), len(codes))
        state.credit -= n
        refs = [_bill(c) for c in codes]
        at = bisect.bisect_right(refs, _bill(state.sweep)) if state.sweep else 0
        out = []
        for i in range(n):
            code = codes[(at + i) % len(codes)]
            state.sweep = code
            if code not in wanted:
                out.append(code)
        return out

    def run_live(self) -> None:
        state = self.state
        actions = _feeds(self, state.year, self.window())
        # Bills the open backfill has not reached: it writes them, silently (rule 5).
        pending: set[str] = set()
        if state.backfill is not None:
            pending = set(state.backfill["bills"][int(state.backfill["done"]) :])
        new = {a.bill.code for a in actions if a.action_id not in state.seen} - pending
        self.counts["feed_actions"] = len(actions)
        self.counts["bills_with_new_actions"] = len(new)
        waiting = sorted(
            set(state.retry) - new,
            key=lambda c: (int(state.retry[c].get("attempts", 0)), _bill(c)),
        )
        retry = set(waiting[:RETRY_PER_RUN])
        self.counts["retry_waiting"] = len(waiting) - len(retry)
        silent = {c for c in retry if state.retry[c].get("backfill")}
        due = sorted(
            (t, c)
            for c, t in state.recheck.items()
            if datetime.fromisoformat(t) <= self.now and c not in new | retry
        )
        recheck = {c for _, c in due[:RECHECK_PER_RUN]}
        sweep = set(self.sweep(new | retry | recheck))
        self.counts["rechecked"] = len(recheck)
        self.counts["swept"] = len(sweep)
        loud = new | (retry - silent) | recheck | sweep
        self.counts["bills"] = len(loud | silent)
        adapter = self.adapter()
        same = self.unmoved(adapter, sweep)
        self.counts["swept_same"] = len(same)
        failed = self.commit(adapter, "live", loud - same)
        failed |= self.commit(adapter, "backfill", silent)
        for code in (loud | silent) - failed:
            state.retry.pop(code, None)
        for code in recheck:
            state.recheck.pop(code, None)  # once; a failed one waits in retry instead
        later = (self.now + RECHECK_AFTER).isoformat()
        for code in new - failed:
            state.recheck[code] = later
        for code in sorted(failed):
            entry = state.retry.get(code, {})
            attempts = int(entry.get("attempts", 0)) + 1
            if attempts >= MAX_ATTEMPTS:
                state.retry.pop(code, None)
                self.errors.append({"ref": code, "error": f"gave up after {attempts} runs"})
            else:
                state.retry[code] = {**entry, "attempts": attempts}
        self.remember(actions, failed)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    with_hearings: bool = False,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).

    `with_hearings` adds the K-511 committee meeting step. Cron's `main` sets it; a caller that
    reads only bills leaves it off, so its recorded routes are unchanged."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, NC).value
    state = State.load(cursor)
    year = parse.session_year(today)
    if not cursor:
        state.year = year
    elif state.backfill is None and state.year != year:
        # A new session: its bills are new, so it starts live from the last day read. Bills of
        # the old one that still fail are dropped with the old session's roll calls.
        state.year = year
        state.seen = {}
        state.rolls = {}
        state.retry = {}
    ensure_nc(conn, state.year)
    session = fast.in_session(conn, NC, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("nc-ncleg"),
    ):
        return None
    # In session, an open backfill takes every other start, so live changes keep flowing.
    interleave = session and state.last == "backfill"
    kind: RunKind = (
        "backfill" if not cursor or (state.backfill is not None and not interleave) else "live"
    )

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
        pages = Pages.load(conn, state.year)
        conn.commit()
        return _Run(
            conn, client, store, run_id, kind, now, today, session, state=state, pages=pages
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        state.last = kind
        ctx.pages.save(conn)
        save_cursor(conn, SOURCE, NC, state.cursor())
        ctx.counts["retry"] = len(state.retry)
        if with_hearings:
            # Committee meetings are a budgeted extra step of this run (K-511, decision 0561).
            hearings.step(ctx, live=kind == "live")

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=NC,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class ActionsProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the two
    chambers' action feeds over the window a live run reads (`LOOKBACK` to today), with their
    validators and last SHA-256 kept in memory. The feed URL is dated, so a new day's window is
    a new URL: the first probe after local midnight is its baseline (the safety sweep still runs
    the cycle), and later posts to that day's feed are changes. A feed not posted yet answers
    404, which is the missing state, not a change, until it appears."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        year = parse.session_year(today)
        begin = today - LOOKBACK
        return self.state.changed(
            client,
            [parse.chamber_actions_url(year, letter, begin, today) for letter in ("H", "S")],
        )


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.nc_ncleg.live",
        run=lambda conn, client, store: run_live(conn, client, store, with_hearings=True),
        probe=ActionsProbe(),
        jurisdiction_id=NC,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
