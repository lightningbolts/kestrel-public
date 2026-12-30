"""The DC Council hearings runner (K-516, decision 0566).

    python -m kestrel_ingest.adapters.dc_lims.live

Cron starts it every 15 minutes. Each due start reads the Council's events API for today back
two weeks and four months ahead, writes every hearing through `commit_meeting`, and marks a
future hearing that leaves the list cancelled. Its first load has no cursor, so it is a
backfill: it writes the hearings and records no event (rule 5). It owns no bills; Open States
stays the bill source, so the registry entry is `primary=False` (decision 0149).

Decision 0045 keeps `lims.dccouncil.gov` off limits (robots.txt disallows every agent); this
runner reads `dccouncil.gov`, the Council's own public site, which allows it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.dc_lims import hearings
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult


def run(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    return hearings.run_live(
        conn, CountingClient(client), store, idle_every=idle_every("dc-council")
    )


class EventsProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the first page
    of the events window the live run reads first (today back two weeks, four months ahead).
    The JSON has no per-request stamp, so its bytes say whether a hearing was added or edited;
    a new local day's window is a change even before its bytes differ."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), hearings.TZ)
        url = hearings.events_url(today - hearings.LIVE_BEHIND, today + hearings.LIVE_AHEAD, 1)
        if self.day is None:
            self.day = today
            self.state.check(client, url)  # the start run just read it: a baseline
            return False
        changed = today != self.day
        self.day = today
        return self.state.changed(client, [url]) or changed


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=hearings.SOURCE,
        module="kestrel_ingest.adapters.dc_lims.live",
        run=run,
        probe=EventsProbe(),
        jurisdiction_id=hearings.JURISDICTION,
        timezone=hearings.TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
