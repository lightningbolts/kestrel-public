"""Record South Carolina meeting and agenda fixtures once (AGENTS.md rule 14, K-512).

    python -m kestrel_ingest.adapters.sc_statehouse.hearings_record <out dir> <week> [...]
        [--agendas 126h16284,126j16697]

A week is the `archiveweek` number (`0` is the current week, `-1` the next). It writes both
chambers' pages gzipped (`week-<n>-H.html.gz`, `-S`), and, for each agenda PDF the pages link
(and any named with `--agendas`), a gzipped PDF when that is under 200 KB, else its extracted
text (`agenda-<stem>.txt.gz`). Requests go through `PoliteClient` (robots.txt, 1 request a
second) with the fixture recording User-Agent. Tests read these files and never call the site.
"""

from __future__ import annotations

import argparse
import gzip
import io
import sys
from pathlib import Path

import pypdf

from kestrel_ingest.adapters.sc_statehouse import hearings
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

LIMIT = 200_000


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="sc_statehouse.hearings_record")
    parser.add_argument("out")
    parser.add_argument("weeks", nargs="+")
    parser.add_argument("--agendas", default="")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    wanted = {a.strip().lower() for a in args.agendas.split(",") if a.strip()}
    stems: set[str] = set()
    for raw in args.weeks:
        seq = int(raw)
        for chamber in ("H", "S"):
            resp = client.get(hearings.page_url(chamber, seq))
            print(f"week-{seq}-{chamber}: HTTP {resp.status}, {len(resp.body)} bytes")
            if resp.status != 200:
                return 1
            (out / f"week-{seq}-{chamber}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
            stems |= {ref.stem for ref in hearings.parse_page(resp.body, chamber)}
    if wanted:
        stems = wanted
    for stem in sorted(stems):
        resp = client.get(hearings.agenda_url(stem))
        print(f"agenda-{stem}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        packed = gzip.compress(resp.body, mtime=0)
        if len(packed) <= LIMIT:
            (out / f"agenda-{stem}.pdf.gz").write_bytes(packed)
            continue
        reader = pypdf.PdfReader(io.BytesIO(resp.body))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        (out / f"agenda-{stem}.txt.gz").write_bytes(gzip.compress(text.encode(), mtime=0))
        print(f"  {stem}: {len(packed)} bytes compressed, wrote its text instead")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
