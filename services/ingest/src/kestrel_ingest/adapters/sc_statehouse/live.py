"""The South Carolina fast adapter's live runner (K-133, decisions 0149, 0150, 0151 and 0170).

    python -m kestrel_ingest.adapters.sc_statehouse.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab, commented out until the
owner turns it on). Each start does one of:

* **Backfill.** With no cursor, the run reads the session's status activity reports one month
  at a time, from the November before the session's first January to today, and writes every
  measure they name as a backfill run: no events, no deliveries (rule 5). Every report carries
  each measure's whole history, so the month a measure first appears in is enough. The cursor
  is saved after every few bills and after every month, so a stopped backfill resumes.
* **Live run** (events fire) while a dated `core.sessions` row of South Carolina covers today;
  out of session, once a day (`fast.is_due`).

A live run reads the House and Senate measures' status activity reports from yesterday (or the
last day read, if earlier) to today: two requests. A report whose bytes match the last one read
for the same range is not stored again; it is already stored, so it is read in place. A measure
is committed when its parsed entry (title, sponsors, actions) differs from the one the cursor
last committed. A committed measure costs one more request, its bill page, for the summary and
the version list (K-272, decision 0350):

* **Rechecks.** A new version is often printed after the action that made it, so each measure a
  live run commits has its bill page read once more on the first run an hour or more later. The
  cursor keeps each recent measure's page SHA-256, so a page with the same bytes is not stored,
  parsed or committed: one request, no writes (rule 4).
* **A small sweep.** Up to `SWEEP_PER_RUN` measures with an action in the last `SWEEP_DAYS`
  have their page read each run, the least recently read first, each at most once in
  `SWEEP_AFTER`. A version printed after the recheck is caught within about a day.
* **Retries.** A measure that failed is retried by later runs, up to `RETRY_PER_RUN` a run and
  `MAX_ATTEMPTS` runs. A retry the live window no longer lists is read from a one-day report of
  its latest action's day, so a failure never widens the window.

Every payload is stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every
measure goes through the shared committer (`pipeline.runner.run_refs`). Open States keeps
running for South Carolina as the backstop and still writes its roll calls; this adapter is the
state's primary source (decision 0014).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.sc_statehouse import hearings, parse
from kestrel_ingest.adapters.sc_statehouse.parse import SC, SOURCE, TZ, ReportBill
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK = timedelta(days=1)  # each live run re-reads yesterday: a late entry keeps its date
RECHECK = timedelta(hours=1)  # a live-committed bill's page is read once more after this long
BACKFILL_CHUNK = 25  # bills between saved backfill progress
MAX_ATTEMPTS = 6  # live runs a failing bill is retried before it is reported and dropped
RETRY_PER_RUN = 10  # failed bills one live run retries
SWEEP_PER_RUN = 4  # bill pages one live run reads beyond the changed ones and the rechecks
SWEEP_DAYS = timedelta(days=14)  # a bill with an action this recent is swept and remembered
SWEEP_AFTER = timedelta(hours=20)  # a swept bill's page is read again after this long
LETTERS = ("H", "S")


def convenes(year: int) -> date:
    """The General Assembly convenes on the second Tuesday in January (S.C. Const. art. III,
    sec. 9): January 14, 2025 for the 126th."""
    first = date(year, 1, 1)
    first_tuesday = first + timedelta(days=(1 - first.weekday()) % 7)
    return first_tuesday + timedelta(days=7)


def ensure_sc(conn: Any, year: int) -> None:
    """South Carolina, its chambers, and the biennium starting in `year`, written only where no
    row exists yet (the Open States loader's own rows win). The biennium has no end date here:
    a later sine die return is common, and the Open States row carries the end."""
    ensure_state(conn, "sc")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'biennium', true, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (
            SC,
            parse.session_identifier(year),
            f"{parse.session_identifier(year)} Regular Session",
            convenes(year),
        ),
    )
    conn.commit()


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('sc-statehouse', South Carolina), as JSON:

    * `year`: the biennium's first year (2025), and `through`: the last day the reports read to.
    * `bills`: per measure ('H3021'), the digest of the report entry last committed.
    * `reports`: per chamber letter, the URL and SHA-256 of the last report read.
    * `recheck`: per measure, when a live run committed it, until its page is read again.
    * `active`: per measure with an action in the last `SWEEP_DAYS`, the SHA-256 of its page as
      last read (`page`), the day of its latest action (`on`), and when its page was last read
      (`read`). Kept small: an older measure is dropped once it is due for nothing.
    * `retry`: per measure, the runs that failed it, the day of its latest action, and whether
      it failed in the backfill.
    * `backfill`: the next month to read, until the first run finishes.
    * `checked_at`: the last finished run.
    """

    year: int = 0
    through: str | None = None
    bills: dict[str, str] = field(default_factory=dict)
    reports: dict[str, list[str]] = field(default_factory=dict)
    recheck: dict[str, str] = field(default_factory=dict)
    active: dict[str, dict[str, str]] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            year=int(value.get("year") or 0),
            through=value.get("through"),
            bills={str(k): str(v) for k, v in (value.get("bills") or {}).items()},
            reports={str(k): list(v) for k, v in (value.get("reports") or {}).items()},
            recheck={str(k): str(v) for k, v in (value.get("recheck") or {}).items()},
            active={str(k): dict(v) for k, v in (value.get("active") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "year": self.year,
            "through": self.through,
            "bills": self.bills,
            "reports": self.reports,
            "recheck": self.recheck,
            "active": self.active,
            "retry": self.retry,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


# --- the adapter ---------------------------------------------------------------------------------


class SouthCarolinaAdapter:
    """One measure per ref: its bill page, read with its entry from a report already stored
    (kept in `entries`, out of the raw object, because it was not fetched again). A page the run
    already read to compare its SHA-256 (`pages`) is used as fetched, not requested again.
    `read` keeps the SHA-256 of each page the commit used."""

    name = SOURCE
    jurisdictions = [SC]

    def __init__(
        self,
        client: Fetcher,
        year: int,
        entries: dict[str, ReportBill],
        pages: dict[str, RawPart] | None = None,
    ) -> None:
        self.client = client
        self.year = year
        self.entries = entries
        self.pages = pages if pages is not None else {}
        self.read: dict[str, str] = {}
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:  # the live runner picks refs
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, code: str) -> RawRef:
        return RawRef(SOURCE, f"{parse.session_identifier(self.year)}/{code}", {"bill": code})

    def fetch(self, ref: RawRef) -> RawObject:
        code = ref.params["bill"]
        part = self.pages.pop(code, None)
        if part is None:
            part = fast.get_part(
                self.client, "page", parse.page_url(self.year, parse.bill_ref(code))
            )
        self.read[code] = _sha(part.body)
        return RawObject(ref, (part,))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        entry = self.entries[raw.ref.params["bill"]]
        return [parse.snapshot(self.year, entry, raw.part("page").body)]


# --- the run -------------------------------------------------------------------------------------


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _month_end(day: date) -> date:
    nxt = date(day.year + day.month // 12, day.month % 12 + 1, 1)
    return nxt - timedelta(days=1)


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    entries: dict[str, ReportBill] = field(default_factory=dict)
    pages: dict[str, RawPart] = field(default_factory=dict)  # read to compare, not yet stored
    days: set[tuple[str, str]] = field(default_factory=set)  # one-day reports read this run

    def _read(self, fetched: list[tuple[str, RawPart]]) -> list[ReportBill]:
        bills: list[ReportBill] = []
        for letter, part in fetched:
            found = parse.report(part.body, self.state.year)
            if any(b.bill.letter != letter for b in found):
                raise parse.ShapeChanged(f"the {letter} report lists another chamber's measure")
            bills.extend(found)
        for b in bills:
            self.entries[b.bill.code] = b
        return bills

    def reports(self, begin: date, end: date) -> list[ReportBill]:
        """Both chambers' reports for `begin` to `end`. A report is stored raw before it is
        read, unless both match the last ones read for the same range: those bytes are already
        stored (decision 0170), so they are read in place and nothing is written (rule 4)."""
        year = self.state.year
        fetched = []
        for letter in LETTERS:
            url = parse.report_url(year, letter, begin, end)
            fetched.append((letter, fast.get_part(self.client, f"report {letter}", url)))
        if all(self.state.reports.get(k) == [p.url, _sha(p.body)] for k, p in fetched):
            self.counts["reports_unchanged"] += len(fetched)
        else:
            parts = tuple(p for _, p in fetched)
            self.sink(RawObject(RawRef(SOURCE, f"{year}/report/{begin}/{end}", {}), parts))
        bills = self._read(fetched)
        for letter, part in fetched:
            self.state.reports[letter] = [part.url, _sha(part.body)]
        self.counts["report_bills"] += len(bills)
        return bills

    def entry(self, code: str, on: str | None) -> ReportBill | None:
        """A measure's report entry: from a report read this run, else from its chamber's
        one-day report for `on` (its latest action's day), stored raw before it is read. That
        report lists the measure with its whole history while `on` is still its latest action's
        day, or any day it acted on."""
        if code in self.entries or on is None:
            return self.entries.get(code)
        letter, day = parse.bill_ref(code).letter, date.fromisoformat(on)
        if (letter, on) not in self.days:
            self.days.add((letter, on))
            year = self.state.year
            part = fast.get_part(
                self.client, f"report {letter}", parse.report_url(year, letter, day, day)
            )
            self.sink(RawObject(RawRef(SOURCE, f"{year}/report/{on}/{on}/{letter}", {}), (part,)))
            self.counts["day_reports"] += 1
            self._read([(letter, part)])
        return self.entries.get(code)

    def remember(self, code: str, page: str | None) -> None:
        """Keep a measure's page SHA-256 while its latest action is recent (the sweep's set)."""
        entry = self.entries.get(code)
        on = entry.actions[-1].acted_on if entry and entry.actions else None
        if on is None or on < self.today - SWEEP_DAYS:
            self.state.active.pop(code, None)
            return
        self.state.active[code] = {
            "page": page or "",
            "on": on.isoformat(),
            "read": self.now.isoformat(),
        }

    def commit(self, kind: RunKind, codes: Iterable[str]) -> set[str]:
        """Fetch each bill page (unless already read), store it, and commit the bills. Returns
        the bills that failed; the others' digests and page SHA-256s are remembered."""
        adapter = SouthCarolinaAdapter(self.client, self.state.year, self.entries, self.pages)
        refs = [adapter.ref(c) for c in sorted(codes, key=parse.bill_ref)]
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.errors.extend(result.errors)
        failed = {e["ref"].split("/", 1)[1] for e in result.errors}
        for ref in refs:
            code = ref.params["bill"]
            self.pages.pop(code, None)
            if code not in failed:
                self.state.bills[code] = self.entries[code].digest()
                self.remember(code, adapter.read.get(code))
        return failed

    def page_changed(self, code: str) -> bool:
        """Read a measure's bill page and compare it with the SHA-256 last read. The same bytes
        are not stored or parsed (rule 4); changed bytes are kept for the commit."""
        part = fast.get_part(
            self.client, "page", parse.page_url(self.state.year, parse.bill_ref(code))
        )
        known = self.state.active.get(code)
        if known is not None and known.get("page") == _sha(part.body):
            known["read"] = self.now.isoformat()
            self.counts["pages_unchanged"] += 1
            return False
        self.pages[code] = part
        return True

    # --- backfill ----------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            state.backfill = {"month": date(state.year - 1, 11, 1).isoformat()}
            save_cursor(self.conn, SOURCE, SC, state.cursor())
        month = date.fromisoformat(state.backfill["month"])
        while month <= self.today:
            end = min(_month_end(month), self.today)
            bills = self.reports(month, end)
            todo = [b.bill.code for b in bills if state.bills.get(b.bill.code) != b.digest()]
            self.counts["bills"] += len(todo)
            for i in range(0, len(todo), BACKFILL_CHUNK):
                for code in self.commit("backfill", todo[i : i + BACKFILL_CHUNK]):
                    state.retry[code] = {
                        "attempts": 1,
                        "backfill": True,
                        "on": self.entries[code].actions[-1].acted_on.isoformat()
                        if self.entries[code].actions
                        else end.isoformat(),
                    }
                save_cursor(self.conn, SOURCE, SC, state.cursor())
            month = end + timedelta(days=1)
            state.backfill = {"month": month.isoformat()}
            save_cursor(self.conn, SOURCE, SC, state.cursor())
        state.backfill = None
        state.through = self.today.isoformat()

    # --- live --------------------------------------------------------------------------------

    def window(self) -> date:
        begin = self.today - LOOKBACK
        if self.state.through is not None:
            begin = min(begin, date.fromisoformat(self.state.through))
        return begin

    def due_rechecks(self) -> set[str]:
        return {
            c
            for c, at in self.state.recheck.items()
            if self.now - datetime.fromisoformat(at) >= RECHECK
        }

    def due_retries(self, listed: set[str]) -> list[str]:
        """Up to `RETRY_PER_RUN` failed bills, those the window lists first (they cost no extra
        report), then the fewest attempts first."""
        order = sorted(
            self.state.retry,
            key=lambda c: (c not in listed, int(self.state.retry[c].get("attempts", 0)), c),
        )
        return order[:RETRY_PER_RUN]

    def sweep(self, taken: set[str]) -> list[str]:
        """Up to `SWEEP_PER_RUN` recent measures whose page was read longest ago, each at most
        once in `SWEEP_AFTER`."""
        cutoff = (self.today - SWEEP_DAYS).isoformat()
        due = [
            (rec.get("read") or "", code)
            for code, rec in self.state.active.items()
            if code not in taken
            and rec.get("on", "") >= cutoff
            and (
                not rec.get("read") or self.now - datetime.fromisoformat(rec["read"]) >= SWEEP_AFTER
            )
        ]
        return [code for _, code in sorted(due)[:SWEEP_PER_RUN]]

    def prune(self) -> None:
        """Drop the measures whose latest action is older than `SWEEP_DAYS` and that wait for
        nothing, so the cursor stays small."""
        cutoff = (self.today - SWEEP_DAYS).isoformat()
        keep = set(self.state.recheck) | set(self.state.retry)
        for code in [c for c, r in self.state.active.items() if r.get("on", "") < cutoff]:
            if code not in keep:
                del self.state.active[code]

    def run_live(self) -> None:
        state = self.state
        bills = self.reports(self.window(), self.today)
        state.through = self.today.isoformat()
        listed = {b.bill.code for b in bills}
        changed = {b.bill.code for b in bills if state.bills.get(b.bill.code) != b.digest()}
        failed: set[str] = set()

        # Failed bills, capped: one over the cap waits, even when the window lists it. One the
        # window no longer lists is read from its day's report.
        picked = self.due_retries(listed)
        changed -= set(state.retry) - set(picked)
        pending = set()
        for code in picked:
            try:
                found = self.entry(code, state.retry[code].get("on"))
            except Exception as e:  # a bad day report fails its bills, not the run
                self.conn.rollback()
                self.errors.append({"ref": code, "error": f"{type(e).__name__}: {e}"})
                found = None
            if found is None:
                failed.add(code)
            else:
                pending.add(code)
        # A bill the backfill failed is still written silently: its history was never announced
        # and must not be announced now (rule 5).
        silent = {c for c in pending if state.retry[c].get("backfill")}
        live = (changed | pending) - silent

        # Rechecks and the sweep: a page whose bytes did not change costs one request.
        due = self.due_rechecks()
        recheck = sorted(due - live - silent, key=parse.bill_ref)
        swept = self.sweep(live | silent | set(recheck))
        moved: set[str] = set()
        for code in [*recheck, *swept]:
            try:
                if self.page_changed(code):
                    on = (state.active.get(code) or {}).get("on")
                    if self.entry(code, on) is not None:
                        moved.add(code)
            except Exception as e:  # retried by the next runs, under the cap
                self.conn.rollback()
                self.errors.append({"ref": code, "error": f"{type(e).__name__}: {e}"})
                failed.add(code)
        self.counts["bills_changed"] = len(changed)
        self.counts["rechecks"] = len(recheck)
        self.counts["swept"] = len(swept)
        self.counts["retries"] = len(picked)
        self.counts["bills"] = len(live | silent | moved)

        failed |= self.commit("live", live | moved)
        failed |= self.commit("backfill", silent)
        for code in due:
            state.recheck.pop(code, None)
        for code in live - failed:
            state.recheck[code] = self.now.isoformat()
        for code in (live | silent | moved) - failed:
            state.retry.pop(code, None)
        for code in sorted(failed):
            entry = state.retry.get(code, {})
            attempts = int(entry.get("attempts", 0)) + 1
            if attempts >= MAX_ATTEMPTS:
                # Reported and dropped. Its entry is remembered and it leaves the sweep, so it
                # is not fetched again until the entry changes (a new action).
                state.retry.pop(code, None)
                state.active.pop(code, None)
                if code in self.entries:
                    state.bills[code] = self.entries[code].digest()
                self.errors.append({"ref": code, "error": f"gave up after {attempts} runs"})
                continue
            if code in self.entries and self.entries[code].actions:
                entry["on"] = self.entries[code].actions[-1].acted_on.isoformat()
            elif "on" not in entry and code in state.active:
                entry["on"] = state.active[code]["on"]
            state.retry[code] = {**entry, "attempts": attempts}
        self.prune()


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, SC).value
    state = State.load(cursor)
    year = parse.session_year(today)
    if not cursor:
        state.year = year
    elif state.backfill is None and state.year != year:
        # A new biennium: its measures are new, so it starts live from the last day read.
        # Measures of the old one that still fail are dropped.
        state.year = year
        state.bills = {}
        state.reports = {}
        state.recheck = {}
        state.active = {}
        state.retry = {}
    ensure_sc(conn, state.year)
    session = fast.in_session(conn, SC, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("sc-statehouse"),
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
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, SC, state.cursor())
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=SC,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


# K-762 (decision 0726): no poll probe. The first request a live run makes is the same
# `statusact.php` status activity report the run reads (both chambers), and it is one to two
# megabytes of HTML with no ETag or Last-Modified, so a 15-second probe would download it again
# every time. The runner stays on cron; its own 5-minute start is the cheap check.


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.sc_statehouse.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store)
        ),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
