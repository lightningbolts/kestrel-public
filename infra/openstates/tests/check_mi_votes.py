"""Checks the patched Michigan vote scraper on recorded journals, inside the image build (K-301,
K-360).

Runs after the patches apply and the scrapers' own dependencies are installed, with
PYTHONPATH=/opt/openstates/openstates/scrapers. It imports Open States code, so it lives in
infra/openstates/ only and never in a Kestrel package (AGENTS.md rule 22). The build fails when
the scraper's roll calls differ from `mi_votes/expected.json`.

`mi_votes/` mirrors services/ingest/tests/fixtures/mi_votes/ byte for byte (the image's build
context is infra/openstates/ alone). There, test_k301_mi_senate_cast_names.py checks the
mirror and checks every expected roll call against the journal's printed totals and Kestrel's
vote sums. The fixtures were recorded once (that directory's README.md); this check never
calls the site.

    python check_mi_votes.py [fixture dir]
"""

from __future__ import annotations

import gzip
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import lxml.html
import scrapelib
from mi.bills import MIBillScraper
from openstates.scrape import Bill


def scraper(fixtures: Path) -> MIBillScraper:
    """A scraper whose requests read the recorded journals. Any other URL answers 404, as a
    journal the fixtures do not hold, so its roll call is skipped."""
    s = MIBillScraper.__new__(MIBillScraper)
    # Scraper.__init__ (not run here) binds these to the logger.
    s.logger = logging.getLogger("mi-check")
    s.info, s.warning = s.logger.info, s.logger.warning

    def get(url: str, **_: Any) -> SimpleNamespace:
        path = fixtures / f"{url.rsplit('/', 1)[-1]}.gz"
        if not path.exists():
            raise scrapelib.HTTPError(SimpleNamespace(status_code=404, url=url, text=""))
        return SimpleNamespace(content=gzip.decompress(path.read_bytes()))

    s.get = get
    return s


def roll_calls(fixtures: Path, case: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The scraper's roll calls for one recorded bill page, by roll call number."""
    page = lxml.html.fromstring(gzip.decompress((fixtures / f"{case['page']}.gz").read_bytes()))
    bill = Bill(case["bill"], case["session"], "A bill", chamber=case["chamber"])
    out: dict[str, dict[str, Any]] = {}
    for vote in scraper(fixtures).scrape_votes(bill, page):
        number = vote.motion_text.upper().split("ROLL CALL #")[1].split()[0]
        casts: dict[str, list[str]] = {}
        for v in vote.votes:
            casts.setdefault(v["option"], []).append(v["voter_name"])
        out[number] = {
            "source": vote.sources[0]["url"].rsplit("/", 1)[-1],
            "counts": {c["option"]: c["value"] for c in vote.counts},
            "casts": casts,
        }
    return out


def main(argv: list[str]) -> int:
    fixtures = Path(argv[1]) if len(argv) > 1 else Path(__file__).parent / "mi_votes"
    expected = json.loads((fixtures / "expected.json").read_text())
    failed = 0
    # "house_bills": House roll calls whose excused and non-voting members the journal does not
    # name (K-360, decision 0431)
    for case in expected["bills"] + expected.get("house_bills", []):
        got = roll_calls(fixtures, case)
        for number, want in case["roll_calls"].items():
            have = got.get(number)
            if have != {k: want[k] for k in ("source", "counts", "casts")}:
                failed += 1
                print(f"MI {case['bill']} roll call {number}: expected {want}, got {have}")
    house = expected["house"]
    names = scraper(fixtures).parse_roll_call(
        f"https://example.invalid/{house['journal']}", house["roll_call"], house["session"]
    )
    if dict(names or {}) != house["casts"]:
        failed += 1
        print(f"MI House roll call {house['roll_call']}: expected {house['casts']}, got {names}")
    if failed:
        print(f"check_mi_votes: {failed} roll calls differ")
        return 1
    print("check_mi_votes: every recorded Michigan roll call matches")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
