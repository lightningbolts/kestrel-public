"""Record North Dakota API fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.nd_legis.record <out dir> [<assembly year>]

Fetches `assemblies.json`, then the assembly's `sessions.json`, `bills.json` and
`roll_call.json` (default: the newest assembly), through `PoliteClient` (robots.txt, 1 request
per second, the rule 13 User-Agent). Writes each body gzipped as `<name>.json.gz`, and
`headers.json` with each file's Last-Modified. The whole files are several megabytes, so
`python -m kestrel_ingest.adapters.nd_legis.trim` cuts the committed fixtures from them.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.nd_legis.parse import ASSEMBLIES_URL, assembly_url, newest_assembly
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    headers: dict[str, dict[str, str | None]] = {}

    def fetch(name: str, url: str) -> bytes:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        headers[name] = {"url": url, "last_modified": resp.last_modified, "etag": resp.etag}
        print(f"{name}: {len(resp.body)} bytes, Last-Modified {resp.last_modified}")
        return resp.body

    assemblies = fetch("assemblies", ASSEMBLIES_URL)
    year = argv[1] if len(argv) == 2 else newest_assembly(assemblies)
    for name in ("sessions", "bills", "roll_call"):
        fetch(name, assembly_url(year, name))
    (out / "headers.json").write_text(json.dumps(headers, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
