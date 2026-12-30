"""The Ohio fast adapter's live runner (K-114 and K-283, decisions 0149, 0151, 0231 and 0361).

    python -m kestrel_ingest.adapters.oh_solar.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). The source is the Ohio
General Assembly's keyless SOLAR API (`search-prod.lis.state.oh.us/api/v2/`). Each start does
one of:

* **Backfill.** With no cursor, the run reads the legislation list and fetches every bill of the
  current general assembly (versions, actions, meetings, and the documents page for the fiscal
  notes, K-478: four requests each) as a backfill run:
  no events (AGENTS.md rule 5). Progress is saved every few bills, so a stopped backfill
  resumes.
* **Live run** (kind 'live', so events fire), while a dated `core.sessions` row of Ohio covers
  today. Out of session it runs at the idle pace (`registry.idle_every`, 5 minutes, decision
  0477); the other starts print "not due".

A live run, in order:

1. **Daily** (first run of the day): the general assembly list and `/legislators/`, whose member
   ids name the `yeas` and `nays` of each vote.
2. **The legislation list**, at most every 5 minutes (about 6 MB, 460 KB gzipped, with no
   conditional GET). A bill that is new, or whose row's `revno` moved, is fetched in full.
3. **Today's calendars and agendas** (`fast.agenda`): both chambers' calendar lists, the PDF of
   each calendar dated today when its `revno` is new, and both chambers' pending committee
   meetings, whose `agenda_summary` names each agenda's bills. Each bill on them has its
   `/actions/` read about every 4 minutes: half of them a run, the longest unread first, and
   always each one last read `DAY_EVERY` (3.5 minutes) ago or more, at most `DAY_CAP` a run.
4. **Retries**: at most `RETRY_PER_RUN` failed bills, in turn, each fetched in full.
5. **The sweep** (decision 0361): the `/actions/` of the other bills that are due. A bill whose
   newest action is under `HOT_DAYS` (30) days old, or not known yet, is due every `HOT_EVERY`
   (40 minutes); an idle one every `COLD_EVERY` (20 hours). At most `HOT_CAP` and `COLD_CAP` of
   them a run, the longest unread first, and none once the run is `BUDGET` (100 seconds) old.

**Between sessions** (K-419, decision 0477) an idle start is the cheap check alone: the
legislation list and the day's four calendar and meeting lists (5 requests), the agenda and
calendar bills they name, and the bills whose `revno` moved. Steps 4 and 5, the retries and the
sweep, run on the day's first start only (`swept_on`), with step 1. A list whose bytes are the
ones last stored from its URL (`feeds`) is not stored again, so an idle start that finds nothing
writes only the run log (rule 4). In session nothing changes.

A bill whose actions payload differs from the one last committed is fetched in full (its
versions and meetings; the actions just read are reused). An actions payload equal to the last
committed one is stored nowhere, as with a 304 (rule 4, decision 0342). Every other payload is
stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every bill goes through
the shared committer (`pipeline.runner.run_refs`).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import math
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.oh_solar import endpoints
from kestrel_ingest.adapters.oh_solar.fiscal import documents_url
from kestrel_ingest.adapters.oh_solar.parse import (
    CHAMBERS,
    OH,
    SOURCE,
    TZ,
    adopted_resolutions,
    agenda_meetings,
    calendar_docs,
    calendar_numbers,
    ga_dates,
    ga_of,
    last_action_on,
    listing_revnos,
    load_json,
    member_names,
    parse_bill,
    session_identifier,
    session_name,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.agenda import DayBills
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

JITTER = timedelta(seconds=30)  # cron starts are not exactly 2 minutes apart
LIST_EVERY = timedelta(minutes=5) - JITTER
BUDGET = 100.0  # seconds; sweep reads start only before this
BACKFILL_CHUNK = 25  # bills between saved backfill progress
# Decision 0361: how often each bill's actions are read, and how many a run.
DAY_EVERY = timedelta(minutes=4) - JITTER  # bills on today's calendars and agendas
DAY_CAP = 100
HOT_DAYS = 30  # a bill whose newest action is younger than this is active
HOT_EVERY = timedelta(minutes=40)  # spec section 5: 45 minutes for other actions
HOT_CAP = 40
COLD_EVERY = timedelta(hours=20)  # an idle bill: within a day
COLD_CAP = 20
RETRY_PER_RUN = 10


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:16]


def _minute(now: datetime) -> int:
    """Minutes since the epoch: the cursor's read times, compact."""
    return int(now.timestamp()) // 60


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('oh-solar', Ohio), as JSON:

    * `ga` ('general_assembly_136') and its `ga_start` and `ga_end` dates.
    * `revnos`: per bill number ('sb120'), the legislation list row's `revno` last committed.
    * `shas`: per bill number, a digest of the actions payload last committed.
    * `list_at`: when the legislation list was last read.
    * `finished`: adopted simple resolutions, which the sweep skips.
    * `day`: today's calendars and agendas and the bills they name (`fast.agenda.DayBills`).
    * `read_at`: per bill number, when a live run last read its actions (minutes since the epoch).
    * `last`: per bill number, the Eastern date of its newest action ('2026-11-18').
    * `retry`: per bill number, the runs that failed it, whether it failed in the backfill, and
      the list `revno` that queued it (committed with the bill when its retry succeeds).
    * `retry_after`: the last failed bill retried, so retries take turns.
    * `members`: member id -> name, from `/legislators/`.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at` (last finished run) and `daily_on` (last daily refresh).
    * `feeds`: per list URL, a digest of the bytes last stored from it (K-419).
    * `swept_on`: the Eastern day of the last out-of-session retries and sweep (K-419).
    """

    ga: str = ""
    ga_start: str | None = None
    ga_end: str | None = None
    revnos: dict[str, int] = field(default_factory=dict)
    shas: dict[str, str] = field(default_factory=dict)
    list_at: str | None = None
    finished: list[str] = field(default_factory=list)
    day: dict[str, Any] | None = None
    read_at: dict[str, int] = field(default_factory=dict)
    last: dict[str, str] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    retry_after: str = ""
    members: dict[str, str] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    daily_on: str | None = None
    feeds: dict[str, str] = field(default_factory=dict)
    swept_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            ga=str(value.get("ga", "")),
            ga_start=value.get("ga_start"),
            ga_end=value.get("ga_end"),
            revnos={str(k): int(v) for k, v in (value.get("revnos") or {}).items()},
            shas={str(k): str(v) for k, v in (value.get("shas") or {}).items()},
            list_at=value.get("list_at"),
            finished=[str(n) for n in value.get("finished") or []],
            day=value.get("day"),
            read_at={str(k): int(v) for k, v in (value.get("read_at") or {}).items()},
            last={str(k): str(v) for k, v in (value.get("last") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            retry_after=str(value.get("retry_after", "")),
            members={str(k): str(v) for k, v in (value.get("members") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            daily_on=value.get("daily_on"),
            feeds={str(k): str(v) for k, v in (value.get("feeds") or {}).items()},
            swept_on=value.get("swept_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "ga": self.ga,
            "ga_start": self.ga_start,
            "ga_end": self.ga_end,
            "revnos": self.revnos,
            "shas": self.shas,
            "list_at": self.list_at,
            "finished": self.finished,
            "day": self.day,
            "read_at": self.read_at,
            "last": self.last,
            "retry": self.retry,
            "retry_after": self.retry_after,
            "members": self.members,
            "checked_at": self.checked_at,
            "daily_on": self.daily_on,
            "feeds": self.feeds,
            "swept_on": self.swept_on,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def bill_order(number: str) -> tuple[str, int]:
    """'hb10' sorts after 'hb9'."""
    i = len(number.rstrip("0123456789"))
    return number[:i], int(number[i:] or 0)


def ensure_oh(conn: Any, ga: str, start: date | None, end: date | None) -> None:
    """Ohio, its two chambers (the shared seed), and the general assembly as one numbering
    session with the Open States identifier ('136'), dated from the SOLAR list."""
    ensure_state(conn, "oh")
    identifier = session_identifier(ga)
    name = session_name(ga, start, end) if start and end else f"{identifier}th General Assembly"
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (OH, identifier, name, start, end),
    )
    conn.commit()


# --- the adapter run_refs drives -----------------------------------------------------------------


class SolarAdapter:
    """Fetches and parses one bill per ref ('general_assembly_136/sb120'). An actions part
    already read this run (by the calendar poll or the sweep) is reused, not fetched again."""

    name = SOURCE
    jurisdictions = [OH]

    def __init__(
        self, client: Any, ga: str, members: dict[str, str], today: date, ga_end: date | None
    ) -> None:
        self.client = client
        self.ga = ga
        self.members = members
        self.today = today
        self.ga_end = ga_end
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.read_actions: dict[str, RawPart] = {}
        self.shas: dict[str, str] = {}  # per bill number, the actions digest of its last parse
        self.lasts: dict[str, str] = {}  # per bill number, its newest action's date

    def ref(self, number: str) -> RawRef:
        return RawRef(SOURCE, f"{self.ga}/{number}", {"number": number})

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        number = str(ref.params["number"])
        actions = self.read_actions.pop(number, None) or fast.get_part(
            self.client, "actions", endpoints.actions(self.ga, number)
        )
        parts = (
            fast.get_part(self.client, "versions", endpoints.versions(self.ga, number)),
            actions,
            fast.get_part(self.client, "meetings", endpoints.meetings(self.ga, number)),
            # The documents page, for the LSC's fiscal notes (K-478, decision 0530).
            fast.get_part(self.client, "documents", documents_url(self.ga, number)),
        )
        return RawObject(ref, parts)

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        snap = parse_bill(
            raw, ga=self.ga, names=self.members, today=self.today, session_end=self.ga_end
        )
        number = str(raw.ref.params["number"])
        self.shas[number] = _sha(raw.part("actions").body)
        if snap.actions:
            self.lasts[number] = max(a.acted_on for a in snap.actions).isoformat()
        return [snap]


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    budget: float = BUDGET
    unread: set[str] = field(default_factory=set)  # bills whose actions read failed this run

    def get(self, name: str, url: str, **kw: Any) -> RawPart:
        return fast.part_of(name, self._ok(url, self.client.get(url, **kw)))

    @staticmethod
    def _ok(url: str, resp: Any) -> Any:
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        return resp

    def keep(self, key: str, *parts: RawPart) -> None:
        """Store payloads raw (rule 3) under a key of their own."""
        self.sink(RawObject(RawRef(SOURCE, f"{self.state.ga}/{key}", {}), parts))

    def keep_list(self, key: str, *parts: RawPart) -> None:
        """A list, stored raw (rule 3), except between sessions when every part's bytes are the
        ones last stored from its URL: those are in the raw store already, as a 304 would say
        (rule 4, K-419). In session it is stored every time, as before."""
        feeds = self.state.feeds
        if not self.session and all(feeds.get(p.url) == _sha(p.body) for p in parts):
            self.counts["lists_unchanged"] += len(parts)
        else:
            self.keep(key, *parts)
        feeds.update({p.url: _sha(p.body) for p in parts})

    def adapter(self) -> SolarAdapter:
        end = date.fromisoformat(self.state.ga_end) if self.state.ga_end else None
        return SolarAdapter(self.client, self.state.ga, self.state.members, self.today, end)

    def over_budget(self) -> bool:
        return self.clock() - self.started >= self.budget

    def commit(self, adapter: SolarAdapter, kind: RunKind, numbers: Iterable[str]) -> set[str]:
        """Fetch, store, parse, and commit these bills. Returns the numbers that failed; the
        others' actions digests move into the cursor."""
        todo = sorted(set(numbers), key=bill_order)
        if not todo:
            return set()
        refs = [adapter.ref(n) for n in todo]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.errors.extend(result.errors)
        failed = {e["ref"].rsplit("/", 1)[-1] for e in result.errors}
        for n in todo:
            if n in failed:
                continue
            if n in adapter.shas:
                self.state.shas[n] = adapter.shas.pop(n)
            if n in adapter.lasts:
                self.state.last[n] = adapter.lasts.pop(n)
        return failed

    # --- steps -------------------------------------------------------------------------------

    def read_list(self) -> dict[str, int]:
        part = self.get("legislation", endpoints.legislation(self.state.ga), accept_gzip=True)
        self.keep_list("legislation", part)
        self.state.list_at = self.now.isoformat()
        self.state.finished = sorted(adopted_resolutions(part.body), key=bill_order)
        return listing_revnos(part.body)

    def daily(self, *, force: bool = False) -> None:
        state = self.state
        if state.daily_on == self.today.isoformat() and not force:
            return
        part = self.get("assemblies", endpoints.assemblies())
        self.keep("assemblies", part)
        listing = load_json(part.body)
        ga = ga_of(listing, self.today)
        if state.ga and ga != state.ga and state.backfill is None:
            # A new general assembly: its bills are new, so it starts live with nothing seen.
            state.revnos, state.shas, state.retry, state.day = {}, {}, {}, None
            state.read_at, state.last, state.retry_after = {}, {}, ""
        state.ga = ga
        start, end = ga_dates(listing, ga)
        state.ga_start, state.ga_end = start.isoformat(), end.isoformat()
        ensure_oh(self.conn, ga, start, end)
        members = self.get("legislators", endpoints.legislators(ga))
        self.keep("legislators", members)
        state.members = member_names(members.body)
        state.daily_on = self.today.isoformat()

    def day_bills(self) -> set[str]:
        """The bills on today's calendars and committee agendas (decision 0151)."""
        state = self.state
        day = DayBills(state.day, self.today)
        for chamber in CHAMBERS:
            cals = self.get(f"calendars-{chamber}", endpoints.calendars(state.ga, chamber))
            meetings = self.get(
                f"meetings-{chamber}",
                endpoints.committee_meetings(state.ga, chamber, self.today),
            )
            self.keep_list(f"day/{self.today}/{chamber}", cals, meetings)
            for path, revno in calendar_docs(cals.body, self.today):

                def read(path: str = path) -> list[str]:
                    pdf = self.get("calendar", endpoints.absolute(path))
                    self.keep(f"calendar/{path.rstrip('/').rsplit('/', 1)[-1]}", pdf)
                    return calendar_numbers(pdf.body)

                day.doc(f"calendar:{path}", revno, read)
            for meeting, revno, bills in agenda_meetings(meetings.body, self.today):
                day.doc(f"meeting:{meeting}", revno, _const(bills))
        self.errors.extend(day.errors)
        self.counts["day_docs_read"] += day.read
        state.day = day.value()
        return day.bills()

    def probe(self, adapter: SolarAdapter, number: str) -> bool | None:
        """Read one bill's actions. True when they differ from the last committed payload;
        None when the read failed (logged, and the bill is fetched in full next run)."""
        try:
            part = self.get("actions", endpoints.actions(self.state.ga, number))
            last = last_action_on(part.body)
        except Exception as e:
            self.errors.append({"ref": number, "error": f"{type(e).__name__}: {e}"})
            self.unread.add(number)
            return None
        self.counts["actions_read"] += 1
        self.state.read_at[number] = _minute(self.now)
        if last is not None:
            self.state.last[number] = last
        if _sha(part.body) == self.state.shas.get(number):
            # The payload last committed, to the byte: nothing to store or parse (rule 4,
            # decision 0342), as with a 304.
            self.counts["actions_unchanged"] += 1
            return False
        # Stored raw at once (rule 3), even when the bill's other parts fail later; the object
        # store keeps one copy per digest.
        self.keep(f"{number}/actions", part)
        adapter.read_actions[number] = part  # reused by the bill's fetch
        return True

    def due(self, numbers: Iterable[str], every: timedelta) -> list[str]:
        """The bills whose actions were last read `every` ago or more (or never), the longest
        unread first."""
        now, gap = _minute(self.now), int(every.total_seconds()) // 60
        read_at = self.state.read_at
        out = [n for n in numbers if n not in read_at or now - read_at[n] >= gap]
        return sorted(out, key=lambda n: (read_at.get(n, 0), bill_order(n)))

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            revnos = self.read_list()
            state.revnos = revnos
            state.backfill = {"numbers": sorted(revnos, key=bill_order), "done": 0}
            save_cursor(self.conn, SOURCE, OH, state.cursor())
        adapter = self.adapter()
        todo = [str(n) for n in state.backfill["numbers"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for n in self.commit(adapter, "backfill", chunk):
                state.retry[n] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, OH, state.cursor())
        state.backfill = None

    # --- live --------------------------------------------------------------------------------

    def live(self) -> None:
        state = self.state
        adapter = self.adapter()
        # Between sessions the retries and the sweep run once an Eastern day (K-419); the other
        # idle starts are the cheap check: the lists and what they name.
        sweeping = self.session or state.swept_on != self.today.isoformat()
        if not self.session and sweeping:
            state.swept_on = self.today.isoformat()
        if not sweeping:
            self.counts["sweep_not_due"] = 1
        full: set[str] = set()
        listed: dict[str, int] | None = None
        if state.list_at is None or self.now - datetime.fromisoformat(state.list_at) >= LIST_EVERY:
            listed = self.read_list()
            full = {n for n, r in listed.items() if state.revnos.get(n) != r}
            self.counts["bills_in_list"] = len(listed)
            self.counts["list_changed"] = len(full)

        try:
            on_day = self.day_bills()
        except Exception as e:  # a failed calendar list must not hold back the list's bills
            self.errors.append({"ref": "day", "error": f"{type(e).__name__}: {e}"})
            on_day = set()
        known = set(listed or state.revnos)
        on_day = {n for n in on_day if n in known} - full
        self.counts["bills_on_day"] = len(on_day)
        retries = self.retries(set(state.retry) - full) if sweeping else set()
        day = on_day - retries
        due = self.due(day, DAY_EVERY)
        # Half the day's bills a run, the longest unread first (at least every due one, at most
        # DAY_CAP), so each is read about every 4 minutes without every other run reading all.
        take = min(DAY_CAP, max(len(due), math.ceil(len(day) / 2)))
        picks = self.due(day, timedelta(0))[:take]
        self.counts["day_deferred"] = max(0, len(due) - take)
        for n in sorted(picks, key=bill_order):
            if self.probe(adapter, n):
                full.add(n)

        # A bill that failed in the backfill is still written quietly when it comes back, so its
        # history never alerts (rule 5).
        want = full | retries
        silent = {n for n in want if state.retry.get(n, {}).get("backfill")}
        failed = self.commit(adapter, "live", want - silent)
        failed |= self.commit(adapter, "backfill", silent)

        pool = known - want - on_day - set(state.retry) - set(state.finished)
        swept = self.sweep(adapter, pool) if sweeping else set()
        failed |= self.commit(adapter, "live", swept)
        failed |= self.unread

        for n in (want | swept) - failed:
            entry = state.retry.pop(n, {})
            if "revno" in entry:  # the list row that queued it, now committed
                state.revnos[n] = int(entry["revno"])
            state.read_at[n] = _minute(self.now)
        for n in failed:
            entry = state.retry.get(n, {})
            state.retry[n] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}
            if listed is not None and n in listed:
                state.retry[n]["revno"] = listed[n]
        if listed is not None:
            # A bill gone from the list is no longer polled. One that failed keeps its old
            # revno (or none), so the next list read fetches it again.
            revnos = {n: r for n, r in listed.items() if n not in failed}
            revnos.update({n: state.revnos[n] for n in failed if n in state.revnos})
            state.revnos = revnos
            state.read_at = {n: t for n, t in state.read_at.items() if n in listed}
            state.last = {n: d for n, d in state.last.items() if n in listed}
        self.counts["retry"] = len(state.retry)

    def retries(self, pending: set[str]) -> set[str]:
        """At most `RETRY_PER_RUN` failed bills, in bill order after the last one tried, so a
        burst of failures is retried over several short runs (decision 0342)."""
        order = sorted(pending, key=bill_order)
        if len(order) <= RETRY_PER_RUN:
            return set(order)
        mark = bill_order(self.state.retry_after) if self.state.retry_after else None
        start = next((i for i, n in enumerate(order) if mark and bill_order(n) > mark), 0)
        chosen = [order[(start + i) % len(order)] for i in range(RETRY_PER_RUN)]
        self.state.retry_after = chosen[-1]
        self.counts["retry_deferred"] = len(order) - RETRY_PER_RUN
        return set(chosen)

    def sweep(self, adapter: SolarAdapter, pool: set[str]) -> set[str]:
        """Read the actions of the pool's bills that are due (decision 0361): an active bill
        (newest action under `HOT_DAYS` old, or not known) every `HOT_EVERY`, an idle one every
        `COLD_EVERY`, at most `HOT_CAP` and `COLD_CAP` a run, and none past the run's budget.
        Returns the bills whose actions changed."""
        since = (self.today - timedelta(days=HOT_DAYS)).isoformat()
        hot = {n for n in pool if self.state.last.get(n, since) >= since}
        hot_due = self.due(hot, HOT_EVERY)
        cold_due = self.due(pool - hot, COLD_EVERY)
        self.counts["hot_bills"] = len(hot)
        self.counts["sweep_deferred"] = max(0, len(hot_due) - HOT_CAP) + max(
            0, len(cold_due) - COLD_CAP
        )
        changed: set[str] = set()
        for n in hot_due[:HOT_CAP] + cold_due[:COLD_CAP]:
            if self.over_budget():
                break
            self.counts["rotated"] += 1
            if self.probe(adapter, n):
                changed.add(n)
        return changed


def _const(bills: list[str]) -> Callable[[], list[str]]:
    return lambda: bills


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, OH, today)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, OH).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("oh-solar"),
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
            clock=clock,
            started=clock(),
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        ctx.daily(force=not state.ga)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, OH, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=OH,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


# K-762 (decision 0726): no poll probe. The legislation list is 6.2 MB raw (about 460 KB
# gzipped) with no validators and no page-size option, so a probe is the whole list every time;
# the small calendar list covers only calendars and agendas, not bill actions.
def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.oh_solar.live",
        run=lambda conn, client, store: run_live(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
