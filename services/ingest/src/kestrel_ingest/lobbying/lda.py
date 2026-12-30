"""Federal lobbying filings from LDA.gov (K-246, decision 0324).

    python -m kestrel_ingest.lobbying.lda [--hours 0.9] [--year 2025 ...] [--no-backfill]
        [--link-all]

The Senate Office of Public Records publishes every LD-1 registration and LD-2 quarterly
report through the LDA.gov REST API. Kestrel reads it anonymously: no key, at most 15 requests
a minute (its robots.txt Crawl-delay is 4 seconds; we wait MIN_INTERVAL). Each page of 25
filings is stored in R2 with its ingest.raw_objects row before it is parsed (rule 3).

A run does two things, each its own ingest.runs row:

1. Live: every filing posted since the last one seen, less an hour of overlap
   (`filing_dt_posted_after`, oldest first). Filings already stored unchanged write nothing
   (rule 4). The cursor's `posted_through` moves to the newest posting read.
2. Backfill: the filings of each year of the last two Congresses, page by page in posting
   order, resuming at the page after the last one stored (cursor `years`). It stops at the
   deadline and continues on the next run; a year is done when its last page is read. The
   whole backfill is about 15,000 pages, so 17 hours at the anonymous rate.

A live read records `lobbying.reported` for an organization that names a bill first (K-1041,
decision 0911), but not before the first load has read every year it needs: until then a filing
that looks new may be history, so the cursor holds no `baseline` and the live read is as silent as
the backfill (rule 5). A page's filings, links and events commit together. Each
page ends by linking bill mentions to stored bills and re-syncing core.lobby_bill_links. The
linking looks only at the page's new filings and the bills changed since its marker, and once a
day at every unlinked mention (decision 0871); `--link-all` does that now.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any, Protocol
from urllib.parse import urlencode

from kestrel_ingest.backfill.rawstore import RawStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import events, rollups, source_lock
from kestrel_ingest.lobbying import lda_store as store
from kestrel_ingest.lobbying.lda_parse import (
    Filing,
    PageError,
    congress_of_year,
    parse_issue_codes,
    parse_page,
)
from kestrel_ingest.orgs import OrgMatcher
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

ADAPTER = "us-lda"
SOURCE = "lda-gov"
API = "https://lda.gov/api/v1/"
PAGE_SIZE = 25  # the API's maximum
MIN_INTERVAL = 4.2  # seconds between requests: 15 a minute is the anonymous limit
OVERLAP = timedelta(hours=1)
RETRIES = 3  # a 429 or 5xx answer waits RETRY_WAIT seconds and asks again
RETRY_WAIT = 60.0


class Client(Protocol):
    def get(self, url: str) -> Response: ...


def filings_url(**params: Any) -> str:
    return f"{API}filings/?" + urlencode(
        {**params, "ordering": "dt_posted", "page_size": PAGE_SIZE}
    )


def year_url(year: int, page: int) -> str:
    return filings_url(filing_year=year, page=page)


def posted_url(after: datetime, page: int) -> str:
    return filings_url(filing_dt_posted_after=after.isoformat(timespec="seconds"), page=page)


ISSUES_URL = f"{API}constants/filing/lobbyingactivityissues/"


def backfill_years(day: date) -> list[int]:
    """The years of the current Congress and the one before it: 2023 to 2026 in 2026."""
    first = 1789 + 2 * (congress_of_year(day.year) - 2)
    return list(range(first, day.year + 1))


def fetch(conn: Any, run: Run, client: Client, raw_store: RawStore, url: str,
          sleep: Any = time.sleep) -> tuple[Response, int]:  # fmt: skip
    """GET with retries on 429 and 5xx. Every answer is stored before it is read."""
    for attempt in range(RETRIES + 1):
        resp = client.get(url)
        raw = record_raw(conn, raw_store, run.id, SOURCE, url, resp.body, resp.status,
                         resp.media_type)  # fmt: skip
        conn.commit()
        run.counts["fetched"] += 1
        if resp.status != 429 and resp.status < 500 or attempt == RETRIES:
            return resp, raw.id
        run.counts["retried"] += 1
        sleep(RETRY_WAIT)
    raise AssertionError("unreachable")


class Loader:
    """Writes pages for one run, sharing the org matcher and the links still to re-sync."""

    def __init__(
        self, conn: Any, run: Run, client: Client, raw_store: RawStore, *, link_all: bool = False,
        quiet: bool = False,
    ) -> None:  # fmt: skip
        self.quiet = quiet or run.is_backfill  # history: no event of any kind (rule 5)
        self.link_all = link_all  # the next page tries every unlinked mention
        self.written: set[str] = set()  # filings written and not yet linked
        self.conn, self.run, self.client, self.raw_store = conn, run, client, raw_store
        self.orgs = OrgMatcher("lda")
        self.affected: store.Affected = set()

    def page(self, url: str) -> tuple[str | None, datetime | None] | None:
        """Reads one page. Returns (next page URL, newest posting on it), or None on failure."""
        run = self.run
        resp, raw_id = fetch(self.conn, run, self.client, self.raw_store, url)
        if resp.status != 200:
            run.error(url, f"HTTP {resp.status}")
            return None
        try:
            page = parse_page(resp.body)
        except PageError as e:
            run.error(url, str(e))
            return None
        for where, why in page.errors:
            run.error(f"filing {where}", why)
        cur = self.conn.cursor()
        added: dict[str, bool] = {}  # filings first stored on this page: is it an original?

        def write(f: Filing, tried: list[int]) -> None:
            if tried:
                self.orgs.forget()  # the rollback may have taken orgs the matcher remembers
            tried.append(1)
            outcome = store.upsert_filing(
                cur, f, self.orgs, raw_id, run.id, self.affected, backfill=self.quiet
            )
            run.counts[outcome] += 1
            if outcome != "unchanged":
                self.written.add(f.uuid)
                run.counts["mentions"] += sum(len(a.mentions) for a in f.activities)
            if outcome == "added":
                added[f.uuid] = not f.amendment

        for f in page.filings:
            # Tried again after a deadlock: a filing skipped for one would lose its alert.
            if not run.attempt(f"filing {f.uuid}", partial(write, f, [])):
                self.orgs.forget()
                added.pop(f.uuid, None)
        run.counts["mentions_linked"] += store.link_mentions(
            cur, self.affected, self.written, full=self.link_all
        )
        run.counts["registration_links"] += store.sync_registrations(cur, self.affected)
        # No run id on a quiet read: nothing is new enough to alert on (rule 5).
        written, removed = store.sync_links(cur, self.affected, None if self.quiet else run.id)
        run.counts["links_written"] += written
        run.counts["links_removed"] += removed
        new = [u for u, original in added.items() if original]
        if new and not self.quiet:
            found = [
                events.Named(bill_id=b, org_id=o, org_name=name, kind=kind, url=url)
                for b, o, name, kind, url in store.first_named(cur, new, added)
            ]
            for k, n in events.record_lobbying(cur, found, "lda", run.id).items():
                run.counts[k] += n
        for how, n in self.orgs.counts.items():
            run.counts[f"orgs_{how}"] += n
        self.orgs.counts.clear()
        self.conn.commit()
        self.written.clear()
        self.link_all = False
        newest = max((f.posted_at for f in page.filings), default=None)
        return page.next_url, newest


def has_baseline(value: dict[str, Any]) -> bool:
    """Whether the first load has read the history a first naming is judged against: every year
    of the two Congresses. Kept in the cursor once true, so a new year never silences the read."""
    if value.get("baseline"):
        return True
    years = value.get("years", {})
    through = datetime.fromisoformat(value["posted_through"]).date()
    return all(years.get(str(y), {}).get("done") for y in backfill_years(through))


def run_live(
    conn: Any,
    client: Client,
    raw_store: RawStore,
    cursor: Cursor,
    *,
    link_all: bool = False,
    daily: bool = True,
) -> Run:
    """Every filing posted since the cursor's `posted_through`. The 10-minute poll
    (`kestrel_ingest.lobby_poll`) leaves the issue codes and the repair of the registration links
    to the daily run (K-1041)."""
    # A page commits its filings and their links together (decision 0871): no commit between.
    run = Run(conn, ADAPTER, "live", US, commit_every=None)
    conn.commit()
    status = None
    try:
        since = datetime.fromisoformat(cursor.value["posted_through"])
        baseline = has_baseline(cursor.value)
        loader = Loader(conn, run, client, raw_store, link_all=link_all, quiet=not baseline)
        resp = fetch(conn, run, client, raw_store, ISSUES_URL)[0] if daily else None
        if resp is not None and resp.status == 200:
            run.counts["issue_codes"] += store.upsert_issue_codes(
                conn.cursor(), parse_issue_codes(resp.body)
            )
            conn.commit()
        newest, page, url = since, 1, posted_url(since - OVERLAP, 1)
        while True:
            got = loader.page(url)
            if got is None:
                status = "failed"
                break
            nxt, seen = got
            newest = max(newest, seen or newest)
            if nxt is None:
                break
            page += 1
            url = posted_url(since - OVERLAP, page)
        if daily:
            run.counts["registration_links"] += store.sync_registrations(conn.cursor(), None)
            conn.commit()
        if status is None:
            value = {**cursor.value, "posted_through": newest.isoformat()}
            if baseline:
                value["baseline"] = True
            save_cursor(conn, ADAPTER, US, Cursor(value))
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
    return run


def run_backfill(conn: Any, client: Client, raw_store: RawStore, years: Iterable[int],
                 deadline: float) -> Run | None:  # fmt: skip
    """Continues each unfinished year until the deadline. None when every year is done."""
    cursor = load_cursor(conn, ADAPTER, US)
    done: dict[str, Any] = dict(cursor.value.get("years", {}))
    todo = [y for y in years if not done.get(str(y), {}).get("done")]
    if not todo:
        return None
    run = Run(conn, ADAPTER, "backfill", US, commit_every=None)
    conn.commit()
    status = None
    try:
        loader = Loader(conn, run, client, raw_store)
        for year in todo:
            state = dict(done.get(str(year), {}))
            page = int(state.get("page", 0)) + 1
            while time.monotonic() < deadline:
                got = loader.page(year_url(year, page))
                if got is None:
                    status = "failed"
                    break
                state["page"] = page
                if got[0] is None:
                    state["done"] = True
                done[str(year)] = state
                cursor = load_cursor(conn, ADAPTER, US)
                save_cursor(conn, ADAPTER, US, Cursor({**cursor.value, "years": done}))
                if state.get("done"):
                    break
                page += 1
            if status or time.monotonic() >= deadline:
                break
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
    return run


def run_all(conn: Any, client: Client, raw_store: RawStore, *, hours: float,
            years: list[int] | None = None, backfill: bool = True,
            now: datetime | None = None, link_all: bool = False) -> list[Run]:  # fmt: skip
    """One scheduled run: the live read, then as much backfill as the time allows."""
    deadline = time.monotonic() + hours * 3600
    now = now or datetime.now(UTC)
    cursor = load_cursor(conn, ADAPTER, US)
    if "posted_through" not in cursor.value:
        # The first run: the backfill reads everything posted before now, the live read the rest.
        cursor = Cursor({**cursor.value, "posted_through": now.isoformat()})
        save_cursor(conn, ADAPTER, US, cursor)
    runs = [run_live(conn, client, raw_store, cursor, link_all=link_all)]
    if backfill:
        found = run_backfill(conn, client, raw_store, years or backfill_years(now.date()), deadline)
        if found is not None:
            runs.append(found)
    return runs


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.lobbying.lda")
    parser.add_argument("--hours", type=float, default=0.9, help="backfill time limit")
    parser.add_argument(
        "--year", type=int, action="append", help="backfill years; default: two Congresses"
    )
    parser.add_argument("--no-backfill", action="store_true")
    parser.add_argument("--link-all", action="store_true", help="try every unlinked bill mention")
    args = parser.parse_args(list(argv) if argv is not None else None)

    with source_lock.daily(ADAPTER):
        worst = _read(args)
    # The public pages read rollups, not these rows (K-939, decision 0840). The source is free
    # meanwhile: a rollup reads the database, not LDA.gov.
    rollups.refresh_quietly(source=(US, ADAPTER))
    return worst


def _read(args: argparse.Namespace) -> int:
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect()
    try:
        client = PoliteClient(
            live_user_agent(), min_interval=MIN_INTERVAL, accept="application/json"
        )
        runs = run_all(conn, client, default_store(), hours=args.hours, years=args.year,
                       backfill=not args.no_backfill, link_all=args.link_all)  # fmt: skip
        worst = 0
        for run in runs:
            counts = dict(run.counts)
            print(
                f"run {run.id} {ADAPTER} ({run.kind}): {counts} errors={len(run.errors)}",
                flush=True,
            )
            for e in run.errors[:20]:
                print(f"  {e['where']}: {e['message']}", file=sys.stderr)
            worst = max(worst, 1 if run.errors else 0)
        return worst
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
