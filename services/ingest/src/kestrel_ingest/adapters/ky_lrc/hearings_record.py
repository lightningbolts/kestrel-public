"""Record Kentucky calendar, committee and agenda fixtures once (AGENTS.md rule 14, K-512).

    python -m kestrel_ingest.adapters.ky_lrc.hearings_record <out dir> --calendar
        [--list URL] [--detail "URL NAME"] [--materials "URL NAME"]
        [--agendas "URL NAME" ...]

Writes each body gzipped under `<out>`, through `PoliteClient` (robots.txt, 1 request a second)
with the fixture recording User-Agent. Tests read these files and never call the sites.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.ky_lrc import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ky_lrc.hearings_record")
    parser.add_argument("out")
    parser.add_argument("--calendar", action="store_true")
    parser.add_argument("--list", action="append", default=[])
    parser.add_argument("--detail", action="append", default=[])
    parser.add_argument("--materials", action="append", default=[])
    parser.add_argument("--agendas", action="append", default=[])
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

    if args.calendar:
        save("calendar.html", hearings.CALENDAR)
    for item in args.list:
        save(f"list-{item}.html", f"https://legislature.ky.gov/Committees/{item}")
    for item in args.detail:
        url, _, name = item.partition(" ")
        save(f"detail-{name}.html", url)
    for item in args.materials:
        url, _, name = item.partition(" ")
        save(f"materials-{name}.html", url)
    for item in args.agendas:
        url, _, name = item.partition(" ")
        save(f"agenda-{name}.pdf", url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
