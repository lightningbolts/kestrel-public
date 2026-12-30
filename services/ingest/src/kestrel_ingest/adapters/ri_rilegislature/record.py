"""Record Rhode Island fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ri_rilegislature.record <out dir> <year> \
        <House|Senate>:<YYYYMMDD> ...

Writes, gzipped: each chamber's session day list (`list-<House>.html.gz`), each named day page
(`day-<House>-<YYYYMMDD>.html.gz`), every roll call report that day links to
(`report-<House>-<id>.html.gz`), and the year's House and Senate text indexes
(`text-<House>-<year>.html.gz`). A second, conditional GET of each text index checks that the
host answers 304 to its own ETag. Prints each file's status, size, ETag and Last-Modified. Tests
read these files and never call the source.
"""

from __future__ import annotations

import gzip
import os
import re
import sys
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ri_rilegislature.urls import (
    HOUSES,
    day_url,
    list_url,
    report_url,
    text_index_url,
)
from kestrel_ingest.http import (
    FIXTURE_RECORDING_USER_AGENT,
    PoliteClient,
    Response,
    live_user_agent,
)

_REPORT = re.compile(r'href="/Votes/(?:House|Senate)/Report/(\d+)"')


def _agent() -> str:
    if os.environ.get("KESTREL_BOT_DOMAIN") and os.environ.get("SCRAPER_CONTACT_EMAIL"):
        return live_user_agent()
    return FIXTURE_RECORDING_USER_AGENT  # decision 0003


def _save(out: Path, name: str, resp: Response) -> None:
    print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}")
    if resp.status == 200:
        (out / f"{name}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, year = Path(argv[0]), int(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(_agent())
    for house in HOUSES:
        _save(out, f"list-{house}", client.get(list_url(house)))
    for arg in argv[2:]:
        house, _, raw = arg.partition(":")
        day = date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
        resp = client.get(day_url(house, day))
        _save(out, f"day-{house}-{raw}", resp)
        for rid in dict.fromkeys(_REPORT.findall(resp.body.decode("utf-8", "replace"))):
            _save(out, f"report-{house}-{rid}", client.get(report_url(house, int(rid))))
    for house in HOUSES:
        url = text_index_url(house, year)
        resp = client.get(url)
        _save(out, f"text-{house}-{year}", resp)
        again = client.get(url, etag=resp.etag, last_modified=resp.last_modified)
        print(f"conditional GET of {url}: HTTP {again.status}, {len(again.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
