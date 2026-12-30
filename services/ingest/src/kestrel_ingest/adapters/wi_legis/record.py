"""Record Wisconsin Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.wi_legis.record <out dir> <year> <schedule day YYYY-MM-DD>
        <item> [<item> ...]

An item is a daily calendar (`assembly:assembly_calendar_26_02_19_2`) or a proposal (`ab604`).
Writes, gzipped: both chambers' vote lists (`votes-<house>.html.gz`) and calendar lists
(`calendars-<house>.html.gz`), the six regular-session proposal lists
(`list-<asm|sen>-<kind>.html.gz`), the committee schedule's print view for the week of the day
(`schedule-<day>.html.gz`), each named calendar (`calendar-<name>.html.gz`), and each proposal's
page (`<code>.html.gz`) with every roll call it links (`roll-<id>.html.gz`) and every committee
record it links (`rocp-<document id>.html.gz`, K-353).

Requests go through PoliteClient (robots.txt, 1 request a second per host) with the fixture
recording User-Agent. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.wi_legis import parse
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    year = int(argv[1])
    day = date.fromisoformat(argv[2])
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)

    def save(name: str, url: str) -> bytes | None:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {url}")
        if resp.status != 200:
            return None
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        return resp.body

    for house in ("assembly", "senate"):
        save(f"votes-{house}.html", parse.vote_list_url(year, house))
        save(f"calendars-{house}.html", parse.calendar_list_url(year, house))
    for house, kind in parse.LISTS:
        save(f"list-{house}-{kind}.html", parse.listing_url(year, house, kind))
    save(f"schedule-{day.isoformat()}.html", parse.schedule_url(day))
    for item in argv[3:]:
        if ":" in item:
            house, name = item.split(":", 1)
            save(f"calendar-{name}.html", parse.calendar_url(year, house, name))
            continue
        bill = parse.bill_ref(item)
        if bill is None:
            print(f"not a proposal: {item}", file=sys.stderr)
            return 2
        body = save(f"{bill.code}.html", parse.proposal_url(year, bill))
        if body is None:
            continue
        page = parse.proposal_page(body, bill)
        for row in page.history:
            for vote_id in row.votes:
                if not (out / f"roll-{vote_id}.html.gz").exists():
                    save(f"roll-{vote_id}.html", parse.vote_url(year, vote_id))
        for link in page.records:
            if not (out / f"rocp-{link.doc_id}.html.gz").exists():
                save(f"rocp-{link.doc_id}.html", parse.record_url(link))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
