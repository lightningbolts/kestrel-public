"""Record printed bill PDFs once as test fixtures (AGENTS.md rule 14, K-12).

Usage: python -m kestrel_ingest.text.record <out dir> [<name>=]<url> [...]

Each file is saved under the name given before `=`, or else the last part of its URL's path (a
URL whose path ends in "/" or names a script, such as Minnesota's or West Virginia's, needs a
name), and `manifest.json` records the URL, the fetch time, the
SHA-256, and the User-Agent sent. The polite client obeys robots.txt and waits 1 second between
requests to one host (rules 12 and 13). Files of 1 MB or more are refused, because CI fails on
them (rule 21).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

MAX_BYTES = 1_000_000


def recording_user_agent() -> str:
    """The rule 13 string when KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set. Without
    them, the fixture string from decision 0003, plus the contact email when only it is set."""
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    email = os.environ.get("SCRAPER_CONTACT_EMAIL", "").strip()
    if email:
        return FIXTURE_RECORDING_USER_AGENT[:-1] + f"; {email})"
    return FIXTURE_RECORDING_USER_AGENT


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    agent = recording_user_agent()
    client = PoliteClient(agent)
    from kestrel_ingest.text.fetch import quote_url

    for arg in argv[1:]:
        name, sep, url = arg.partition("=")
        if not sep or "://" in name:
            name, url = unquote(urlsplit(arg).path.rsplit("/", 1)[-1]), arg
        resp = client.get(quote_url(url))
        if resp.status != 200:
            print(f"{url}: HTTP {resp.status}", file=sys.stderr)
            return 1
        if len(resp.body) >= MAX_BYTES:
            print(f"{url}: {len(resp.body)} bytes, over the 1 MB fixture limit", file=sys.stderr)
            return 1
        (out / name).write_bytes(resp.body)
        manifest[name] = {
            "url": url,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
            "media_type": resp.media_type,
            "user_agent": agent,
        }
        print(f"{name}: {len(resp.body)} bytes")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
