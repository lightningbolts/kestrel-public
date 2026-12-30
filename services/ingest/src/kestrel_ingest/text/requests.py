"""Readers' text requests: fetch the text of a version a reader opened, ahead of the backlog
(decision 0221).

    python -m kestrel_ingest.text.requests --hours 1
    python -m kestrel_ingest.text.requests [--for 55]

When a reader opens a bill text page and the version it shows has no text yet, the web app
inserts one `text_request` job (`apps/web/lib/data/textRequests.ts`), deduplicated per version
while it is open, as it already inserts comparison and report jobs. Cron starts this runner every
minute. Each pass:

1. Claims the due `text_request` jobs, at most `PER_PASS`, and for each version without text
   raises its pending `fetch_text` job to priority 1, or queues one at priority 1. A version
   with text, removed, unknown, on a site that answers with a bot challenge, or whose fetch
   died needs nothing. A request for a comparison raises its `diff_versions` job the same way.
2. Runs the priority-1 `fetch_text` jobs, and only those, so a request never waits behind the
   backlog. Each stores the diffs against its neighbours as it lands, as every fetch does. The
   other text workers may take them too.
   `PoliteClient` and the shared host pacing keep 1 request per second per site (rule 12).

A request a reader made becomes a fetch within a minute, and the text follows in seconds unless
the site is slow.

With `--hours` (K-288, decision 0366) the runner stays up that long, and cron starts it again
under its lock. Every `--every` seconds (default 5) it asks one cheap question, `has_work`: is a
request, or a priority-1 text or comparison job, due? Only then does it open an `ingest.runs`
row and run passes, and it closes the row once nothing is due. It also opens one row an hour
with nothing due (a heartbeat pass, which puts back the leases of runners that died). An idle
hour so writes one run and makes no request. A minute-cron `--for 55` loop wrote a run each
minute and held a job slot all the time.

With `--for` the runner repeats passes until `--for` seconds are up, then exits, in one run.

* Connects as the normalizer (KESTREL_NORMALIZER_DATABASE_URL), the only writer of core.
* Fetches with the rule 13 User-Agent, so it needs KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL.
* Writes no events and no deliveries.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from typing import Any

from kestrel_ingest.http import PoliteClient, live_user_agent
from kestrel_ingest.jobs import Job, run_pending
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text.fetch import SOURCE, Fetcher, TextStore
from kestrel_ingest.text.hosts import unreachable

KIND = "text_request"
# The priority of a reader's text job. Live runs queue at 5, the backlog at 6 to 8.
PRIORITY = 1
# Requests promoted per pass. A crawler that opens every bill makes one request per version; this
# keeps it from filling every worker with priority-1 jobs at once (decision 0221).
PER_PASS = 60
# A run opens at least this often with nothing due (seconds): the heartbeat pass.
HEARTBEAT = 3600.0
# The job kinds a pass fetches at PRIORITY; text.worker.FETCH_KINDS (a test checks they match).
PASS_KINDS = ("fetch_text", "diff_versions")

# Is anything due for a pass? Each exists is one probe of jobs_kind_claim
# (kind, priority, run_after, id) where status = 'pending', so an idle check reads a few index
# pages, in one round trip.
_HAS_WORK = (
    "select exists (select 1 from ingest.jobs where kind = 'text_request'"
    "   and status = 'pending' and run_after <= now())"
    " or exists (select 1 from ingest.jobs where kind in ('fetch_text', 'diff_versions')"
    "   and status = 'pending' and priority <= %s and run_after <= now())"
)


def has_work(conn: Any) -> bool:
    """True when a reader's request, or a job one raised, is due."""
    cur = conn.cursor()
    cur.execute(_HAS_WORK, (PRIORITY,))
    row = cur.fetchone()
    conn.commit()
    return bool(row[0])


def promote(conn: Any, version_id: str) -> str:
    """Make sure the version's text job runs next. Returns what it did: 'has_text', 'skipped',
    'dead', 'raised', 'running', or 'queued'. A version whose text job died is not fetched again
    for a reader: the page links to the official text, and `--retry-dead` stays the way to try it
    again (decision 0221)."""
    cur = conn.cursor()
    cur.execute(
        "select text_object_key is not null, removed_at is not null, url"
        " from core.bill_versions where id = %s",
        (version_id,),
    )
    row = cur.fetchone()
    if row is None or row[1] or not row[2] or unreachable(row[2]):
        conn.commit()
        return "skipped"
    if row[0]:
        conn.commit()
        return "has_text"
    key = f"fetch_text:{version_id}"
    cur.execute(
        "update ingest.jobs set priority = %s, run_after = least(run_after, now())"
        " where kind = 'fetch_text' and dedupe_key = %s and status = 'pending'"
        " and priority > %s",
        (PRIORITY, key, PRIORITY),
    )
    if cur.rowcount:
        conn.commit()
        return "raised"
    cur.execute(
        "select exists (select 1 from ingest.jobs where kind = 'fetch_text'"
        " and dedupe_key = %s and status = 'dead')",
        (key,),
    )
    if cur.fetchone()[0]:
        cur.execute(
            "select exists (select 1 from ingest.jobs where kind = 'fetch_text'"
            " and dedupe_key = %s and status in ('pending', 'running'))",
            (key,),
        )
        open_job = cur.fetchone()[0]
        conn.commit()
        return "running" if open_job else "dead"
    return _queue(conn, "fetch_text", {"version_id": version_id}, key)


def promote_diff(conn: Any, from_id: str, to_id: str) -> str:
    """Make sure the comparison a reader asked for runs next: raise its pending `diff_versions`
    job (one a workspace queued at a lower priority) to priority 1, or queue one. Returns
    'raised', 'running', or 'queued'."""
    key = f"diff_versions:{from_id}:{to_id}"
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set priority = %s, run_after = least(run_after, now())"
        " where kind = 'diff_versions' and dedupe_key = %s and status = 'pending'"
        " and priority > %s",
        (PRIORITY, key, PRIORITY),
    )
    if cur.rowcount:
        conn.commit()
        return "raised"
    return _queue(conn, "diff_versions", {"from": from_id, "to": to_id}, key)


def _queue(conn: Any, kind: str, payload: dict[str, str], key: str) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values (%s, %s::jsonb, %s, %s) on conflict do nothing",
        (kind, json.dumps(payload), key, PRIORITY),
    )
    queued = cur.rowcount == 1
    conn.commit()
    # No new row: an open job holds the key, already at priority 1 or running.
    return "queued" if queued else "running"


def run_pass(conn: Any, fetch_handlers: dict[str, Callable[[Job], None]]) -> dict[str, int]:
    """One pass: promote the due requests, then run the priority-1 text jobs."""
    outcomes: dict[str, int] = {}

    def on_request(job: Job) -> None:
        p = job.payload
        if "from" in p:
            what = "diff_" + promote_diff(conn, str(p["from"]), str(p["to"]))
        else:
            what = promote(conn, str(p["version_id"]))
        outcomes[what] = outcomes.get(what, 0) + 1

    counts = run_pending(conn, {KIND: on_request}, limit=PER_PASS)
    fetched = run_pending(
        conn, fetch_handlers, limit=PER_PASS * 2, spread_hosts=True, max_priority=PRIORITY
    )
    out = {f"request_{k}": v for k, v in counts.items()}
    out.update(outcomes)
    out.update({f"fetch_{k}": v for k, v in fetched.items()})
    return out


def run(
    conn: Any,
    store: TextStore,
    fetcher: Fetcher,
    *,
    seconds: float = 0,
    pause: float = 5,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, int]:
    """Passes until `seconds` have gone by (at least one). Returns the summed counts."""
    from kestrel_ingest.text.worker import FETCH_KINDS, handlers

    run_id = start_run(conn, SOURCE, None, "live")
    total: dict[str, int] = {}
    try:
        kinds = handlers(conn, store, fetcher, run_id, None)
        fetch_handlers = {k: v for k, v in kinds.items() if k in FETCH_KINDS}
        end = clock() + seconds
        while True:
            for k, v in run_pass(conn, fetch_handlers).items():
                total[k] = total.get(k, 0) + v
            if clock() + pause >= end:
                break
            sleep(pause)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    _close(conn, run_id, total)
    return total


def _close(conn: Any, run_id: int, total: dict[str, int]) -> None:
    unfinished = any(total.get(f"fetch_{k}") for k in ("pending", "dead", "lost"))
    finish_run(conn, run_id, "partial" if unfinished else "succeeded", total, [])


def serve(
    conn: Any,
    store: TextStore,
    fetcher: Fetcher,
    *,
    seconds: float,
    pause: float = 5,
    heartbeat: float = HEARTBEAT,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Stay up for `seconds`: check `has_work` every `pause` seconds and run passes, in one
    `ingest.runs` row, only while something is due, or once each `heartbeat` (the first check
    included). A pass that did something is followed at once by the next. Returns the summed
    counts, with `runs` and `checks`."""
    from kestrel_ingest.text.worker import FETCH_KINDS, handlers

    end = clock() + seconds
    beat = clock()
    out: dict[str, int] = {"runs": 0, "checks": 0}
    run_id: int | None = None
    total: dict[str, int] = {}
    fetch_handlers: dict[str, Callable[[Job], None]] = {}
    try:
        while True:
            work = has_work(conn)
            out["checks"] += 1
            if run_id is not None and not work:
                _close(conn, run_id, total)
                log(f"text requests: run {run_id} {total}")
                run_id = None
            if clock() >= end:
                break
            did: dict[str, int] = {}
            if run_id is None and (work or clock() >= beat):
                run_id = start_run(conn, SOURCE, None, "live")
                out["runs"] += 1
                total = {}
                beat = clock() + heartbeat
                kinds = handlers(conn, store, fetcher, run_id, None)
                fetch_handlers = {k: v for k, v in kinds.items() if k in FETCH_KINDS}
            if run_id is not None:
                did = run_pass(conn, fetch_handlers)
                for k, v in did.items():
                    total[k] = total.get(k, 0) + v
                    out[k] = out.get(k, 0) + v
            if not did:
                if clock() + pause >= end:
                    end = clock()  # one last check closes an open run
                    continue
                sleep(pause)
    except Exception as e:
        conn.rollback()
        if run_id is not None:
            error = [{"ref": "", "error": f"{type(e).__name__}: {e}"}]
            finish_run(conn, run_id, "failed", {}, error)
        raise
    if run_id is not None:  # still due at the end: the next start takes it over
        _close(conn, run_id, total)
    return out


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.text.worker import LeasedFetcher, _normalizer_url, _store, leased

    parser = argparse.ArgumentParser(description="Run readers' text requests.")
    parser.add_argument("--for", dest="seconds", type=float, default=0, help="keep polling")
    parser.add_argument(
        "--hours", type=float, default=None, help="stay up, opening a run only when work is due"
    )
    parser.add_argument("--every", type=float, default=5.0, help="seconds between checks")
    args = parser.parse_args(argv)
    conn = leased(_normalizer_url())
    fetcher = LeasedFetcher(PoliteClient(live_user_agent()), conn)
    try:
        if args.hours is not None:
            counts = serve(conn, _store(), fetcher, seconds=args.hours * 3600, pause=args.every)
        else:
            counts = run(conn, _store(), fetcher, seconds=args.seconds)
    finally:
        conn.close()
    print(f"text requests: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
