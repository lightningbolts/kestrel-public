"""New York Assembly public hearings, from January 2025 to today (K-510, decision 0560).

    python -m kestrel_ingest.adapters.ny_nysenate.hearings_backfill

A backfill run: every hearing the Assembly's committee pages still list, written with no events
and no deliveries (rule 5). It is resumable; a start stops at its first saved cursor after
`KESTREL_BACKFILL_SECONDS` and the next start goes on from it.
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.ny_nysenate.hearings import run_hearings_backfill
from kestrel_ingest.fast import live as fast

SOURCE = "ny-nysenate-hearings"


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ny_nysenate.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
