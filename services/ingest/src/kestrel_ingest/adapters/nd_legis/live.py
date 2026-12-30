"""The North Dakota fast adapter's live runner (K-144, decision 0242).

    python -m kestrel_ingest.adapters.nd_legis.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab). In session (a dated
`core.sessions` row of North Dakota covers today) every start polls; out of session it polls
once a day, and the other starts print "not due" and write nothing (decision 0149, section 1).

A poll is three conditional GETs (If-Modified-Since; the host sends Last-Modified and no ETag):

1. `assemblies.json`, which names the newest assembly ('69-2025'). A new assembly starts with no
   bill digests, so each of its bills is new.
2. The assembly's `bills.json` and 3. its `roll_call.json`.

An unchanged file answers 304 with no body, and nothing is stored. When either file changed,
both bodies are stored raw first (rule 3) as one raw object, and the other file is fetched
again without a validator if it answered 304. The files have no change feed, so the runner keeps
a digest of each bill's JSON and its roll calls in its cursor, and commits only the bills whose
digest moved, through the shared committer.

* **Backfill.** With no cursor the run is a backfill (no events, no deliveries; rule 5). It
  commits every bill of the assembly in chunks and saves its progress after each, so a stopped
  backfill resumes where it stopped. A bill that fails in the backfill is retried silently.
* **Live.** Every other run is live: events fire for what changed. A bill that fails keeps its
  old digest, and the file validators are dropped, so the next start reads both files again
  and retries it.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.nd_legis import parse
from kestrel_ingest.adapters.nd_legis.parse import SOURCE, TZ
from kestrel_ingest.backfill.seed import ensure_state, ordinal
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.identity import ND
from kestrel_ingest.pipeline import commit as committer
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

BACKFILL_CHUNK = 50  # bills between saved backfill progress


@dataclass
class State:
    """The cursor in ingest.cursors ('nd-legis', North Dakota), as JSON:

    * `assembly`: the assembly read ('69-2025').
    * `validators`: per URL, the Last-Modified (and ETag, if one is ever sent) of its last 200.
    * `digests`: per bill key of the file ('1001'), the digest of the bill as last committed.
    * `silent`: bills that failed in the backfill, retried as backfill writes.
    * `backfill`: true until the first run has committed every bill.
    * `checked_at`: the last finished run.
    """

    assembly: str = ""
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    silent: list[str] = field(default_factory=list)
    backfill: bool = False
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            assembly=str(value.get("assembly", "")),
            validators={str(k): dict(v) for k, v in (value.get("validators") or {}).items()},
            digests={str(k): str(v) for k, v in (value.get("digests") or {}).items()},
            silent=[str(k) for k in value.get("silent") or []],
            backfill=bool(value.get("backfill")),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "assembly": self.assembly,
            "validators": self.validators,
            "digests": self.digests,
            "silent": self.silent,
            "checked_at": self.checked_at,
        }
        if self.backfill:
            value["backfill"] = True
        return Cursor(value)


def ensure_nd(conn: Any, assembly_year: str) -> None:
    """North Dakota, its two chambers, and the assembly's numbering session, keyed as Open
    States keys it ('69'). No dates: Open States fills them (decision 0107), and a dated session
    is what puts the runner in session."""
    ensure_state(conn, "nd")
    number = parse.assembly_number(assembly_year)
    start = int(assembly_year.split("-")[1])
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict (jurisdiction_id, identifier)"
        " do nothing",
        (
            ND,
            number,
            f"{ordinal(int(number))} Legislative Assembly ({start}-{(start + 1) % 100:02d})",
        ),
    )
    conn.commit()


def _order(key: str) -> tuple[int, str]:
    return (int(key), key) if key.isdigit() else (sys.maxsize, key)


@dataclass
class _Run(RunContext):
    """The shared run context with North Dakota's cursor."""

    state: State = field(default_factory=State)

    def fetch(self, name: str, url: str, *, fresh: bool) -> RawPart | None:
        if fresh:
            self.state.validators.pop(url, None)
        part = fast.fetch_if_changed(self.client, name, url, self.state.validators)
        self.counts["files_changed" if part is not None else "files_unchanged"] += 1
        return part

    def assembly(self, kind: RunKind) -> None:
        """Read `assemblies.json` when it changed, and move to a newer assembly."""
        part = self.fetch("assemblies", parse.ASSEMBLIES_URL, fresh=not self.state.assembly)
        if part is None:
            return
        self.sink(RawObject(RawRef(SOURCE, "assemblies", {}), (part,)))
        newest = parse.newest_assembly(part.body)
        if newest == self.state.assembly:
            return
        if self.state.assembly and kind == "live":
            # A new assembly numbers its bills afresh (rule 6): each one is new.
            self.counts["new_assembly"] = 1
            old = self.state.assembly
            for name in ("bills", "roll_call"):
                self.state.validators.pop(parse.assembly_url(old, name), None)
            self.state.digests = {}
            self.state.silent = []
        self.state.assembly = newest

    def files(self, kind: RunKind) -> tuple[RawPart, RawPart] | None:
        """Both files when either changed (a 304 is fetched again in full), else None."""
        bills_url = parse.assembly_url(self.state.assembly, "bills")
        roll_url = parse.assembly_url(self.state.assembly, "roll_call")
        backfill = kind == "backfill"
        bills = self.fetch("bills", bills_url, fresh=backfill)
        rolls = self.fetch("roll_call", roll_url, fresh=backfill)
        if bills is None and rolls is None:
            return None
        if bills is None:
            bills = self.fetch("bills", bills_url, fresh=True)
        if rolls is None:
            rolls = self.fetch("roll_call", roll_url, fresh=True)
        if bills is None or rolls is None:  # a 304 to a GET with no validator
            raise FetchFailed(f"{bills_url}: answered 304 without a validator")
        return bills, rolls

    def commit(
        self, snaps: Iterable[tuple[str, BillSnapshot]], kind: RunKind, raw_id: int | None
    ) -> set[str]:
        """Commit each bill in its own transaction. Returns the keys that failed."""
        failed: set[str] = set()
        for key, snap in snaps:
            try:
                done = committer.commit_snapshot(
                    self.conn,
                    snap,
                    run_id=self.run_id,
                    run_kind=kind,
                    raw_object_id=raw_id,
                    timezone=TZ,
                )
            except Exception as e:  # one bad bill must not stop the run
                self.conn.rollback()
                self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                failed.add(key)
                continue
            self.counts["changed" if done.changed else "unchanged"] += 1
            self.counts["events"] += done.recorded
        return failed

    def work(self) -> None:
        state = self.state
        self.assembly(self.kind)
        if not state.assembly:
            raise FetchFailed(f"{parse.ASSEMBLIES_URL}: no assembly")
        ensure_nd(self.conn, state.assembly)
        got = self.files(self.kind)
        if got is None:
            return
        bills, rolls = got
        ids = self.sink(RawObject(RawRef(SOURCE, f"{state.assembly}/files", {}), (bills, rolls)))
        raw_id = ids.get("bills")
        digests = parse.bill_digests(bills.body, rolls.body)
        self.counts["bills_in_file"] = len(digests)
        _, snaps = parse.parse_files(bills.body, rolls.body)
        by_key = {s.source_key.split("/", 1)[1]: s for s in snaps}
        if self.kind == "backfill":
            self.backfill(digests, by_key, raw_id)
        else:
            self.live(digests, by_key, raw_id)

    def backfill(
        self, digests: dict[str, str], by_key: dict[str, BillSnapshot], raw_id: int | None
    ) -> None:
        state = self.state
        if not state.backfill:
            state.backfill = True
            save_cursor(self.conn, SOURCE, ND, state.cursor())
        todo = sorted((k for k in digests if k not in state.digests), key=_order)
        self.counts["bills"] = len(todo)
        for i in range(0, len(todo), BACKFILL_CHUNK):
            chunk = todo[i : i + BACKFILL_CHUNK]
            failed = self.commit(((k, by_key[k]) for k in chunk), "backfill", raw_id)
            for key in chunk:
                if key in failed:
                    if key not in state.silent:
                        state.silent.append(key)
                else:
                    state.digests[key] = digests[key]
            save_cursor(self.conn, SOURCE, ND, state.cursor())
        state.backfill = False

    def live(
        self, digests: dict[str, str], by_key: dict[str, BillSnapshot], raw_id: int | None
    ) -> None:
        state = self.state
        silent = [k for k in state.silent if k in digests]
        changed = sorted(
            (k for k in digests if state.digests.get(k) != digests[k] and k not in silent),
            key=_order,
        )
        self.counts["bills"] = len(changed) + len(silent)
        failed = self.commit(((k, by_key[k]) for k in changed), "live", raw_id)
        failed_silent = self.commit(((k, by_key[k]) for k in silent), "backfill", raw_id)
        for key in changed + silent:
            if key not in failed and key not in failed_silent:
                state.digests[key] = digests[key]
        state.silent = sorted(failed_silent, key=_order)
        # Bills the file no longer lists: forget them, so a bill that comes back is read again.
        for key in set(state.digests) - set(digests):
            state.digests.pop(key)
        if failed or failed_silent:
            # Read both files again at the next start, so the failed bills are retried.
            for name in ("bills", "roll_call"):
                state.validators.pop(parse.assembly_url(state.assembly, name), None)
        self.counts["silent"] = len(state.silent)


class FilesProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the three files
    the run reads first, `assemblies.json` and the current assembly's `bills.json` and
    `roll_call.json`. The host sends `Last-Modified` and no ETag, so a quiet poll costs three
    304s. A 200 whose bytes are the last ones seen is not a change (a mtime bump alone must not
    wake a run); the run tells the probe the assembly it read (`note`), so a new assembly moves
    the watch with it."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.assembly = ""
        self.state = fast.SourceProbe()

    def note(self, assembly: str) -> None:
        self.assembly = assembly

    def __call__(self, client: Any) -> bool:
        assembly = self.assembly or parse.current_assembly(fast.local_today(self._now(), TZ))
        return self.state.changed(
            client,
            [
                parse.ASSEMBLIES_URL,
                parse.assembly_url(assembly, "bills"),
                parse.assembly_url(assembly, "roll_call"),
            ],
        )


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[str], None] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, ND).value
    state = State.load(cursor)
    session = fast.in_session(conn, ND, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("nd-legis"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill) else "live"

    def make_context(
        conn: Any,
        client: CountingClient,
        store: RawStore,
        run_id: int,
        kind: RunKind,
        now: datetime,
        today: Any,
        session: bool,
    ) -> _Run:
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        ctx.work()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, ND, state.cursor())
        if note is not None:
            note(state.assembly)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=ND,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def main(argv: list[str]) -> int:
    probe = FilesProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.nd_legis.live",
        run=lambda conn, client, store: run_live(conn, client, store, note=probe.note),
        probe=probe,
        jurisdiction_id=ND,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
