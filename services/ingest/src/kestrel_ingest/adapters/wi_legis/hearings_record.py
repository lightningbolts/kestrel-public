"""Record Wisconsin committee-schedule fixtures once (AGENTS.md rule 14, K-512).

    python -m kestrel_ingest.adapters.wi_legis.hearings_record <out dir> <monday> [...]

Each Monday's print view is written gzipped as `week-<YYYY-MM-DD>.html.gz`, through
`PoliteClient` (robots.txt, 1 request a second) with the fixture recording User-Agent. Tests
read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.wi_legis import parse
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for raw in argv[1:]:
        week = date.fromisoformat(raw)
        resp = client.get(parse.schedule_url(week))
        print(f"week-{week}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        (out / f"week-{week.isoformat()}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
