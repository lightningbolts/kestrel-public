"""Record the K-140 fixtures once (AGENTS.md rule 14): Recent Activities pages and bill pages.

    python -m kestrel_ingest.adapters.ar_arkleg.record_bills <out dir> \\
        --day 2025-02-12 --day 2026-11-25 --bill 2025/2025R/HB1220 --bill 2025/2025R/SB16

Each page is written gzipped, exactly as served: `<out>/recent-<day>.html.gz` and
`<out>/<session code with '/' as '_'>/<bill>.html.gz`. Requests go through PoliteClient
(robots.txt, 1 request a second) with the fixture recording User-Agent (decision 0003). Tests
answer the same URLs from these files and never call the site.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ar_arkleg.bills import detail_url, recent_url
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="record_bills")
    ap.add_argument("out", type=Path)
    ap.add_argument("--day", action="append", default=[], type=date.fromisoformat)
    ap.add_argument("--bill", action="append", default=[], help="<session code>/<bill>")
    args = ap.parse_args(argv)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for day in args.day:
        _save(client, recent_url(day), args.out / f"recent-{day.isoformat()}.html.gz")
    for ref in args.bill:
        code, _, bill = str(ref).rpartition("/")
        _save(client, detail_url(bill, code), args.out / code.replace("/", "_") / f"{bill}.html.gz")
    return 0


def _save(client: PoliteClient, url: str, path: Path) -> None:
    resp = client.get(url)
    if resp.status != 200:
        raise SystemExit(f"{url}: HTTP {resp.status}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(resp.body, mtime=0))
    print(f"{path}: {len(resp.body)} bytes from {url}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
