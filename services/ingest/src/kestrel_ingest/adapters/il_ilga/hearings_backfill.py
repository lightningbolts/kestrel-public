"""Illinois committee hearings, from January 2025 to today (K-510, decision 0560).

    python -m kestrel_ingest.adapters.il_ilga.hearings_backfill

A resumable backfill run over each chamber's committee list and every committee's Hearings
page, one detail page per hearing, with no events and no deliveries (rule 5). The site asks for
a 10 second crawl delay; this runner takes its time and saves its cursor often.
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.il_ilga.hearings import run_hearings_backfill
from kestrel_ingest.fast import live as fast

SOURCE = "il-ilga-hearings"


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.il_ilga.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
