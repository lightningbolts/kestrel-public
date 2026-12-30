"""Record Mississippi bill status fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ms_billstatus.record <out dir> <session> [<measure> ...]

Writes, under `<out>/<session>/`:

* `allmsrs.xml.gz`: the session's change list, gzipped (the regular session's is about 2 MB);
* `history/<type><nnnn>.xml`: each named measure's history ('HB1', 'SB2001'), or every measure
  in the change list when none is named;
* `votes/<house|senate>/<file>.pdf`: every roll call PDF those histories link to.

It also writes `<out>/sessions.htm` and prints each file's status, size, ETag and Last-Modified,
then makes a conditional GET of the change list with its own validators, to check that the
server answers 304 (a quiet poll costs no body). Uses the rule 13 User-Agent when
KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set, else the fixture-recording one. Tests
read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.ms_billstatus.parse import (
    SESSIONS_URL,
    history_url,
    listing_url,
    measure_id,
    parse_history,
    parse_listing,
)
from kestrel_ingest.http import (
    FIXTURE_RECORDING_USER_AGENT,
    PoliteClient,
    Response,
    live_user_agent,
)


def _agent() -> str:
    try:
        return live_user_agent()
    except RuntimeError:
        return FIXTURE_RECORDING_USER_AGENT


def _show(name: str, r: Response) -> None:
    print(f"{name}: HTTP {r.status}, {len(r.body)} bytes, {r.etag} {r.last_modified}")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, session = Path(argv[0]), argv[1]
    root = out / session
    (root / "history").mkdir(parents=True, exist_ok=True)
    client = PoliteClient(_agent())

    sessions = client.get(SESSIONS_URL)
    _show("sessions.htm", sessions)
    if sessions.status == 200:
        (out / "sessions.htm").write_bytes(sessions.body)

    url = listing_url(session)
    listing = client.get(url)
    _show("allmsrs.xml", listing)
    if listing.status != 200:
        return 1
    (root / "allmsrs.xml.gz").write_bytes(gzip.compress(listing.body, mtime=0))
    # The ETag changes from one request to the next (Cloudflare in front of IIS), so only
    # If-Modified-Since can answer 304; with both, the server answers 200 (decision 0165).
    for name, last_modified, etag in (
        ("If-Modified-Since", listing.last_modified, None),
        ("If-None-Match", None, listing.etag),
    ):
        again = client.get(url, etag=etag, last_modified=last_modified)
        print(f"conditional GET with {name}: HTTP {again.status}, {len(again.body)} bytes")

    parsed = parse_listing(listing.body, url)
    wanted = [measure_id(m) for m in argv[2:]] or [(m.bill_type, m.number) for m in parsed.measures]
    for bill_type, number in wanted:
        h_url = history_url(session, bill_type, number)
        resp = client.get(h_url)
        _show(f"{bill_type}{number}", resp)
        if resp.status != 200:
            continue
        (root / "history" / f"{bill_type}{number:04d}.xml").write_bytes(resp.body)
        for v_url in parse_history(resp.body, h_url, session).vote_urls:
            target = root / "votes" / "/".join(v_url.split("/votes/", 1)[1].split("/")[-2:])
            if target.exists():
                continue
            vote = client.get(v_url)
            _show(f"  {target.relative_to(root)}", vote)
            if vote.status == 200:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(vote.body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
