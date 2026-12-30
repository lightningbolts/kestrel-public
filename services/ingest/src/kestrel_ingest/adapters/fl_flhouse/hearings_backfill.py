"""Florida House and Senate committee meetings, from January 2025 to today (K-510, decision
0560).

    python -m kestrel_ingest.adapters.fl_flhouse.hearings_backfill

A resumable backfill: the House schedule for each day and each Senate committee's meeting
records, one notice per meeting, with no events and no deliveries (rule 5).
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.fl_flhouse.hearings import run_hearings_backfill
from kestrel_ingest.fast import live as fast

SOURCE = "fl-flhouse-hearings"


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.fl_flhouse.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
