"""The New Jersey bill runner (K-117, decision 0234).

    python -m kestrel_ingest.adapters.nj_njleg.bills_live

Cron starts it every hour, a few minutes after the legislature rebuilds its database. Each start
sends one conditional GET for each open Legislature's text database (`bills.text_zip_url`). An
unchanged file answers 304: nothing is stored and only the run log is written (rule 4). A file
whose bill tables match the last one's (a rebuild that changed only the member biographies)
writes nothing either. A changed file is stored raw first (rule 3), then parsed, and each bill
whose snapshot hash differs from the one the cursor holds goes through the shared committer
(`pipeline.commit`), which writes the bill, its actions, versions, and sponsors, and records the
events (rule 26).

* The adapter is New Jersey's primary source (`fast.registry`): Open States only fills empty
  bill fields, and adds no actions, because this file holds the whole history in the
  legislature's own words (decision 0234).
* The vote reader (`nj_njleg.live`, decision 0096) still writes the floor roll calls.
* The first read of a Legislature is a backfill run: no events, no alerts (rule 5). It saves
  progress every `SAVE_EVERY` bills, and a stopped backfill starts again as a backfill and
  skips the bills already written. A bill that failed in the backfill is written silently when
  a later run succeeds with it.
* A bill that fails is logged in the run's errors. The file's validators are then dropped, so
  the next start reads the file again and retries it.
* A Legislature is open in its two years and the January after them.

Requests go through PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second
per host shared across machines (decision 0079).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.nj_njleg.bills import (
    NJ,
    SOURCE,
    parse_text_zip,
    session_of,
    tables_sha256,
    text_zip_url,
)
from kestrel_ingest.adapters.nj_njleg.parse import TZ, session_years
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

MODULE = "kestrel_ingest.adapters.nj_njleg.bills_live"
SAVE_EVERY = 500  # bills between saved backfill progress


def open_sessions(today: date) -> list[str]:
    """The Legislatures whose files can still change: the sitting one, and in the January a new
    Legislature starts, the one before it too."""
    current = session_of(today.year)
    found = [current]
    if today.month == 1 and session_years(current)[0] == today.year:
        found.insert(0, str(int(current) - 1))
    return found


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def ensure_session(conn: Any, identifier: str) -> None:
    """The Legislature's core.sessions row, when no source has written it yet. It starts on the
    second Tuesday of January of its first year (N.J. Const. art. IV, s. I, par. 3)."""
    start = session_years(identifier)[0]
    first = date(start, 1, 1)
    tuesday = first.toordinal() + (1 - first.weekday()) % 7 + 7
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'regular', true, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (NJ, identifier, f"{_ordinal(int(identifier))} Legislature", date.fromordinal(tuesday)),
    )
    conn.commit()


def digest(snap: Any) -> str:
    return content_hash(normalize(snap)).hex()[:16]


def _work(
    session: str,
    state: dict[str, Any],
    validators: dict[str, dict[str, str]],
    save: Any,
) -> Any:
    url = text_zip_url(session)

    def work(ctx: RunContext) -> None:
        backfill = ctx.kind == "backfill"
        started = datetime.now(UTC).isoformat()
        bills: dict[str, str] = state.setdefault("bills", {})
        quiet: set[str] = set(state.get("quiet", []))
        if backfill:
            validators.pop(url, None)  # a backfill reads the whole file, finished or not
        part = fast.fetch_if_changed(ctx.client, "text", url, validators)
        if part is None:
            ctx.counts["files_unchanged"] += 1
            save()
            return
        sha = tables_sha256(part.body)
        if sha == state.get("sha") and not backfill:
            # A rebuild with the same bill tables (only another table, or nothing, changed).
            ctx.counts["files_unchanged"] += 1
            save()
            return
        ids = ctx.sink(RawObject(RawRef(SOURCE, f"{session}/{url.rsplit('/', 1)[-1]}"), (part,)))
        parsed = parse_text_zip(part.body, session)
        ctx.counts["parsed"] += len(parsed.bills)
        ctx.counts["unknown_action_rows"] += sum(parsed.unknown_codes.values())
        failed = False
        for n, snap in enumerate(parsed.bills, start=1):
            key = f"{snap.bill_type}{snap.base_number}"
            d = digest(snap)
            if bills.get(key) == d:
                ctx.counts["unchanged"] += 1
                continue
            kind: RunKind = "backfill" if backfill or key in quiet else "live"
            try:
                done = commit_snapshot(
                    ctx.conn,
                    snap,
                    run_id=ctx.run_id,
                    run_kind=kind,
                    raw_object_id=ids["text"],
                    timezone=TZ,
                )
            except Exception as e:  # one bad bill must not stop the run
                ctx.conn.rollback()
                ctx.errors.append({"ref": snap.source_key, "error": f"{type(e).__name__}: {e}"})
                failed = True
                if backfill:
                    quiet.add(key)
                continue
            bills[key] = d
            quiet.discard(key)
            ctx.counts["changed" if done.changed else "unchanged"] += 1
            ctx.counts["events"] += done.recorded
            if backfill and n % SAVE_EVERY == 0:
                state["quiet"] = sorted(quiet)
                save()
        state["quiet"] = sorted(quiet)
        if failed:
            validators.pop(url, None)  # the next start reads the file again and retries
            state.pop("sha", None)
        else:
            state["sha"] = sha
        if backfill:  # finished; a bill that failed is written silently later
            # In the same saved cursor as the last bills, so a run stopped for time at this
            # save (decision 0310) still counts its backfill as done.
            state["backfilled"] = started
        save()

    return work


def run_bills(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> list[RunResult]:
    """One cron start: for each open Legislature, a backfill run if its backfill has not
    finished, else a live run. Cursor: {"validators": {<url>: {"etag", "last_modified"}},
    "sessions": {<id>: {"backfilled": <ISO time>, "sha", "bills": {<bill>: <digest>},
    "quiet": [<bill>]}}, "checked_at": <ISO time>}."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, NJ).value
    sessions: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in dict(cursor.get("sessions") or {}).items()
    }
    validators: dict[str, dict[str, str]] = {
        str(k): dict(v) for k, v in dict(cursor.get("validators") or {}).items()
    }
    wanted = open_sessions(today)
    for identifier in wanted:
        ensure_session(conn, identifier)
    in_session = fast.in_session(conn, NJ, today)
    backfill_open = any(not sessions.get(s, {}).get("backfilled") for s in wanted)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=backfill_open,
        checked_at=cursor.get("checked_at"),
        session=in_session,
        now=now,
        idle_every=idle_every("nj-njleg-bills"),
    ):
        return []

    def save() -> None:
        value = {"validators": validators, "sessions": sessions, "checked_at": now.isoformat()}
        save_cursor(conn, SOURCE, NJ, Cursor(value))
        conn.commit()

    results = []
    for identifier in wanted:
        state = sessions.setdefault(identifier, {})
        kind: RunKind = "live" if state.get("backfilled") else "backfill"
        result = fast.run_cycle(
            conn,
            CountingClient(client),
            store,
            source=SOURCE,
            jurisdiction_id=NJ,
            kind=kind,
            now=now,
            today=today,
            session=in_session,
            work=_work(identifier, state, validators, save),
        )
        results.append(result)
    return results


class BillsProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of each open
    Legislature's text database, with its validators and last SHA-256 kept in memory. The file is
    large, but it answers a conditional GET with 304 and the legislature rebuilds it about hourly,
    so a probe costs headers and one download on a real change."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        return self.state.changed(client, [text_zip_url(s) for s in open_sessions(today)])


def main(argv: list[str]) -> int:
    options = fast.probe_args(argv)
    if argv and options is None:
        print(f"usage: python -m {MODULE} [--hours H [--every S]]", file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.http import PoliteClient, live_user_agent
    from kestrel_ingest.lease import LeasedConnection, OutOfTime

    agent = live_user_agent()
    url = fast.normalizer_url()
    conn = LeasedConnection(lambda: connect(url))  # held only while it writes (decision 0310)
    if options is not None:
        hours, every = options
        stopping, restore = fast.stop_on_sigterm()
        try:
            counts = fast.serve(
                conn,
                PoliteClient(agent),
                fast.raw_store(),
                source=SOURCE,
                jurisdiction_id=NJ,
                run=run_bills,
                probe=BillsProbe(),
                seconds=hours * 3600,
                every=every,
                timezone=TZ,
                stop=stopping.is_set,
            )
        finally:
            restore()
            conn.close()
        print(
            f"{SOURCE}: {counts['probes']} probes, {counts['changes']} changes,"
            f" {counts['runs']} runs"
        )
        return 0
    try:
        results = run_bills(conn, PoliteClient(agent), fast.raw_store())
    except OutOfTime as stop:  # the next start resumes the backfill
        results = [stop.result]
    finally:
        conn.close()
    if not results:
        print(f"{SOURCE}: not due (out of session, checked within a day)")
    for result in results:
        print(f"run {result.run_id} {SOURCE}: {result.status} {dict(result.counts)}")
        for error in result.errors[:50]:
            print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
