"""Record Photon and Nominatim answers for address suggestions (decision 0133, rule 14).

Run once by hand, never from a test:

    uv run python scripts/fixtures/record_address_suggestions.py [--only photon-nothing,...]

Reads apps/web/test/fixtures/address-suggest/cases.json and writes each raw response body to
responses/<id>.json beside it, byte for byte. The lines are public buildings (the Washington
State Capitol, Seattle City Hall, the White House) or made-up text, never anyone's home.

The requests are the ones the web app sends (apps/web/lib/address-suggest.ts, photonUrl and
nominatimUrl). The client waits 1 second between requests per host (Nominatim's usage policy
and rule 12), reads robots.txt, and sends the Kestrel User-Agent (rule 13): the full string when
KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are set, otherwise the decision 0003
fixture-recording one.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient, live_user_agent

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "apps/web/test/fixtures/address-suggest"
PHOTON = "https://photon.komoot.io/api/"
NOMINATIM = "https://nominatim.openstreetmap.org/search"

# Keep in step with STATE_BIAS and US_BIAS in apps/web/lib/address-suggest.ts (only the states
# the cases use).
BIAS = {"wa": (47.4, -122.3)}
US_BIAS = (39.8, -98.6)


def normalize(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()[:120]


def photon_url(line: str, state: str | None) -> str:
    lat, lon = BIAS.get(state or "", US_BIAS)
    params = [
        ("q", normalize(line)),
        ("limit", "15"),
        ("lang", "en"),
        ("layer", "house"),
        ("layer", "street"),
        ("lat", str(lat)),
        ("lon", str(lon)),
        ("zoom", "7" if state else "4"),
        ("location_bias_scale", "0.3"),
    ]
    return f"{PHOTON}?{urlencode(params)}"


def nominatim_url(line: str, state: str | None) -> str:
    q = normalize(line)
    # withState in apps/web/lib/geocoder.ts: the cases name no state or ZIP code of their own.
    if state:
        q = f"{q}, {state.upper()}"
    params = {
        "q": q,
        "format": "jsonv2",
        "addressdetails": "1",
        "limit": "5",
        "countrycodes": "us,pr",
    }
    return f"{NOMINATIM}?{urlencode(params)}"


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
    parser.add_argument("--only", help="comma-separated case ids to record")
    args = parser.parse_args(argv)

    cases = json.loads((FIXTURES / "cases.json").read_text())
    wanted = set(args.only.split(",")) if args.only else None
    client = PoliteClient(user_agent(), min_interval=1.0)
    out = FIXTURES / "responses"
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for case in cases:
        if wanted and case["id"] not in wanted:
            continue
        build = photon_url if case["source"] == "photon" else nominatim_url
        resp = client.get(build(case["line"], case["state"]))
        if resp.status == 200:
            (out / f"{case['id']}.json").write_bytes(resp.body)
        else:
            failed += 1
        print(f"{case['id']}: HTTP {resp.status}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
