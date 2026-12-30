"""Record Kansas API fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ks_kslegislature.record <out dir> [<BILLNO> ...]

Writes gzipped bodies to `<out>`: `biennia`, the newest `events` page, every `votes` page and
every `bill_status` page of the active biennium, the `bill_status/<BILLNO>/` detail of each named
bill and of the bills in the three newest events, and the `votes/<apn>/` detail of every roll
call on the named bills. Requests go through PoliteClient at `PACE` seconds (the API's anonymous
limit is 30 a minute) with the rule 13 User-Agent. Tests read these files and never call the API.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.ks_kslegislature import parse
from kestrel_ingest.http import PoliteClient, live_user_agent


def fixture_name(kind: str, key: str | int = "") -> str:
    """The file a recorded body is kept in: 'events-0.json.gz', 'vote-<apn with dashes>...'."""
    text = str(key).replace("/", "-").replace(".odt", "")
    return f"{kind}-{text}.json.gz" if text != "" else f"{kind}.json.gz"


def vote_fixture(apn: str) -> str:
    """'b2025_26/year2/house/.../vote_records/0437_SB430.odt' -> 'vote-house-0437_SB430.json.gz'."""
    parts = apn.split("/")
    return fixture_name("vote", f"{parts[2]}-{parts[-1]}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent(), parse.PACE)

    def get(url: str, name: str) -> bytes:
        resp = client.get(url)
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / name).write_bytes(gzip.compress(resp.body, mtime=0))
        return resp.body

    biennium = parse.active_biennium(get(parse.biennia_url(), fixture_name("biennia")))
    events = parse.parse_events(get(parse.events_url(biennium), fixture_name("events", 0)))
    bills = list(dict.fromkeys(argv[1:]))
    for entry in events.entries[:3]:
        bills.extend(b for b in entry.bills if b not in bills)
    offset, votes = 0, []
    while True:
        page = parse.parse_votes(
            get(parse.votes_url(biennium, offset), fixture_name("votes", offset))
        )
        votes.extend(page.entries)
        if not page.more:
            break
        offset += parse.VOTES_PAGE
    offset = 0
    while True:
        _, _, more = parse.parse_bill_page(
            get(parse.bills_url(biennium, offset), fixture_name("bills", offset))
        )
        if not more:
            break
        offset += parse.BILLS_PAGE
    for billno in bills:
        get(parse.bill_url(biennium, billno), fixture_name("bill", billno))
    for vote in votes:
        if vote.bills and vote.bills[0] in argv[1:]:
            get(parse.vote_url(biennium, vote.key), vote_fixture(vote.key))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
