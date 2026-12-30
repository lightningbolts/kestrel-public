"""Record Florida fast adapter fixtures once (AGENTS.md rule 14, K-128).

    python -m kestrel_ingest.adapters.fl_flhouse.record <out dir> \
        --bills 84422 84423 ... --citators 2026D 2027 [--senate 2026/967] [--committee 83593]

Writes, all gzipped:

* `bill-<BillId>.html.gz`: the House bill page (a missing id answers the site map, recorded as
  it comes back after the redirect), and `vote-<VoteId>.html.gz` for every floor vote it links;
* `<session>-senhist.pdf.gz` and `<session>-hsehist.pdf.gz`: the Online Sunshine citators;
* `senate-<year>-<number>.html.gz`: a flsenate.gov bill page, to compare its action wording
  (what Open States reads) with the House page's;
* `committee-vote-<VoteId>.html.gz`: every House committee vote page (`billvote.aspx`) the bill
  page of each `--committee` BillId links; a bill page already recorded here is read from its
  file, not fetched again (K-357, decision 0428);
* `manifest.json`: per file, the URL and the response's media type, ETag, and Last-Modified.

Tests read these files and never call the sites.
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

from kestrel_ingest.adapters.fl_flhouse.parse import (
    bill_url,
    citator_url,
    read_bill_page,
    senate_bill_url,
)
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent


def user_agent() -> str:
    """The rule 13 User-Agent when its settings are present, else the decision 0003 recording
    one, as the Utah recorder does."""
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    return FIXTURE_RECORDING_USER_AGENT


def _args(argv: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"bills": [], "citators": [], "senate": [], "committee": []}
    key = ""
    for a in argv:
        if a.startswith("--"):
            key = a[2:]
            if key not in out:
                raise SystemExit(f"unknown option {a}")
        elif key:
            out[key].append(a)
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    opts = _args(argv[1:])
    client = PoliteClient(user_agent())
    path = out / "manifest.json"
    manifest: dict[str, dict[str, str | None]] = (
        json.loads(path.read_text()) if path.exists() else {}
    )

    def save(name: str, url: str) -> bytes:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[name] = {
            "url": url,
            "media_type": resp.media_type,
            "etag": resp.etag,
            "last_modified": resp.last_modified,
        }
        path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
        print(f"{name}: {len(resp.body)} bytes")
        return resp.body

    for bill_id in opts["bills"]:
        page = read_bill_page(save(f"bill-{bill_id}.html", bill_url(int(bill_id))))
        for vote in page.votes if page is not None else ():
            save(f"vote-{vote.vote_id}.html", vote.url)
    for session in opts["citators"]:
        for chamber in ("senhist", "hsehist"):
            save(f"{session}-{chamber}.pdf", citator_url(session, chamber))
    for bill_id in opts["committee"]:
        held = out / f"bill-{bill_id}.html.gz"
        body = (
            gzip.decompress(held.read_bytes())
            if held.exists()
            else save(f"bill-{bill_id}.html", bill_url(int(bill_id)))
        )
        page = read_bill_page(body, int(bill_id))
        for row in page.committee_votes if page is not None else ():
            save(f"committee-vote-{row.vote_id}.html", row.url)
    for ref in opts["senate"]:
        year, number = ref.split("/")
        save(f"senate-{year}-{number}.html", senate_bill_url(year, number))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
