"""Record Wyoming API fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.wy_wyoleg.record <out dir>

Writes gzipped JSON under `<out>` and a `manifest.json` with each file's URL, status, size and
SHA-256. At 1 request per second it takes about 11 seconds. Tests read these files and never
call the API.

* `list-2026.json.gz`: the runner's change list for the 2026 budget session with no date
  filter, which is also what the backfill reads (`endpoints.bill_list`).
* `bill-<number>.json.gz`: the runner's bill request for each fixture bill (`endpoints.bill`).

Sends the rule 13 User-Agent when KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set, else
the decision 0003 recording User-Agent.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.wy_wyoleg import endpoints
from kestrel_ingest.adapters.wy_wyoleg.parse import check_bill, check_list
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

YEAR = 2026
# An enacted bill with committee and floor votes, a failed introduction, a bill that died in
# committee, one that failed in Committee of the Whole, a concurrence, a failed
# reconsideration, a withdrawn bill, a veto, the budget with line item vetoes, and a joint
# resolution.
BILLS = (
    "HB0002",
    "HB0006",
    "HB0015",
    "HB0019",
    "HB0075",
    "HB0083",
    "HB0137",
    "HB0178",
    "SF0001",
    "SJ0001",
)


def user_agent() -> str:
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    return FIXTURE_RECORDING_USER_AGENT


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    agent = user_agent()
    client = PoliteClient(agent)
    wanted = [(f"list-{YEAR}", endpoints.bill_list(YEAR))]
    wanted += [(f"bill-{n}", endpoints.bill(YEAR, n)) for n in BILLS]
    files: dict[str, object] = {}
    for name, url in wanted:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            print(resp.body[:500].decode(errors="replace"), file=sys.stderr)
            return 1
        if name.startswith("list-"):
            check_list(resp.body)
        else:
            check_bill(resp.body, name.removeprefix("bill-"))
        (out / f"{name}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        files[name] = {
            "url": url,
            "status": resp.status,
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "user_agent": agent,
        "year": YEAR,
        "bills": list(BILLS),
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
