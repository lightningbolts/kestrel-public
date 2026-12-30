"""Record Georgia API fixtures once (AGENTS.md rule 14, K-115).

    python -m kestrel_ingest.adapters.ga_legis.record <out dir> [<sessionId>] [<details>]

Needs KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL (rule 13). Through `PoliteClient` at
1 request per second, it writes to `<out>`, each file gzipped:

* `sessions.json.gz`; with no `<sessionId>`, it records this list and stops, so you can pick one;
* `vote-list-<chamber>.json.gz` for `House` and `Senate`, and `vote-<id>.json.gz` for the first
  `<details>` roll calls of each (default 3);
* `search-<page>.json.gz` for every page of the session's status sweep;
* `detail-<id>.json.gz` for the first `<details>` bills of the first page, and for each bill a
  recorded roll call names.

The token itself is never written. Tests read these files and never call the API. Run it again
on a later day for the change-detection pair (`<out>` of the second run in its own folder).
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ga_legis import api
from kestrel_ingest.http import PoliteClient, live_user_agent

CHAMBERS = {"House": api.HOUSE, "Senate": api.SENATE}
MAX_PAGES = 40  # about 25 pages a session; stop well past it if the sweep never ends


def _save(out: Path, name: str, body: bytes, status: int) -> Any:
    print(f"{name}: HTTP {status}, {len(body)} bytes")
    if status not in (200, 204):
        return None
    (out / f"{name}.json.gz").write_bytes(gzip.compress(body, mtime=0))
    return json.loads(body) if body else None


def _ids(value: Any, *keys: str) -> list[int]:
    """Ids of the items of a list (or of `results`), under the first key that holds one."""
    items = value.get("results", value.get("items", [])) if isinstance(value, dict) else value
    out: list[int] = []
    for item in items if isinstance(items, list) else []:
        for key in keys:
            if isinstance(item, dict) and isinstance(item.get(key), int):
                out.append(item[key])
                break
    return out


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = api.GeorgiaClient(PoliteClient(live_user_agent()))
    resp = client.get(api.sessions_url())
    _save(out, "sessions", resp.body, resp.status)
    if len(argv) == 1:
        return 0
    session_id = int(argv[1])
    details = int(argv[2]) if len(argv) == 3 else 3
    bills: list[int] = []
    for chamber, number in CHAMBERS.items():
        resp = client.get(api.vote_list_url(number, session_id))
        votes = _save(out, f"vote-list-{chamber}", resp.body, resp.status)
        for vote_id in _ids(votes, "id", "voteId")[:details]:
            resp = client.get(api.vote_detail_url(vote_id))
            vote = _save(out, f"vote-{vote_id}", resp.body, resp.status)
            legislation = vote.get("legislation") if isinstance(vote, dict) else None
            bills += _ids(legislation if isinstance(legislation, list) else [legislation], "id")
    for page in range(MAX_PAGES):
        resp = client.post(api.search_url(page), api.search_body(session_id))
        found = _save(out, f"search-{page}", resp.body, resp.status)
        if resp.status == 204 or not _ids(found, "id", "legislationId"):
            break
        if page == 0:
            bills = _ids(found, "id", "legislationId")[:details] + bills
    for bill_id in dict.fromkeys(bills):
        resp = client.get(api.detail_url(bill_id))
        _save(out, f"detail-{bill_id}", resp.body, resp.status)
    print(f"token calls: {client.tokens}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
