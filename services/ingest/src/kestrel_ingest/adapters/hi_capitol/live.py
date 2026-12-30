"""The Hawaii fast adapter's live runner (K-145, spec sections 2 and 5, decision 0173).

    python -m kestrel_ingest.adapters.hi_capitol.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab). It reads the Hawaii
Legislature's own site, `data.capitol.hawaii.gov` (`endpoints`), and is Hawaii's primary source;
the Open States runner stays as the backstop and only fills what this adapter lacks (decision
0014). Each start does one of:

* **Backfill.** With no cursor, the run reads the six status reports (HB, SB, HR, HCR, SR,
  SCR) and then every measure they list, as a backfill run: no events and no deliveries
  (AGENTS.md rule 5). Progress is saved every `CHUNK` measures, so a stopped backfill resumes
  without reading the reports again. About 4,000 measures at 1 request per second: about 70
  minutes, once.
* **Live run** (`ingest.runs.kind` 'live', so events fire), on every start while a dated Hawaii
  `core.sessions` row covers today; out of session once a day (`fast.is_due`).

A live run reads the six status reports (about 9 MB, 6 requests: the site sends no ETag or
Last-Modified, so there is nothing to make conditional), stored raw before they are read
(rule 3). Each row's version label and current status line (chamber, date, text) is compared
with the line the cursor last committed. Only the measures whose line changed, or that are new,
are read again, one request each, through the shared committer (`pipeline.runner.run_refs`). A
status line that does not change writes nothing (rule 4).

The measures are those of the session of the current year in Hawaii. Hawaii numbers its bills
across the Legislature's two-year term, so a bill is keyed by the term ('2025-2026'), as the
Open States rule keys it, and a resolution by its year ('2026'), which numbers resolutions
(decision 0389). The Open States backstop creates each session row; a year whose
row does not exist yet is skipped with an error until it does. In a new year the cursor starts
over, and every measure of the new session is news. A measure Kestrel does not hold yet whose
history starts before this year (a bill carried over into the second year) is written as a
backfill, so its old history does not alert.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.hi_capitol import endpoints, hearings
from kestrel_ingest.adapters.hi_capitol.parse import (
    HI,
    SOURCE,
    TZ,
    NotAMeasure,
    ReportRow,
    parse_measure,
    parse_report,
)
from kestrel_ingest.adapters.hi_capitol.roster import Roster, load_roster
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.numbering import ensure_term
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

CHUNK = 25  # measures between saved backfill progress
RETRY_LIMIT = 10  # runs a failing measure is retried before the run reports it and drops it
_KEY = re.compile(r"^([A-Z]+)(\d+)$")


def digest(row: ReportRow) -> str:
    return hashlib.sha256("\x1f".join(row.line).encode()).hexdigest()[:16]


def split_key(key: str) -> tuple[str, int]:
    m = _KEY.match(key)
    if m is None:
        raise ValueError(f"not a measure key: {key!r}")
    return m[1], int(m[2])


@dataclass
class State:
    """The cursor in ingest.cursors ('hi-capitol', Hawaii), as JSON:

    * `year`: the session year the lines belong to.
    * `lines`: per measure ('HB9'), the digest of the report line last committed.
    * `retry`: per measure, the live runs that failed it. `quiet`: the same for measures whose
      backfill read failed; they are retried as a backfill, so their history stays silent.
    * `backfill`: {'bills': [keys], 'done': n, 'lines': {...}} until the first run finishes.
    * `checked_at`: the last finished run.
    """

    year: int | None = None
    lines: dict[str, str] = field(default_factory=dict)
    retry: dict[str, int] = field(default_factory=dict)
    quiet: dict[str, int] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            year=value.get("year"),
            lines={str(k): str(v) for k, v in (value.get("lines") or {}).items()},
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            quiet={str(k): int(v) for k, v in (value.get("quiet") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "year": self.year,
                "lines": self.lines,
                "retry": self.retry,
                "quiet": self.quiet,
                "backfill": self.backfill,
                "checked_at": self.checked_at,
            }
        )


def has_session(conn: Any, year: int) -> bool:
    """The year's core.sessions row exists (Open States adds it). Its two-year term, which
    holds the year's bills (decision 0389), is made here when Open States has not yet."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.sessions where jurisdiction_id = %s"
        " and identifier = %s)",
        (HI, str(year)),
    )
    found = bool(cur.fetchone()[0])
    if found:
        ensure_term(cur, HI, "hi", year)
    conn.commit()
    return found


def is_stored(conn: Any, snap: BillSnapshot) -> bool:
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s)",
        (HI, snap.session_identifier, snap.bill_type, snap.base_number),
    )
    found = bool(cur.fetchone()[0])
    conn.commit()
    return found


class MeasureAdapter:
    """Fetches and parses one measure page per ref, for `run_refs`."""

    name = SOURCE
    jurisdictions = [HI]

    def __init__(self, client: Fetcher, year: int, members: Roster | None = None) -> None:
        self.client = client
        self.year = year
        self.roster = members  # gives floor votes their ayes (K-355, decision 0426)
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, key: str) -> RawRef:
        measure_type, number = split_key(key)
        return RawRef(
            SOURCE,
            f"{self.year}/{key}",
            {"year": self.year, "type": measure_type, "number": number},
        )

    def fetch(self, ref: RawRef) -> RawObject:
        url = endpoints.measure(ref.params["year"], ref.params["type"], ref.params["number"])
        return RawObject(ref, (fast.get_part(self.client, "measure", url),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        p = raw.ref.params
        try:
            body = raw.part("measure").body
            return [parse_measure(body, p["type"], p["number"], p["year"], self.roster)]
        except NotAMeasure as e:
            self.skipped.append(str(e))
            return []


def read_reports(client: Fetcher, year: int, sink: Any, today: date) -> dict[str, str]:
    """The six status reports, stored raw first, as {measure key: line digest}."""
    parts = tuple(
        fast.get_part(client, f"report-{t.lower()}", endpoints.status_report(year, t))
        for t in endpoints.MEASURE_TYPES
    )
    sink(RawObject(RawRef(SOURCE, f"{year}/reports/{today.isoformat()}"), parts))
    lines: dict[str, str] = {}
    for part in parts:
        for row in parse_report(part.body):
            if row.measure_type in endpoints.MEASURE_TYPES:
                lines[row.key] = digest(row)
    return lines


@dataclass
class _Run(RunContext):
    """The shared run context with Hawaii's cursor."""

    state: State = field(default_factory=State)
    year: int = 0
    roster: Roster | None = None

    def commit(self, kind: RunKind, keys: Iterable[str]) -> set[str]:
        """Fetch, store, parse and commit these measures. Returns the keys that failed."""
        refs_wanted = sorted(set(keys))
        if not refs_wanted:
            return set()
        if self.roster is None:
            self.roster = load_roster(self.conn)
        adapter = MeasureAdapter(self.client, self.year, self.roster)
        refs = [adapter.ref(k) for k in refs_wanted]

        def kind_of(snap: BillSnapshot) -> RunKind:
            # A carried-over bill new to Kestrel: its history from last year is not news.
            if (
                kind == "live"
                and snap.actions
                and snap.actions[0].acted_on.year < self.year
                and not is_stored(self.conn, snap)
            ):
                return "backfill"
            return kind

        result = run_refs(
            self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ, kind_of=kind_of
        )
        for name, n in result.counts.items():
            if name != "skipped":
                self.counts[name] += n
        self.counts["skipped"] += len(adapter.skipped)
        self.errors.extend(result.errors)
        failed = {e["ref"] for e in result.errors}
        return {r.key.split("/", 1)[1] for r in refs if r.key in failed}

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, HI, self.state.cursor())

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            lines = read_reports(self.client, self.year, self.sink, self.today)
            state.year = self.year
            state.backfill = {"bills": sorted(lines), "done": 0, "lines": lines}
            self.save()
        todo: list[str] = list(state.backfill["bills"])
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + CHUNK]
            for key in self.commit("backfill", chunk):
                state.quiet[key] = 1
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.lines = dict(state.backfill["lines"])
        for key in state.quiet:  # read again, quietly, until it commits
            state.lines.pop(key, None)
        state.backfill = None

    def live(self) -> None:
        state = self.state
        if state.year != self.year:  # a new session: every measure in it is news
            state.year, state.lines, state.retry, state.quiet = self.year, {}, {}, {}
        current = read_reports(self.client, self.year, self.sink, self.today)
        self.counts["listed"] = len(current)
        changed = {k for k, d in current.items() if state.lines.get(k) != d}
        quiet = set(state.quiet)  # read as a backfill, even when its line moved
        wanted = (changed | set(state.retry)) - quiet
        self.counts["bills"] = len(wanted | quiet)
        failed = self.commit("live", wanted)
        failed_quiet = self.commit("backfill", quiet)
        for queue, done, bad in ((state.retry, wanted, failed), (state.quiet, quiet, failed_quiet)):
            for key in done - bad:
                queue.pop(key, None)
                if key in current:
                    state.lines[key] = current[key]
            for key in bad:
                queue[key] = queue.get(key, 0) + 1
                if queue[key] >= RETRY_LIMIT:
                    queue.pop(key)
                    if key in current:
                        state.lines[key] = current[key]
                    self.errors.append({"ref": key, "error": f"gave up after {RETRY_LIMIT} runs"})
        # A measure the reports no longer list is forgotten; if it comes back it is read again,
        # and an unchanged page writes nothing.
        state.lines = {k: v for k, v in state.lines.items() if k in current}
        self.counts["retry"] = len(state.retry) + len(state.quiet)


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, HI).value
    state = State.load(cursor)
    session = fast.in_session(conn, HI, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("hi-capitol"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    # A backfill finishes the year it started in, even past midnight on December 31.
    year = state.year if state.backfill is not None and state.year else today.year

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
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state, year=year)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if not has_session(conn, year):
            ctx.errors.append(
                {
                    "ref": str(year),
                    "error": f"no core.sessions row for Hawaii {year} yet (Open States adds it)",
                }
            )
            return
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        ctx.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=HI,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def _run_live(conn: Any, client: Any, store: Any) -> Any:
    result = run_live(conn, client, store)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


# K-762 (decision 0726): no poll probe. The six status reports are about 9 MB, and the House
# report alone is 3.2 MB; six big reads every 15 seconds is too heavy.
def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.hi_capitol.live",
        run=_run_live,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
