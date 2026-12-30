"""Record North Carolina fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.nc_ncleg.record <out dir> <year> <from MM-DD-YYYY>
        <to MM-DD-YYYY> <bill> [<bill> ...]

Writes, gzipped: the session's bill list (`listing-<year>.xml.gz`), both chambers' action feeds
for the date range (`actions-<H|S>-<from>-<to>.xml.gz`), and for each bill ('H34') its history
feed (`history-<bill>.xml.gz`), its page (`page-<bill>.html.gz`), and every roll call transcript
the page links (`roll-<H|S>-<n>.html.gz`). Requests go through PoliteClient: robots.txt, the
`www` host's 2-second Crawl-delay, and the rule 13 User-Agent. Tests read these files and never
call the site.
"""

from __future__ import annotations

import gzip
import sys
from datetime import datetime
from pathlib import Path

from kestrel_ingest.adapters.nc_ncleg.parse import (
    bill_page,
    bill_ref,
    chamber_actions_url,
    history_url,
    listing_url,
    page_url,
    roll_call_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) < 5:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    year = int(argv[1])
    begin = datetime.strptime(argv[2], "%m-%d-%Y").date()
    end = datetime.strptime(argv[3], "%m-%d-%Y").date()
    client = PoliteClient(live_user_agent())

    def save(name: str, url: str) -> bytes | None:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {url}")
        if resp.status != 200:
            return None
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        return resp.body

    save(f"listing-{year}.xml", listing_url(year))
    for letter in ("H", "S"):
        save(
            f"actions-{letter}-{argv[2]}-{argv[3]}.xml",
            chamber_actions_url(year, letter, begin, end),
        )
    for code in argv[4:]:
        bill = bill_ref(f"/BillLookUp/{year}/{code}")
        if bill is None:
            print(f"not a bill: {code}", file=sys.stderr)
            return 2
        save(f"history-{bill.code}.xml", history_url(year, bill))
        page = save(f"page-{bill.code}.html", page_url(year, bill))
        if page is None:
            continue
        for row in bill_page(page).votes:
            name = f"roll-{row.letter}-{row.number}.html"
            if not (out / f"{name}.gz").exists():
                save(name, roll_call_url(year, row.letter, row.number))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
