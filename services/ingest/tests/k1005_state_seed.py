"""Ohio, Maryland and Nevada lobbying in a scratch database, for the web app's K-1005 tests.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k1005_state_seed.py

The recorded fixtures go through the real loaders and the real rollup, so no rollup row is written
by hand. Every bill the Ohio fixtures name is stored first."""

from __future__ import annotations

import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parents[3]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]

from k978_state_seed import connect  # noqa: E402
from kestrel_ingest.backfill.rawstore import DirStore  # noqa: E402
from kestrel_ingest.backfill.seed import ensure_state  # noqa: E402
from kestrel_ingest.lobbying import rollups  # noqa: E402
from kestrel_ingest.lobbying.states import ohio  # noqa: E402
from test_k959_state_lobbying import add_bill, add_session  # noqa: E402
from test_k1005_state_lobbying import MD, NV, OH, Site, load  # noqa: E402

SESSIONS = (
    (OH, "136", date(2025, 1, 6)),
    (MD, "2025", date(2025, 1, 8)),
    (MD, "2026", date(2026, 1, 14)),
    (NV, "83", date(2025, 2, 3)),
)


def main() -> None:
    conn = connect()
    for state, identifier, start in SESSIONS:
        ensure_state(conn, state.abbr)
        add_session(conn, state.jurisdiction, identifier, "regular", start)
    site = Site("oh")
    named = set()
    for period in ohio.periods(site.pages[ohio.SEARCH].decode()):
        for row in ohio.rows(site.pages[ohio.export_url(period)], period)[0]:
            if bill := ohio._BILL.match(row["Bill"]):
                named.add((bill[1], int(bill[2])))
    for kind, number in sorted(named):
        add_bill(conn, OH.jurisdiction, "136", kind, number)
    conn.commit()
    with tempfile.TemporaryDirectory() as raw:
        for state in (OH, MD, NV):
            load(conn, DirStore(Path(raw)), state.abbr)
            rollups.register(conn, state.jurisdiction, state.source)
            conn.commit()
            rollups.refresh(conn, place=state.jurisdiction)
    conn.close()


if __name__ == "__main__":
    main()
