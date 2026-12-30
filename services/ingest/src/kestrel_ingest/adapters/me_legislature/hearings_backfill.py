"""Maine committee hearings and work sessions from January 2025 to today (K-514, decision 0564).

    python -m kestrel_ingest.adapters.me_legislature.hearings_backfill

A resumable backfill run over monthly calendar ranges, with no events and no deliveries (rule 5).
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.me_legislature.hearings import (
    HEARINGS_SOURCE,
    run_hearings_backfill,
)
from kestrel_ingest.fast import live as fast


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=HEARINGS_SOURCE,
        module="kestrel_ingest.adapters.me_legislature.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
