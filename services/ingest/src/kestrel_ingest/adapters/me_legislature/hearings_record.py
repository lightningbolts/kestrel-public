"""Record Maine calendar fixtures once (AGENTS.md rule 14, K-514).

    python -m kestrel_ingest.adapters.me_legislature.hearings_record <out dir> <start> <end>

Writes the calendar events and the event bills for the date range, gzipped, through
`PoliteClient` (robots.txt, one request a second) with the fixture recording User-Agent.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.me_legislature import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    start, end = date.fromisoformat(argv[1]), date.fromisoformat(argv[2])
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for name, url in (
        (f"events-{start.isoformat()}_{end.isoformat()}", hearings.events_url(start, end)),
        (f"bills-{start.isoformat()}_{end.isoformat()}", hearings.bills_url(start, end)),
    ):
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
