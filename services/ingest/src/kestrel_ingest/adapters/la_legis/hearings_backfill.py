"""Louisiana committee meetings from January 2025 to today (K-512, decision 0562).

    python -m kestrel_ingest.adapters.la_legis.hearings_backfill

Louisiana's source keeps only the meetings still ahead, so this reads that page once as a
backfill run, with no events and no deliveries (rule 5). The decision records that Louisiana
history begins at the merge date.
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.la_legis.hearings import HEARINGS_SOURCE, run_hearings_backfill
from kestrel_ingest.fast import live as fast


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=HEARINGS_SOURCE,
        module="kestrel_ingest.adapters.la_legis.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
