"""Record Senate Periodical Press Gallery fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.us_senate_press.record <out dir> <post id> [<post id> ...]

Writes `<out>/list.json.gz` (the list the live runner polls) and `<out>/post-<id>.json.gz` for
each post, all gzipped. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.us_senate_press.parse import LIST_URL, post_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    for name, url in [("list", LIST_URL), *((f"post-{i}", post_url(int(i))) for i in argv[1:])]:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        print(f"{name}: {len(resp.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
