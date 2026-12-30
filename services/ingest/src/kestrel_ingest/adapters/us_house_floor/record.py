"""Record House Clerk floor summary fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.us_house_floor.record <out dir> <YYYYMMDD> [<YYYYMMDD> ...]

Writes `<out>/floor-<YYYYMMDD>.xml.gz` for each legislative day, gzipped, and prints each file's
status, size, ETag and Last-Modified. A second, conditional GET of the first day checks that the
Clerk answers 304 to its own ETag (the runner's poll costs no body). Tests read these files and
never call the Clerk.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.us_house_floor.parse import floor_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    first = None
    for raw in argv[1:]:
        day = date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
        resp = client.get(floor_url(day))
        print(
            f"{raw}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            continue
        (out / f"floor-{raw}.xml.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        first = first or (day, resp.etag, resp.last_modified)
    if first is not None:
        day, etag, modified = first
        again = client.get(floor_url(day), etag=etag, last_modified=modified)
        print(f"conditional GET of {day:%Y%m%d}: HTTP {again.status}, {len(again.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
