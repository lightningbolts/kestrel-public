"""Record directory listing fixtures once (AGENTS.md rule 14, K-249).

    python -m kestrel_ingest.text.listings_record <out dir> <listing URL> [...]

Writes each listing gzipped as `<out>/<n>.listing.gz` (an FTP listing as its LIST lines) and a
`manifest.json` with each file's URL, fetch time, size and SHA-256. Tests read these files and
never call the sites. Sends the rule 13 User-Agent when KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL are set, else the decision 0003 recording User-Agent; the clients read
robots.txt and keep 1 request per second.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from kestrel_ingest.http import (
    FIXTURE_RECORDING_USER_AGENT,
    FtpClient,
    PoliteClient,
    live_user_agent,
)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    ua = (
        live_user_agent()
        if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL")
        else FIXTURE_RECORDING_USER_AGENT
    )
    http, ftp = PoliteClient(ua), FtpClient(ua)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    for url in argv[1:]:
        if url.startswith("ftp://"):
            session = ftp.open(urlsplit(url).hostname or "")
            try:
                body = "\n".join(session.dir_lines(url)).encode()
            finally:
                session.close()
            status = 200
        else:
            resp = http.get(url)
            body, status = resp.body, resp.status
        name = f"{len(manifest):02d}.listing.gz"
        (out / name).write_bytes(gzip.compress(body, mtime=0))
        manifest[name] = {
            "url": url,
            "status": status,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "user_agent": ua,
        }
        print(f"{name}: {url} ({len(body)} bytes, HTTP {status})")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
