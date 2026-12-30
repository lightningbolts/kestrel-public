"""New York's recorded reports through the real loader and rollup, into the database of the
environment (apps/web/test/k996-state-setup.ts)."""

from __future__ import annotations

import sys
import tempfile
from datetime import date
from pathlib import Path

from kestrel_ingest.backfill.db import connect
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base

sys.path[:0] = [str(Path(__file__).parents[3]), str(Path(__file__).parent)]
import test_k996_new_york_lobbying as k996  # noqa: E402


def main() -> None:
    conn = connect()
    ensure_state(conn, "ny")
    for year in (2017, 2019, 2021, 2023, 2025):
        k996.add_session(conn, k996.NY, f"{year}-{year + 1}", "regular", date(year, 1, 8))
    conn.commit()
    with tempfile.TemporaryDirectory() as folder:
        store = DirStore(Path(folder))
        run = base.run_state(conn, k996.outside_lobbyists_only(), store, k996.loader(), k996.TODAY)
    if run.errors:
        raise SystemExit(str(run.errors[0]))
    rollups.refresh_quietly(source=(k996.NY, "ny-coelig-lobby"))


if __name__ == "__main__":
    main()
