"""Record New Mexico Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.nm_nmlegis.record <out dir>

Writes gzipped payloads under `<out>` and a `manifest.json` with each file's URL, status, size
and SHA-256, at 1 request per second (about 70 requests). Tests read these files and never call
the site.

* `form.html.gz` and `list-2026.html.gz`: the Legislation Listing's search form and the runner's
  postback for the 2026 Regular session (every measure, `endpoints.list_form`).
* `folder-<name>.html.gz`: session folder listings: the runner's (`endpoints.FOLDERS`), and the
  three version folders the runner no longer lists, kept from the 2026 recording.
* `bill-<id>.html.gz`: each fixture measure's page (`endpoints.bill`).
* `vote-<file>.gz`: each roll call PDF of the fixture measures, and every roll call whose file
  name names no measure (`010.084.PDF`).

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

from kestrel_ingest.adapters.nm_nmlegis import endpoints
from kestrel_ingest.adapters.nm_nmlegis.listing import (
    file_bill,
    form_fields,
    parse_folder,
    parse_list,
)
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

YEAR = 2026
# The budget (a committee substitute, a concurrence, a partial veto), a bill folded into it, a
# bill never printed, an enacted bill with both floor votes, a pocket veto, a veto, two bills
# that failed, a Senate bill with numbered Senate roll calls, a failed concurrence, a
# constitutional amendment, and a memorial.
BILLS = (
    ("HB", 2),
    ("HB", 3),
    ("HB", 5),
    ("HB", 9),
    ("HB", 96),
    ("HB", 103),
    ("HB", 153),
    ("SB", 18),
    ("SB", 96),
    ("SB", 100),
    ("HJR", 1),
    ("HM", 1),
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
    files: dict[str, object] = {}

    def keep(name: str, url: str, body: bytes, status: int) -> None:
        print(f"{name}: HTTP {status}, {len(body)} bytes")
        (out / f"{name}.gz").write_bytes(gzip.compress(body, mtime=0))
        files[name] = {
            "url": url,
            "status": status,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        }

    def get(name: str, url: str, headers: dict[str, str] | None = None) -> bytes:
        resp = client.get(url, headers=headers)
        if resp.status != 200:
            raise SystemExit(f"{name}: HTTP {resp.status}")
        keep(name, url, resp.body, resp.status)
        return resp.body

    cookie = endpoints.antixsrf_cookie()
    form = get("form.html", endpoints.LIST, cookie)
    hidden, sessions = form_fields(form)
    resp = client.post(
        endpoints.LIST,
        endpoints.list_form(hidden, sessions[endpoints.session_name(YEAR)]),
        endpoints.FORM_TYPE,
        headers=cookie,
    )
    if resp.status != 200:
        raise SystemExit(f"list: HTTP {resp.status}")
    rows = parse_list(resp.body, endpoints.session_name(YEAR))
    keep(f"list-{YEAR}.html", endpoints.LIST, resp.body, resp.status)

    votes: list[str] = []
    for folder in endpoints.FOLDERS:
        body = get(f"folder-{folder.replace('/', '-')}.html", endpoints.folder(YEAR, folder))
        if folder == endpoints.VOTES:
            votes = [e.name for e in parse_folder(body)]
    for bill_type, number in BILLS:
        get(f"bill-{bill_type}{number}.html", endpoints.bill(YEAR, bill_type, number))
    wanted = [n for n in votes if file_bill(n) in BILLS or file_bill(n) is None]
    for name in wanted:
        get(f"vote-{name}", endpoints.vote(YEAR, name))

    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "user_agent": agent,
        "year": YEAR,
        "listed": len(rows),
        "bills": [f"{t} {n}" for t, n in BILLS],
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
