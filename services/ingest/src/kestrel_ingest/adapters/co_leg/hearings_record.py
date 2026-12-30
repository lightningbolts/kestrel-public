"""Record Colorado schedule, committee and summary fixtures once (AGENTS.md rule 14, K-512).

    python -m kestrel_ingest.adapters.co_leg.hearings_record <out dir> --schedule --committees
        [--committee "URL NAME"] [--summary ID] [--agenda "URL NAME"]

Writes each body gzipped under `<out>`, through `PoliteClient` (robots.txt, 1 request a second)
with the fixture recording User-Agent. Tests read these files and never call the site.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.co_leg import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="co_leg.hearings_record")
    parser.add_argument("out")
    parser.add_argument("--schedule", action="store_true")
    parser.add_argument("--committees", action="store_true")
    parser.add_argument("--committee", action="append", default=[])
    parser.add_argument("--summary", action="append", default=[])
    parser.add_argument("--agenda", action="append", default=[])
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)

    def save(name: str, url: str) -> None:
        resp = client.get(url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))

    if args.schedule:
        save("schedule.html", hearings.SCHEDULE)
    if args.committees:
        save("committees.html", hearings.COMMITTEES)
    for item in args.committee:
        url, _, name = item.partition(" ")
        save(f"committee-{name}.html", url)
    for meeting_id in args.summary:
        save(
            f"summary-{meeting_id}.html", f"{hearings.BASE}/committee_meeting_summary/{meeting_id}"
        )
    for item in args.agenda:
        url, _, name = item.partition(" ")
        save(f"agenda-{name}.html", url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
