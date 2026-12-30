"""Run the text jobs that are due: `fetch_text`, `diff_versions`, `summarize`, `related_bills`,
`parse_enactment`, then `compare_bills`, `summarize_detail` and `policy_direction`. Each
run also records the session law dates that have arrived (`after_enactment.record_due_dates`).

    python -m kestrel_ingest.text.worker --no-fetch --no-related --budget-minutes 15

Cron leaves fetches to the slot-free fleet and finishes the current job at the deadline.
Manual runs without --no-fetch also handle fetch_text.

* Connects as the normalizer (KESTREL_NORMALIZER_DATABASE_URL), the only writer of core.
* Stores payloads and text in R2 when R2_ACCOUNT_ID is set, else in KESTREL_RAW_DIR.
* Fetches with the rule 13 User-Agent, so it needs KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL.
* Claims summarize jobs only when SUMMARY_MODEL_API_KEY is set; without it they wait.
* Runs summarize_detail jobs, in a pass of their own, at most DETAIL_SUMMARY_RUN_LIMIT per
  invocation and DETAIL_SUMMARY_DAILY_LIMIT in any 24 hours (decision 0065); the rest wait.
* Runs compare_bills jobs (readers' comparison requests) in a pass of their own before the
  detail pass, at most COMPARE_RUN_LIMIT per invocation and COMPARE_DAILY_LIMIT in any 24 hours
  (decision 0069).

Each invocation is one `ingest.runs` row (adapter 'bill-text'), which the raw payloads cite.

    python -m kestrel_ingest.text.worker --fetch-only

runs only `fetch_text` and `diff_versions` jobs (decision 0075).

    python -m kestrel_ingest.text.worker --related-only

runs only `related_bills` jobs (K-893, decision 0796): the priority-9 signature rebuild queued by
decision 0763. A related job is CPU and database only, with no rate-limited host, so this runner
spreads no hosts, runs no model passes, and records no due dates. The main text worker still runs
related_bills jobs too; jobs are claimed with row locks, so two workers never run one.

The connection is a `lease.LeasedConnection` (K-288, decision 0366): a site that is slow to
answer, a robots.txt read, or a model call that outlasts `GRACE` seconds with no transaction
open gives the connection back, and the next statement opens it again. A quick fetch keeps it, so
the usual fetch and its writes pay one connection.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

from kestrel_ingest.db import connect
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.jobs import Handler, Job, PermanentJobError, pause_host, run_pending
from kestrel_ingest.lease import LeasedConnection
from kestrel_ingest.pipeline.raw_store import LocalRawStore, R2RawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text import after_enactment, compare, detail, direction, related
from kestrel_ingest.text.fetch import SOURCE, Fetcher, TextStore, diff_pair, fetch_text
from kestrel_ingest.text.hosts import (
    NO_ANSWER_PAUSE_MINUTES,
    NO_ANSWER_TRIES,
    SiteNotAnswering,
    pause_note,
)
from kestrel_ingest.text.summarize import GeminiModel, SummaryModel, summarize

# Seconds a network wait may last before the lease gives the idle connection back. Longer than a
# usual PDF download (one to three seconds), so most fetches keep their connection; a slow site
# and a model call (ten seconds or more) do not hold one.
GRACE = 5.0


class TextModel(SummaryModel, detail.DetailModel, Protocol):
    """The summary model: plain text for summaries, JSON for detailed summaries."""


def _waiting(lease: LeasedConnection | None) -> AbstractContextManager[None]:
    return lease.waiting() if lease is not None else nullcontext()


class LeasedFetcher:
    """A fetcher whose requests run inside the lease's `waiting()`: a long one gives the idle
    database connection back. Other attributes (`allowed`, which may read robots.txt) pass
    through, and a callable one waits the same way."""

    def __init__(self, inner: Any, lease: LeasedConnection | None) -> None:
        self.inner = inner
        self.lease = lease

    def get(self, url: str, **kw: Any) -> Response:
        with _waiting(self.lease):
            result: Response = self.inner.get(url, **kw)
        return result

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self.inner, name)
        if not callable(attr):
            return attr

        def waited(*args: Any, **kw: Any) -> Any:
            with _waiting(self.lease):
                return attr(*args, **kw)

        return waited


class LeasedModel:
    """The summary model, each call inside the lease's `waiting()`."""

    def __init__(self, inner: TextModel, lease: LeasedConnection | None) -> None:
        self.inner = inner
        self.lease = lease
        self.name = inner.name

    def generate(self, prompt: str) -> str:
        with _waiting(self.lease):
            return self.inner.generate(prompt)

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
        with _waiting(self.lease):
            return self.inner.generate_json(prompt, schema)


def leased(url: str) -> LeasedConnection:
    """The text runners' connection (decision 0366)."""
    return LeasedConnection(lambda: connect(url), grace=GRACE)


def handlers(
    conn: Any,
    store: TextStore,
    fetcher: Fetcher,
    run_id: int,
    model: TextModel | None,
    tally: dict[str, int] | None = None,
) -> dict[str, Handler]:
    def on_fetch(job: Job) -> None:
        try:
            done = fetch_text(conn, store, fetcher, run_id, str(job.payload["version_id"]))
        except SiteNotAnswering as e:
            # The site did not answer (decision 0293): hold its other fetches, and give this
            # one NO_ANSWER_TRIES tries in place of the usual six.
            conn.rollback()
            pause_host(conn, e.url, NO_ANSWER_PAUSE_MINUTES, pause_note(e.url))
            if job.attempts >= NO_ANSWER_TRIES:
                raise PermanentJobError(str(e)) from e
            raise
        if done.coarse and tally is not None:
            # Changed pieces a diff left whole, past its work budget (decision 0286).
            tally["coarse_diffs"] = tally.get("coarse_diffs", 0) + done.coarse

    def on_diff(job: Job) -> None:
        diff_pair(conn, store, str(job.payload["from"]), str(job.payload["to"]))

    def on_summarize(job: Job) -> None:
        assert model is not None
        summarize(conn, store, model, str(job.payload["version_id"]))

    def on_related(job: Job) -> None:
        notify = bool(job.payload.get("notify", True))
        related.related_bills(conn, store, str(job.payload["bill_id"]), notify=notify)

    def on_enactment(job: Job) -> None:
        after_enactment.parse_enactment(conn, store, str(job.payload["version_id"]))

    out: dict[str, Callable[[Job], None]] = {
        "fetch_text": on_fetch,
        "diff_versions": on_diff,
        related.KIND: on_related,
        after_enactment.KIND: on_enactment,
    }
    if model is not None:
        out["summarize"] = on_summarize
    return out


# The jobs an extra (--fetch-only) worker runs: no model calls, so no daily limits.
FETCH_KINDS = frozenset({"fetch_text", "diff_versions"})

# The job a --related-only worker runs (K-893, decision 0796): the priority-9 signature rebuild.
RELATED_KINDS = frozenset({related.KIND})


def detail_handlers(conn: Any, store: TextStore, model: TextModel) -> dict[str, Handler]:
    def on_detail(job: Job) -> None:
        detail.summarize_detail(conn, store, model, str(job.payload["version_id"]))

    return {detail.KIND: on_detail}


def direction_handlers(conn: Any, model: TextModel) -> dict[str, Handler]:
    def on_direction(job: Job) -> None:
        direction.classify(conn, model, str(job.payload["bill_id"]))

    return {direction.KIND: on_direction}


def compare_handlers(conn: Any, model: TextModel) -> dict[str, Handler]:
    def on_compare(job: Job) -> None:
        compare.compare_bills(conn, model, [str(b) for b in job.payload["bill_ids"]])

    return {compare.KIND: on_compare}


def progress(label: str, snapshot: Callable[[], dict[str, int]], finished: threading.Event) -> None:
    """Keep logging even while the main thread waits on a single job."""
    while not finished.wait(300):
        print(f"{label} progress: {snapshot()}", flush=True)


def run(
    conn: Any,
    store: TextStore,
    fetcher: Fetcher,
    model: TextModel | None,
    *,
    detail_limit: int | None = None,
    compare_limit: int | None = None,
    fetch_only: bool = False,
    related_only: bool = False,
    limit: int = 1000,
    no_fetch: bool = False,
    no_related: bool = False,
    budget_minutes: float = 15,
) -> dict[str, int]:
    """Run every due text job, with `fetch_only` only the fetch and diff jobs, or with
    `related_only` only the related_bills jobs (K-893, decision 0796): no host spreading, no
    model passes, and no due-date recording. `detail_limit` and `compare_limit` replace the
    allowances (tests only).

    The scheduled worker (decision 0800) passes `no_fetch` (the fleet fetches; only fetch_text
    jobs with no host, which the fleet cannot claim, are settled here) and `no_related` (the
    live-lane related runner drains the rebuild), and stops claiming after `budget_minutes`.
    The due-date recording always runs: it is one query and a few writes."""
    deadline = monotonic() + budget_minutes * 60

    def expired() -> bool:
        return not related_only and monotonic() >= deadline

    counts: dict[str, int] = {}
    run_id = start_run(conn, SOURCE, None, "live")
    finished = threading.Event()
    threading.Thread(
        target=progress, args=("text jobs", counts.copy, finished), daemon=True
    ).start()
    try:
        tally: dict[str, int] = {}
        kinds = handlers(conn, store, fetcher, run_id, model, tally)
        if related_only:
            kinds = {k: v for k, v in kinds.items() if k in RELATED_KINDS}
        elif fetch_only:
            kinds = {k: v for k, v in kinds.items() if k in FETCH_KINDS}
        hostless: dict[str, Handler] = {}
        if not related_only and not fetch_only:
            if no_fetch:
                hostless = {"fetch_text": kinds.pop("fetch_text")}
            if no_related:
                kinds = {k: v for k, v in kinds.items() if k not in RELATED_KINDS}
        model_passes = model is not None and not fetch_only and not related_only
        if model_passes and model is not None:
            # Readers' compare_bills jobs first (at most COMPARE_RUN_LIMIT a run), so a long
            # summarize backlog in the main pass cannot spend the budget first (decision 0800).
            left = compare.allowance(conn) if compare_limit is None else compare_limit
            if left > 0:
                run_pending(
                    conn, compare_handlers(conn, model), limit=left, stop=expired, counts=counts
                )
        # Fetch jobs from sites whose request slot is free come first (decision 0093). The
        # related-only runner has no host, so it takes the plain claim order.
        run_pending(
            conn,
            kinds,
            limit=limit,
            spread_hosts="fetch_text" in kinds,
            stop=expired,
            counts=counts,
        )
        if hostless and not expired():
            run_pending(conn, hostless, limit=limit, stop=expired, counts=counts, hostless=True)
        if model_passes and model is not None and not expired():
            passes = [
                (
                    detail.allowance(conn) if detail_limit is None else detail_limit,
                    detail_handlers(conn, store, model),
                ),
                (detail.RUN_LIMIT, direction_handlers(conn, model)),
            ]
            for left, kinds in passes:
                if left > 0 and not expired():
                    run_pending(conn, kinds, limit=left, stop=expired, counts=counts)
        for k, v in tally.items():
            counts[k] = counts.get(k, 0) + v
        if not fetch_only and not related_only:
            # K-68: the effective and expiry dates that have arrived (decision 0256).
            dated = after_enactment.record_due_dates(conn, run_id)
            if dated:
                counts["date_events"] = dated
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    finally:
        finished.set()
    # A retry still pending, a dead job, or a lost lease means some text did not land.
    unfinished = any(counts.get(k) for k in ("pending", "dead", "lost"))
    finish_run(conn, run_id, "partial" if unfinished else "succeeded", counts, [])
    return counts


def _normalizer_url() -> str:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{db}"


def _store() -> TextStore:
    if os.environ.get("R2_ACCOUNT_ID"):
        return R2RawStore.from_env()
    return LocalRawStore(Path(os.environ.get("KESTREL_RAW_DIR", "data/raw")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the text jobs that are due.")
    parser.add_argument(
        "--fetch-only", action="store_true", help="only fetch_text and diff_versions jobs"
    )
    parser.add_argument(
        "--related-only", action="store_true", help="only related_bills jobs (decision 0796)"
    )
    parser.add_argument(
        "--limit", type=int, default=1000, help="run at most this many jobs, then exit"
    )
    parser.add_argument("--no-fetch", action="store_true", help="leave fetch_text to the fleet")
    parser.add_argument(
        "--no-related", action="store_true", help="leave related_bills to the related runner"
    )
    parser.add_argument(
        "--budget-minutes",
        type=float,
        default=15,
        help="finish the current job after this many minutes (except related-only)",
    )
    args = parser.parse_args(argv)
    conn = leased(_normalizer_url())
    fetcher = LeasedFetcher(PoliteClient(live_user_agent()), conn)
    try:
        found = None if (args.fetch_only or args.related_only) else GeminiModel.from_env()
        model = None if found is None else LeasedModel(found, conn)
        counts = run(
            conn,
            _store(),
            fetcher,
            model,
            fetch_only=args.fetch_only,
            related_only=args.related_only,
            limit=args.limit,
            no_fetch=args.no_fetch,
            no_related=args.no_related,
            budget_minutes=args.budget_minutes,
        )
    finally:
        conn.close()
    print(f"text jobs: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
