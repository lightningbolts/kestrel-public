"""Record Idaho Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.id_legislature.record <out dir> <year> [<number> ...]

Writes `<out>/list-<year>.html.gz` (the status list page) and `<out>/bill-<number>.html.gz` for
each measure (`BILLS` when none is named), gzipped, at 1 request per second with the fixture
recording User-Agent (decision 0003), and `<out>/manifest.json` with each file's URL, HTTP
status, size and SHA-256. Tests read these files and never call the Legislature.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.id_legislature import endpoints
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

# The 2026 measures the tests replay: enacted (H 500, S 1221), line item veto (H 968), veto
# (H 674), failed in the House (H 569) and in the Senate (H 610), sent to the 14th Order (H 526,
# S 1441), held (SCR 114, H 746, S 1422), never referred (H 589), re-referred (H 834), and two
# adopted with voice votes and a roll call (HCR 20, HJM 9).
BILLS = (
    "H0500",
    "H0674",
    "H0968",
    "H0569",
    "H0610",
    "H0526",
    "S1441",
    "SCR114",
    "H0589",
    "HCR020",
    "HJM009",
    "S1221",
    "H0746",
    "S1422",
    "H0834",
)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    year = int(argv[1])
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    wanted = [(f"list-{year}", endpoints.status_list(year))]
    wanted += [(f"bill-{n}", endpoints.bill(year, n)) for n in (argv[2:] or BILLS)]
    manifest = []
    for name, url in wanted:
        resp = client.get(url)
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        manifest.append(
            {
                "file": f"{name}.html.gz",
                "url": url,
                "status": resp.status,
                "bytes": len(resp.body),
                "sha256": hashlib.sha256(resp.body).hexdigest(),
                "etag": resp.etag,
                "last_modified": resp.last_modified,
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        if resp.status == 200:
            (out / f"{name}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
