"""The Wisconsin fast adapter's live runner (K-129, decisions 0149, 0150, 0151 and 0164).

    python -m kestrel_ingest.adapters.wi_legis.live
    python -m kestrel_ingest.adapters.wi_legis.live --fill-casts [--dry-run]

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab, commented out until the
owner turns it on). Wisconsin publishes no change list that robots.txt allows (`/feed/` is
disallowed), so each start builds one from the pages it may read:

1. **Roll calls.** Both chambers' vote lists (2 requests). A row past the last one seen is a new
   roll call, and its bill is read now.
2. **Today's floor calendars and committee meetings.** Both calendar lists (2 requests), each of
   today's daily calendars (1 request each), and the committee schedule's print view for the
   week (1 request). Every bill they name is read on every start (decision 0151), through the
   shared day helper (`fast.agenda.DayBills`).
3. **The proposal lists**, on every start in session (6 requests, decision 0355), and every
   `LISTING_IDLE` between sessions (K-420): a new proposal, or one whose status changed, is
   read now. A list with the bytes last read is not stored or parsed again.
4. **The retry list**: a bill that failed is read again, at most `RETRY_PER_RUN` a start,
   fewest attempts first, until `MAX_ATTEMPTS`.
5. **The sweep.** A few more bills in number order, wrapping at the end, so a change none of
   the lists shows (a coauthor added, a fiscal estimate received) is still read within a day:
   as many bills as the time since the last start is of a day (`SWEEP_EVERY`), at least
   `SWEEP_MIN`, and never past the start's budget (`RUN_REQUESTS`). At about 2,800 proposals
   and a start every 5 minutes that is 10 bills a start (decision 0355). Before decision 0355
   the sweep took every request left of the budget, about 250 a start.

A bill read costs its proposal page, each roll call page it links that was not read before, and
each committee record (ROCP) it links that was not read since its link last changed (K-353,
decision 0424): roll calls do not change once posted, so one already read comes back from the
raw store, and so does a record whose link reads the same. A committee record names the members
behind each committee vote the history reports ("Report passage recommended by Committee on
Education, Ayes 8, Noes 5"). A page
whose bytes are the same as the last one committed is not stored or parsed again (rule 4, and
the K-106 runner's rule for an unchanged file). A changed page is stored raw before it is parsed
(rule 3), and every bill goes through the shared committer (`pipeline.runner.run_refs`). This
adapter is Wisconsin's primary source (decision 0014); Open States keeps running as the
backstop, and keeps the special and extraordinary sessions, which this adapter does not read.

With no cursor the run is a backfill: both vote lists (to know the roll calls already posted),
the proposal lists, and every regular-session proposal, with no events and no deliveries
(rule 5). Progress is saved every few bills, so a stopped backfill resumes.

Out of session the runner starts at the idle pace (`registry.idle_every`, 5 minutes, decision
0478), and splits its start in two (K-420):

* **The cheap check**, at every idle start: the two vote lists, the two calendar lists (and a
  calendar dated today, if any), and the committee schedule (the hearings): 5 requests, 4 to
  docs.legis.wisconsin.gov and 1 to committeeschedule.legis.wisconsin.gov, about 5 seconds. The
  six proposal lists join it every `LISTING_IDLE` (every third start), so a start costs 5 or 11
  requests. A list, calendar or schedule with the bytes last read is not stored again, so a
  check that finds nothing writes only the run log (rule 4). Only what the check shows changed
  is read: a bill with a new roll call, a bill on a calendar or meeting that is new or changed
  since the last start, and a new proposal or one whose status moved.
* **The sweep**, on the first live start of each local day (`swept_on`): every listed bill, the
  proposal lists, the retry list (a failed bill waits for it), and every bill on today's
  calendars and meetings, as the once-a-day run read before.

In session nothing changed: every start is the check and its in-session sweep above.

`--fill-casts` is the one-time reload of decision 0424: a `backfill` run that reads again every
bill with a roll call stored without casts (the committee votes Open States stored with their
counts only), so this adapter's named copy takes each one over. It remembers the bills it read,
so a second fill reads nothing. `--dry-run` only lists the bills.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import functools
import hashlib
import math
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.wi_legis import hearings, parse
from kestrel_ingest.adapters.wi_legis.parse import SOURCE, TZ, WI
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.agenda import DayBills
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

RUN_REQUESTS = 270  # one in-session start's request ceiling: under 5 minutes at 1 a second
LISTING_EVERY = timedelta(minutes=5)  # the proposal lists, in session: every start
JITTER = timedelta(minutes=2)  # a start a little early still reads them
CHUNK = 20  # bills per commit batch, and between saved backfill progress
MAX_ATTEMPTS = 6  # live runs a failing bill is retried before it is reported and dropped
RETRY_PER_RUN = 20  # failed bills a live start reads again; the rest wait for the next start
SWEEP_EVERY = timedelta(days=1)  # the sweep reads every listed bill within this
SWEEP_MIN = 10  # bills the sweep reads at least, per in-session start
LISTING_IDLE = timedelta(minutes=15)  # the proposal lists between sessions (K-420)
HOUSES = ("assembly", "senate")

# The day each biennium's Legislature convened (the inauguration of its members, the first
# day of the regular session). Open States gives the same date for 2025. The session's end is
# left open: the Open States loader's row wins when it exists, with its own end date.
CONVENED: dict[int, date] = {2025: date(2025, 1, 6)}


def ensure_wi(conn: Any, year: int) -> None:
    """Wisconsin, its chambers, and the biennium numbered by `year`, written only where no row
    exists yet (the Open States loader's own rows win)."""
    ensure_state(conn, "wi")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'biennium', true, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (WI, str(year), f"{year} Regular Session", CONVENED.get(year)),
    )
    conn.commit()


def _sha(body: bytes | str) -> str:
    raw = body.encode() if isinstance(body, str) else body
    return hashlib.sha256(raw).hexdigest()


def _calendar_codes(body: bytes) -> list[str]:
    return [b.code for b in parse.calendar_bills(body)]


def _bill(code: str) -> parse.BillRef:
    ref = parse.bill_ref(code)
    if ref is None:
        raise ValueError(f"not a Wisconsin proposal: {code!r}")
    return ref


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('wi-legis', Wisconsin), as JSON:

    * `year`: the biennium ('2025'); `votes`: the last roll call number seen per chamber.
    * `day`: today's calendars and meetings, and the bills each names (`DayBills`).
    * `listed`: every regular-session proposal and its status, from the proposal lists, read
      at `listed_at`; `after`: the last bill the sweep reached.
    * `pages`: per bill, the SHA-256 (16 hex digits) of the page last committed; `rolls`: per
      roll call id, the SHA-256 of the page stored raw; `lists`: the same for the lists.
    * `records`: per committee record (ROCP document id), the SHA-256 (16 hex digits) of the
      link's label on the proposal page and the SHA-256 of the record stored raw, as
      'label:sha' (decision 0424).
    * `filled`: the bills `--fill-casts` has read again for their committee casts.
    * `retry`: per bill, the runs that failed it and whether it failed in the backfill.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at`: the last finished run.
    * `swept_on`: the Central day of the last out-of-session sweep, once a day (K-420).
    """

    year: int = 0
    votes: dict[str, int] = field(default_factory=dict)
    day: dict[str, Any] | None = None
    listed: dict[str, str] = field(default_factory=dict)
    listed_at: str | None = None
    after: str | None = None
    pages: dict[str, str] = field(default_factory=dict)
    rolls: dict[str, str] = field(default_factory=dict)
    lists: dict[str, str] = field(default_factory=dict)
    records: dict[str, str] = field(default_factory=dict)
    filled: list[str] = field(default_factory=list)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    swept_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            year=int(value.get("year") or 0),
            votes={str(k): int(v) for k, v in (value.get("votes") or {}).items()},
            day=value.get("day"),
            listed={str(k): str(v) for k, v in (value.get("listed") or {}).items()},
            listed_at=value.get("listed_at"),
            after=value.get("after"),
            pages={str(k): str(v) for k, v in (value.get("pages") or {}).items()},
            rolls={str(k): str(v) for k, v in (value.get("rolls") or {}).items()},
            lists={str(k): str(v) for k, v in (value.get("lists") or {}).items()},
            records={str(k): str(v) for k, v in (value.get("records") or {}).items()},
            filled=[str(c) for c in value.get("filled") or ()],
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "year": self.year,
            "votes": self.votes,
            "day": self.day,
            "listed": self.listed,
            "listed_at": self.listed_at,
            "after": self.after,
            "pages": self.pages,
            "rolls": self.rolls,
            "lists": self.lists,
            "records": self.records,
            "filled": self.filled,
            "retry": self.retry,
            "checked_at": self.checked_at,
            "swept_on": self.swept_on,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


# --- the adapter ---------------------------------------------------------------------------------


class WisconsinAdapter:
    """One bill per ref: its proposal page, the roll call pages it links, and the committee
    records it links (decision 0424). A page with the bytes last committed yields an empty raw
    object and no snapshot. A roll call already stored is read from `store` and kept out of the
    raw object, because it was not fetched; so is a committee record whose link reads as it did
    when the record was stored (the label gains the report's date when the committee reports).
    A record the site does not serve is left out, and the bill is written without it."""

    name = SOURCE
    jurisdictions = [WI]

    def __init__(self, client: Fetcher, state: State, store: Any) -> None:
        self.client = client
        self.state = state
        self.store = store
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.reused: dict[str, dict[str, bytes]] = {}
        self.pending: dict[str, tuple[str, dict[str, str], dict[str, str]]] = {}
        self.same = 0  # pages with the bytes last committed
        self.reads = 0  # roll calls read from the raw store instead of the site
        self.record_reads = 0  # committee records read from the raw store
        self.record_misses = 0  # committee records the site did not serve

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:  # the runner picks refs
        return ()

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, code: str) -> RawRef:
        year = self.state.year
        return RawRef(SOURCE, f"{year}/{code}", {"year": year, "bill": code})

    def _stored(self, held: str | None) -> bytes | None:
        get = getattr(self.store, "get", None)
        if not held or get is None:
            return None
        try:
            body: bytes = get(object_key(SOURCE, bytes.fromhex(held)))
        except Exception:
            return None
        return body if _sha(body) == held else None

    def _stored_roll(self, vote_id: str) -> bytes | None:
        return self._stored(self.state.rolls.get(vote_id))

    def _stored_record(self, link: parse.RecordLink) -> bytes | None:
        label, _, held = self.state.records.get(link.doc_id, "").partition(":")
        return self._stored(held) if label == _sha(link.label)[:16] else None

    def fetch(self, ref: RawRef) -> RawObject:
        year, bill = int(ref.params["year"]), _bill(ref.params["bill"])
        page = fast.get_part(self.client, "page", parse.proposal_url(year, bill))
        digest = _sha(page.body)[:16]
        if self.state.pages.get(bill.code) == digest:
            self.same += 1
            return RawObject(ref, ())
        parts: list[RawPart] = [page]
        reused: dict[str, bytes] = {}
        proposal = parse.proposal_page(page.body, bill)
        for row in proposal.history:
            for vote_id in row.votes:
                if f"roll {vote_id}" in reused or any(p.name == f"roll {vote_id}" for p in parts):
                    continue
                body = self._stored_roll(vote_id)
                if body is not None:
                    reused[f"roll {vote_id}"] = body
                    self.reads += 1
                    continue
                parts.append(
                    fast.get_part(self.client, f"roll {vote_id}", parse.vote_url(year, vote_id))
                )
        for link in proposal.records:
            body = self._stored_record(link)
            if body is not None:
                reused[f"rocp {link.doc_id}"] = body
                self.record_reads += 1
                continue
            try:
                parts.append(
                    fast.get_part(self.client, f"rocp {link.doc_id}", parse.record_url(link))
                )
            except fast.FetchFailed:
                self.record_misses += 1
        self.reused[ref.key] = reused
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        if not raw.parts:
            return []
        year, bill = int(raw.ref.params["year"]), _bill(raw.ref.params["bill"])
        given = dict(self.reused.pop(raw.ref.key, {}))
        fetched = {p.name: p.body for p in raw.parts if p.name != "page"}
        given.update(fetched)
        rolls = {k.removeprefix("roll "): b for k, b in given.items() if k.startswith("roll ")}
        records = {k.removeprefix("rocp "): b for k, b in given.items() if k.startswith("rocp ")}
        body = raw.part("page").body
        page = parse.proposal_page(body, bill)
        snap = parse.snapshot(year, page, rolls, records)
        fetched_rolls = {k[5:]: b for k, b in fetched.items() if k.startswith("roll ")}
        fetched_records = {k[5:]: b for k, b in fetched.items() if k.startswith("rocp ")}
        labels = {link.doc_id: _sha(link.label)[:16] for link in page.records}
        self.pending[bill.code] = (
            _sha(body)[:16],
            {v: _sha(b) for v, b in fetched_rolls.items()},
            {d: f"{labels[d]}:{_sha(b)}" for d, b in fetched_records.items() if d in labels},
        )
        return [snap]

    def settle(self, failed: set[str]) -> None:
        """Remember the pages and roll calls of the bills that committed."""
        for code, (digest, rolls, records) in self.pending.items():
            if code not in failed:
                self.state.pages[code] = digest
                self.state.rolls.update(rolls)
                self.state.records.update(records)
        self.pending.clear()


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    budget: int | None = None  # requests this start may make; None reads every bill
    adapter_: WisconsinAdapter | None = None
    done: set[str] = field(default_factory=set)

    def adapter(self) -> WisconsinAdapter:
        if self.adapter_ is None:
            self.adapter_ = WisconsinAdapter(self.client, self.state, self.store)
        return self.adapter_

    def read(self, name: str, url: str) -> tuple[bytes, bool]:
        """GET a list or a calendar. Stored raw only when its bytes changed since the last
        read; returns the body and whether it changed."""
        part = fast.get_part(self.client, name, url)
        digest = _sha(part.body)[:16]
        changed = self.state.lists.get(url) != digest
        if changed:
            self.sink(RawObject(RawRef(SOURCE, f"{self.state.year}/{name}", {}), (part,)))
            self.state.lists[url] = digest
        else:
            self.counts["lists_unchanged"] += 1
        return part.body, changed

    def commit(self, kind: RunKind, codes: Iterable[str]) -> set[str]:
        """Read, store, parse, and commit these bills. Returns the bills that failed."""
        todo = sorted(set(codes) - self.done, key=_bill)
        if not todo:
            return set()
        adapter = self.adapter()
        refs = [adapter.ref(c) for c in todo]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["pages_unchanged"] = adapter.same
        self.counts["rolls_from_store"] = adapter.reads
        self.counts["records_from_store"] = adapter.record_reads
        if adapter.record_misses:
            self.counts["records_missing"] = adapter.record_misses
        self.errors.extend(result.errors)
        failed = {e["ref"].split("/", 1)[1] for e in result.errors}
        adapter.settle(failed)
        self.done.update(todo)
        return failed

    def over_budget(self) -> bool:
        return self.budget is not None and self.client.requests >= self.budget

    # --- the change list ---------------------------------------------------------------------

    def new_votes(self) -> set[str]:
        """Bills with a roll call past the last one seen, per chamber."""
        out: set[str] = set()
        for house in HOUSES:
            body, _ = self.read(f"votes-{house}", parse.vote_list_url(self.state.year, house))
            rows = parse.vote_list(body)
            last = self.state.votes.get(house, 0)
            for row in rows:
                if row.number > last and row.session == "REG" and row.bill is not None:
                    out.add(row.bill.code)
                    self.counts["new_roll_calls"] += 1
            if rows:
                self.state.votes[house] = max(last, max(r.number for r in rows))
        return out

    def day_bills(self, *, fresh_only: bool = False) -> set[str]:
        """Every bill on today's floor calendars and today's committee meetings. With
        `fresh_only` (an idle start that is not the day's sweep, K-420), only the bills named by
        a calendar or meeting that is new or changed since the last start."""
        year, today = self.state.year, self.today
        day = DayBills(self.state.day, today)
        fresh: set[str] = set()

        def noted(read: Callable[[], Iterable[str]]) -> Callable[[], list[str]]:
            def wrapped() -> list[str]:
                codes = list(read())
                fresh.update(codes)
                return codes

            return wrapped

        for house in HOUSES:
            body, _ = self.read(f"calendars-{house}", parse.calendar_list_url(year, house))
            for cal_house, name in parse.calendar_list(body):
                if parse.calendar_day(name) != today:
                    continue
                cal, _ = self.read(f"calendar-{name}", parse.calendar_url(year, cal_house, name))
                day.doc(
                    f"{cal_house}/{name}",
                    _sha(parse.document_part(cal))[:16],
                    noted(functools.partial(_calendar_codes, cal)),
                )
        key = f"schedule/{today}"
        try:
            body, _ = self.read(f"schedule-{today}", parse.schedule_url(today))
            meetings = [m for m in parse.schedule(body) if m.day == today and not m.cancelled]
        except (fast.FetchFailed, parse.ShapeChanged) as e:
            # The schedule is its own host: a failure there keeps the bills it named earlier
            # today, and the rest of the run goes on.
            self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
            held = (self.state.day or {}).get("docs", {}).get(key)
            if held is not None:
                day.doc(key, str(held.get("rev", "")), lambda: [])
        else:
            rev = _sha(repr([(m.committee, m.notice, m.bills) for m in meetings]))[:16]
            day.doc(key, rev, noted(lambda: [b.code for m in meetings for b in m.bills]))
        self.errors.extend(day.errors)
        self.state.day = day.value()
        self.counts["day_docs_read"] += day.read
        return fresh if fresh_only else day.bills()

    def read_listings(self) -> set[str]:
        """Every regular-session proposal and its status. Returns the new and changed ones."""
        year = self.state.year
        listed: dict[str, str] = {}
        for house, kind in parse.LISTS:
            body, _ = self.read(f"list-{house}-{kind}", parse.listing_url(year, house, kind))
            listed.update(parse.listing(body))
        moved = {c for c, s in listed.items() if self.state.listed.get(c) != s}
        self.state.listed = listed
        self.state.listed_at = self.now.isoformat()
        return moved

    def rotation(self) -> list[str]:
        """Every listed bill, starting after the last one the sweep reached."""
        order = sorted(self.state.listed, key=_bill)
        if self.state.after in self.state.listed:
            i = order.index(self.state.after) + 1
            order = order[i:] + order[:i]
        return order

    def sweep_size(self) -> int:
        """Bills the sweep reads this start: the share of every listed bill that the time since
        the last start is of `SWEEP_EVERY`, at least `SWEEP_MIN`. Out of session, every bill."""
        listed = len(self.state.listed)
        if not self.session:
            return listed
        checked = self.state.checked_at
        elapsed = self.now - datetime.fromisoformat(checked) if checked else SWEEP_EVERY
        share = max(elapsed, timedelta(0)) / SWEEP_EVERY
        return min(listed, max(SWEEP_MIN, math.ceil(listed * share)))

    def retries(self) -> tuple[set[str], set[str]]:
        """The failed bills to read again this start, at most `RETRY_PER_RUN`, fewest attempts
        first: (live ones, ones that failed in the backfill and stay silent)."""
        retry = self.state.retry
        order = sorted(retry, key=lambda c: (int(retry[c].get("attempts", 0)), _bill(c)))
        picked = set(order[:RETRY_PER_RUN])
        self.counts["retry_waiting"] = len(order) - len(picked)
        silent = {c for c in picked if retry[c].get("backfill")}
        return picked - silent, silent

    # --- backfill ----------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            self.new_votes()  # the roll calls already posted are not new
            self.counts.pop("new_roll_calls", None)
            self.read_listings()
            state.backfill = {"bills": sorted(state.listed, key=_bill), "done": 0}
            save_cursor(self.conn, SOURCE, WI, state.cursor())
        todo = list(state.backfill["bills"])
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + CHUNK]
            for code in self.commit("backfill", chunk):
                state.retry[code] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, WI, state.cursor())
        state.backfill = None
        state.after = None

    # --- live --------------------------------------------------------------------------------

    def run_live(self) -> None:
        state = self.state
        # Out of session only the day's first start sweeps (K-420); the others are the check.
        swept = self.session or state.swept_on != self.today.isoformat()
        if not self.session:
            self.counts["swept"] = int(swept)
            if swept:
                state.swept_on = self.today.isoformat()
        voted = self.new_votes()
        today = self.day_bills(fresh_only=not swept)
        moved: set[str] = set()
        every = LISTING_EVERY if self.session else LISTING_IDLE
        due = (
            state.listed_at is None
            or self.now - datetime.fromisoformat(state.listed_at) >= every - JITTER
        )
        if due or (swept and not self.session):
            moved = self.read_listings()
        self.counts["bills_voted"] = len(voted)
        self.counts["bills_today"] = len(today)
        self.counts["bills_listed_changed"] = len(moved)
        retry, silent = self.retries() if swept else (set(), set())
        news = voted | today | moved
        failed = self.commit("live", news | retry)
        failed |= self.commit("backfill", silent - news)
        tried = news | retry | silent
        # The sweep: the next few bills in number order, within the budget; out of session,
        # every bill on the day's first start and none on the others. A bill read above this
        # start counts as swept.
        order = self.rotation()[: self.sweep_size()] if swept else []
        rotated = i = 0
        while i < len(order) and not self.over_budget():
            chunk = [c for c in order[i : i + CHUNK] if c not in self.done]
            i += CHUNK
            state.after = order[min(i, len(order)) - 1]
            if chunk:
                failed |= self.commit("live", chunk)
                tried |= set(chunk)
                rotated += len(chunk)
        self.counts["bills_rotated"] = rotated
        for code in tried - failed:
            state.retry.pop(code, None)
        for code in sorted(failed):
            entry = state.retry.get(code, {})
            attempts = int(entry.get("attempts", 0)) + 1
            if attempts >= MAX_ATTEMPTS:
                state.retry.pop(code, None)
                self.errors.append({"ref": code, "error": f"gave up after {attempts} runs"})
            else:
                state.retry[code] = {**entry, "attempts": attempts}


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    budget: int | None = RUN_REQUESTS,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked within the
    idle pace).
    `budget` caps an in-session start's requests; out of session the start reads every bill."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, WI).value
    state = State.load(cursor)
    year = parse.session_year(today)
    if not cursor:
        state.year = year
    elif state.backfill is None and state.year != year:
        # A new biennium: its bills are new, so it starts live. The old one's bills that
        # still fail are dropped with its pages, roll calls and lists.
        state = State(year=year, checked_at=state.checked_at, listed_at=None)
    ensure_wi(conn, state.year)
    session = fast.in_session(conn, WI, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("wi-legis"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, WI, state.cursor())
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=WI,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=_context(state, budget if session else None),
    )


# --- the committee casts reload (K-353, decision 0424) ------------------------------------------

# The bills of the cursor's biennium with a standing roll call that has no casts: the committee
# votes another source stored with their counts only, before this adapter read the committee
# records.
_CASTLESS = (
    "select distinct b.bill_type, b.base_number from core.votes v"
    " join core.bills b on b.id = v.bill_id"
    " join core.sessions s on s.id = b.session_id"
    " where b.jurisdiction_id = %s and s.identifier = %s"
    " and v.record_kind = 'roll_call' and v.removed_at is null"
    " and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)"
)

# The bills of the cursor's biennium with an Assembly roll call that printed paired members and
# does not add up: read before this adapter named the pairs (K-371, decision 0441). A bill here
# is read again even when an earlier fill read it; once its pairs are named its counts match and
# it leaves this list.
_PAIRED_SHORT = (
    "select distinct b.bill_type, b.base_number from core.votes v"
    " join core.bills b on b.id = v.bill_id"
    " join core.sessions s on s.id = b.session_id"
    " where b.jurisdiction_id = %s and s.identifier = %s"
    " and v.record_kind = 'roll_call' and v.removed_at is null"
    " and v.counts_match is false and v.reported_counts ? 'paired'"
)


def fill_todo(conn: Any, state: State) -> list[str]:
    """The bills `--fill-casts` reads: a roll call stored without casts, and not read by an
    earlier fill; and a roll call with paired members whose counts do not match, even when an
    earlier fill read its bill. A roll call the Legislature publishes no names for (a Senate
    Organization hearing waiver) stays without casts, and its bill is not read twice."""
    cur = conn.cursor()
    cur.execute(_CASTLESS, (WI, str(state.year)))
    rows = cur.fetchall()
    cur.execute(_PAIRED_SHORT, (WI, str(state.year)))
    paired = cur.fetchall()
    conn.commit()
    done = set(state.filled)
    codes = _codes(rows) - done
    return sorted(codes | _codes(paired), key=_bill)


def _codes(rows: list[tuple[str, int]]) -> set[str]:
    return {ref.code for ref in (parse.bill_ref(f"{t}{n}") for t, n in rows) if ref is not None}


def fill_casts(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult:
    """Read again, as a `backfill` run (no events, no deliveries, rule 5), every bill with a
    roll call stored without casts: its proposal page is parsed even when its bytes are the
    ones last committed, and its committee records are fetched. A committee vote another
    source stored with its counts only is taken over by this adapter's named copy. Progress is
    saved every `CHUNK` bills, so a stopped fill resumes, and a second fill reads nothing."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, WI).value
    state = State.load(cursor)
    if not cursor or state.backfill is not None:
        raise RuntimeError(f"{SOURCE}: the first backfill has not finished; run the adapter first")
    session = fast.in_session(conn, WI, today)
    todo = fill_todo(conn, state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        filled = set(state.filled)
        ctx.counts["bills"] = len(todo)
        for i in range(0, len(todo), CHUNK):
            chunk = todo[i : i + CHUNK]
            for code in chunk:
                state.pages.pop(code, None)  # parse the page even when its bytes are the same
            failed = ctx.commit("backfill", chunk)
            filled.update(set(chunk) - failed)
            state.filled = sorted(filled, key=_bill)
            save_cursor(conn, SOURCE, WI, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=WI,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=_context(state, None),
    )


def _context(state: State, budget: int | None) -> Callable[..., _Run]:
    def make(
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
            conn, client, store, run_id, kind, now, today, session, state=state, budget=budget
        )

    return make


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


class VoteListProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the two chambers'
    vote lists, the first change list a live start reads (Wisconsin publishes no allowed feed,
    decision 0164). The pages send no validators, so `SourceProbe` compares SHA-256. The calendar
    and proposal lists keep the safety sweep's full cycle."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        year = parse.session_year(fast.local_today(self._now(), TZ))
        return self.state.changed(client, [parse.vote_list_url(year, house) for house in HOUSES])


def main(argv: list[str]) -> int:
    module = "kestrel_ingest.adapters.wi_legis.live"
    if argv[:1] != ["--fill-casts"]:
        return fast.main(
            argv,
            source=SOURCE,
            module=module,
            run=lambda conn, client, store: _with_hearings(
                conn, client, store, run_live(conn, client, store)
            ),
            probe=VoteListProbe(),
            jurisdiction_id=WI,
            timezone=TZ,
        )
    if argv[1:] not in ([], ["--dry-run"]):
        print(f"usage: python -m {module} [--fill-casts [--dry-run]]", file=sys.stderr)
        return 2
    url = fast.normalizer_url()
    if argv[1:] == ["--dry-run"]:
        conn = connect(url)
        try:
            todo = fill_todo(conn, State.load(load_cursor(conn, SOURCE, WI).value))
        finally:
            conn.close()
        print(f"{SOURCE}: --fill-casts would read {len(todo)} bills: {' '.join(todo)}")
        return 0
    return fast.main(
        [],
        source=SOURCE,
        module=module,
        run=lambda conn, client, store: fill_casts(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
