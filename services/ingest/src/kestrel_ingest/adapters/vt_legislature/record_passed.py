"""Record the Bills Passed lists once (AGENTS.md rule 14, K-156).

    python -m kestrel_ingest.adapters.vt_legislature.record_passed <out dir> <year>

writes `<out>/<year>/passed-house.json.gz` and `passed-senate.json.gz`, gzipped and exactly as
served, after checking that each parses. PoliteClient honors the site's 30 second `Crawl-delay`.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.vt_legislature.passed import LISTS, parse_passed, passed_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, year = Path(argv[0]) / argv[1], int(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    for which in LISTS:
        resp = client.get(passed_url(year, which))
        if resp.status != 200:
            print(f"{resp.url}: HTTP {resp.status}", file=sys.stderr)
            return 1
        rows = parse_passed(resp.body, which)
        (out / f"passed-{which}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        print(f"{which}: {len(rows)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
