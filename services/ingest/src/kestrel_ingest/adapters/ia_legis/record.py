"""Record Iowa fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ia_legis.record <out dir> <GA> <YYYYMMDD> [<YYYYMMDD> ...]

For each day: the Session Daily fragment and both chambers' journals. For each bill a fragment
names: its history page and its BillBook page. Pages are gzipped; a journal is kept as the PDF.
`manifest.json` lists every URL with its status, file, media type, ETag and Last-Modified, so a
test can replay exactly what the site answered (a missing journal is a 404 with no file). A
second, conditional GET of the first journal found checks whether the site answers 304.
Requests go through PoliteClient: robots.txt, the rule 13 User-Agent, one request a second.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ia_legis.parse import (
    LOWER,
    UPPER,
    billbook_url,
    history_url,
    journal_url,
    parse_session_daily,
    session_daily_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    ga = int(argv[1])
    days = [date(int(r[:4]), int(r[4:6]), int(r[6:8])) for r in argv[2:]]
    client = PoliteClient(live_user_agent())
    manifest: dict[str, dict[str, Any]] = {}

    def keep(url: str, name: str, gz: bool) -> bytes | None:
        resp = client.get(url)
        entry: dict[str, Any] = {
            "status": resp.status,
            "media_type": resp.media_type,
            "etag": resp.etag,
            "last_modified": resp.last_modified,
        }
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status == 200:
            file = f"{name}.gz" if gz else name
            body = gzip.compress(resp.body, mtime=0) if gz else resp.body
            (out / file).write_bytes(body)
            entry["file"] = file
        manifest[url] = entry
        return resp.body if resp.status == 200 else None

    bills: set[str] = set()
    journal = None
    for day in days:
        body = keep(session_daily_url(day, ga), f"daily-{day:%Y%m%d}.html", True)
        if body is not None:
            entries, _ = parse_session_daily(body)
            bills |= {e.bill.name for e in entries}
        for chamber, code in ((LOWER, "hjnl"), (UPPER, "sjnl")):
            url = journal_url(chamber, day)
            if keep(url, f"{code}-{day:%Y%m%d}.pdf", False) is not None and journal is None:
                journal = url
    for name in sorted(bills):
        keep(history_url(ga, name), f"history-{name}.html", True)
        keep(billbook_url(ga, name), f"billbook-{name}.html", True)
    if journal is not None:
        held = manifest[journal]
        again = client.get(journal, etag=held["etag"], last_modified=held["last_modified"])
        print(f"conditional GET of {journal}: HTTP {again.status}, {len(again.body)} bytes")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
