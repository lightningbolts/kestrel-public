"""Record Utah Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ut_legislature.record <out dir> <session> <bill> [<bill> ...]
    python -m kestrel_ingest.adapters.ut_legislature.record <out dir> --minutes <path> [...]

Writes `<out>/listing.html.gz` (the session's `billlist.jsp`) and `<out>/<bill>.json.gz` for each
bill (`HB0001`), gzipped, and `<out>/manifest.json` with each file's URL, ETag, Last-Modified,
size and SHA-256. PoliteClient honours robots.txt and its 10-second Crawl-delay. Tests read these
files and never call the site. The glen billlist is not recorded: it needs the Legislature's
key, which Kestrel does not hold yet (decision 0167).

`--minutes` records committee minutes pages (`/interim/2026/html/00000359.htm`, the bill JSON's
`minutesURL`) as `minutes-<file>.htm.gz`, with their own `manifest.json` in that folder
(tests/fixtures/ut_legislature/minutes, K-357, decision 0428).

Sends the rule 13 User-Agent when KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set, else
the decision 0003 recording User-Agent.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ut_legislature.parse import (
    bill_url,
    listing_url,
    minutes_url,
    split_number,
)
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent


def user_agent() -> str:
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    return FIXTURE_RECORDING_USER_AGENT


def record_minutes(out: Path, paths: list[str]) -> int:
    agent = user_agent()
    client = PoliteClient(agent)
    path = out / "manifest.json"
    out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = (
        json.loads(path.read_text()) if path.exists() else {"user_agent": agent, "files": {}}
    )
    for minutes in paths:
        url = minutes_url(minutes)
        name = f"minutes-{url.rsplit('/', 1)[-1]}"
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        manifest["files"][name] = {
            "url": url,
            "etag": resp.etag,
            "last_modified": resp.last_modified,
            "media_type": resp.media_type,
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "--minutes":
        return record_minutes(Path(argv[0]), argv[2:])
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out, session, bills = Path(argv[0]), argv[1], argv[2:]
    for number in bills:
        split_number(number)
    out.mkdir(parents=True, exist_ok=True)
    agent = user_agent()
    client = PoliteClient(agent)
    files: dict[str, object] = {}
    wanted = [("listing.html", listing_url(session))]
    wanted += [(f"{n}.json", bill_url(session, n)) for n in bills]
    for name, url in wanted:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        files[name] = {
            "url": url,
            "etag": resp.etag,
            "last_modified": resp.last_modified,
            "media_type": resp.media_type,
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "user_agent": agent,
        "session": session,
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
