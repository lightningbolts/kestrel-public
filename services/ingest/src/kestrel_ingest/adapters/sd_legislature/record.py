"""Record South Dakota Legislature API fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.sd_legislature.record <out dir> <SessionId> <bill> [...]

for example `... tests/fixtures/sd_legislature 71 "HB 1001" "SB 6"`. It writes, gzipped, the
Sessions list, the session's whole BillStatus payload, and for each named bill its detail, its
versions and every roll call its actions name. Each file is named for its URL path
(`api_Bills_BillStatus_71.json.gz`). Tests answer the same URLs from these files and never call
the site.

It reads BillStatus a second time after the host's 60-second cache has expired and prints
whether the two bodies are byte for byte the same: the runner skips a body it has processed
already, which only works when an unchanged session gives an unchanged body.

PoliteClient honors robots.txt (it allows `/api/`) and waits a second between requests.
"""

from __future__ import annotations

import gzip
import hashlib
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from kestrel_ingest.adapters.sd_legislature.parse import (
    bill_key,
    bill_status_url,
    bill_url,
    parse_bill_status,
    sessions_url,
    versions_url,
    vote_ids,
    vote_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def fixture_name(url: str) -> str:
    return urlsplit(url).path.strip("/").replace("/", "_") + ".json.gz"


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    session_id = int(argv[1])
    wanted = {" ".join(b.split()).upper() for b in argv[2:]}
    client = PoliteClient(live_user_agent())

    def save(url: str) -> bytes:
        resp = client.get(url)
        print(f"{url}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / fixture_name(url)).write_bytes(gzip.compress(resp.body, mtime=0))
        return resp.body

    save(sessions_url())
    status = save(bill_status_url(session_id))
    bills = {bill_key(b): b for b in parse_bill_status(status)}
    missing = wanted - set(bills)
    if missing:
        raise SystemExit(f"not in session {session_id}: {sorted(missing)}")
    for key in sorted(wanted):
        bill = bills[key]
        save(bill_url(int(bill["BillId"])))
        save(versions_url(int(bill["BillId"])))
        for vote in vote_ids(bill):
            save(vote_url(vote))
    time.sleep(61)  # past the host's max-age=60
    again = client.get(bill_status_url(session_id)).body
    same = hashlib.sha256(again).digest() == hashlib.sha256(status).digest()
    print(f"BillStatus again after 61 s: {len(again)} bytes, identical: {same}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
