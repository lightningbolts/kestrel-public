"""Record Senate LIS floor activity fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.us_senate_floor.record <out dir> <YYYYMMDD> [<YYYYMMDD> ...]

Writes `<out>/floor-<YYYYMMDD>.xml.gz` for each day the Senate posted a file, gzipped, and
`<out>/missing-<YYYYMMDD>.htm.gz` for a day it did not (senate.gov redirects a missing file to
its "file not found" page, which answers 200). Prints each file's status, type, size, ETag and
Last-Modified. A second, conditional GET of the first file checks that senate.gov answers 304 to
its own ETag. Tests read these files and never call senate.gov.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.us_senate_floor.parse import floor_url, is_floor_file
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
            f"{raw}: HTTP {resp.status} {resp.media_type}, {len(resp.body)} bytes,"
            f" {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            continue
        found = is_floor_file(resp.body)
        name = f"floor-{raw}.xml.gz" if found else f"missing-{raw}.htm.gz"
        (out / name).write_bytes(gzip.compress(resp.body, mtime=0))
        if found:
            first = first or (day, resp.etag, resp.last_modified)
    if first is not None:
        day, etag, modified = first
        again = client.get(floor_url(day), etag=etag, last_modified=modified)
        print(f"conditional GET of {day:%Y%m%d}: HTTP {again.status}, {len(again.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
