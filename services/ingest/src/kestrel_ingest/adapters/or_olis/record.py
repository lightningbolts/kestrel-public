"""Record Oregon OData fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.or_olis.record <out dir>

Writes gzipped JSON under `<out>` and a `manifest.json` with each file's URL, status, size and
SHA-256, then prints them. At 1 request per second it takes about 12 seconds. Tests read these
files and never call the API.

* `listing-2026R1.json.gz`: the runner's session list (`endpoints.session_measures`).
* `measures.json.gz` and `agenda.json.gz`: the runner's two batch requests for the fixture
  bills (`endpoints.measures` and `endpoints.agenda_items`).
* `changes-<table>.json.gz`, one per change table: the runner's change list for the last
  afternoon of the 2026 session, with two clauses the runner does not send. One bounds the
  window above (`UNTIL`), so the file stays the same size whenever it is recorded. The other
  keeps only the fixture bills, so a test needs no payload for the other bills that changed that
  afternoon. The tests serve these files at the runner's own URLs, cut to each simulated run's
  time.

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

from kestrel_ingest.adapters.or_olis import endpoints
from kestrel_ingest.adapters.or_olis.live import OVERLAP
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

SESSION = "2026R1"
BILLS = [("HB", 4014), ("HB", 4145), ("HB", 4177), ("HCR", 201), ("SB", 1501), ("SB", 1514)]
# The simulated backfill runs at FROM, so the change lists start at FROM less the overlap.
FROM = datetime(2026, 3, 6, 14, 30)
UNTIL = datetime(2026, 3, 6, 17, 0)


def recording_changes(table: endpoints.ChangeTable) -> str:
    """The runner's change list URL with the window's upper bound and the bill filter added."""
    d = table.dates
    lo, hi = endpoints.stamp(FROM - OVERLAP), endpoints.stamp(UNTIL)
    extra = (
        f"(({d}CreatedDate gt {lo} and {d}CreatedDate le {hi})"
        f" or ({d}ModifiedDate gt {lo} and {d}ModifiedDate le {hi}))"
        f" and ({endpoints.bill_filter(SESSION, BILLS)})"
    )
    return endpoints.changes(table, [SESSION], FROM - OVERLAP, extra)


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
    wanted = [
        ("listing-2026R1", endpoints.session_measures(SESSION)),
        ("measures", endpoints.measures(SESSION, BILLS)),
        ("agenda", endpoints.agenda_items(SESSION, BILLS)),
        *((f"changes-{t.name}", recording_changes(t)) for t in endpoints.CHANGE_TABLES),
    ]
    manifest: dict[str, object] = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "user_agent": agent,
        "session": SESSION,
        "bills": [f"{p} {n}" for p, n in BILLS],
        "window": [(FROM - OVERLAP).isoformat(), UNTIL.isoformat()],
        "files": {},
    }
    files: dict[str, object] = {}
    for name, url in wanted:
        resp = client.get(url)
        rows = len(json.loads(resp.body).get("value", [])) if resp.status == 200 else 0
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {rows} rows")
        if resp.status != 200:
            print(resp.body[:500].decode(errors="replace"), file=sys.stderr)
            return 1
        (out / f"{name}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        files[name] = {
            "url": url,
            "status": resp.status,
            "bytes": len(resp.body),
            "rows": rows,
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
    manifest["files"] = files
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
