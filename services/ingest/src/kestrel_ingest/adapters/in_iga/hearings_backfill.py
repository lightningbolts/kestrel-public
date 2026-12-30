"""Indiana committee meetings, every session from 2025 (K-547, decision 0597).

    python -m kestrel_ingest.adapters.in_iga.hearings_backfill

A resumable backfill run, one session's meeting list at a time, with no events and no deliveries
(rule 5). It reads the 2025 and 2026 sessions and any later stored session. A missing key skips
Indiana quietly (decision 0045).
"""

from __future__ import annotations

import sys

from kestrel_ingest.adapters.in_iga import endpoints
from kestrel_ingest.adapters.in_iga.hearings import HEARINGS_SOURCE, run_hearings_backfill
from kestrel_ingest.fast import live as fast


def main(argv: list[str]) -> int:
    key = endpoints.api_key()
    if key is None:
        print(f"{HEARINGS_SOURCE}: skipped: no key ({endpoints.KEY_VAR})")
        return 0
    return fast.main(
        argv,
        source=HEARINGS_SOURCE,
        module="kestrel_ingest.adapters.in_iga.hearings_backfill",
        run=lambda conn, client, store: run_hearings_backfill(
            conn, endpoints.IgaHttp(client.user_agent, key), store
        ),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
