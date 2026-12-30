"""Connecticut lobbying in a scratch database, for the K-1060 pages.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k1060_state_seed.py

The recorded fixtures go through the real loader and the real rollup."""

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
from kestrel_ingest.lobbying.states import base, connecticut  # noqa: E402
from test_k959_state_lobbying import add_session  # noqa: E402
from test_k1005_state_lobbying import Site  # noqa: E402


def main() -> None:
    conn = connect()
    state = connecticut.Connecticut()
    ensure_state(conn, state.abbr)
    add_session(conn, state.jurisdiction, "2025", "regular", date(2025, 1, 8))
    conn.commit()
    with tempfile.TemporaryDirectory() as raw:
        got = base.run_state(conn, Site("ct"), DirStore(Path(raw)), state, date(2026, 12, 23))
        if got.errors:
            raise SystemExit(f"ct: {got.errors}")
        rollups.register(conn, state.jurisdiction, state.source)
        conn.commit()
        rollups.refresh(conn, place=state.jurisdiction)
    conn.close()


if __name__ == "__main__":
    main()
