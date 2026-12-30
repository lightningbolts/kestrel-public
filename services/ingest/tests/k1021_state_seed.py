"""Nebraska, South Dakota and Tennessee lobbying in a scratch database, for the K-1021 pages.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k1021_state_seed.py

The recorded fixtures go through the real loaders and the real rollup."""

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
from kestrel_ingest.lobbying.states import base, live  # noqa: E402
from test_k959_state_lobbying import add_session  # noqa: E402
from test_k1005_state_lobbying import Site  # noqa: E402
from test_k1021_south_dakota_lobbying import site as south_dakota_site  # noqa: E402
from test_k1021_tennessee_lobbying import Session  # noqa: E402

TODAY = date(2026, 12, 23)
SESSIONS = (
    ("ne", "108", date(2023, 1, 4)),
    ("ne", "109", date(2025, 1, 8)),
    ("sd", "2025", date(2025, 1, 14)),
    ("sd", "2026", date(2026, 1, 13)),
    ("tn", "114", date(2025, 1, 14)),
)


def main() -> None:
    conn = connect()
    for abbr, identifier, start in SESSIONS:
        ensure_state(conn, abbr)
        add_session(conn, live.STATES[abbr]().jurisdiction, identifier, "regular", start)
    conn.commit()
    with tempfile.TemporaryDirectory() as raw:
        for abbr, at in (("ne", Site("ne")), ("sd", south_dakota_site()), ("tn", Session())):
            state = live.STATES[abbr]()
            got = base.run_state(conn, at, DirStore(Path(raw)), state, TODAY)
            if got.errors:
                raise SystemExit(f"{abbr}: {got.errors}")
            rollups.register(conn, state.jurisdiction, state.source)
            conn.commit()
            rollups.refresh(conn, place=state.jurisdiction)
    conn.close()


if __name__ == "__main__":
    main()
