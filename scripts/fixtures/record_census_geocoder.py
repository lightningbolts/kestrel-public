"""Record Census Geocoder responses for the district finder test (K-10, AGENTS.md rule 14).

Run once by hand, never from a test:

    uv run python scripts/fixtures/record_census_geocoder.py [--only wa-1,wa-2]
    uv run python scripts/fixtures/record_census_geocoder.py --search

Reads the test addresses from apps/web/test/fixtures/census-geocoder/addresses.json and writes
each raw response body to responses/<id>.json beside it, byte for byte. With --search it reads
search-cases.json instead (incomplete and ambiguous lines for the address search) and writes to
search/<id>.json. The addresses are public buildings (city halls, county offices), not anyone's
home.

The request is the same one the web app sends (apps/web/lib/geocoder.ts): the one-line address
geographies endpoint, Current benchmark and vintage, the congressional and both state
legislative layers. The client waits 1 second between requests and reads robots.txt
(rules 12 and 13). It sends the full rule 13 User-Agent when KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL are set, and otherwise the fixture-recording User-Agent from decision 0003.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "apps/web/test/fixtures/census-geocoder"
ENDPOINT = "https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress"
# Keep in step with GEOCODER_PARAMS in apps/web/lib/geocoder.ts.
PARAMS = {
    "benchmark": "Public_AR_Current",
    "vintage": "Current_Current",
    "layers": "54,56,58",
    "format": "json",
}


def user_agent() -> str:
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    print(
        "KESTREL_BOT_DOMAIN or SCRAPER_CONTACT_EMAIL not set: using the decision 0003 "
        "fixture-recording User-Agent",
        file=sys.stderr,
    )
    return FIXTURE_RECORDING_USER_AGENT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated address ids to record")
    parser.add_argument("--search", action="store_true", help="record search-cases.json instead")
    args = parser.parse_args(argv)

    if args.search:
        cases, outdir = "search-cases.json", "search"
    else:
        cases, outdir = "addresses.json", "responses"
    addresses = json.loads((FIXTURES / cases).read_text())
    wanted = set(args.only.split(",")) if args.only else None
    client = PoliteClient(user_agent(), min_interval=1.0)
    out = FIXTURES / outdir
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for entry in addresses:
        if wanted and entry["id"] not in wanted:
            continue
        url = f"{ENDPOINT}?{urlencode({'address': entry['address'], **PARAMS})}"
        resp = client.get(url)
        matches = 0
        if resp.status == 200:
            body = json.loads(resp.body)
            matches = len(body.get("result", {}).get("addressMatches", []))
            (out / f"{entry['id']}.json").write_bytes(resp.body)
        else:
            failed += 1
        print(f"{entry['id']}: HTTP {resp.status}, {matches} match(es)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
