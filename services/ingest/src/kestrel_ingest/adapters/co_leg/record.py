"""Record Colorado fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.co_leg.record <out dir> <session name> <measure|-> [bill ...]

Fetches every page of the bill search for one session (with `measures[]=<measure>` unless the
measure is `-`), each measure it lists and each named bill, and every vote page those bill pages
link, through `PoliteClient` (robots.txt, 1 request per second, the rule 13 User-Agent, and
`Accept: text/html`). Writes each body gzipped and `manifest.json`, which maps each URL to its
file. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from kestrel_ingest.adapters.co_leg.parse import (
    PAGE_SIZE,
    bill_links,
    parse_bill_id,
    parse_search,
    search_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent

ACCEPT = "text/html"


def file_name(url: str) -> str:
    parts = urlsplit(url)
    if parts.query:
        return f"search-{hashlib.sha256(parts.query.encode()).hexdigest()[:10]}.html.gz"
    return parts.path.strip("/").replace("/", "_") + ".html.gz"


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out, session, measure, *extra = argv
    root = Path(out)
    root.mkdir(parents=True, exist_ok=True)
    manifest_path = root / "manifest.json"
    manifest: dict[str, str] = (
        json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    )
    client = PoliteClient(live_user_agent(), accept=ACCEPT)

    def get(url: str) -> bytes:
        resp = client.get(url)
        print(f"{resp.status} {len(resp.body):>7} {url}")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        name = file_name(url)
        (root / name).write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[url] = name
        return resp.body

    filters = () if measure == "-" else (("measures[]", measure),)
    bills: list[str] = []
    page = 1
    while True:
        found = parse_search(get(search_url([session], page, filters)))
        bills += [r.bill_id for r in found.rows]
        if len(found.rows) < PAGE_SIZE or page * PAGE_SIZE >= found.total:
            break
        page += 1
    for raw in dict.fromkeys(bills + [parse_bill_id(b).raw for b in extra]):
        links = bill_links(get(parse_bill_id(raw).url))
        for url in links.floor_votes + links.committee_votes:
            get(url)
    manifest_path.write_text(json.dumps(dict(sorted(manifest.items())), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
