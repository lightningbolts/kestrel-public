"""The Wyoming fast adapter's live runner (K-137, spec sections 2 and 5, decision 0149).

    python -m kestrel_ingest.adapters.wy_wyoleg.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). It reads the Wyoming
Legislature's keyless OData API (`endpoints`) and is Wyoming's primary source; the Open States
runner stays as the backstop and only fills what this adapter lacks (decision 0014). Each start
does one of:

* **Backfill.** With no cursor, the run lists every bill of the tracked sessions and writes them
  as a backfill run: no events and no deliveries (AGENTS.md rule 5). Progress is saved every
  `BACKFILL_CHUNK` bills, so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live', so events fire), on every start while a dated
  Wyoming `core.sessions` row covers today; out of session once a day (`fast.is_due`).

The tracked sessions are Wyoming's `core.sessions` rows named by a year ('2026') from this year
or last year: the Governor acts on a bill for weeks after the session ends. The Open States
backstop creates each row with its dates. Special sessions stay with Open States.

A live run asks the change list (`endpoints.bill_list`) for each tracked year's bills whose
last action is dated within `LOOKBACK` of the previous poll. `lastActionDate` is a date with no
time, so the runner keeps a digest of each bill's last action line, date and status, and fetches
a bill (`endpoints.bill`, one request) only when that digest changed. A quiet poll costs one
request a year.

A roll call can post with no new action line (a failed veto override, in 2026), and the last
action line hides a second action entered in the same poll. So each run also re-reads `ROTATE`
bills: first those with a last action in the last `LOOKBACK` days, then the rest, the longest
unread first. A bill that fails stays in `retry` for the next run.

Every payload is stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every
bill goes through the shared committer (`pipeline.runner.run_refs`). When a payload's shape is
not the one `parse` knows, the run stops as failed with that error and saves no cursor.

A session that becomes tracked after the first run (a new year) is read in full by the live run
that first sees it, so its new bills alert. Bills the backstop already wrote are taken over
without a second alert (decision 0014).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.wy_wyoleg import endpoints, hearings
from kestrel_ingest.adapters.wy_wyoleg.parse import (
    SOURCE,
    TZ,
    WY,
    ListRow,
    ShapeChanged,
    check_list,
    parse_bill,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK = timedelta(days=3)  # the change list re-reads this far before the previous poll
ROTATE = 2  # bills re-read on each run whatever the change list says
RETRY_LIMIT = 10  # runs a failing bill is retried before the run reports it and drops it
BACKFILL_CHUNK = 25  # bills between saved backfill progress
_YEAR = re.compile(r"^\d{4}$")

Bill = tuple[int, str]  # (year, 'HB0002')


def bill_key(bill: Bill) -> str:
    return f"{bill[0]}/{bill[1]}"


def parse_key(key: str) -> Bill:
    year, number = key.split("/", 1)
    return int(year), number


def row_digest(row: ListRow) -> str:
    text = "\x1f".join((row.last_action_date, row.last_action, row.status))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class State:
    """The cursor (ingest.cursors), as one object."""

    # year -> bill number -> [digest of its list row, its last action date 'YYYY-MM-DD']
    lists: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    since: dict[str, str] = field(default_factory=dict)  # year -> local day of the last poll
    fetched: dict[str, str] = field(default_factory=dict)  # bill key -> last read (UTC ISO)
    retry: dict[str, int] = field(default_factory=dict)  # bill key -> failed runs
    # Bills whose backfill chunk failed: retried as a backfill, so their history stays silent.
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
            since=dict(value.get("since") or {}),
            fetched=dict(value.get("fetched") or {}),
            retry={k: int(v) for k, v in (value.get("retry") or {}).items()},
            quiet={k: int(v) for k, v in (value.get("quiet") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "lists": self.lists,
                "since": self.since,
                "fetched": self.fetched,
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
        self.since = {y: v for y, v in self.since.items() if y in kept}
        for queue in (self.fetched, self.retry, self.quiet):
            for key in [k for k in queue if k.split("/")[0] not in kept]:
                del queue[key]


def tracked_years(conn: Any, today: date) -> list[int]:
    """Wyoming's core.sessions rows named by a year, from this year or last year."""
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (WY,))
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return sorted(int(s) for s in rows if _YEAR.match(s) and int(s) >= today.year - 1)


class BillAdapter:
    """Fetches and parses one bill per ref, for `run_refs`."""

    name = SOURCE
    jurisdictions = [WY]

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
        return [parse_bill(raw.part("bill").body, str(raw.ref.params["number"]))]


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, WY, today)


@dataclass
class _Run(RunContext):
    """The shared run context with Wyoming's cursor."""

    state: State = field(default_factory=State)
    years: list[int] = field(default_factory=list)
    rotate: int = ROTATE

    def commit(self, kind: RunKind, bills: Iterable[Bill]) -> set[Bill]:
        """Fetch, store, parse and commit these bills. Returns the bills that failed. A payload
        of an unknown shape stops the run."""
        adapter = BillAdapter(self.client)
        wanted = sorted(set(bills))
        if not wanted:
            return set()
        refs = [adapter.ref(b) for b in wanted]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        for k, v in result.counts.items():
            if k != "skipped":
                self.counts[k] += v
        shape = [e for e in result.errors if e["error"].startswith(ShapeChanged.__name__)]
        if shape:
            raise ShapeChanged(f"{shape[0]['ref']}: {shape[0]['error']}")
        self.errors.extend(result.errors)
        failed = {parse_key(e["ref"]) for e in result.errors}
        stamp = self.now.isoformat()
        for bill in wanted:
            if bill not in failed:
                self.state.fetched[bill_key(bill)] = stamp
        return failed

    def list_year(self, year: int, since: date | None) -> list[ListRow]:
        url = endpoints.bill_list(year, since)
        part = fast.get_part(self.client, f"list-{year}", url)
        day = "all" if since is None else since.isoformat()
        self.sink(RawObject(RawRef(SOURCE, f"{year}/list/{day}"), (part,)))  # raw first
        return check_list(part.body)

    def read_year(self, year: int, since: date | None) -> set[Bill]:
        """List a year (all of it, or the bills dated from `since`) and return the bills whose
        list row changed."""
        rows = self.list_year(year, since)
        held = self.state.lists.setdefault(str(year), {})
        changed: set[Bill] = set()
        for row in rows:
            digest = row_digest(row)
            if since is None or (held.get(row.number) or [""])[0] != digest:
                changed.add((year, row.number))
            held[row.number] = [digest, row.last_action_date[:10]]
        self.state.since[str(year)] = self.today.isoformat()
        self.counts["listed"] += len(rows)
        return changed

    def rotation(self, skip: set[Bill]) -> list[Bill]:
        """The bills to re-read: recently active first, then the longest unread."""
        recent = (self.today - LOOKBACK).isoformat()
        candidates = []
        for year in self.years:
            for number, (_, acted) in self.state.lists.get(str(year), {}).items():
                bill = (year, number)
                if bill in skip:
                    continue
                read = self.state.fetched.get(bill_key(bill), "")
                candidates.append((acted < recent, read, bill))
        return [b for _, _, b in sorted(candidates)[: self.rotate]]

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            bills: set[Bill] = set()
            for year in self.years:
                bills |= self.read_year(year, None)
            state.backfill = {"bills": [bill_key(b) for b in sorted(bills)], "done": 0}
            save_cursor(self.conn, SOURCE, WY, state.cursor())
        todo = [parse_key(k) for k in state.backfill["bills"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for bill in self.commit("backfill", chunk):
                state.quiet[bill_key(bill)] = 1
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, WY, state.cursor())
        state.backfill = None

    def live(self) -> None:
        state = self.state
        wanted: set[Bill] = set()
        for year in self.years:
            last = state.since.get(str(year))
            since = None if last is None else date.fromisoformat(last) - LOOKBACK
            wanted |= self.read_year(year, since)
        retry = {parse_key(k) for k in state.retry} - wanted
        quiet = {parse_key(k) for k in state.quiet} - wanted - retry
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
        for bill in wanted:  # a live read of a quiet bill settles it
            state.quiet.pop(bill_key(bill), None)
        self.counts["retry"] = len(state.retry) + len(state.quiet)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    rotate: int = ROTATE,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, WY).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("wy-wyoleg"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    years = tracked_years(conn, today)
    state.keep_years(years)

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
            rotate=rotate,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, WY, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=WY,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def run_all(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    """The bill run, then the hearing step at the same pace. A hearing failure is reported
    without disturbing the bills that already committed (decision 0565)."""
    first = not bool(load_cursor(conn, SOURCE, WY).value)
    result = run_live(conn, client, store)
    if result is not None:
        try:
            hearings.run_live(conn, client, store, live=not first)
        except Exception as e:  # noqa: BLE001 - the bill run is already committed
            print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    return result


class ListProbe:
    """The cheap check of poll mode (K-762, decision 0726): the change list (`bill_list`) for
    this year and last, the sessions the runner tracks, with the same `LOOKBACK` window a live
    run asks for. The API sends no validators, so `SourceProbe` compares SHA-256; a quiet poll
    costs two small lists and writes nothing."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        since = today - LOOKBACK
        return self.state.changed(
            client, [endpoints.bill_list(year, since) for year in (today.year, today.year - 1)]
        )


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.wy_wyoleg.live",
        run=run_all,
        probe=ListProbe(),
        jurisdiction_id=WY,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
