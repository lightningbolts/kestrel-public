"""Record Louisiana scheduled-meeting and agenda fixtures once (AGENTS.md rule 14, K-512).

    python -m kestrel_ingest.adapters.la_legis.hearings_record <out dir> <Y-M-D> <agenda id> ...

Writes `bycmte.html` and `agenda-<id>.html`, gzipped, through `PoliteClient` (robots.txt, 1
request a second) with the fixture recording User-Agent. Tests read these files and never call
the site.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.la_legis import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    date.fromisoformat(argv[1])
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for name, url in [("bycmte", hearings.BYCMTE)] + [
        (f"agenda-{m}", f"https://legis.la.gov/legis/Agenda.aspx?m={m}") for m in argv[2:]
    ]:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        (out / f"{name}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
