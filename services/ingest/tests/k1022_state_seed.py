"""Oregon and Louisiana lobbying in a scratch database, for the web app's K-1022 tests.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k1022_state_seed.py

The recorded fixtures go through the real loaders and the real rollup, so no rollup row is written
by hand."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parents[3]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]

from k978_state_seed import connect  # noqa: E402
from kestrel_ingest.backfill.rawstore import DirStore  # noqa: E402
from kestrel_ingest.backfill.seed import ensure_state  # noqa: E402
from kestrel_ingest.lobbying import rollups  # noqa: E402
from test_k959_state_lobbying import add_session  # noqa: E402
from test_k1022_state_lobbying import LA, OR, SESSIONS, load  # noqa: E402


def main() -> None:
    conn = connect()
    for state, identifier, start in SESSIONS:
        ensure_state(conn, state.abbr)
        add_session(conn, state.jurisdiction, identifier, "regular", start)
    conn.commit()
    with tempfile.TemporaryDirectory() as raw:
        for state in (OR, LA):
            load(conn, DirStore(Path(raw)), state.abbr)
            rollups.register(conn, state.jurisdiction, state.source)
            conn.commit()
            rollups.refresh(conn, place=state.jurisdiction)
    conn.close()


if __name__ == "__main__":
    main()
