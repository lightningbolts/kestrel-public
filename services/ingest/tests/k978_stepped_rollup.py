"""The real lobbying rollup, one commit at a time, for the web app's K-978 test.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k978_stepped_rollup.py <keys per batch>

After each committed batch it prints "step <kind> <number>" and waits for a line, so the test can
read what a page would show between two commits. It ends with "done".
"""

from __future__ import annotations

import sys

from k978_state_seed import connect
from kestrel_ingest.lobbying import rollups


def pause(kind: str, number: int) -> None:
    print(f"step {kind} {number}", flush=True)
    if sys.stdin.readline().strip() == "stop":
        raise SystemExit(0)


if __name__ == "__main__":
    rollups.BATCH = int(sys.argv[1])
    rollups._batch_done = pause
    connection = connect()
    try:
        rollups.refresh(connection)
        print("done", flush=True)
    finally:
        connection.close()
