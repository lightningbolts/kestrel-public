"""Record the schedule fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.us_schedules.record <out dir> <since YYYY-MM-DD> <monday> ...

Fetches, with the rule 13 User-Agent at 1 request per second:

* the Bills This Week XML of each Monday given;
* every House committee meeting feed, and the meeting XML of each feed item dated on or after
  `since` (the meetings the live runner reads);
* the Senate `hearings.xml`.

Each body is written gzipped as `<n>.gz`, and `manifest.json` maps each URL to its file, status,
media type, ETag and Last-Modified. A second, conditional GET of the Senate list checks that it
answers 304. Tests read these files and never call the sources.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.us_schedules.parse import (
    HOUSE_COMMITTEES,
    SENATE_URL,
    feed_url,
    parse_feed,
    week_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    since = date.fromisoformat(argv[1])
    client = PoliteClient(live_user_agent())
    manifest: dict[str, dict[str, object]] = {}

    def fetch(name: str, url: str) -> bytes | None:
        resp = client.get(url)
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        entry: dict[str, object] = {"status": resp.status, "media_type": resp.media_type}
        if resp.etag:
            entry["etag"] = resp.etag
        if resp.last_modified:
            entry["last_modified"] = resp.last_modified
        if resp.status == 200:
            (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
            entry["file"] = f"{name}.gz"
        manifest[url] = entry
        return resp.body if resp.status == 200 else None

    for raw in argv[2:]:
        monday = date.fromisoformat(raw)
        fetch(f"week-{monday:%Y%m%d}", week_url(monday))
    for code in HOUSE_COMMITTEES:
        body = fetch(f"feed-{code}", feed_url(code))
        for item in parse_feed(body) if body else []:
            if item.meeting_on is not None and item.meeting_on >= since:
                fetch(f"meeting-{item.event_id}", item.xml_url)
    fetch("senate-hearings", SENATE_URL)
    held = manifest[SENATE_URL]
    etag, modified = held.get("etag"), held.get("last_modified")
    again = client.get(
        SENATE_URL,
        etag=etag if isinstance(etag, str) else None,
        last_modified=modified if isinstance(modified, str) else None,
    )
    print(f"conditional GET of the Senate list: HTTP {again.status}, {len(again.body)} bytes")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
