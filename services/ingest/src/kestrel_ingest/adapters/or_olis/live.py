"""The Oregon fast adapter's live runner (K-119, spec sections 2 and 5, decision 0149).

    python -m kestrel_ingest.adapters.or_olis.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). It reads the Oregon
Legislature's keyless OData API (`endpoints`) and is Oregon's primary source; the Open States
runner stays as the backstop and only fills what this adapter lacks (decision 0014). Each start
does one of:

* **Backfill.** With no cursor, the run lists every measure of the tracked sessions and writes
  them as a backfill run: no events and no deliveries (AGENTS.md rule 5). Progress is saved
  after each batch, so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live', so events fire), on every start while a dated
  Oregon `core.sessions` row covers today; out of session once a day (`fast.is_due`).

The tracked sessions are Oregon's `core.sessions` rows with an OLIS session key ('2026R1',
'2025S1') from this year or last year: a bill of last year's session still gets the Governor's
signature, its chapter and its effective date months after sine die. The Open States backstop
creates each session row with its dates, so a session is tracked from the first run after that.

A live run finds what changed with one filtered request per table (`endpoints.CHANGE_TABLES`):
history actions, floor votes, committee votes, measures, documents, sponsors, agenda items,
and agenda items whose meeting changed. Each asks for rows created or modified after the
table's high-water mark less `OVERLAP`, because a row can be stamped a little before it is
committed. A row already handled in the overlap is remembered by its digest and does not fetch
its bill again. The changed bills are then fetched in batches (`endpoints.batches`), two
requests a batch, so a quiet poll costs 8 requests and a burst of 100 bills about 4 more.
Every payload is stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every
bill goes through the shared committer (`pipeline.runner.run_refs`). A batch that fails keeps
its bills in `retry` for the next run.

**Reload** (`--backfill <session>`, K-359, decision 0430): every bill of one OLIS session is
read again from the API and written as a backfill run, with no events, through the same
resumable backfill (a stopped reload resumes on the next start). The change-list marks stay
where they were, so the next live run still reads what changed meanwhile. It is how a parser
change reaches the bills already stored without alerting:

    python -m kestrel_ingest.adapters.or_olis.live --backfill 2026R1

A session that becomes tracked after the first run (a new session) is read in full by the live
run that first sees it, so its new bills alert. Bills the backstop already wrote are taken over
without a second alert (decision 0014).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.or_olis import endpoints
from kestrel_ingest.adapters.or_olis.parse import OR, SESSION_KEY, SOURCE, TZ, parse_batch
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

OVERLAP = timedelta(minutes=10)  # each poll re-reads this much before the high-water mark
RETRY_LIMIT = 10  # runs a failing bill is retried before the run reports it and drops it

Bill = tuple[str, str, int]  # (session, prefix, number)


def bill_key(bill: Bill) -> str:
    return f"{bill[0]}/{bill[1]} {bill[2]}"


def parse_key(key: str) -> Bill:
    session, rest = key.split("/", 1)
    prefix, number = rest.split(" ")
    return session, prefix, int(number)


def source_now(now: datetime) -> datetime:
    """The source's own clock: Pacific time with no offset."""
    return now.astimezone(ZoneInfo(TZ)).replace(tzinfo=None, microsecond=0)


def _stamp(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(microsecond=0)


def _digest(table: str, row: dict[str, Any]) -> str:
    text = table + "\x1f" + json.dumps(row, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class State:
    """The cursor (ingest.cursors), as one object."""

    since: dict[str, str] = field(default_factory=dict)  # table -> high-water mark
    recent: dict[str, str] = field(default_factory=dict)  # row digest -> its stamp
    retry: dict[str, int] = field(default_factory=dict)  # bill key -> failed runs
    # Bills whose backfill batch failed: retried as a backfill, so their history stays silent.
    quiet: dict[str, int] = field(default_factory=dict)
    loaded: list[str] = field(default_factory=list)  # sessions read in full
    backfill: dict[str, Any] | None = None  # {'bills': [keys], 'done': n}
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            since=dict(value.get("since") or {}),
            recent=dict(value.get("recent") or {}),
            retry={k: int(v) for k, v in (value.get("retry") or {}).items()},
            quiet={k: int(v) for k, v in (value.get("quiet") or {}).items()},
            loaded=list(value.get("loaded") or []),
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "since": self.since,
                "recent": self.recent,
                "retry": self.retry,
                "quiet": self.quiet,
                "loaded": sorted(self.loaded),
                "backfill": self.backfill,
                "checked_at": self.checked_at,
            }
        )


def tracked_sessions(conn: Any, today: date) -> list[str]:
    """Oregon's core.sessions rows with an OLIS key from this year or last year."""
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (OR,))
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return sorted(s for s in rows if SESSION_KEY.match(s) and int(s[:4]) >= today.year - 1)


class BatchAdapter:
    """Fetches and parses one batch of bills per ref, for `run_refs`."""

    name = SOURCE
    jurisdictions = [OR]

    def __init__(self, client: Fetcher) -> None:
        self.client = client
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def refs(self, bills: Iterable[Bill]) -> list[RawRef]:
        by_session: dict[str, list[tuple[str, int]]] = {}
        for session, prefix, number in sorted(set(bills)):
            by_session.setdefault(session, []).append((prefix, number))
        refs = []
        for session, wanted in sorted(by_session.items()):
            for batch in endpoints.batches(session, wanted):
                first, last = batch[0], batch[-1]
                refs.append(
                    RawRef(
                        SOURCE,
                        f"{session}/{first[0]} {first[1]}..{last[0]} {last[1]}",
                        {"session": session, "bills": [list(b) for b in batch]},
                    )
                )
        return refs

    def fetch(self, ref: RawRef) -> RawObject:
        session = ref.params["session"]
        bills = [(p, int(n)) for p, n in ref.params["bills"]]
        return RawObject(
            ref,
            (
                fast.get_part(self.client, "measures", endpoints.measures(session, bills)),
                fast.get_part(self.client, "agenda", endpoints.agenda_items(session, bills)),
            ),
        )

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        snaps, skipped = parse_batch(raw.part("measures").body, raw.part("agenda").body)
        self.skipped.extend(skipped)
        return snaps


def ref_bills(ref: RawRef) -> list[Bill]:
    return [(ref.params["session"], p, int(n)) for p, n in ref.params["bills"]]


@dataclass
class Discovery:
    bills: set[Bill]
    counts: dict[str, int]


def discover(
    client: Fetcher, state: State, sessions: list[str], sink: Any, today: date
) -> Discovery:
    """One filtered request per change table. Returns the bills with a row not handled before,
    and moves each table's high-water mark and the overlap's digests."""
    bills: set[Bill] = set()
    counts: dict[str, int] = {}
    floor = None
    for table in endpoints.CHANGE_TABLES:
        mark = _stamp(state.since[table.name])
        part = fast.get_part(client, table.name, endpoints.changes(table, sessions, mark - OVERLAP))
        sink(RawObject(RawRef(SOURCE, f"changes/{table.name}/{today}"), (part,)))  # raw first
        doc = json.loads(part.body)
        if doc.get("odata.nextLink"):  # never seen: the server returns every row at once
            raise fast.FetchFailed(f"{table.name}: the server paged its answer")
        rows = doc["value"]
        new = 0
        for row in rows:
            stamps = [_stamp(s) for s in table.stamps(row)]
            if not stamps:
                continue
            latest = max(stamps)
            mark = max(mark, latest)
            digest = _digest(table.name, row)
            if digest in state.recent:
                continue
            state.recent[digest] = latest.isoformat()
            if row.get("MeasurePrefix") and row.get("MeasureNumber") is not None:
                bills.add((row["SessionKey"], row["MeasurePrefix"], int(row["MeasureNumber"])))
                new += 1
        counts[f"rows_{table.name}"] = new
        state.since[table.name] = mark.isoformat()
        floor = mark if floor is None else min(floor, mark)
    if floor is not None:
        keep = floor - OVERLAP
        state.recent = {d: s for d, s in state.recent.items() if _stamp(s) >= keep}
    return Discovery(bills, counts)


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, OR, today)


@dataclass
class _Run(RunContext):
    """The shared run context with Oregon's cursor."""

    state: State = field(default_factory=State)
    sessions: list[str] = field(default_factory=list)

    def commit(self, kind: RunKind, bills: Iterable[Bill]) -> set[Bill]:
        """Fetch, store, parse and commit these bills in batches. Returns the bills whose
        batch failed."""
        adapter = BatchAdapter(self.client)
        refs = adapter.refs(bills)
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["skipped"] += len(adapter.skipped)
        self.errors.extend(result.errors)
        failed_keys = {e["ref"] for e in result.errors}
        return {b for r in refs if r.key in failed_keys for b in ref_bills(r)}

    def list_session(self, session: str) -> list[Bill]:
        part = fast.get_part(self.client, f"list-{session}", endpoints.session_measures(session))
        self.sink(RawObject(RawRef(SOURCE, f"{session}/listing"), (part,)))
        return [
            (session, m["MeasurePrefix"], int(m["MeasureNumber"]))
            for m in json.loads(part.body)["value"]
            if m.get("MeasurePrefix") and m.get("MeasureNumber") is not None
        ]

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            # Each poll reads OVERLAP before its mark, so the first one re-reads the rows
            # stamped just before the backfill listed the bills.
            start = source_now(self.now).isoformat()
            state.since = {t.name: start for t in endpoints.CHANGE_TABLES}
            bills: list[Bill] = []
            for session in self.sessions:
                bills.extend(self.list_session(session))
            state.loaded = list(self.sessions)
            state.backfill = {"bills": [bill_key(b) for b in sorted(set(bills))], "done": 0}
            save_cursor(self.conn, SOURCE, OR, state.cursor())
        todo = [parse_key(k) for k in state.backfill["bills"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + endpoints.BATCH_BILLS]
            for bill in self.commit("backfill", chunk):
                state.quiet[bill_key(bill)] = 1
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, OR, state.cursor())
        state.backfill = None

    def start_reload(self, session: str) -> None:
        """Queue every bill of `session` for the backfill, leaving the change-list marks."""
        bills = self.list_session(session)
        self.state.backfill = {"bills": [bill_key(b) for b in sorted(set(bills))], "done": 0}
        save_cursor(self.conn, SOURCE, OR, self.state.cursor())

    def live(self) -> None:
        state = self.state
        wanted: set[Bill] = set()
        for session in self.sessions:
            if session not in state.loaded:
                wanted.update(self.list_session(session))
                state.loaded.append(session)
        start = source_now(self.now).isoformat()
        for table in endpoints.CHANGE_TABLES:
            state.since.setdefault(table.name, start)
        if self.sessions:
            found = discover(self.client, state, self.sessions, self.sink, self.today)
            self.counts.update(found.counts)
            wanted |= found.bills
        retry = {parse_key(k) for k in state.retry} - wanted
        quiet = {parse_key(k) for k in state.quiet} - wanted - retry
        self.counts["bills"] = len(wanted | retry | quiet)
        failed = self.commit("live", wanted | retry)
        failed_quiet = self.commit("backfill", quiet)
        for queue, done, bad in (
            (state.retry, wanted | retry, failed),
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
    reload: str | None = None,
    note: Callable[[list[str]], None] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today). With
    `reload` (an OLIS session key), that session's bills are read again as a backfill. `note`
    hands the tracked sessions to the poll probe, so it names the same ones the run reads."""
    if reload is not None and not SESSION_KEY.match(reload):
        raise ValueError(f"not an OLIS session key: {reload!r}")
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, OR).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if reload is None and not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("or-olis"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None or reload) else "live"
    sessions = tracked_sessions(conn, today)
    if note is not None:
        note(sessions)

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
            conn, client, store, run_id, kind, now, today, session, state=state, sessions=sessions
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if reload is not None and cursor and state.backfill is None:
            ctx.start_reload(reload)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, OR, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=OR,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class ChangesProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the first change
    table the live run reads (history actions), filtered to the run's tracked sessions, with its
    validators and last SHA-256 kept in memory. The run learns the sessions from the database, so
    `note` hands them over after the start run; a probe with no sessions yet says no. The window
    is fixed when the probe first asks (the start run's time less `OVERLAP`), so the URL does not
    move poll to poll and the newest rows are what the bytes (or ETag) show. The other change
    tables and an edit an earlier window missed are the safety sweep's."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.sessions: list[str] = []
        self.since: datetime | None = None

    def note(self, sessions: list[str]) -> None:
        self.sessions = list(sessions)

    def __call__(self, client: Fetcher) -> bool:
        if not self.sessions:
            return False
        if self.since is None:
            self.since = source_now(self._now()) - OVERLAP
        return self.state.check(
            client, endpoints.changes(endpoints.CHANGE_TABLES[0], self.sessions, self.since)
        )


MODULE = "kestrel_ingest.adapters.or_olis.live"


def main(argv: list[str]) -> int:
    reload: str | None = None
    if argv[:1] == ["--backfill"]:
        if len(argv) != 2 or not SESSION_KEY.match(argv[1].strip()):
            print(f"usage: python -m {MODULE} [--backfill <OLIS session, 2026R1>]", file=sys.stderr)
            return 2
        reload, argv = argv[1].strip(), []
    probe = ChangesProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: run_live(
            conn, client, store, reload=reload, note=probe.note
        ),
        probe=probe,
        jurisdiction_id=OR,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
