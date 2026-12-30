"""Record Alaska committee-meeting fixtures once (AGENTS.md rule 14, K-514).

    python -m kestrel_ingest.adapters.ak_basis.hearings_record <out dir> <start> <end>

Writes the API's answer for the date range gzipped under `<out>/meetings-<start>_<end>.json.gz`,
through `PoliteClient` (robots.txt, one request a second) with the fixture recording
User-Agent. Tests read the file and never call the API.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ak_basis import basis, hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    start, end = date.fromisoformat(argv[1]), date.fromisoformat(argv[2])
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    query = hearings.meetings_query(start, end)
    url = basis.section_url("committees", 34)
    part = basis.request(client, f"meetings/{start}", url, query)
    name = f"meetings-{start.isoformat()}_{end.isoformat()}.json.gz"
    (out / name).write_bytes(gzip.compress(part.body, mtime=0))
    print(f"{name}: HTTP {part.http_status}, {len(part.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
