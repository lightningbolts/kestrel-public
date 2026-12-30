"""Record Kentucky Legislative Record fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ky_lrc.record <out dir> <session code> <bill> [<bill> ...]

`<session code>` is the Record's own, such as `26RS`; each `<bill>` is a page name such as `hb1`.
Writes, gzipped, both chambers' proceedings pages, the four bill and resolution lists, each named
bill's page, and its `vote_history.pdf` when the page links one, plus `manifest.json` with each
URL's status, ETag and Last-Modified. A second, conditional GET of the first vote history checks
that the site answers 304 to its own ETag. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ky_lrc.parse import (
    LIST_PAGES,
    PROCEEDINGS_PAGES,
    page_url,
    parse_bill_page,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    code = argv[1]
    client = PoliteClient(live_user_agent())
    manifest: dict[str, dict[str, Any]] = {}

    def save(name: str, url: str) -> bytes | None:
        resp = client.get(url)
        manifest[name] = {
            "url": url,
            "status": resp.status,
            "media_type": resp.media_type,
            "etag": resp.etag,
            "last_modified": resp.last_modified,
        }
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            return None
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        return resp.body

    for page in (*PROCEEDINGS_PAGES, *LIST_PAGES):
        save(page, page_url(code, page))
    first_pdf: str | None = None
    for bill in argv[2:]:
        body = save(f"{bill}.html", page_url(code, f"{bill}.html"))
        if body is None:
            continue
        votes = parse_bill_page(body, code, f"{bill}.html").votes_url
        if votes:
            if save(f"{bill}-vote_history.pdf", votes) is not None:
                first_pdf = first_pdf or f"{bill}-vote_history.pdf"
    if first_pdf is not None:
        held = manifest[first_pdf]
        again = client.get(
            str(held["url"]), etag=held["etag"] or None, last_modified=held["last_modified"] or None
        )
        print(f"conditional GET of {first_pdf}: HTTP {again.status}, {len(again.body)} bytes")
        manifest["conditional_check"] = {"name": first_pdf, "status": again.status}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
