"""Keep the public site's shared cache warm (K-189, decision 0276).

The web app keeps each public read in a shared cache: fresh for 5 minutes, then served as it is
while it refreshes in the background, up to 1 hour for lists and dashboards and 24 hours for a
bill, vote, or person (decision 0062). Traffic is light, so a list page often goes an hour
without a reader, and the next reader waits for the full database read (2 to 5 seconds on the
Micro database). This job opens the main public pages for every legislature, one request a
second, so no entry gets that old: a request for a stale entry is answered from the cache and
starts its refresh, and the next reader gets the new value. It runs every 30 minutes, and a run
stops after 3 pages that fail or take over 5 seconds, so it never keeps a struggling database
pinned (decision 0288).

    python -m kestrel_ingest.warm [--dry-run]

Needs APP_URL (the site's address), KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL (the rule 13
User-Agent). Without APP_URL it exits and sends nothing, like the cache purge (decision 0036).
It opens no database connection: the job spaces its own requests, one a second, and the client
paces nothing itself, so no slot is reserved in ingest.host_pacing. No other Kestrel job fetches
the site.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import quote_plus

from kestrel_ingest.http import PoliteClient, live_user_agent
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS

# The sections the sitemap lists that read the database (apps/web/lib/site.ts SITEMAP_PATHS).
SECTIONS = (
    "/",
    "/people",
    "/bills",
    "/hearings",
    "/votes",
    "/executive-orders",
    "/dashboards",
    "/civic",
)

# Each legislature's default view of each list, the views a reader lands on from the state
# menus. Congress is "us".
PER_LEGISLATURE = (
    "/bills?state={abbr}",
    "/votes?state={abbr}",
    "/people?leg={abbr}",
    "/dashboards/{abbr}",
)

# The bill list's 22 topics across every legislature (BILL_TOPICS in apps/web/lib/bill-filters.ts;
# tests/test_warm.py fails when they differ). Opened last, so a run that stops early under strain
# has opened the pages readers use most (K-1033, decision 0904).
TOPICS = (
    "agriculture",
    "behavioral-health",
    "budget",
    "business",
    "children",
    "civil-rights",
    "crime",
    "education",
    "elections",
    "energy",
    "environment",
    "firearms",
    "health",
    "housing",
    "immigration",
    "insurance",
    "labor",
    "taxes",
    "technology",
    "transportation",
    "tribal",
    "veterans",
)

# Words readers compare across legislatures (K-1093, decision 0947): the site's own examples and the
# plain words of the topics above. The first reading of one takes the database many seconds, and the
# site keeps what it found for a day, so each run opens the next two, and every word comes round
# inside seven hours. Last of all: a slow one then holds up no other page.
COMPARED = (
    "abortion",
    "AI",
    "energy",
    "immigration",
    "short-term rentals",
    "agriculture",
    "budget",
    "business",
    "children",
    "civil rights",
    "crime",
    "education",
    "elections",
    "environment",
    "firearms",
    "health",
    "housing",
    "insurance",
    "labor",
    "taxes",
    "technology",
    "transportation",
    "tribal",
    "veterans",
)
COMPARED_PER_RUN = 2
RUN_SECONDS = 30 * 60

# A run that would overlap the next one stops early; cron starts it every 30 minutes
# (decision 0288), which still opens each page well inside its 1-hour stale limit.
DEADLINE_SECONDS = 13 * 60
# One page past this took a full database read, not a cache hit.
SLOW_SECONDS = 1.0
# Seconds from one request's start to the next (AGENTS.md rule 12).
INTERVAL_SECONDS = 1.0
# A page that fails or takes longer than this means the database is struggling, not just
# refreshing one entry (decision 0288).
STRAINED_SECONDS = 5.0
# A run stops after this many strained pages, so it never keeps a struggling database pinned.
MAX_STRAINED = 3


def legislatures() -> list[str]:
    return sorted(JURISDICTIONS) + ["us"]


def paths(abbrs: Iterable[str] | None = None) -> list[str]:
    """Every path to open: sections, then each legislature's pages, then each topic's bills."""
    found = list(SECTIONS)
    for abbr in abbrs if abbrs is not None else legislatures():
        found.extend(p.format(abbr=abbr) for p in PER_LEGISLATURE)
    found.extend(f"/bills?topic={topic}" for topic in TOPICS)
    return found


def compared(now: float) -> list[str]:
    """The comparison pages whose turn it is at `now` (seconds since 1970)."""
    first = int(now // RUN_SECONDS) * COMPARED_PER_RUN
    words = [COMPARED[(first + i) % len(COMPARED)] for i in range(COMPARED_PER_RUN)]
    return [f"/dashboards/topics?q={quote_plus(word)}" for word in words]


@dataclass
class Result:
    opened: int = 0
    slow: int = 0
    failed: int = 0
    skipped: int = 0  # left for the next run when the deadline came or the site was strained
    strained: int = 0  # pages that failed or took over STRAINED_SECONDS


def warm(
    base: str,
    get: Callable[[str], int],
    targets: list[str],
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    interval: float = INTERVAL_SECONDS,
    deadline: float = DEADLINE_SECONDS,
    log: Callable[[str], None] = print,
) -> Result:
    """Open each path under `base`, `interval` seconds apart. `get` returns the HTTP status (0
    for no answer); the time a page takes is measured around `get` alone, after the wait."""
    result = Result()
    start = clock()
    base = base.rstrip("/")
    last: float | None = None
    for i, path in enumerate(targets):
        if clock() - start > deadline:
            result.skipped = len(targets) - i
            log(f"deadline reached, {result.skipped} pages left for the next run")
            break
        if last is not None:
            wait = last + interval - clock()
            if wait > 0:
                sleep(wait)
        began = last = clock()
        status = get(base + path)
        took = clock() - began
        result.opened += 1
        if status != 200:
            result.failed += 1
            log(f"{path}: status {status}")
        elif took > SLOW_SECONDS:
            result.slow += 1
            log(f"{path}: {took:.1f}s")
        if status != 200 or took > STRAINED_SECONDS:
            result.strained += 1
            if result.strained >= MAX_STRAINED:
                # The database is struggling: every further page would add a read it cannot
                # finish (decision 0288). Stop and leave the rest for a later run.
                result.skipped = len(targets) - i - 1
                log(
                    f"site under strain ({result.strained} pages failed or took over "
                    f"{STRAINED_SECONDS:.0f}s), stopping; {result.skipped} pages left"
                )
                break
    return result


def _client_get(client: PoliteClient) -> Callable[[str], int]:
    def get(url: str) -> int:
        if not client.allowed(url):
            return 0
        try:
            return client.get(url).status
        except OSError:
            return 0

    return get


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.warm")
    parser.add_argument("--dry-run", action="store_true", help="print the paths and send nothing")
    args = parser.parse_args(argv)
    targets = paths() + compared(time.time())
    if args.dry_run:
        print("\n".join(targets))
        return 0
    base = os.environ.get("APP_URL", "").strip()
    if not base:
        print("APP_URL is not set; nothing sent")
        return 0
    # min_interval 0: warm() spaces the requests, so the client reserves no pacing slot in the
    # database and its wait is not counted in a page's time.
    # A broad topic's first reading can go 30 seconds between two parts of its page, and hanging up
    # would leave it unkept (K-1100).
    client = PoliteClient(live_user_agent(), min_interval=0.0, timeout=60.0)
    # Read robots.txt before the run, a full interval ahead of the first page: the client keeps
    # it, so later checks send nothing, and every request stays a second apart (rule 12).
    client.allowed(base.rstrip("/") + "/")
    time.sleep(INTERVAL_SECONDS)
    result = warm(base, _client_get(client), targets, clock=time.monotonic, sleep=time.sleep)
    print(
        f"opened {result.opened} pages: {result.slow} slow, {result.failed} failed, "
        f"{result.skipped} left"
        + (" (stopped: site under strain)" if result.strained >= MAX_STRAINED else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
