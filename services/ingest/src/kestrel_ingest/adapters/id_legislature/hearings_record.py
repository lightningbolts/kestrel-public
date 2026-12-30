"""Record Idaho committee-agenda fixtures once (AGENTS.md rule 14, K-514).

    python -m kestrel_ingest.adapters.id_legislature.hearings_record <out dir> <year> <CODE> \
        <agenda file> [...]

Writes the year's standing-committee index, the committee page, and each named agenda PDF,
gzipped, through `PoliteClient` (robots.txt, one request a second) with the fixture recording
User-Agent.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.id_legislature import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    year, code = int(argv[1]), argv[2]
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    manifest: dict[str, str] = {}

    def save(name: str, url: str) -> None:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[url] = f"{name}.gz"

    save(f"index-{year}", hearings.index_url(year))
    save(
        f"committee-{year}-{code}",
        f"https://legislature.idaho.gov/sessioninfo/{year}/standingcommittees/{code}/",
    )
    for name in argv[3:]:
        save(
            f"agenda-{name.rsplit('.', 1)[0]}",
            "https://legislature.idaho.gov/wp-content/uploads/sessioninfo/"
            f"{year}/standingcommittees/{name}",
        )
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
