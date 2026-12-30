"""Record South Carolina fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.sc_statehouse.record <out dir> <year> <from MM-DD-YYYY>
        <to MM-DD-YYYY> <bill> [<bill> ...]

Writes, gzipped: the House and Senate measures' status activity reports for the date range
(`report-<H|S>-<from>-<to>.html.gz`), and each bill's page (`page-<bill>.html.gz`, for 'H3021'
or 'S26'). Requests go through PoliteClient: robots.txt, 1 request a second, and the rule 13
User-Agent. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from datetime import datetime
from pathlib import Path

from kestrel_ingest.adapters.sc_statehouse.parse import bill_ref, page_url, report_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    year = int(argv[1])
    begin = datetime.strptime(argv[2], "%m-%d-%Y").date()
    end = datetime.strptime(argv[3], "%m-%d-%Y").date()
    client = PoliteClient(live_user_agent())

    def save(name: str, url: str) -> None:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {url}")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))

    for letter in ("H", "S"):
        save(f"report-{letter}-{argv[2]}-{argv[3]}.html", report_url(year, letter, begin, end))
    for code in argv[4:]:
        save(f"page-{code}.html", page_url(year, bill_ref(code)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
