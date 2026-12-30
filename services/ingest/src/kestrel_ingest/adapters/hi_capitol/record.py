"""Record Hawaii fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.hi_capitol.record <out dir> <year> [HB328 SB1 ...]

Writes `<out>/report-<type>.html.gz` for each status report the runner polls and
`<out>/measure-<TYPE><number>.html.gz` for each named measure, all gzipped, plus a
`manifest.json` with each file's URL, size and SHA-256. Tests read these files and never call
the site.

Sends the rule 13 User-Agent when KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set, else
the decision 0003 recording User-Agent. PoliteClient reads robots.txt and keeps 1 request per
second.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

_MEASURE = re.compile(r"^([A-Z]+)(\d+)$")


def user_agent() -> str:
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    return FIXTURE_RECORDING_USER_AGENT


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, year = Path(argv[0]), int(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    wanted: list[tuple[str, str]] = []
    if not (out / "report-hb.html.gz").exists():
        wanted += [
            (f"report-{t.lower()}", endpoints.status_report(year, t))
            for t in endpoints.MEASURE_TYPES
        ]
    for arg in argv[2:]:
        m = _MEASURE.match(arg.upper())
        if not m or m[1] not in endpoints.MEASURE_TYPES:
            raise SystemExit(f"not a measure: {arg}")
        wanted.append((f"measure-{m[1]}{m[2]}", endpoints.measure(year, m[1], int(m[2]))))
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    client = PoliteClient(user_agent())
    for name, url in wanted:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[name] = {
            "url": url,
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
        print(f"{name}: {len(resp.body)} bytes")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
