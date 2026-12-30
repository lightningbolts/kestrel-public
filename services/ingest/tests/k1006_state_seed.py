"""Iowa and North Carolina lobbying in a scratch database, for the web app's K-1006 tests.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k1006_state_seed.py

The recorded fixtures go through the real loaders and the real rollup, so no rollup row is written
by hand. Every Iowa bill the fixtures declare on is stored first."""

from __future__ import annotations

import gzip
import re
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
from test_k1006_state_lobbying import IA, NC, load  # noqa: E402


def main() -> None:
    conn = connect()
    ensure_state(conn, "ia")
    ensure_state(conn, "nc")
    add_session(conn, IA.jurisdiction, "2025-2026", "biennium", date(2025, 1, 13))
    add_session(conn, NC.jurisdiction, "2025", "regular", date(2025, 1, 8))
    fixtures = Path(__file__).parent / "fixtures" / "states" / "ia"
    pages = b"".join(gzip.decompress(p.read_bytes()) for p in fixtures.glob("*.gz"))
    named = re.findall(rb">\s*(HF|SF|HJR|SJR)\s+(\d+)\s*<", pages)
    for kind, number in sorted({(k.decode(), int(n)) for k, n in named}):
        add_bill(conn, IA.jurisdiction, "2025-2026", kind, number)
    conn.commit()
    with tempfile.TemporaryDirectory() as raw:
        for state in (IA, NC):
            load(conn, DirStore(Path(raw)), state.abbr)
            rollups.register(conn, state.jurisdiction, state.source)
            conn.commit()
            rollups.refresh(conn, place=state.jurisdiction)
    conn.close()


if __name__ == "__main__":
    main()
