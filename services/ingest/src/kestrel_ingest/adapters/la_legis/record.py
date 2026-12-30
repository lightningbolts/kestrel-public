"""Record Louisiana Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.la_legis.record <out dir> [bill ...]

Writes, under `<out>`:

* `search-26RS.html.gz`: the session's bill search form (`endpoints.bill_search`).
* `daily-26RS-h0511.pdf` to `daily-26RS-s0512.pdf`: the Daily Legislative Actions PDFs of
  both chambers on May 11 and 12, 2026, the days the tests replay.
* `page-26RS-<bill>.html.gz`: each bill page (`endpoints.bill_info`), the fixture bills by
  default.
* `docs-<instrument>-<kind>.html.gz`: the full list behind each menu a page cut short.
* `vote-<id>.pdf`: each floor vote PDF a fixture bill lists.
* `docs-249908-votes.html.gz`: HB 1's full vote list, for the parser test (`EXTRA_DOCS`).
* `manifest.json`: each file's URL, HTTP status, size, SHA-256, ETag and Last-Modified.

At 1 request per second it takes about a minute. Tests read these files and never call the
site. Sends the rule 13 User-Agent when KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set,
else the decision 0003 recording User-Agent.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from kestrel_ingest.adapters.la_legis import endpoints
from kestrel_ingest.adapters.la_legis.parse import (
    floor_vote_urls,
    needed_docs,
    parse_bill_page,
)
from kestrel_ingest.http import (
    FIXTURE_RECORDING_USER_AGENT,
    PoliteClient,
    Response,
    live_user_agent,
)

CODE = "26RS"
DAYS = (date(2026, 5, 11), date(2026, 5, 12))  # the days the tests replay
# Every bill the tests' cut bill list names (HB 1 to 5, HCR 1, SB 1 and 2, SR 1), and a
# number with no bill behind it.
BILLS = ["HB1", "HB2", "HB3", "HB4", "HB5", "HCR1", "SB1", "SB2", "SR1", "HB9999"]
# HB 1's full vote list (BillDocs.aspx), which no fixture bill needs: its labels carry a comma
# the menu drops, and the parser must read both forms alike.
EXTRA_DOCS = [("249908", "votes")]


def user_agent() -> str:
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    return FIXTURE_RECORDING_USER_AGENT


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    bills = argv[1:] or BILLS
    agent = user_agent()
    client = PoliteClient(agent)
    files: dict[str, object] = {}

    def keep(name: str, resp: Response, *, compress: bool) -> bytes:
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{resp.url}: HTTP {resp.status}")
        body = gzip.compress(resp.body, mtime=0) if compress else resp.body
        (out / name).write_bytes(body)
        files[name] = {
            "url": resp.url,
            "status": resp.status,
            "media_type": resp.media_type,
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
            "etag": resp.etag,
            "last_modified": resp.last_modified,
        }
        return resp.body

    keep(f"search-{CODE}.html.gz", client.get(endpoints.bill_search(CODE)), compress=True)
    for day in DAYS:
        for chamber in ("h", "s"):
            url = endpoints.daily_actions(CODE, chamber, day)
            keep(f"daily-{CODE}-{chamber}{day:%m%d}.pdf", client.get(url), compress=False)
    for bill in bills:
        url = endpoints.bill_info(CODE, bill)
        body = keep(f"page-{CODE}-{bill}.html.gz", client.get(url), compress=True)
        try:
            page = parse_bill_page(body, url)
        except ValueError as e:  # the error page of a number with no bill
            print(f"  {bill}: {e}")
            continue
        if page.truncated:
            print(f"  {bill}: cut-short menus {sorted(page.truncated)}")
        docs: dict[str, bytes] = {}
        for doc_url in needed_docs(page):
            kind = doc_url.rsplit("t=", 1)[1]
            name = f"docs-{page.instrument}-{kind}.html.gz"
            docs[doc_url] = keep(name, client.get(doc_url), compress=True)
        for vote_url in floor_vote_urls(page, docs):
            doc = vote_url.rsplit("d=", 1)[1]
            keep(f"vote-{doc}.pdf", client.get(vote_url), compress=False)
    for instrument, kind in EXTRA_DOCS:
        url = endpoints.bill_docs(instrument, kind)
        keep(f"docs-{instrument}-{kind}.html.gz", client.get(url), compress=True)
    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "user_agent": agent,
        "session": CODE,
        "days": [d.isoformat() for d in DAYS],
        "bills": bills,
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
