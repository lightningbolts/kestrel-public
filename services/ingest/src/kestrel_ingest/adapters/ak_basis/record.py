"""Record BASIS fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ak_basis.record <out dir> <session> <since YYYY-MM-DD> \
        <bill> [<bill> ...]

Writes, gzipped and exactly as served, through the runner's own requests (`basis.request`):

* `sessions-<session>.json.gz`: the Legislature's session dates;
* `listing-<session>.json.gz`: every bill of the Legislature, as the backfill lists them;
* `changes-<since>.json.gz`: the change list from that journal date;
* `bill-<TYPE><number>.json.gz` for each bill ('HB10', 'SB201');
* `manifest.json`: each file's stored URL, with the query as its fragment.

Tests read these files and never call the API.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ak_basis import basis
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    session, since = int(argv[1]), date.fromisoformat(argv[2])
    client = PoliteClient(live_user_agent())
    asks: list[tuple[str, str, tuple[str, ...]]] = [
        (f"sessions-{session}", basis.section_url("sessions", session), ()),
        (f"listing-{session}", basis.bills_url(session), ()),
        (f"changes-{since}", basis.bills_url(session), basis.changes_query(since)),
    ]
    for bill in argv[3:]:
        name = f"bill-{''.join(bill.split())}"
        asks.append((name, basis.bills_url(session), basis.bill_query(bill)))
    manifest = {}
    for name, url, query in asks:
        part = basis.request(client, name, url, query)
        (out / f"{name}.json.gz").write_bytes(gzip.compress(part.body, mtime=0))
        manifest[f"{name}.json.gz"] = part.url
        print(f"{name}: HTTP {part.http_status}, {len(part.body)} bytes")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
