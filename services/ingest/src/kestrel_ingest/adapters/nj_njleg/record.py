"""Record njleg fixtures once (AGENTS.md rule 14): floor vote zips and bills' vote API answers.

    python -m kestrel_ingest.adapters.nj_njleg.record <out dir> <zip> [<zip> ...] -- <bill> ...

for example `... tests/fixtures/nj_njleg A2025 S2025 A2026 S2026 -- A4071 S420`. Each zip is
written as fetched to `<out>/<zip>.zip` (it is compressed already), and each bill's vote API
answer gzipped as `<out>/totals-<bill>.json.gz`. Tests answer the same URLs from these files
and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.nj_njleg.parse import FILES, parse_totals, totals_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 2 or "--" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    split = argv.index("--")
    zips, bills = argv[1:split], argv[split + 1 :]
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    for name in zips:
        resp = client.get(f"{FILES}/{name}.zip")
        if resp.status != 200:
            raise SystemExit(f"{resp.url}: HTTP {resp.status}")
        (out / f"{name}.zip").write_bytes(resp.body)
        print(f"{name}.zip: {len(resp.body)} bytes")
    for bill in bills:
        resp = client.get(totals_url(bill, 2026))
        if resp.status != 200:
            raise SystemExit(f"{resp.url}: HTTP {resp.status}")
        (out / f"totals-{bill}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        print(f"{bill}: {len(parse_totals(resp.body))} recorded roll calls")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
