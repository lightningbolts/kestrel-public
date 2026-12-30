"""Record Hawaii hearing fixtures once (AGENTS.md rule 14, K-514).

    python -m kestrel_ingest.adapters.hi_capitol.hearings_record <out dir> [<notice> ...]

`<notice>` is a notice file name ('HEARING_JHA_01-28-25_.HTM') or a full URL. Writes the upcoming
page, the 2025 and 2026 notice-directory listings, and each named notice, gzipped, through
`PoliteClient` (robots.txt, one request a second) with the fixture recording User-Agent.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.hi_capitol import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) < 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    manifest: dict[str, str] = {}

    def save(name: str, url: str) -> None:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[url] = f"{name}.gz"

    save("upcoming", hearings.UPCOMING)
    for year in (2025, 2026):
        save(f"directory-{year}", hearings.directory_url(year))
    for notice in argv[1:]:
        if notice.startswith("http"):
            url, name = notice, notice.rsplit("/", 1)[-1]
        else:
            year_text, name = notice.split(":", 1) if ":" in notice else ("2025", notice)
            url = hearings.directory_url(int(year_text)) + name
        save(f"notice-{name.rsplit('.', 1)[0]}", url)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
