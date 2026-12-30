"""Record Delaware meeting fixtures once (AGENTS.md rule 14, K-514).

    python -m kestrel_ingest.adapters.de_legis.hearings_record <out dir> [--assembly N]
        [--committee ID ...] [--meeting ID ...]

Writes the upcoming grid, the committee list of each assembly, each committee's minutes and each
meeting's agenda items, gzipped, through `PoliteClient` (robots.txt, one request a second) with
the fixture recording User-Agent.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from pathlib import Path

from kestrel_ingest.adapters.de_legis import hearings
from kestrel_ingest.adapters.de_legis.parse import FORM_TYPE, KENDO_FORM
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="de_legis.hearings_record")
    parser.add_argument("out")
    parser.add_argument("--assembly", type=int, default=153)
    parser.add_argument("--committee", type=int, action="append", default=[])
    parser.add_argument("--meeting", type=int, action="append", default=[])
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)

    def save(name: str, url: str) -> None:
        resp = client.post(url, KENDO_FORM, FORM_TYPE)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))

    save("upcoming", hearings.UPCOMING)
    for assembly in (153, 154):
        save(f"committees-{assembly}", hearings.committees_url(assembly))
    for committee in args.committee:
        save(f"minutes-{committee}", hearings.minutes_url(committee))
    for meeting in args.meeting:
        save(f"items-{meeting}", hearings.items_url(meeting))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
