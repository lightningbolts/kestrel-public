"""Record Arkansas meeting-calendar fixtures once (AGENTS.md rule 14, K-514).

    python -m kestrel_ingest.adapters.ar_arkleg.hearings_record <out dir> <start> <end>
        [<day>:<committee substring> ...]

Writes the calendar page and each agenda PDF it links, gzipped, through `PoliteClient`
(robots.txt, one request a second) with the fixture recording User-Agent. A `day:name` argument
limits the PDFs to that day's committee. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ar_arkleg import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

_ID = re.compile(r"(\d+)\.pdf", re.I)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    start, end = date.fromisoformat(argv[1]), date.fromisoformat(argv[2])
    picks = [a.split(":", 1) for a in argv[3:]]
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    manifest: dict[str, str] = {}

    def save(name: str, url: str) -> bytes:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[url] = f"{name}.gz"
        return resp.body

    url = hearings.calendar_url(start, end)
    name = f"schedule-{start.isoformat()}_{end.isoformat()}"
    body = save(name, url)
    seen: set[str] = set()
    for ref in hearings.parse_schedule(body):
        agenda = ref.agenda_url
        if agenda is None or agenda in seen:
            continue
        if picks and not any(
            ref.day.isoformat() == day and name.lower() in ref.committee_name.lower()
            for day, name in picks
        ):
            continue
        seen.add(agenda)
        found = _ID.search(agenda.split("path=")[-1])
        agenda_name = f"agenda-{found[1] if found else len(seen)}"
        save(agenda_name, agenda)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
