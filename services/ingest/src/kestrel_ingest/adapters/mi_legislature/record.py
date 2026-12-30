"""Record Michigan Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.mi_legislature.record <out dir> <ObjectName> [...]

Writes, gzipped, through `PoliteClient` (robots.txt, the rule 13 User-Agent, one request per
second, which the site's Automated Data Collection Policy also sets):

* `feed.xml.gz`, the billupdate.xml feed, then a conditional GET of it with its own ETag, to
  check that the runner's poll of an unchanged feed costs a 304 and no body;
* `listing-House.html.gz` and `listing-Senate.html.gz`, the introduced-bill listings of the
  biennium of the first bill named;
* `<ObjectName>-<part>.xml.gz` for each bill (`2025-HB-4961`) and each of the four API calls.

Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.mi_legislature.parse import (
    FEED_URL,
    LISTING_CHAMBERS,
    OPS,
    BillName,
    listing_url,
    service_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    names = [BillName.parse(a) for a in argv[1:]]
    if len(argv) < 2 or None in names:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())

    def save(file: str, url: str) -> None:
        resp = client.get(url)
        print(
            f"{file}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status == 200:
            (out / file).write_bytes(gzip.compress(resp.body, mtime=0))

    feed = client.get(FEED_URL)
    print(f"feed: HTTP {feed.status}, {len(feed.body)} bytes, {feed.etag} {feed.last_modified}")
    (out / "feed.xml.gz").write_bytes(gzip.compress(feed.body, mtime=0))
    again = client.get(FEED_URL, etag=feed.etag, last_modified=feed.last_modified)
    print(f"conditional GET of the feed: HTTP {again.status}, {len(again.body)} bytes")
    biennium = names[0].biennium  # type: ignore[union-attr]
    for chamber in LISTING_CHAMBERS:
        save(f"listing-{chamber}.html.gz", listing_url(biennium, chamber))
    for name in names:
        assert name is not None
        for part, op in OPS.items():
            save(f"{name.object_name}-{part}.xml.gz", service_url(op, name))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
