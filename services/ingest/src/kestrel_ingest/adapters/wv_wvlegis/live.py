"""The West Virginia hearings runner (K-516, decision 0566).

    python -m kestrel_ingest.adapters.wv_wvlegis.live

Cron starts it every 15 minutes. Each due start reads the interim committee schedule and the
House and Senate recent agenda pages, writes every meeting through `commit_meeting`, and marks
a future meeting that leaves the list cancelled. Its first load has no cursor, so it is a
backfill: it writes the meetings and records no event (rule 5). It owns no bills; Open States
stays the bill source, so the registry entry is `primary=False` (decision 0149).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.wv_wvlegis import hearings
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult


def run(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    return hearings.run_live(
        conn, CountingClient(client), store, idle_every=idle_every("wv-wvlegis")
    )


class ScheduleProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the House and
    Senate recent-agenda pages and the two weeks of the interim schedule, the pages a live run
    reads first. The site sends no validators, so `SourceProbe` compares SHA-256; a quiet poll
    costs four small pages and writes nothing."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Any) -> bool:
        today = fast.local_today(self._now(), hearings.TZ)
        urls = [hearings.HOUSE_RECENT, hearings.SENATE_RECENT]
        urls += [
            hearings.interim_url(today + timedelta(days=7 * week))
            for week in range(hearings.LIVE_WEEKS)
        ]
        return self.state.changed(client, urls)


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=hearings.SOURCE,
        module="kestrel_ingest.adapters.wv_wvlegis.live",
        run=run,
        probe=ScheduleProbe(),
        jurisdiction_id=hearings.JURISDICTION,
        timezone=hearings.TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
