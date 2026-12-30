"""Record malegislature.gov bill fixtures once (AGENTS.md rule 14, K-121).

    python -m kestrel_ingest.adapters.ma_malegislature.record_bills <out dir> <court> \\
        --bills <key> [<key> ...] --hearings <id> [<id> ...]

for example `... tests/fixtures/ma_malegislature_bills 194 --bills H4038 H4585 --hearings 5818`.
It writes, gzipped, into `<out>/<court>/`:

* `document-<key>.json.gz` and `history-<key>.json.gz` for each bill, exactly as served;
* `documents.json.gz`: the court's Documents list, cut to the entries of the recorded bills. The
  whole list is 12.6 MB, over the 1 MB file limit (rule 21); each kept entry is as served;
* `calendar-House.html.gz` and `calendar-Senate.html.gz`, `hearings.json.gz`,
  `hearing-<id>.json.gz` for each hearing, and `sessions.json.gz` (the court's sittings), as
  served.

Requests go through PoliteClient: robots.txt, the rule 13 User-Agent, one request a second.
Tests answer the same URLs from these files and never call the site.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.ma_malegislature.bills import (
    CALENDAR_URL,
    HEARINGS_URL,
    document_key,
    document_url,
    documents_url,
    hearing_url,
    history_url,
    sessions_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent

LIMIT = 1_000_000  # rule 21


def main(argv: list[str]) -> int:
    if len(argv) < 4 or "--bills" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0]) / argv[1]
    court = int(argv[1])
    rest = argv[2:]
    split = rest.index("--hearings") if "--hearings" in rest else len(rest)
    bills = [b.upper() for b in rest[1:split] if b != "--bills"]
    hearings = [int(h) for h in rest[split + 1 :]]
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent(), timeout=180.0)

    def get(url: str) -> bytes:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        return resp.body

    def save(name: str, body: bytes) -> None:
        packed = gzip.compress(body, mtime=0)
        if len(packed) > LIMIT:
            raise SystemExit(f"{name}: {len(packed)} bytes gzipped, over the 1 MB limit")
        (out / name).write_bytes(packed)
        print(f"{name}: {len(body)} bytes")

    listed = json.loads(get(documents_url(court)))
    wanted = set(bills)
    save(
        "documents.json.gz",
        json.dumps([e for e in listed if document_key(e) in wanted]).encode(),
    )
    for key in bills:
        save(f"document-{key}.json.gz", get(document_url(court, key)))
        save(f"history-{key}.json.gz", get(history_url(court, key)))
    for chamber, url in CALENDAR_URL.items():
        save(f"calendar-{chamber}.html.gz", get(url))
    save("hearings.json.gz", get(HEARINGS_URL))
    for h in hearings:
        save(f"hearing-{h}.json.gz", get(hearing_url(h)))
    save("sessions.json.gz", get(sessions_url(court)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
