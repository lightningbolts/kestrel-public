"""Record Nebraska Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ne_legislature.record <out dir> \
        [--day YYYY-MM-DD ...] [--bill DOCUMENT_ID ...]

For each `--day`, the three calendar CSVs the live runner reads (agenda, journal summary,
introduced legislation). For each `--bill`, the bill page and every recorded vote it links.
Each body is written gzipped as `<n>.html.gz` or `<n>.csv.gz`, and `manifest.json` maps each URL
to its file. Fetches go through `PoliteClient`, which reads robots.txt and keeps the site's
`Crawl-delay: 3`, with the rule 13 User-Agent. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ne_legislature.parse import (
    agenda_url,
    bill_url,
    introduced_url,
    parse_bill_page,
    summary_url,
    vote_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    days: list[date] = []
    bills: list[int] = []
    flag = ""
    for arg in argv[1:]:
        if arg in ("--day", "--bill"):
            flag = arg
        elif flag == "--day":
            days.append(date.fromisoformat(arg))
        elif flag == "--bill":
            bills.append(int(arg))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    manifest_path = out / "manifest.json"
    manifest: dict[str, str] = (
        json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    )
    client = PoliteClient(live_user_agent())

    def save(url: str, suffix: str) -> bytes | None:
        resp = client.get(url)
        print(f"HTTP {resp.status} {len(resp.body):>7} bytes  {url}")
        if resp.status != 200:
            return None
        name = manifest.get(url) or f"{len(manifest) + 1:03d}{suffix}.gz"
        (out / name).write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[url] = name
        return resp.body

    for day in days:
        for url in (agenda_url(day), summary_url(day), introduced_url(day)):
            save(url, ".csv")
    for document_id in bills:
        body = save(bill_url(document_id), ".html")
        if body is None:
            continue
        for key in parse_bill_page(body).vote_keys:
            save(vote_url(key), ".html")
    manifest_path.write_text(json.dumps(dict(sorted(manifest.items())), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
