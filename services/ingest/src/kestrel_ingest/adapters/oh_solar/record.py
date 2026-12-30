"""Record SOLAR API fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.oh_solar.record <out dir> <YYYY-MM-DD> <bill> [<bill> ...]

For one general assembly day it writes, gzipped:

* `assemblies.json.gz`, `legislation.json.gz` (the full list), `legislators.json.gz`;
* `calendars-house.json.gz`, `calendars-senate.json.gz`, and each floor calendar PDF dated that
  day as `<calendar id>.pdf.gz`;
* `meetings-house-<day>.json.gz` and `meetings-senate-<day>.json.gz`;
* per bill ('sb120'): `<bill>-versions.json.gz`, `<bill>-actions.json.gz`,
  `<bill>-meetings.json.gz`.

Each line printed gives the URL, status and size. Tests read these files and never call the
API. The legislation list is fetched with `Accept-Encoding: gzip` and stored decompressed here, so
every fixture is plain JSON inside its own gzip.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.oh_solar import endpoints
from kestrel_ingest.adapters.oh_solar.parse import CHAMBERS, ga_of, maybe_gunzip
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    day = date.fromisoformat(argv[1])
    client = PoliteClient(live_user_agent())

    def save(name: str, url: str, *, gz: bool = False) -> bytes:
        resp = client.get(url, accept_gzip=gz)
        body = maybe_gunzip(resp.body)
        print(f"{url}: HTTP {resp.status}, {len(resp.body)} bytes ({len(body)} plain)")
        if resp.status != 200:
            raise SystemExit(f"stopped: {url} answered {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(body, mtime=0))
        return body

    listing = json.loads(save("assemblies.json", endpoints.assemblies()))
    ga = ga_of(listing, day)
    save("legislation.json", endpoints.legislation(ga), gz=True)
    save("legislators.json", endpoints.legislators(ga))
    for chamber in CHAMBERS:
        cals = json.loads(save(f"calendars-{chamber}.json", endpoints.calendars(ga, chamber)))
        for cal in cals:
            if cal.get("date") == day.isoformat():
                save(
                    f"{cal['download'].rstrip('/').rsplit('/', 1)[-1]}.pdf",
                    endpoints.absolute(cal["download"]),
                )
        save(
            f"meetings-{chamber}-{day.isoformat()}.json",
            endpoints.committee_meetings(ga, chamber, day),
        )
    for bill in argv[2:]:
        save(f"{bill}-versions.json", endpoints.versions(ga, bill))
        save(f"{bill}-actions.json", endpoints.actions(ga, bill))
        save(f"{bill}-meetings.json", endpoints.meetings(ga, bill))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
