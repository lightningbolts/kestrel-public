"""Record Missouri hearing-list fixtures once (AGENTS.md rule 14, K-512).

    python -m kestrel_ingest.adapters.mo_legislature.hearings_record <out dir> <YYYY-MM-DD>

Writes the House UpcomingHearingList for that day's session and the Senate hearings page,
gzipped, through `PoliteClient` (robots.txt, the House's 20 second crawl delay) with the fixture
recording User-Agent. Tests read these files and never call the sites.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.mo_legislature import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    today = date.fromisoformat(argv[1])
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for name, url in (
        ("house", hearings.house_url(today)),
        ("senate", hearings.SENATE),
    ):
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        (out / f"{name}.xml.gz" if name == "house" else out / f"{name}.html.gz").write_bytes(
            gzip.compress(resp.body, mtime=0)
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
