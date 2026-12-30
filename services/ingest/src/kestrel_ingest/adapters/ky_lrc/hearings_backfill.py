"""Kentucky committee meetings from January 2025 to today (K-512, decision 0562).

    python -m kestrel_ingest.adapters.ky_lrc.hearings_backfill

A resumable backfill run over each committee's Meeting Materials pages, with no events and no
deliveries (rule 5).
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.ky_lrc.hearings import HEARINGS_SOURCE, run_hearings_backfill
from kestrel_ingest.fast import live as fast


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=HEARINGS_SOURCE,
        module="kestrel_ingest.adapters.ky_lrc.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
