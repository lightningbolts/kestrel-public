"""The Michigan fast adapter's live runner (K-111, decisions 0149, 0150 and 0161).

    python -m kestrel_ingest.adapters.mi_legislature.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). Each start does one of:

* **Backfill.** With no cursor, the run reads the two introduced-bill listings of the current
  biennium (about 3,700 bills in 2025-2026) and commits every bill as a backfill run: no events
  and no deliveries (rule 5). Progress is saved every few bills, so a stopped backfill resumes.
  It also reads the feed once, so the first live run starts from the feed as it stood.
* **Live run** (`ingest.runs.kind` 'live'), at every start while a dated `core.sessions` row of
  Michigan covers today, else once a day (`fast.is_due`).

A live run reads `billupdate.xml` with a conditional GET: an unchanged feed costs one 304 and
stores nothing. A new build of the feed (a new `lastBuildDate`) names the bills that changed in
its 5-minute window, and each is fetched with four LITWebServices calls and its bill page (K-478)
and committed through the
shared committer. The feed fires on spelling fixes too; the content hash makes those writes
silent (rule 4).

The feed goes on naming a bill, build after build, for days after its last action, and its entry
does not say when something else changes. So a bill the feed names again is read **page first**
(K-1210, decision 0979): the bill page prints the history, documents, sponsors and analyses the
four calls and the page itself give, so a page whose content is the one the runner last read is
treated like a 304, stores nothing, and costs one request instead of five. A page that changed is
read in full, and again in full at the next SETTLE_READS builds, because the page and the calls
do not always change at the same moment.

The feed holds only its latest window, so a poll that came too late may have missed a build.
The **sweep** covers that (decisions 0161, 0342 and 0974). It is queued once a day, and again
after any start that came more than GAP after the one before it. The queue holds every Michigan
bill with an action in the last SWEEP_DAYS days (from any source, so an action Open States found
first is read again from the Legislature) or seen in the feed in that time, and every bill in the
introduced-bill listings that the runner has not seen yet.

A run works the queue only up to SWEEP_BUDGET requests and saves the rest in the cursor, so the
next start goes on where it stopped. The budget keeps such a run short enough that the next start
is not itself a gap. A gap sweep first reads only the bill's history (one call)
and compares its SHA-256 with the history the runner last committed: an unchanged history is
treated like a 304, stores nothing, and the bill's other three calls are skipped. The daily
sweep marks every queued bill (`full`) to be read in full, once, so a change outside the history (a
title, a version, a sponsor) is at most a day late; a gap that comes while they wait adds history
reads only. Bills that failed are retried at most RETRY_PER_RUN a run, in
turn, so a parser bug that failed a thousand bills cannot make one run take hours.

A new Legislature clears the queue, so what is still in it at the end of December 31 of an even
year is not read. On that one day a run works the queue as it did before decision 0974: up to
LAST_DAY_BUDGET requests, and a gap that comes while full reads wait is read in full too.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.mi_legislature import hearings
from kestrel_ingest.adapters.mi_legislature.adapter import MichiganAdapter, ref_of
from kestrel_ingest.adapters.mi_legislature.fiscal import page_url
from kestrel_ingest.adapters.mi_legislature.parse import (
    FEED_URL,
    LISTING_CHAMBERS,
    MI,
    OPS,
    SOURCE,
    TZ,
    BillName,
    biennium_of,
    listing_url,
    parse_feed,
    parse_listing,
    service_url,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

GAP = timedelta(minutes=5)  # the feed's window: a longer wait between polls may miss a build
SWEEP_DAYS = 3  # the sweep re-reads bills with an action or a feed item this recent
BACKFILL_CHUNK = 25  # bills between saved backfill progress
# Requests a live run may spend on the sweep queue: about 75 seconds at 1.25 s each. The poller
# starts the next run 2 minutes after this one ends, and that must be well inside GAP (0974).
SWEEP_BUDGET = 60
LAST_DAY_BUDGET = 240  # the same on a Legislature's last day: what is left then is lost
SWEEP_CHUNK = 6  # sweep bills between saved progress: half a run's full reads
RETRY_PER_RUN = 10  # failed bills a live run retries, in turn (50 requests)
# Full reads of a feed bill after the one that found its page changed. A replay of a month of reads
# found 3 changes the calls gave later than the page with none, and no such change with 1 (0979).
SETTLE_READS = 2
FULL_CALLS = len(OPS) + 1  # requests for one bill read in full: the calls and the bill page
HASH_CHARS = 16  # of the history's and the page's SHA-256, kept per bill in the cursor
_MAIN = re.compile(rb"<main\b.*?</main>", re.S)


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def last_day(today: date) -> bool:
    """Whether a new Legislature starts tomorrow: December 31 of an even year."""
    return biennium_of((today + timedelta(days=1)).year) != biennium_of(today.year)


def ensure_mi(conn: Any, biennium: str) -> None:
    """Michigan's jurisdiction, chambers, and the biennium's session. Open States normally made
    them first, with the session's dates; this only fills a fresh database."""
    ensure_state(conn, "mi")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict do nothing",
        (MI, biennium, f"{biennium} Regular Session"),
    )
    conn.commit()


@dataclass
class State:
    """The cursor in ingest.cursors ('mi-legislature', Michigan), as JSON:

    * `biennium`; `validators`, the feed's ETag and Last-Modified (`fast.fetch_if_changed`);
      `built`, the feed's last `lastBuildDate` read.
    * `known`: every bill (ObjectName) of the biennium the runner has listed or fetched.
    * `recent`: per bill, the last day it was in the feed, for SWEEP_DAYS.
    * `retry`: per bill, the runs that failed it and whether it failed in the backfill.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at` (the last run's start), `swept_on` (the last sweep's day), and
      `sweep_pending` (a late poll may have missed a build).
    * `queue`: the sweep's bills not read yet, and `full`, those of them the daily sweep reads
      in full; the others are read history first (a gap). `history`: per bill, the start of the
      SHA-256 of the history last committed. `pages`: the same of the page content, for the bills
      in `recent`, and `settle`: how many more feed builds read such a bill in full whatever its
      page says. `retry_after`: the last failed bill retried, for
      the turn.
    """

    biennium: str = ""
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    built: str = ""
    known: list[str] = field(default_factory=list)
    recent: dict[str, str] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    swept_on: str | None = None
    sweep_pending: bool = False
    queue: list[str] = field(default_factory=list)
    full: list[str] = field(default_factory=list)
    history: dict[str, str] = field(default_factory=dict)
    pages: dict[str, str] = field(default_factory=dict)
    settle: dict[str, int] = field(default_factory=dict)
    retry_after: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        queue = [str(k) for k in value.get("queue") or []]
        # A cursor saved before K-1198 has one flag, `queue_full`, for the whole queue.
        full = value["full"] if "full" in value else queue if value.get("queue_full") else []
        return cls(
            biennium=str(value.get("biennium", "")),
            validators={str(k): dict(v) for k, v in (value.get("validators") or {}).items()},
            built=str(value.get("built", "")),
            known=[str(k) for k in value.get("known") or []],
            recent={str(k): str(v) for k, v in (value.get("recent") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
            sweep_pending=bool(value.get("sweep_pending", False)),
            queue=queue,
            full=[str(k) for k in full],
            history={str(k): str(v) for k, v in (value.get("history") or {}).items()},
            pages={str(k): str(v) for k, v in (value.get("pages") or {}).items()},
            settle={str(k): int(v) for k, v in (value.get("settle") or {}).items()},
            retry_after=value.get("retry_after"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "biennium": self.biennium,
            "validators": self.validators,
            "built": self.built,
            "known": sorted(self.known, key=_order),
            "recent": self.recent,
            "retry": self.retry,
            "checked_at": self.checked_at,
            "swept_on": self.swept_on,
            "sweep_pending": self.sweep_pending,
            "queue": self.queue,
            "full": self.full,
            "history": self.history,
            "pages": self.pages,
            "settle": self.settle,
            "retry_after": self.retry_after,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def _order(object_name: str) -> tuple[str, int, int]:
    name = BillName.parse(object_name)
    return ("", 0, 0) if name is None else (name.bill_type, name.number, name.year)


def _name(object_name: str) -> BillName:
    name = BillName.parse(object_name)
    if name is None:
        raise ValueError(f"not a Michigan bill: {object_name!r}")
    return name


def history_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:HASH_CHARS]


def page_hash(body: bytes) -> str | None:
    """The bill page's content, without the site's banner (which prints each chamber's next
    meeting) and with runs of spaces collapsed. None when the page does not show a bill."""
    main = _MAIN.search(body)
    if main is None or b'id="BillHeading"' not in main[0]:
        return None
    return hashlib.sha256(b" ".join(main[0].split())).hexdigest()[:HASH_CHARS]


class _Adapter(MichiganAdapter):
    """Reuses the part (a history or a page) already read for a bill, and notes the hash of each
    history and page."""

    def __init__(self, client: Fetcher, probed: dict[str, RawPart]) -> None:
        super().__init__(client)
        self.probed = probed
        self.hashes: dict[str, str] = {}
        self.pages: dict[str, str | None] = {}

    def fetch(self, ref: RawRef) -> RawObject:
        name = _name(ref.key)
        held = self.probed.pop(ref.key, None)
        urls = {part: service_url(op, name) for part, op in OPS.items()}
        urls["page"] = page_url(name)  # K-478, decision 0530
        parts = [
            held if held is not None and held.name == part else fast.get_part(self.client, part, u)
            for part, u in urls.items()
        ]
        body = {p.name: p.body for p in parts}
        self.hashes[ref.key] = history_hash(body["history"])
        self.pages[ref.key] = page_hash(body["page"])
        return RawObject(ref, tuple(parts))


@dataclass
class _Run(RunContext):
    """The shared run context (`fast.RunContext`) with Michigan's cursor."""

    state: State = field(default_factory=State)

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, MI, self.state.cursor())

    def commit(
        self, kind: RunKind, names: set[str], probed: dict[str, RawPart] | None = None
    ) -> set[str]:
        """Fetch, store, parse, and commit these bills. Returns the ones that failed."""
        if not names:
            return set()
        adapter = _Adapter(self.client, dict(probed or {}))
        refs = [ref_of(_name(n)) for n in sorted(names, key=_order)]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update(result.counts)
        self.errors.extend(result.errors)
        known = set(self.state.known)
        known.update(names)
        self.state.known = sorted(known, key=_order)
        failed = {e["ref"] for e in result.errors}
        for key in names:
            if key in failed or key not in adapter.hashes:
                self.state.history.pop(key, None)
                self.state.pages.pop(key, None)
                self.state.settle.pop(key, None)
            else:
                self.state.history[key] = adapter.hashes[key]
                self.hold_page(key, adapter.pages[key])
        return failed

    def hold_page(self, key: str, page: str | None) -> None:
        """Keep the page's hash of a bill the feed names, just read in full, and count its full
        reads down once the page stays the same."""
        state = self.state
        if page is None or key not in state.recent:
            state.pages.pop(key, None)
            state.settle.pop(key, None)
            return
        if state.pages.get(key) != page:
            state.settle[key] = SETTLE_READS
        elif state.settle.get(key, 0) > 1:
            state.settle[key] -= 1
        else:
            state.settle.pop(key, None)
        state.pages[key] = page

    def changed_pages(self, named: set[str]) -> tuple[set[str], dict[str, RawPart]]:
        """The feed's bills to read in full, and the pages read to find that out. A bill whose
        page is the one last read is left out: nothing about it changed."""
        state = self.state
        out: set[str] = set()
        probed: dict[str, RawPart] = {}
        for key in sorted(named, key=_order):
            held = state.pages.get(key)
            if held is None or key in state.settle or key in state.retry:
                out.add(key)
                continue
            self.counts["feed_probed"] += 1
            try:
                part = fast.get_part(self.client, "page", page_url(_name(key)))
            except Exception:  # the full read asks again, and reports the bill if it fails too
                out.add(key)
                continue
            if page_hash(part.body) == held:
                self.counts["feed_same"] += 1
                continue
            probed[key] = part
            out.add(key)
        return out, probed

    def note(self, names: set[str], failed: set[str], *, backfill: bool = False) -> None:
        for key in names - failed:
            self.state.retry.pop(key, None)
        for key in failed:
            entry = self.state.retry.get(key, {"backfill": backfill})
            self.state.retry[key] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}

    def listings(self) -> set[str]:
        """Every bill in the two introduced-bill listings (stored raw first)."""
        out: set[str] = set()
        for chamber in LISTING_CHAMBERS:
            part = fast.get_part(
                self.client, f"listing-{chamber}", listing_url(self.state.biennium, chamber)
            )
            self.sink(
                RawObject(RawRef(SOURCE, f"{self.state.biennium}/listing/{chamber}"), (part,))
            )
            out |= {
                n.object_name for n in parse_listing(part.body) if n.biennium == self.state.biennium
            }
        return out

    def poll(self) -> tuple[set[str], bool]:
        """The feed: the bills of a new build, and whether this poll found one."""
        part = fast.fetch_if_changed(self.client, "feed", FEED_URL, self.state.validators)
        if part is None:
            self.counts["feed_unchanged"] += 1
            return set(), False
        self.sink(RawObject(RawRef(SOURCE, f"feed/{self.now:%Y%m%dT%H%M%S}"), (part,)))
        feed = parse_feed(part.body)
        self.counts["feed_items"] += len(feed.items)
        self.counts["feed_skipped"] += feed.skipped
        if feed.built == self.state.built:
            return set(), False
        self.state.built = feed.built
        return {n.object_name for n in feed.items if n.biennium == self.state.biennium}, True

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            self.poll()  # the feed as it stands: the first live run reads only later builds
            names = self.listings()
            state.backfill = {"names": sorted(names, key=_order), "done": 0}
            self.save()
        todo = [str(n) for n in state.backfill["names"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = set(todo[done : done + BACKFILL_CHUNK])
            self.note(chunk, self.commit("backfill", chunk), backfill=True)
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.backfill = None
        state.swept_on = self.today.isoformat()

    # --- live --------------------------------------------------------------------------------

    def live(self) -> None:
        state = self.state
        if (
            self.session
            and state.checked_at is not None
            and self.now - datetime.fromisoformat(state.checked_at) > GAP
        ):
            state.sweep_pending = True
            self.counts["feed_gap"] += 1
        named, _ = self.poll()
        for key in named:
            state.recent[key] = self.today.isoformat()
        wanted, probed = self.changed_pages(named)
        daily = state.swept_on != self.today.isoformat()
        if state.sweep_pending or daily:
            self.enqueue(full=daily)
        # A bill that failed is never left to its page, so `wanted` holds every one the feed names.
        retry = self.retry_turn(set(state.retry) - wanted)
        silent = {k for k in retry if state.retry[k].get("backfill")}
        self.counts["bills"] = len(wanted | retry)
        failed = self.commit("live", wanted | (retry - silent), probed)
        failed |= self.commit("backfill", silent)
        self.note(wanted | retry, failed)
        state.queue = [k for k in state.queue if k not in wanted | retry]
        self.work_queue()
        cutoff = (self.today - timedelta(days=SWEEP_DAYS)).isoformat()
        state.recent = {k: v for k, v in state.recent.items() if v >= cutoff}
        state.pages = {k: v for k, v in state.pages.items() if k in state.recent}
        state.settle = {k: v for k, v in state.settle.items() if k in state.pages}

    def retry_turn(self, failed: set[str]) -> set[str]:
        """At most RETRY_PER_RUN failed bills, taking up after the last one retried."""
        ordered = sorted(failed, key=_order)
        after = self.state.retry_after
        if after is not None and BillName.parse(after) is not None:
            later = [k for k in ordered if _order(k) > _order(after)]
            ordered = later + [k for k in ordered if k not in set(later)]
        turn = ordered[:RETRY_PER_RUN]
        self.state.retry_after = turn[-1] if len(turn) < len(ordered) else None
        self.counts["retry_deferred"] = len(ordered) - len(turn)
        return set(turn)

    def enqueue(self, *, full: bool) -> None:
        """Add the sweep's bills to the queue. The daily sweep marks the whole queue to be read
        in full; a gap marks nothing, except on the Legislature's last day while marks wait."""
        state = self.state
        since = self.today - timedelta(days=SWEEP_DAYS)
        listed = self.listings()
        new = listed - set(state.known)
        recent = {k for k, v in state.recent.items() if v >= since.isoformat()}
        active = self.active(since)
        swept = new | recent | active
        self.counts["sweep_new"] = len(new)
        self.counts["sweep_bills"] = len(swept)
        queued = set(state.queue)
        state.queue += sorted(new - queued, key=_order) + sorted(swept - new - queued, key=_order)
        if full or (state.full and last_day(self.today)):
            state.full = list(state.queue)
        if full:
            state.swept_on = self.today.isoformat()
        state.sweep_pending = False

    def work_queue(self) -> None:
        """Read the sweep queue up to the day's budget; the rest waits for the next run.

        A bill the daily sweep did not mark is read history first: a history the runner has
        committed before, unchanged to the byte, means the bill needs nothing more, as a 304
        would. Any other bill is read in full, reusing the history just read."""
        state = self.state
        full = set(state.full)
        budget = LAST_DAY_BUDGET if last_day(self.today) else SWEEP_BUDGET
        start = self.client.requests
        pending: set[str] = set()
        probed: dict[str, RawPart] = {}

        def cost() -> int:
            spent = self.client.requests - start
            return spent + sum(FULL_CALLS - (k in probed) for k in pending)

        def flush() -> None:
            self.counts["sweep_read"] += len(pending)
            failed = self.commit("live", pending, probed)
            self.note(pending, failed)
            pending.clear()
            probed.clear()
            left = set(state.queue)
            state.full = [k for k in state.full if k in left]

        while state.queue and cost() + FULL_CALLS <= budget:
            key = state.queue.pop(0)
            if BillName.parse(key) is None:
                continue
            held = state.history.get(key)
            if key not in full and held is not None:
                self.counts["sweep_probed"] += 1
                try:
                    part = fast.get_part(
                        self.client, "history", service_url(OPS["history"], _name(key))
                    )
                except Exception as e:  # one bad bill must not stop the run
                    self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                    self.note({key}, {key})
                    continue
                if history_hash(part.body) == held:
                    self.counts["sweep_unchanged"] += 1
                    continue
                probed[key] = part
            pending.add(key)
            if len(pending) >= SWEEP_CHUNK:
                flush()
                self.save()
        flush()
        self.counts["sweep_left"] = len(state.queue)

    def active(self, since: date) -> set[str]:
        """This biennium's bills with an action on or after `since`, from any source."""
        cur = self.conn.cursor()
        cur.execute(
            "select s.source_key from core.bill_source_ids s"
            " join core.bills b on b.id = s.bill_id join core.sessions x on x.id = b.session_id"
            " where s.source = %s and b.jurisdiction_id = %s and x.identifier = %s"
            " and b.removed_at is null and b.last_action_on >= %s",
            (SOURCE, MI, self.state.biennium, since),
        )
        rows = {str(r[0]) for r in cur.fetchall()}
        self.conn.commit()
        return rows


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
    reads only bills (the K-111 tests) leaves it off, so its recorded routes are unchanged."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, MI).value
    state = State.load(cursor)
    biennium = biennium_of(today.year)
    ensure_mi(conn, biennium)
    session = fast.in_session(conn, MI, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None or bool(state.queue),
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("mi-legislature"),
    ):
        return None
    if not cursor:
        state.biennium = biennium
    elif state.backfill is None and state.biennium != biennium:
        # A new Legislature: its bills are new, so it starts live. Bills of the old one that
        # still fail keep their keys and are retried.
        state.biennium = biennium
        state.known = []
        state.recent = {}
        state.queue = []
        state.full = []
        state.history = {}
        state.pages = {}
        state.settle = {}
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
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        ctx.save()
        ctx.counts["retry"] = len(state.retry)
        if with_hearings:
            # Committee meetings are a budgeted extra step of this run (K-511, decision 0561).
            hearings.step(ctx, live=kind == "live")

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=MI,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class FeedProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of
    `billupdate.xml`, the feed the live run reads first, with its validators kept in memory.

    The feed is rebuilt every five minutes in session, which moves `lastBuildDate` even when no
    bill changed, so the probe compares the items (each bill's object name and its text), not
    the bytes: a rebuild with the same items is not a change. A build that names a bill is."""

    def __init__(self) -> None:
        self.validators: dict[str, dict[str, str]] = {}
        self.items: dict[str, str] | None = None

    def __call__(self, client: Any) -> bool:
        part = fast.fetch_if_changed(client, "feed", FEED_URL, self.validators)
        if part is None:
            return False
        found = {name.object_name: text for name, text in parse_feed(part.body).items.items()}
        before = self.items
        self.items = found
        return before is not None and before != found


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.mi_legislature.live",
        run=lambda conn, client, store: run_live(conn, client, store, with_hearings=True),
        probe=FeedProbe(),
        jurisdiction_id=MI,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
