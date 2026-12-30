"""Record arkleg fixtures once (AGENTS.md rule 14): a bill page and every roll call it links to.

    python -m kestrel_ingest.adapters.ar_arkleg.record <out dir> <session> <bill> [<bill> ...]

for example `... tests/fixtures/ar_arkleg 2025 HB1001 HB1560`. Each page is written gzipped as
`<out>/<session>/<bill>.html.gz` and `<out>/<session>/<chamber>-<rcs>.html.gz`. Tests answer
the same URLs from these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.ar_arkleg.parse import bill_url, parse_bill_page, session_code
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out, session, bills = Path(argv[0]) / argv[1], argv[1], argv[2:]
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    for bill in bills:
        resp = client.get(bill_url(bill, session_code(session)))
        if resp.status != 200:
            raise SystemExit(f"{resp.url}: HTTP {resp.status}")
        (out / f"{bill}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        for link in parse_bill_page(resp.body):
            vote = client.get(link.url)
            if vote.status != 200:
                raise SystemExit(f"{link.url}: HTTP {vote.status}")
            name = f"{link.chamber}-{link.rcs}.html.gz"
            (out / name).write_bytes(gzip.compress(vote.body, mtime=0))
            print(f"{bill} {link.chamber} {link.rcs}: {link.action}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
