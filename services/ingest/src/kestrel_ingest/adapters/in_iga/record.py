"""Record Indiana fixtures once (AGENTS.md rule 14, decision 0163).

    python -m kestrel_ingest.adapters.in_iga.record <out dir> <session> <bill name> [...]
        [--day YYYY-MM-DD]

It writes, from `api.iga.in.gov` with `INDIANA_API_KEY` (decision 0045):

* `root.json` (`/`, the sessions) and `session-<session>.json` (`/{session}`), to confirm the
  session names;
* `listing-<session>-<n>.json`, the first two pages of the session's bill listing;
* for each bill ('HB1001'): `bill-<session>-<name>.json` and `actions-<session>-<name>.json`;
* `meetings-<session>.json` and `calendars-<session>.json`, the first page of each, and with
  `--day` the first meeting and calendar of that day (`meeting-<day>.json`,
  `calendar-<day>.json`), to check the hint shapes (decision 0163).

Pacing, the User-Agent and robots.txt (read with the key, decision 0076) are IgaHttp's. The key
is never written: every file is the response body, and the printed lines carry the key-free
URL. Tests read these files and never call the API.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.in_iga import endpoints
from kestrel_ingest.adapters.in_iga.parse import actions_link, listing_page, todays_items
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT


def main(argv: list[str]) -> int:
    day: date | None = None
    if "--day" in argv:
        i = argv.index("--day")
        day = date.fromisoformat(argv[i + 1])
        argv = argv[:i] + argv[i + 2 :]
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    key = endpoints.api_key()
    if key is None:
        print(f"no {endpoints.KEY_VAR}: nothing recorded (decision 0045)", file=sys.stderr)
        return 1
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    session = argv[1]
    api = endpoints.IgaHttp(FIXTURE_RECORDING_USER_AGENT, key)

    def save(name: str, url: str) -> bytes | None:
        resp = api.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.url}")
        if resp.status != 200:
            return None
        (out / name).write_bytes(resp.body)
        return bytes(resp.body)

    save("root.json", f"{endpoints.API}/")
    save(f"session-{session}.json", endpoints.session_root(session))
    url: str | None = endpoints.bills(session)
    for page in (1, 2):
        body = save(f"listing-{session}-{page}.json", url) if url else None
        if body is None:
            break
        _, nxt = listing_page(body)
        url = endpoints.next_page(nxt) if nxt else None
    for name in argv[2:]:
        body = save(
            f"bill-{session}-{name}.json", f"{endpoints.API}/{session}/bills/{name.lower()}"
        )
        link = actions_link(body) if body else None
        if link:
            save(f"actions-{session}-{name}.json", endpoints.absolute(link))
    for kind, single, listing in (
        ("meetings", "meeting", endpoints.meetings(session)),
        ("calendars", "calendar", endpoints.calendars(session)),
    ):
        body = save(f"{kind}-{session}.json", listing)
        if body is None or day is None:
            continue
        try:
            links, _ = todays_items(body, day)
        except (ValueError, json.JSONDecodeError) as e:
            print(f"{kind}: not the expected shape: {e}")
            continue
        if links:
            save(f"{single}-{day.isoformat()}.json", endpoints.absolute(links[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
