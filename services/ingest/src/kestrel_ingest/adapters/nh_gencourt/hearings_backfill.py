"""New Hampshire committee hearings, every event the calendar still returns (K-548).

    python -m kestrel_ingest.adapters.nh_gencourt.hearings_backfill

The General Court's calendar keeps no archive, so New Hampshire's stored history starts at the
feed's earliest date: every current and future event it returns. The run is silent (no events,
no deliveries), idempotent and resumable through the shared cursor.
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.nh_gencourt.hearings import (
    HEARINGS_SOURCE,
    run_hearings_backfill,
)
from kestrel_ingest.fast import live as fast


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=HEARINGS_SOURCE,
        module="kestrel_ingest.adapters.nh_gencourt.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
