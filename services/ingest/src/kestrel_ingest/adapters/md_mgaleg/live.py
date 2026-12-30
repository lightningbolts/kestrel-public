"""The Maryland fast adapter's live runner (K-118, decisions 0149, 0151 and 0254).

    python -m kestrel_ingest.adapters.md_mgaleg.live
    python -m kestrel_ingest.adapters.md_mgaleg.live --fill-casts [--dry-run]
    python -m kestrel_ingest.adapters.md_mgaleg.live --fill-fiscal [--dry-run]

`--fill-casts` (K-356, decision 0427) reads again the stored sheet of every floor roll call
stored without casts and adds the casts that now add up, as a backfill run with no request to
the Assembly (`fill`).

Cron starts it every minute under `flock -n` (infra/cron/crontab). Each start does one of:

* **Backfill.** With no cursor, the run reads the session's master list and writes every bill as
  a backfill run: no events, no deliveries (AGENTS.md rule 5). Progress is saved every few bills,
  so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live', so events fire) while a dated `core.sessions` row of
  Maryland covers today. Out of session it runs once a day; other starts print "not due".

A live run in session finds what changed in two ways:

1. **The floor.** For each chamber, `POST FloorActions/CheckProceedingsChanged`, the check the
   Assembly's own floor page makes every 15 seconds. When it reports a change, or when the
   chamber's proceedings were last read FLOOR_RECHECK ago, the run reads
   `GetProceedings/{chamber}`, stores it raw, and when its body changed, queues every bill it
   names. The proceedings answer HTTP 500 when the chamber is not sitting; that is counted, not
   an error. Their format is not yet recorded (they are served only in session), so the run
   reads only bill numbers out of them, which needs no knowledge of the layout.
2. **The master list.** Every MASTER_EVERY, a conditional GET of `legislation.json`. An
   unchanged list costs a 304. A changed one is stored raw and each record is compared with the
   digest the cursor holds; a bill whose record changed is queued.

Queued bills are then read (the bill page and its roll call PDFs, `adapter.py`) and committed
through the shared committer (`pipeline.runner.run_refs`), floor bills first, until the run's
time budget is spent; the rest wait in the cursor for the next start.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.md_mgaleg import endpoints, fill, fiscal_fill
from kestrel_ingest.adapters.md_mgaleg.adapter import MarylandAdapter
from kestrel_ingest.adapters.md_mgaleg.parse import (
    MD,
    SOURCE,
    TZ,
    bill_numbers_in,
    master_digests,
    master_records,
    regular_session_dates,
    session_code,
    session_identifier,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

MODULE = "kestrel_ingest.adapters.md_mgaleg.live"
FLOOR_RECHECK = timedelta(minutes=4)  # read the proceedings at least this often in session
MASTER_EVERY = timedelta(minutes=15)  # the master list's conditional GET
BUDGET = 240.0  # seconds of bill reads per run; the rest wait for the next start
BACKFILL_CHUNK = 25  # bills between saved backfill progress
ATTEMPTS = 5  # runs a failing bill is retried before it is given up and reported


# --- reference rows ------------------------------------------------------------------------------


def ensure_md(conn: Any, code: str) -> None:
    """Maryland, its two chambers (backfill.seed, as Open States seeds them), and the session
    the code names. A regular session gets its constitutional dates, so the runner knows when
    Maryland is in session (decision 0254). `on conflict do nothing`: the Open States session of
    the same identifier, when it exists, is kept as it is."""
    ensure_state(conn, "md")
    identifier = session_identifier(code)
    year = int(code[:4])
    regular = code.upper().endswith("RS")
    start, end = regular_session_dates(year) if regular else (None, None)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (
            MD,
            identifier,
            f"{year} Regular Session" if regular else f"{year} Special Session {code[-1]}",
            "regular" if regular else "special",
            start,
            end,
        ),
    )
    conn.commit()


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('md-mgaleg', Maryland), as JSON:

    * `code`: the session followed ('2027RS').
    * `validators`: the master list's ETag and Last-Modified (`fast.fetch_if_changed`).
    * `master_sha` and `master_at`: the SHA-256 of the last master list read (its body is read
      back from the raw store on a 304) and when it was last polled.
    * `digests`: per bill, the digest of the master list record last committed.
    * `floor`: per chamber, the SHA-256 of the proceedings last read and when.
    * `pending`: bills queued and not yet read, floor bills first.
    * `retry`: per bill, the runs that failed it.
    * `sheets`: floor roll call PDFs already stored, by link, with their SHA-256.
    * `silent`: bills the backfill could not read, read again later as a backfill (no events).
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at`: the last finished run.
    """

    code: str = ""
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    master_sha: str | None = None
    master_at: str | None = None
    digests: dict[str, str] = field(default_factory=dict)
    floor: dict[str, dict[str, str]] = field(default_factory=dict)
    pending: list[str] = field(default_factory=list)
    retry: dict[str, int] = field(default_factory=dict)
    sheets: dict[str, str] = field(default_factory=dict)
    silent: list[str] = field(default_factory=list)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None

    @classmethod
    def load(cls, value: Mapping[str, Any]) -> State:
        return cls(
            code=str(value.get("code", "")),
            validators={str(k): dict(v) for k, v in (value.get("validators") or {}).items()},
            master_sha=value.get("master_sha"),
            master_at=value.get("master_at"),
            digests={str(k): str(v) for k, v in (value.get("digests") or {}).items()},
            floor={str(k): dict(v) for k, v in (value.get("floor") or {}).items()},
            pending=[str(n) for n in value.get("pending") or []],
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            sheets={str(k): str(v) for k, v in (value.get("sheets") or {}).items()},
            silent=[str(n) for n in value.get("silent") or []],
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "code": self.code,
            "validators": self.validators,
            "master_sha": self.master_sha,
            "master_at": self.master_at,
            "digests": self.digests,
            "floor": self.floor,
            "pending": self.pending,
            "retry": self.retry,
            "sheets": self.sheets,
            "silent": self.silent,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def _queue(pending: list[str], numbers: Iterable[str], *, first: bool = False) -> list[str]:
    """`pending` with `numbers` added once each: at the front for floor bills."""
    numbers = [n for n in dict.fromkeys(numbers)]
    if first:
        return numbers + [n for n in pending if n not in numbers]
    return pending + [n for n in numbers if n not in pending]


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    """The shared run context (`fast.RunContext`) with Maryland's cursor and clock."""

    state: State = field(default_factory=State)
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    records: dict[str, dict[str, Any]] | None = None

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, MD, self.state.cursor())

    def over_budget(self) -> bool:
        return self.clock() - self.started >= BUDGET

    # --- the master list -----------------------------------------------------------------------

    def poll_master(self, *, force: bool = False) -> dict[str, str] | None:
        """The master list, by conditional GET when due. Returns the changed records' digests
        (bill -> digest) when the list changed, else None."""
        state = self.state
        if not force and state.master_at is not None:
            if self.now - datetime.fromisoformat(state.master_at) < MASTER_EVERY:
                return None
        url = endpoints.legislation_json(state.code)
        part = fast.fetch_if_changed(self.client, "legislation", url, state.validators)
        state.master_at = self.now.isoformat()
        if part is None:
            self.counts["master_unchanged"] += 1
            return None
        self.sink(RawObject(RawRef(SOURCE, f"{state.code}/legislation.json", {}), (part,)))
        self.records = master_records(part.body)
        state.master_sha = hashlib.sha256(part.body).hexdigest()
        digests = master_digests(self.records)
        self.counts["master_bills"] = len(digests)
        return {n: d for n, d in digests.items() if state.digests.get(n) != d}

    def master(self) -> dict[str, dict[str, Any]]:
        """The master list's records: the one read in this run, else the stored copy."""
        if self.records is None:
            sha = self.state.master_sha
            if sha is None:
                raise fast.FetchFailed("no master list stored yet")
            body = self.store.get(object_key(SOURCE, bytes.fromhex(sha)))
            self.records = master_records(body)
        return self.records

    # --- the floor -----------------------------------------------------------------------------

    def poll_floor(self) -> list[str]:
        """Bills named by a chamber's proceedings that changed since the last read."""
        found: list[str] = []
        for chamber in endpoints.CHAMBERS:
            held = self.state.floor.get(chamber, {})
            due = (
                "read_at" not in held
                or self.now - datetime.fromisoformat(held["read_at"]) >= FLOOR_RECHECK
            )
            try:
                resp = self.client.post(
                    endpoints.check_proceedings(),
                    endpoints.check_body(chamber),
                    "application/json;charset=utf-8",
                )
                changed = resp.status == 200 and bool(
                    json.loads(resp.body or b"{}").get("ProceedingsChanged")
                )
            except ValueError:
                changed = False  # not JSON: fall back to the timed read
            if not (changed or due):
                continue
            resp = self.client.get(endpoints.proceedings(chamber))
            held = {**held, "read_at": self.now.isoformat()}
            self.state.floor[chamber] = held
            if resp.status != 200:
                self.counts["proceedings_unavailable"] += 1  # the chamber is not sitting
                continue
            part = fast.part_of(f"proceedings-{chamber}", resp)
            sha = hashlib.sha256(resp.body).hexdigest()
            if sha == held.get("sha"):
                self.counts["proceedings_unchanged"] += 1
                continue
            self.sink(RawObject(RawRef(SOURCE, f"{self.state.code}/floor/{chamber}", {}), (part,)))
            self.state.floor[chamber] = {**held, "sha": sha}
            self.counts["proceedings_changed"] += 1
            found.extend(bill_numbers_in(resp.body.decode("utf-8", errors="replace")))
        return list(dict.fromkeys(found))

    # --- committing bills ----------------------------------------------------------------------

    def adapter(self) -> MarylandAdapter:
        return MarylandAdapter(
            self.client,
            self.state.code,
            self.master(),
            self.store,
            self.state.sheets,
            lambda: self.today,
        )

    def commit(self, kind: RunKind, numbers: list[str]) -> set[str]:
        """Read and commit these bills. Returns the ones that failed."""
        if not numbers:
            return set()
        adapter = self.adapter()
        refs = [adapter.ref(n) for n in numbers]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        failed = {e["ref"].split("/", 1)[1] for e in result.errors}
        records = self.master()
        for number in numbers:
            if number not in failed and number in records:
                self.state.digests[number] = master_digests({number: records[number]})[number]
        for error in result.errors if kind == "live" else ():
            number = error["ref"].split("/", 1)[1]
            attempts = self.state.retry.get(number, 0) + 1
            if attempts >= ATTEMPTS:
                self.state.retry.pop(number, None)
                self.errors.append(
                    {**error, "error": f"gave up after {ATTEMPTS} runs: {error['error']}"}
                )
            else:
                self.state.retry[number] = attempts
                self.counts["failed"] += 1
        for number in set(numbers) - failed:
            self.state.retry.pop(number, None)
        return failed

    # --- backfill ------------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            self.poll_master(force=True)
            state.backfill = {"numbers": sorted(self.master()), "done": 0}
            self.save()
        todo = [str(n) for n in state.backfill["numbers"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            # A bill the backfill could not read is read again by the next runs, still
            # silently: it is history, whatever run reads it (rule 5).
            failed = self.commit("backfill", chunk)
            state.silent = sorted(set(state.silent) | failed)
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.backfill = None

    # --- live ----------------------------------------------------------------------------------

    def run_live(self, *, force_master: bool = False) -> None:
        state = self.state
        floor = self.poll_floor() if self.session else []
        changed = self.poll_master(force=not self.session or force_master)
        busy = floor or changed or state.pending or state.retry or state.silent
        records = self.master() if busy else {}
        unknown = [n for n in floor if n not in records]
        if unknown:
            self.counts["floor_unknown_bills"] += len(unknown)
        state.pending = _queue(state.pending, sorted(changed or {}))
        state.pending = _queue(state.pending, sorted(state.retry))
        state.pending = _queue(state.pending, [n for n in floor if n in records], first=True)
        self.counts["floor_bills"] = len([n for n in floor if n in records])
        self.counts["master_changed"] = len(changed or {})
        if state.silent and not self.over_budget():
            failed = self.commit("backfill", [n for n in state.silent if n in records])
            state.silent = sorted(failed)
        while state.pending and not self.over_budget():
            chunk, state.pending = state.pending[:BACKFILL_CHUNK], state.pending[BACKFILL_CHUNK:]
            chunk = [n for n in chunk if n in records]
            failed = self.commit("live", chunk)
            state.pending = [n for n in state.pending if n not in failed]
            self.save()
        self.counts["pending"] = len(state.pending)
        self.counts["retry"] = len(state.retry)


# --- one cron start -------------------------------------------------------------------------------


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    force_master: bool = False,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today). A probe
    that saw the master list change passes `force_master`, so the run reads it at once instead of
    waiting for MASTER_EVERY."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, MD).value
    state = State.load(cursor)
    code = session_code(today)
    ensure_md(conn, state.code or code)
    if state.code and state.code != code:
        ensure_md(conn, code)
    session = fast.in_session(conn, MD, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("md-mgaleg"),
    ):
        return None
    if not cursor:
        state.code = code
    elif state.backfill is None and state.code != code:
        # A new session: its bills are new, so it starts live. Its first list is compared with no
        # digests, and every prefiled bill is announced as introduced.
        state = State(code=code, validators=state.validators, checked_at=state.checked_at)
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
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live(force_master=force_master)
        state.checked_at = now.isoformat()
        ctx.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=MD,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def fill_main(argv: list[str]) -> int:
    """`--fill-casts [--dry-run]`: fill the stored floor roll calls without casts (`fill`)."""
    if argv not in ([], ["--dry-run"]):
        print(f"usage: python -m {MODULE} [--fill-casts [--dry-run]]", file=sys.stderr)
        return 2
    dry_run = argv == ["--dry-run"]
    conn = connect(fast.normalizer_url())
    try:
        result = fill.run_fill(conn, fast.raw_store(), dry_run=dry_run)
    finally:
        conn.close()
    label = "dry run" if dry_run else f"run {result.run_id}"
    print(f"{label} {SOURCE} --fill-casts: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


def fill_fiscal_main(argv: list[str]) -> int:
    """`--fill-fiscal [--dry-run]`: the fiscal notes the stored bill pages name (`fiscal_fill`)."""
    if argv not in ([], ["--dry-run"]):
        print(f"usage: python -m {MODULE} [--fill-fiscal [--dry-run]]", file=sys.stderr)
        return 2
    dry_run = argv == ["--dry-run"]
    conn = connect(fast.normalizer_url())
    try:
        result = fiscal_fill.run_fill(conn, fast.raw_store(), dry_run=dry_run)
    finally:
        conn.close()
    label = "dry run" if dry_run else f"run {result.run_id}"
    print(f"{label} {SOURCE} --fill-fiscal: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


class MasterProbe:
    """The cheap check of poll mode (K-762, decision 0726): the master list's conditional GET,
    the run's own bill change list, with its validators and last SHA-256 kept in memory. An
    unchanged list answers 304, and a moved ETag on the same bytes is not a change.

    The floor's first request is `CheckProceedingsChanged`, a POST the probe cannot make with
    the conditional GET (and whose state the run and a probe would share), so the floor stays on
    the run's own FLOOR_RECHECK inside the 5-minute safety sweep."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.changed = False

    def __call__(self, client: Any) -> bool:
        code = session_code(fast.local_today(self._now(), TZ))
        changed = self.state.check(client, endpoints.legislation_json(code))
        if changed:
            self.changed = True
        return changed

    def take(self) -> bool:
        """Whether the probe has seen a change since the last run, clearing the mark: the run it
        triggers reads the master list at once rather than waiting for MASTER_EVERY."""
        changed, self.changed = self.changed, False
        return changed


def _probe_run(
    conn: Any, client: Any, store: Any, probe: MasterProbe, *, now: datetime | None = None
) -> RunResult | None:
    return run_live(conn, client, store, force_master=probe.take(), now=now)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--fill-casts"]:
        return fill_main(argv[1:])
    if argv[:1] == ["--fill-fiscal"]:
        return fill_fiscal_main(argv[1:])
    probe = MasterProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: _probe_run(conn, client, store, probe),
        probe=probe,
        jurisdiction_id=MD,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
