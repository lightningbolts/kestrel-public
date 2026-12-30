"""Kentucky lobbying in a scratch database, for the web app's K-1099 tests.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k1099_state_seed.py

The fixtures go through the real loader and the real rollup, so no rollup row is written by hand."""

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
from test_k959_state_lobbying import add_bill, add_session  # noqa: E402
from test_k1099_kentucky import BILLS, KY, Site, ky, load  # noqa: E402


def main() -> None:
    conn = connect()
    ensure_state(conn, "ky")
    for year in (2022, 2023, 2024, 2025, 2026):
        add_session(conn, KY.jurisdiction, f"{year}RS", "regular", date(year, 1, 4))
    words = ky.bill_text(Site().body(BILLS))
    named = set().union(*(ky.bills_in(text, 2026) for text in words.values()))
    for year, kind, number in sorted(named):
        if year == 2026:
            add_bill(conn, KY.jurisdiction, "2026RS", kind, number)
    conn.commit()
    with tempfile.TemporaryDirectory() as raw:
        load(conn, DirStore(Path(raw)))
        rollups.register(conn, KY.jurisdiction, KY.source)
        conn.commit()
        rollups.refresh(conn, place=KY.jurisdiction)
    conn.close()


if __name__ == "__main__":
    main()
