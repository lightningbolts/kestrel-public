"""Record Montana fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.mt_legmt.record <out dir> <session id> <bill id> [...]

Writes, gzipped:

* `sessions.json.gz`, `bill-types.json.gz`, `categories.json.gz`, `legislators.json.gz` and
  `committees.json.gz`: the reference lists;
* `bills.json.gz`: one search page that holds exactly the named bills (`billIds`);
* `votes-<id>.json.gz`, `hearings-<id>.json.gz` and `versions-<id>.json.gz` for each bill.

`api.legmt.gov` asks for 10 seconds between requests (`Crawl-delay: 10`), which `PoliteClient`
honors, so a recording of 8 bills takes about 5 minutes. Tests read these files and never call
the API.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.mt_legmt.parse import (
    BILL_TYPES_URL,
    CATEGORIES_URL,
    COMMITTEES_URL,
    LEGISLATORS_URL,
    SESSIONS_URL,
    bill_doc,
    bill_head,
    hearings_url,
    parse_page,
    parse_sessions,
    search_url,
    versions_url,
    votes_url,
)
from kestrel_ingest.http import PoliteClient, Response, live_user_agent


def _save(out: Path, name: str, resp: Response) -> bytes:
    if resp.status != 200:
        raise SystemExit(f"{resp.url}: HTTP {resp.status} {resp.body[:200]!r}")
    (out / f"{name}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    print(f"{name}: {len(resp.body)} bytes")
    return resp.body


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    session_id = int(argv[1])
    ids = [int(a) for a in argv[2:]]
    client = PoliteClient(live_user_agent(), timeout=180)
    sessions = parse_sessions(_save(out, "sessions", client.get(SESSIONS_URL)))
    session = next(s for s in sessions if s.id == session_id)
    for name, url in [
        ("bill-types", BILL_TYPES_URL),
        ("categories", CATEGORIES_URL),
        ("legislators", LEGISLATORS_URL),
        ("committees", COMMITTEES_URL),
    ]:
        _save(out, name, client.get(url))
    body = json.dumps({"sessionIds": [session_id], "billIds": ids}).encode()
    page = parse_page(
        _save(out, "bills", client.post(search_url(len(ids), 0), body, "application/json"))
    )
    got = sorted(i for i, _ in page.items)
    if got != sorted(ids):
        raise SystemExit(f"the search returned bills {got}, not {sorted(ids)}")
    for bill_id, raw in page.items:
        head = bill_head(bill_doc(raw))
        assert head is not None
        _save(out, f"votes-{bill_id}", client.get(votes_url(bill_id)))
        _save(out, f"hearings-{bill_id}", client.get(hearings_url(bill_id)))
        url = versions_url(session.legislature, session.ordinals, head.bill_type, head.number)
        _save(out, f"versions-{bill_id}", client.get(url))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
