"""Record Missouri fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.mo_legislature.record <out dir> <year> \
        --days YYYY-MM-DD,... --senate SB835=417,SJR87=104,... --house HB1740,HB2002,... \
        --house-journals 46,... --senate-journal-list \
        --senate-journals /26info/Journals/X.pdf,...

Writes each payload gzipped under `<out>`: the Senate day lists (`daily-<YYYYMMDD>`), the Senate
bill list (`senate-list`), each Senate bill's page, actions and versions (`senate-<bill>-page`,
`-actions`, `-text`), and the House bill list, calendar, hearings and bills (`house-list`,
`house-calendar`, `house-hearings`, `house-<bill>`), and with the journal options (K-350) the
House journals (`house-journal-<NNN>`), the Senate's journal list (`senate-journal-list`) and
Senate journals by their path (`senate-journal-<file name>`). Every request goes through
`PoliteClient`, so robots.txt, the 1 second default and the House's 20 second `Crawl-delay`
hold. Tests read these files and never call the sites.
"""

from __future__ import annotations

import argparse
import gzip
import re
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.http import PoliteClient, live_user_agent

_BILL = re.compile(r"^([A-Z]+)(\d+)$")


def _bill(text: str) -> tuple[str, int]:
    m = _BILL.match(text)
    if not m:
        raise SystemExit(f"not a bill: {text!r}")
    return m[1], int(m[2])


def manifest(args: argparse.Namespace) -> list[tuple[str, str]]:
    year = int(args.year)
    out: list[tuple[str, str]] = []
    for day in filter(None, args.days.split(",")):
        d = date.fromisoformat(day)
        out.append((f"daily-{d:%Y%m%d}", ep.daily_actions_url(d, year)))
    if args.senate_list:
        out.append(("senate-list", ep.senate_list_url(year)))
    for item in filter(None, args.senate.split(",")):
        bill, _, raw_id = item.partition("=")
        bill_type, number = _bill(bill)
        bill_id = int(raw_id)
        out += [
            (f"senate-{bill}-page", ep.senate_bill_url(year, bill_id)),
            (f"senate-{bill}-actions", ep.senate_actions_url(year, bill_id, bill_type, number)),
            (f"senate-{bill}-text", ep.senate_text_url(year, bill_id)),
        ]
    if not args.journals_only:
        out += [
            ("house-list", ep.house_list_url(year)),
            ("house-calendar", ep.house_calendar_url(year)),
            ("house-hearings", ep.house_hearings_url(year)),
        ]
    for day in filter(None, args.house_journals.split(",")):
        out.append((f"house-journal-{int(day):03d}", ep.house_journal_url(year, int(day))))
    if args.senate_journal_list:
        out.append(("senate-journal-list", ep.senate_journal_list_url(year)))
    for path in filter(None, args.senate_journals.split(",")):
        stem = path.rsplit("/", 1)[-1].removesuffix(".pdf")
        out.append((f"senate-journal-{stem}", f"{ep.SENATE_SITE}{path}"))
    for bill in filter(None, args.house.split(",")):
        bill_type, number = _bill(bill)
        out.append((f"house-{bill}", ep.house_bill_url(year, bill_type, number)))
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.adapters.mo_legislature.record")
    parser.add_argument("out")
    parser.add_argument("year")
    parser.add_argument("--days", default="")
    parser.add_argument("--senate", default="")
    parser.add_argument("--senate-list", action="store_true")
    parser.add_argument("--house", default="")
    parser.add_argument("--house-journals", default="")
    parser.add_argument("--senate-journal-list", action="store_true")
    parser.add_argument("--senate-journals", default="")
    parser.add_argument("--journals-only", action="store_true", help="skip the House lists")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    for name, url in manifest(args):
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        print(f"{name}: {len(resp.body)} bytes {resp.etag or ''} {resp.last_modified or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
