"""The Utah fast adapter's live runner (K-132, decisions 0149, 0151 and 0167).

    python -m kestrel_ingest.adapters.ut_legislature.live
    python -m kestrel_ingest.adapters.ut_legislature.live --fill-casts [--session ID] [--dry-run]

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab, committed commented out).
le.utah.gov asks for a 10-second `Crawl-delay`, which `PoliteClient` honours, so every request
costs about 10 seconds. Each start does one of:

* **Backfill.** With no cursor, the run reads the numbered bill list (`billlist.jsp`) of the
  current general session and every bill's JSON, as a backfill run: no events, no deliveries
  (rule 5). Progress is saved every `BACKFILL_CHUNK` bills, so a stopped backfill resumes. At
  10 seconds a bill, about 1,000 bills take 2.8 hours.
* **Live run** (`ingest.runs.kind` 'live'), on every start while a dated `core.sessions` row of
  Utah covers today, else at its idle pace, every 5 minutes (`fast.is_due`, decision 0461).

Between sessions (K-419, decision 0477) the day's first live run is the daily sweep
(`OUT_OF_SESSION_REQUESTS`, `SWEEP_OUT_OF_SESSION` bills; `swept_on` keeps the Mountain day).
Every other idle start is the cheap check: the hourly listing when due, and the due bills (those
customers watch, or with a recent action), within `IDLE_REQUESTS` (3, about 30 seconds at the
Crawl-delay) and no sweep. When a change list names bills, the start reads them as well, up to
`OUT_OF_SESSION_REQUESTS`. An unchanged listing is not stored again (rule 4).

le.utah.gov has no keyless list of bills by last action (decision 0356): `billlist.jsp` shows
only new bills and new versions, and the glen `billlist` needs the Legislature's key. So a live
run reads only the bills that are due, each with a conditional GET that costs a 304 when the
bill has not changed (decision 0356, K-278). In this order, within `CYCLE_REQUESTS` (20) in
session, `OUT_OF_SESSION_REQUESTS` (60) on the daily run and `IDLE_REQUESTS` (3) on the other
idle starts, and `LIVE_SECONDS` of wall time:

1. The change lists, each at most once an hour (the Legislature asks this of the glen
   `billlist`): the glen `billlist` when `UTAH_API_KEY` is set (decision 0045), and the keyless
   `billlist.jsp` (new bills and new substitutes). A bill whose time changed is queued.
2. The due bills. Each bill has a re-check interval from what its last JSON said: 5 minutes on
   a floor reading calendar or a committee agenda for today, 10 minutes when customers watch it
   (`app.watchlist_items`, read through the dispatcher's role when
   `KESTREL_INGEST_DATABASE_URL` is set), 15 minutes with an action in the last day, 2 hours
   with one in the last week. The most overdue come first. Other bills are not due.
3. The retries, at most `RETRY_PER_RUN` a run, then the bills a change list named. At least
   `QUEUE_MIN` requests stay for these when any wait.
4. Without a key, a sweep of the `SWEEP_IN_SESSION` (4) bills checked longest ago, 50 on the
   daily run, so a change no list shows is caught within about a day. A finished bill (filed)
   is swept at most every `FINAL_RECHECK`.

A changed bill's committee roll calls need the minutes of their meetings (`minutesURL`, decision
0428). Minutes this source stored before are read back from the raw store; others are fetched
and stored with the bill (rule 3). A minutes page that cannot be read leaves its roll calls
without casts, and the bill's validators are dropped so its next check parses it again. A
meeting whose `minutesURL` names no page ("/") has no minutes yet: nothing is fetched for it and
its roll calls keep their counts only (decision 0445).

`--fill-casts` is the one-time reload of decision 0428: a `backfill` run that reads again every
bill of a session with a committee roll call stored without casts, and its minutes. The session
is the cursor's unless `--session` names another (decision 0442); a past session's fill leaves
the live cursor's session, validators, bills and listing as they were. It keeps the bills it
read in the cursor, per session (`filled`), so a second fill reads nothing. `--dry-run` lists
the bills and fetches nothing.

An unchanged bill costs a 304 and stores nothing. A changed one is stored raw (rule 3) and
committed through `pipeline.runner.run_refs`. A bill that failed in the backfill stays a
backfill write until it commits (rule 5). The glen token is never stored: its URL is written
with `<UTAH_API_KEY>` in place of the token, in raw objects, the cursor and errors.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (rule 13); UTAH_API_KEY and KESTREL_INGEST_DATABASE_URL are optional.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ut_legislature.parse import (
    GENERAL_SESSIONS,
    MOUNTAIN,
    SOURCE,
    TZ,
    UT,
    bill_code,
    bill_url,
    general_session,
    glen_billlist_url,
    hints,
    listing_url,
    minutes_url,
    parse_bill,
    parse_glen_billlist,
    parse_listing,
    session_identifier,
    split_number,
    wanted_minutes,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import _stored_tally, _tally
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot, VoteSnap

CYCLE_REQUESTS = 20  # requests a live run in session makes at most: about 3.5 minutes
OUT_OF_SESSION_REQUESTS = 60  # the day's first run out of session: the daily sweep
IDLE_REQUESTS = 3  # every other idle start (K-419): about 30 seconds at the 10 s Crawl-delay
LIVE_SECONDS = 240.0  # a live run starts no bill after this, so it ends before the next start
OUT_OF_SESSION_SECONDS = 900.0
QUEUE_MIN = 5  # requests a cycle keeps for retries and queued bills when any wait
LIST_EVERY = timedelta(hours=1)  # each change list at most once an hour
# How often a bill is checked, from what its last JSON said (decision 0356).
HOT = timedelta(minutes=5)  # on a floor reading calendar, or a committee agenda for today
WATCHED = timedelta(minutes=10)  # bills customers watch
ACTIVE = timedelta(minutes=15)  # an action in the last day
RECENT = timedelta(hours=2)  # an action in the last week
DAY, WEEK = timedelta(hours=24), timedelta(days=7)
SLACK = timedelta(minutes=1)  # cron jitter: a bill checked 4.5 minutes ago is due at 5
SWEEP_IN_SESSION = 4  # bills checked longest ago, swept every live run without the key
SWEEP_OUT_OF_SESSION = 50  # the daily sweep out of session, once a Mountain day (`swept_on`)
FINAL_RECHECK = timedelta(days=3)  # a filed bill is swept at most this often
RETRY_PER_RUN = 5  # failed bills retried a run, fewest attempts first
BACKFILL_CHUNK = 25
MAX_ATTEMPTS = 6  # runs a failing bill is retried before it is reported and dropped
TOKEN_MARK = "<UTAH_API_KEY>"
MINUTES = "minutes "  # a raw part holding committee minutes: 'minutes /interim/2026/html/1.htm'
_LOCAL = "%Y-%m-%d %H:%M:%S"  # how the source writes an action's local time, to the second

Watched = Callable[[str], list[str]]  # session identifier -> bill numbers customers watch


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


# --- state ------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('ut-legislature', Utah), as JSON:

    * `session`: the le.utah.gov session id ('2026GS').
    * `validators`: per bill JSON URL, the ETag and Last-Modified of its last 200.
    * `bills`: per bill number, what its last JSON said: latest action time (`last`), on a
      floor calendar (`cal`), committee meeting dates (`mtg`), filed (`final`); and when the
      bill was last checked, by a 200 or a 304 (`seen`, UTC).
    * `listing` and `glen`: per bill number, the time each change list last showed;
      `listing_at` and `glen_at`, when each was last read.
    * `queue`: bills a change list named that are not read yet. `retry`: failed bills and their
      failed runs. `silent`: bills that failed in the backfill, written as a backfill when they
      commit (rule 5).
    * `backfill`: the first run's bills and how many are done, until it finishes.
    * `checked_at`: the last finished run. `swept_on`: the Mountain day of the last daily sweep
      out of session (K-419).
    * `listing_sha`: the SHA-256 of the listing last stored, so an unchanged one is not stored.
    * `minutes`: per committee minutes path, the SHA-256 of the page this source stored.
    * `filled`: per session id, the bills `--fill-casts` has read again for their committee
      casts. A cursor written before decision 0442 holds a flat list, of its own session.
    """

    session: str = ""
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    bills: dict[str, dict[str, Any]] = field(default_factory=dict)
    listing: dict[str, str] = field(default_factory=dict)
    listing_at: str | None = None
    glen: dict[str, str] = field(default_factory=dict)
    glen_at: str | None = None
    queue: list[str] = field(default_factory=list)
    retry: dict[str, int] = field(default_factory=dict)
    silent: list[str] = field(default_factory=list)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    swept_on: str | None = None
    listing_sha: str | None = None
    minutes: dict[str, str] = field(default_factory=dict)
    filled: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            session=str(value.get("session", "")),
            validators={str(k): dict(v) for k, v in (value.get("validators") or {}).items()},
            bills={str(k): dict(v) for k, v in (value.get("bills") or {}).items()},
            listing=dict(value.get("listing") or {}),
            listing_at=value.get("listing_at"),
            glen=dict(value.get("glen") or {}),
            glen_at=value.get("glen_at"),
            queue=list(value.get("queue") or []),
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            silent=list(value.get("silent") or []),
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
            listing_sha=value.get("listing_sha"),
            minutes={str(k): str(v) for k, v in (value.get("minutes") or {}).items()},
            filled=_load_filled(value.get("filled"), str(value.get("session", ""))),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "session": self.session,
            "validators": self.validators,
            "bills": self.bills,
            "listing": self.listing,
            "listing_at": self.listing_at,
            "glen": self.glen,
            "glen_at": self.glen_at,
            "queue": self.queue,
            "retry": self.retry,
            "silent": self.silent,
            "checked_at": self.checked_at,
            "swept_on": self.swept_on,
            "listing_sha": self.listing_sha,
            "minutes": self.minutes,
            "filled": self.filled,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def _load_filled(value: Any, session: str) -> dict[str, list[str]]:
    """`filled` keyed by session; a flat list (before decision 0442) is the cursor's session's."""
    if isinstance(value, dict):
        return {str(k): [str(n) for n in v] for k, v in value.items() if v}
    numbers = [str(n) for n in value or ()]
    return {session: numbers} if numbers and session else {}


# --- reference rows -----------------------------------------------------------------------------


def ensure_ut(conn: Any, session: str) -> None:
    """Utah, its chambers, and the session's core.sessions row in the shape Open States writes
    it ('2026', '2026 General Session', regular), with the official dates when known. Whichever
    source writes the row first keeps it (`on conflict do nothing`)."""
    ensure_state(conn, "ut")
    identifier = session_identifier(session)
    start, end = GENERAL_SESSIONS.get(identifier, (None, None))
    name = f"{identifier} General Session" if session.endswith("GS") else session
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (UT, identifier, name, "regular" if session.endswith("GS") else "special", start, end),
    )
    conn.commit()


def roll_calls_with_casts(conn: Any, snap_key: tuple[str, str, int]) -> set[Any]:
    """Tallies of the bill's roll calls that another source stored with member positions."""
    identifier, bill_type, number = snap_key
    cur = conn.cursor()
    cur.execute(
        "select v.chamber_id, v.voted_on, v.reported_counts,"
        " (select jsonb_object_agg(p.position, p.n) from (select c.position, count(*) as n"
        " from core.vote_casts c where c.vote_id = v.id group by c.position) p)"
        " from core.votes v join core.bills b on b.id = v.bill_id"
        " join core.sessions s on s.id = b.session_id"
        " left join ingest.raw_objects r on r.id = v.raw_object_id"
        " where b.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s and v.removed_at is null"
        " and coalesce(r.source, '') <> %s"
        " and exists (select 1 from core.vote_casts c where c.vote_id = v.id)",
        (UT, identifier, bill_type, number, SOURCE),
    )
    return {_stored_tally(*row) for row in cur.fetchall()} - {None}


# --- the adapter run_refs drives ------------------------------------------------------------------


class Prefetched:
    """`run_refs` drives this: `fetch` hands back the payload the runner already fetched with
    a conditional GET, and `parse` keeps each bill's watch-set hints."""

    name = SOURCE
    jurisdictions = [UT]

    def __init__(self, conn: Any, today: date) -> None:
        self.conn = conn
        self.today = today
        self.raw: dict[str, RawObject] = {}
        self.hints: dict[str, dict[str, Any]] = {}
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.reused: dict[str, dict[str, bytes]] = {}  # per bill key, minutes read from store

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return [r.ref for r in self.raw.values()]

    def next_cursor(self) -> Cursor:
        return Cursor({})

    def fetch(self, ref: RawRef) -> RawObject:
        return self.raw[ref.key]

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        body = raw.part("bill").body
        number = raw.ref.key.split("/")[1]
        h = hints(body)
        self.hints[number] = {
            "last": h.last_action_at,
            "cal": h.on_calendar,
            "mtg": list(h.meetings),
            "final": h.final,
        }
        session = raw.ref.key.split("/")[0]
        bill_type, base = split_number(number)
        held = roll_calls_with_casts(self.conn, (session_identifier(session), bill_type, base))

        def keep(v: VoteSnap) -> bool:
            return _tally(v.chamber_id, v.voted_on, v.reported_counts) not in held

        minutes = dict(self.reused.get(raw.ref.key, {}))
        minutes.update({p.name[len(MINUTES) :]: p.body for p in raw.parts if p.name != "bill"})
        return [parse_bill(body, today=self.today, keep_vote=keep, minutes=minutes)]


# --- what a live run reads ------------------------------------------------------------------------


def _due(at: str | None, now: datetime) -> bool:
    return at is None or now - datetime.fromisoformat(at) >= LIST_EVERY


@dataclass
class Plan:
    """The bills one live run reads, in order: due bills, retries, queued bills, the sweep."""

    due: list[str] = field(default_factory=list)
    retry: list[str] = field(default_factory=list)
    queue: list[str] = field(default_factory=list)
    sweep: list[str] = field(default_factory=list)
    floor: int = 0
    watched: int = 0
    waiting: int = 0  # due bills left for the next run

    @property
    def bills(self) -> list[str]:
        return list(dict.fromkeys([*self.due, *self.retry, *self.queue, *self.sweep]))


def _seen(state: State, number: str) -> datetime | None:
    at = state.bills.get(number, {}).get("seen") or state.checked_at
    return datetime.fromisoformat(at) if at else None


def interval(
    hint: dict[str, Any], *, now: datetime, today: date, watched: bool
) -> timedelta | None:
    """How often a bill is checked, from what its last JSON said, or None: only the sweep."""
    if hint.get("cal") or today.isoformat() in (hint.get("mtg") or []):
        return HOT
    if watched:
        return WATCHED
    local = now.astimezone(MOUNTAIN)
    last = str(hint.get("last") or "")
    if last and last >= (local - DAY).strftime(_LOCAL):
        return ACTIVE
    if last and last >= (local - WEEK).strftime(_LOCAL):
        return RECENT
    return None


def plan(
    state: State,
    *,
    now: datetime,
    today: date,
    budget: int,
    queued: set[str],
    watched: list[str],
    sweep: int,
) -> Plan:
    """Pick the bills a live run reads within `budget` requests (decision 0356). Pure: it reads
    the state and changes nothing."""
    out = Plan()
    watch = set(watched)
    scored: list[tuple[float, tuple[str, int], str]] = []
    for number, hint in state.bills.items():
        every = interval(hint, now=now, today=today, watched=number in watch)
        if every is None:
            continue
        if every == HOT:
            out.floor += 1
        elif every == WATCHED:
            out.watched += 1
        seen = _seen(state, number)
        age = (now - seen) if seen else None
        if age is None or age >= every - SLACK:
            ratio = float("inf") if age is None else age / every
            scored.append((-ratio, _order(number), number))
    due = [n for _, _, n in sorted(scored)]
    retry = sorted(state.retry, key=lambda n: (state.retry[n], _order(n)))[:RETRY_PER_RUN]
    queue = sorted((queued | set(state.queue)) - set(state.retry), key=_order)
    queue = [n for n in queue if n not in set(due)]
    # The sweep: bills checked longest ago that nothing else picks. Its few slots are kept even
    # when the due bills would fill the budget, so a busy day cannot starve it.
    taken = set(due) | set(state.retry) | set(queue)
    epoch = datetime.min.replace(tzinfo=UTC)
    candidates = []
    for number in dict.fromkeys([*state.listing, *state.bills]) if sweep > 0 else ():
        if number in taken:
            continue
        seen = _seen(state, number) or epoch
        if state.bills.get(number, {}).get("final") and now - seen < FINAL_RECHECK:
            continue
        candidates.append((seen, _order(number), number))
    swept = [n for _, _, n in sorted(candidates)[: max(0, min(sweep, budget))]]
    keep = min(QUEUE_MIN, len(retry) + len(queue)) + len(swept)
    out.due = due[: max(0, budget - keep)]
    out.waiting = len(due) - len(out.due)
    out.retry = [n for n in retry if n not in set(out.due)][: max(0, budget - len(out.due))]
    room = budget - len(out.due) - len(out.retry)
    out.queue = queue[: max(0, room - len(swept))]
    room -= len(out.queue)
    out.sweep = swept[: max(0, room)]
    return out


# --- one run -----------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    token: str | None = None
    watched: Watched | None = None
    budget: int = CYCLE_REQUESTS
    clock: Callable[[], float] = time.monotonic
    stop_at: float | None = None  # a live run starts no bill fetch after this clock time
    sweep: int | None = None  # None: SWEEP_IN_SESSION, or out of session the daily sweep
    minutes_cache: dict[str, bytes] = field(default_factory=dict)  # minutes read this run
    # The session whose bills `fetch_bills` reads, when not the cursor's: a past session's fill
    # (decision 0442). Its reads leave the live cursor's validators, bills and retries alone.
    read_session: str | None = None

    def redact(self, text: str) -> str:
        return text.replace(self.token, TOKEN_MARK) if self.token else text

    def error(self, ref: str, e: Exception) -> None:
        self.errors.append({"ref": ref, "error": self.redact(f"{type(e).__name__}: {e}")})

    # --- fetching -----------------------------------------------------------------------------

    def stored_minutes(self, path: str) -> bytes | None:
        """Minutes this source stored before, read back from the raw store."""
        held = self.state.minutes.get(path)
        if not held:
            return None
        try:
            body = self.store.get(object_key(SOURCE, bytes.fromhex(held)))
        except Exception:  # missing from the store: fetch it again
            return None
        return body if hashlib.sha256(body).hexdigest() == held else None

    def read_minutes(self, body: bytes) -> tuple[list[RawPart], dict[str, bytes], bool]:
        """The minutes a bill's committee roll calls need: (fetched parts, bodies read back from
        the raw store, whether any could not be read)."""
        parts: list[RawPart] = []
        reused: dict[str, bytes] = {}
        missing = False
        try:
            paths = wanted_minutes(body)
        except ValueError:
            return parts, reused, False  # the bill itself fails in parse, with its error
        for path in paths:
            held = self.minutes_cache.get(path) or self.stored_minutes(path)
            if held is not None:
                reused[path] = held
                self.counts["minutes_reused"] += 1
                continue
            self.budget -= 1
            try:
                part = fast.get_part(self.client, f"{MINUTES}{path}", minutes_url(path))
            except Exception as e:
                self.error(path, e)
                missing = True
                continue
            parts.append(part)
            self.minutes_cache[path] = part.body
            self.counts["minutes_fetched"] += 1
        return parts, reused, missing

    def fetch_bills(
        self, numbers: list[str], kind: RunKind, *, force: bool = False
    ) -> tuple[set[str], set[str]]:
        """Conditional GETs (plain GETs when `force`), then one commit per changed bill.
        Returns the bills that failed and the bills checked (a 304, or a 200 that committed).
        A live run stops starting fetches at `stop_at`; the bills it did not reach are in
        neither set."""
        state = self.state
        session = self.read_session or state.session
        live_session = session == state.session  # else the cursor's bill state is not touched
        adapter = Prefetched(self.conn, self.today)
        failed: set[str] = set()
        checked: set[str] = set()
        silent = set(state.silent) if live_session else set()
        unread: set[str] = set()  # bills whose minutes could not be read
        for number in numbers:
            if self.stop_at is not None and self.clock() >= self.stop_at:
                self.counts["stopped_early"] = 1
                break
            url = bill_url(session, number)
            self.budget -= 1
            try:
                if force:
                    part: RawPart | None = fast.get_part(self.client, "bill", url)
                else:
                    part = fast.fetch_if_changed(self.client, "bill", url, state.validators)
            except Exception as e:
                self.error(f"{session}/{number}", e)
                failed.add(number)
                continue
            if part is None:
                self.counts["not_modified"] += 1
                checked.add(number)
                continue
            key = f"{session}/{number}"
            minutes, reused, missing = self.read_minutes(part.body)
            if missing:
                unread.add(number)
            adapter.reused[key] = reused
            adapter.raw[key] = RawObject(RawRef(SOURCE, key, {}), (part, *minutes))
        if adapter.raw:
            refs = [r.ref for r in adapter.raw.values()]

            def kind_of(snap: BillSnapshot) -> RunKind:
                # A bill that failed in the backfill is still history when it commits (rule 5).
                return "backfill" if snap.source_key.split("/")[1] in silent else kind

            result = run_refs(
                self.conn,
                adapter,
                self.store,
                self.run_id,
                kind,
                refs,
                timezone=TZ,
                kind_of=kind_of if silent and kind != "backfill" else None,
            )
            self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
            for err in result.errors:
                self.errors.append({"ref": err["ref"], "error": self.redact(err["error"])})
                number = err["ref"].split("/")[1]
                failed.add(number)
                # A payload that did not commit must be fetched in full next time.
                state.validators.pop(bill_url(session, number), None)
            checked |= {k.split("/")[1] for k in adapter.raw} - failed
            for key, raw in adapter.raw.items():
                if key.split("/")[1] in checked:
                    for p in raw.parts[1:]:
                        state.minutes[p.name[len(MINUTES) :]] = p.sha256.hex()
        for number in unread:
            # Parse it again at its next check, when the minutes may be readable.
            state.validators.pop(bill_url(session, number), None)
        if not live_session:
            return failed, checked
        state.bills.update(adapter.hints)
        seen = self.now.isoformat()
        for number in checked:
            state.bills.setdefault(number, {})["seen"] = seen
        if silent & checked:
            state.silent = [n for n in state.silent if n not in checked]
        return failed, checked

    def read_listing(self) -> set[str]:
        """billlist.jsp: bills that are new or have a new version since the last read."""
        state = self.state
        url = listing_url(state.session)
        part = fast.get_part(self.client, "listing", url)
        self.budget -= 1
        if part.sha256.hex() != state.listing_sha:  # an unchanged listing is not stored (rule 4)
            self.sink(RawObject(RawRef(SOURCE, f"{state.session}/listing", {}), (part,)))
            state.listing_sha = part.sha256.hex()
        else:
            self.counts["listing_unchanged"] = 1
        listed = parse_listing(part.body)
        changed = {n for n, stamp in listed.items() if state.listing.get(n) != stamp}
        state.listing = listed
        state.listing_at = self.now.isoformat()
        self.counts["listed"] = len(listed)
        return changed

    def read_glen(self) -> set[str]:
        """The glen billlist (with the Legislature's key): bills whose update time moved."""
        state = self.state
        assert self.token
        resp = self.client.get(glen_billlist_url(state.session, self.token))
        self.budget -= 1
        if resp.status != 200:
            raise fast.FetchFailed(
                f"{glen_billlist_url(state.session, TOKEN_MARK)}: HTTP {resp.status}"
            )
        part = RawPart(
            "glen_billlist",
            glen_billlist_url(state.session, TOKEN_MARK),
            datetime.now(UTC),
            resp.status,
            resp.media_type,
            resp.body,
        )
        self.sink(RawObject(RawRef(SOURCE, f"{state.session}/glen-billlist", {}), (part,)))
        stamps = parse_glen_billlist(part.body)
        changed = {n for n, s in stamps.items() if state.glen and state.glen.get(n) != s}
        state.glen = stamps
        state.glen_at = self.now.isoformat()
        self.counts["glen_listed"] = len(stamps)
        return changed

    # --- backfill -----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            numbers = sorted(self.read_listing(), key=_order)
            state.backfill = {"bills": numbers, "done": 0}
            save_cursor(self.conn, SOURCE, UT, state.cursor())
        todo = list(state.backfill["bills"])
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            failed, _ = self.fetch_bills(chunk, "backfill")
            for number in sorted(failed, key=_order):
                state.retry[number] = 1
                if number not in state.silent:
                    state.silent.append(number)
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, UT, state.cursor())
        state.backfill = None

    # --- live ---------------------------------------------------------------------------------

    def watched_bills(self) -> list[str]:
        if self.watched is None:
            return []
        try:
            numbers = self.watched(session_identifier(self.state.session))
        except Exception as e:
            self.error("watched", e)
            return []
        return [n for n in numbers if n in self.state.bills]

    def live(self) -> None:
        state = self.state
        # Out of session, the day's first run sweeps; the others are the cheap check (K-419).
        daily = not self.session and state.swept_on != self.today.isoformat()
        if self.session:
            self.budget, seconds, sweep = CYCLE_REQUESTS, LIVE_SECONDS, SWEEP_IN_SESSION
        elif daily:
            self.budget, seconds = OUT_OF_SESSION_REQUESTS, OUT_OF_SESSION_SECONDS
            sweep = SWEEP_OUT_OF_SESSION
            state.swept_on = self.today.isoformat()
        else:
            self.budget, seconds, sweep = IDLE_REQUESTS, LIVE_SECONDS, 0
        self.stop_at = self.clock() + seconds
        queued: set[str] = set()
        if _due(state.listing_at, self.now):
            try:
                queued |= self.read_listing()
            except Exception as e:
                self.error(f"{state.session}/listing", e)
        if self.token and _due(state.glen_at, self.now):
            try:
                queued |= self.read_glen()
            except Exception as e:
                self.error(f"{state.session}/glen-billlist", e)
        self.counts["changed"] = len(queued)  # bills the change lists named this run
        waiting = queued | set(state.queue)
        if not self.session and not daily and waiting:
            # The check found a change: read what it named in this start too.
            self.budget += min(len(waiting), OUT_OF_SESSION_REQUESTS - IDLE_REQUESTS)
            self.stop_at = self.clock() + OUT_OF_SESSION_SECONDS
        if self.sweep is not None:
            sweep = self.sweep
        if self.token:
            sweep = 0  # glen gives every bill's update time: no sweep (decision 0167)
        picks = plan(
            state,
            now=self.now,
            today=self.today,
            budget=self.budget,
            queued=queued,
            watched=self.watched_bills(),
            sweep=sweep,
        )
        self.counts["watch_floor"] = picks.floor
        self.counts["watch_watched"] = picks.watched
        self.counts["watch"] = len(picks.due)
        self.counts["due_waiting"] = picks.waiting
        self.counts["rotation"] = len(picks.sweep)
        wanted = picks.bills
        failed, checked = self.fetch_bills(wanted, "live")
        for n in wanted:
            if n in failed:
                state.retry[n] = state.retry.get(n, 0) + 1
                if state.retry[n] >= MAX_ATTEMPTS:
                    state.retry.pop(n)
                    self.errors.append(
                        {
                            "ref": f"{state.session}/{n}",
                            "error": f"gave up after {MAX_ATTEMPTS} runs",
                        }
                    )
            elif n in checked:
                state.retry.pop(n, None)
        done = failed | checked
        state.queue = sorted((queued | set(state.queue)) - done - set(state.retry), key=_order)
        self.counts["queued"] = len(state.queue)
        self.counts["retry"] = len(state.retry)
        self.counts["retries_waiting"] = len(set(state.retry) - done)


def _order(number: str) -> tuple[str, int]:
    bill_type, base = split_number(number)
    return bill_type, base


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    token: str | None = None,
    watched: Watched | None = None,
    clock: Callable[[], float] = time.monotonic,
    sweep: int | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `clock` times the live run's `LIVE_SECONDS`; `sweep` sets the sweep's size (tests)."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, UT).value
    state = State.load(cursor)
    session = general_session(today)
    if not cursor:
        state.session = session
    elif state.backfill is None and state.session != session:
        # A new general session: its bills are new, so it starts live. Its first listing queues
        # every bill, and each one's first commit announces it.
        # The fill progress of past sessions stays (decision 0442).
        state = State(session=session, retry={}, checked_at=state.checked_at, filled=state.filled)
    ensure_ut(conn, state.session)
    in_session = fast.in_session(conn, UT, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=in_session,
        now=now,
        idle_every=idle_every("ut-legislature"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"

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
            token=token,
            watched=watched,
            clock=clock,
            sweep=sweep,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, UT, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=UT,
        kind=kind,
        now=now,
        today=today,
        session=in_session,
        work=work,
        make_context=make_context,
    )


# --- the committee casts reload (decision 0428) -------------------------------------------------

FILL_CHUNK = 25  # bills between saved fill progress

# This source's committee roll calls of a session that have no casts, by bill.
_CASTLESS = (
    "select distinct b.bill_type, b.base_number from core.votes v"
    " join core.bills b on b.id = v.bill_id join core.sessions s on s.id = b.session_id"
    " join ingest.raw_objects r on r.id = v.raw_object_id"
    " where b.jurisdiction_id = %s and s.identifier = %s and r.source = %s"
    " and v.motion_kind = 'committee' and v.record_kind = 'roll_call'"
    " and v.removed_at is null"
    " and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)"
)


def fill_todo(conn: Any, state: State, session: str | None = None) -> list[str]:
    """The bills `--fill-casts` reads in `session` (default: the cursor's): a committee roll
    call of this source stored without casts, and not read by an earlier fill of that session.
    A roll call whose minutes print no matching motion stays without casts, and its bill is not
    read twice."""
    session = session or state.session
    cur = conn.cursor()
    cur.execute(_CASTLESS, (UT, session_identifier(session), SOURCE))
    rows = cur.fetchall()
    conn.commit()
    done = set(state.filled.get(session, ()))
    return sorted({bill_code(str(t), int(n)) for t, n in rows} - done, key=_order)


def fill_casts(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    session: str | None = None,
) -> RunResult:
    """Read again, as a `backfill` run (no events, no deliveries, rule 5), every bill of
    `session` (default: the cursor's) with a committee roll call stored without casts: its JSON
    is fetched in full and parsed even when unchanged, with the minutes its committee roll calls
    need. Progress is saved per session every `FILL_CHUNK` bills, so a stopped fill resumes, and
    a second fill reads nothing. A past session's fill leaves the live cursor's session,
    validators, bills and listing as they were (decision 0442)."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, UT).value
    state = State.load(cursor)
    if not cursor or state.backfill is not None:
        raise RuntimeError(f"{SOURCE}: the first backfill has not finished; run the adapter first")
    filling = session or state.session
    session_identifier(filling)  # a session id le.utah.gov knows ('2026GS'), else ValueError
    in_session = fast.in_session(conn, UT, today)
    todo = fill_todo(conn, state, filling)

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
            read_session=filling,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        filled = set(state.filled.get(filling, ()))
        ctx.counts["bills"] = len(todo)
        for i in range(0, len(todo), FILL_CHUNK):
            chunk = todo[i : i + FILL_CHUNK]
            failed, _ = ctx.fetch_bills(chunk, "backfill", force=True)
            filled.update(set(chunk) - failed)
            state.filled[filling] = sorted(filled, key=_order)
            save_cursor(conn, SOURCE, UT, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=UT,
        kind="backfill",
        now=now,
        today=today,
        session=in_session,
        work=work,
        make_context=make_context,
    )


# --- command line ------------------------------------------------------------------------------


def watched_reader(url: str) -> Watched:
    """Bills customers watch, delegated through `kestrel_ingest.hooks` so open-core runs without
    the workspace `app` schema (decision 1007). Read only: no app row is written."""
    from kestrel_ingest import hooks

    def read(identifier: str) -> list[str]:
        rows = hooks.watched_bills(url, UT, identifier)
        return [bill_code(str(t), int(n)) for t, n in rows]

    return read


def fill_args(argv: list[str]) -> tuple[str | None, bool]:
    """The arguments after `--fill-casts`: (`--session` id or None, `--dry-run`). Raises
    ValueError on anything else."""
    session: str | None = None
    dry_run = False
    rest = list(argv)
    while rest:
        arg = rest.pop(0)
        if arg == "--dry-run" and not dry_run:
            dry_run = True
        elif arg == "--session" and session is None and rest:
            session = rest.pop(0)
            session_identifier(session)  # '2026GS' or '2025S1', else ValueError
        else:
            raise ValueError(f"unexpected argument: {arg}")
    return session, dry_run


# K-762 (decision 0726): no poll probe. billlist.jsp only lists new bills and new versions, and
# a live run reads it at most once an hour (LIST_EVERY): a run the probe opened would skip the
# listing, so the change it saw would wait for the hourly read. Action changes come from the
# per-bill due checks, not the listing. The listing is 261 KB with no validators, and the host
# asks for a 10-second Crawl-delay, so a probe every 15 seconds would take two-thirds of its
# request slots away from the run.


def main(argv: list[str]) -> int:
    module = "kestrel_ingest.adapters.ut_legislature.live"
    if argv[:1] == ["--fill-casts"]:
        try:
            session, dry_run = fill_args(argv[1:])
        except ValueError as e:
            print(f"{e}", file=sys.stderr)
            print(
                f"usage: python -m {module} [--fill-casts [--session 2026GS] [--dry-run]]",
                file=sys.stderr,
            )
            return 2
        if dry_run:
            from kestrel_ingest.db import connect

            conn = connect(fast.normalizer_url())
            try:
                state = State.load(load_cursor(conn, SOURCE, UT).value)
                todo = fill_todo(conn, state, session)
            finally:
                conn.close()
            print(
                f"{SOURCE}: --fill-casts of {session or state.session} would read"
                f" {len(todo)} bills: {' '.join(todo)}"
            )
            return 0
        return fast.main(
            [],
            source=SOURCE,
            module=module,
            run=lambda conn, client, store: fill_casts(conn, client, store, session=session),
        )
    token = os.environ.get("UTAH_API_KEY", "").strip() or None
    ingest_url = os.environ.get("KESTREL_INGEST_DATABASE_URL", "").strip()
    watched = watched_reader(ingest_url) if ingest_url else None
    return fast.main(
        argv,
        source=SOURCE,
        module=module,
        run=lambda conn, client, store: run_live(conn, client, store, token=token, watched=watched),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
