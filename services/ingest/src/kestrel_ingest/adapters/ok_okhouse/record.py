"""Record Oklahoma House floor vote fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ok_okhouse.record <out dir> [<rcs> ...]

Writes `<out>/showvotes-<YYYYMMDD>.html.gz` (the vote list's first page, as served) and
`<out>/<NN>LEG/OKH<rcs>.TXT.gz` for each roll call the page lists, plus each extra roll call
number given, all gzipped. It prints each file's status, size, ETag and Last-Modified, then
makes a conditional GET of the first roll call with its own ETag, to check that the House
answers 304 (the runner never fetches a stored roll call again, but a re-check costs no body).
Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import sys
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.ok_okhouse.parse import LIST_URL, parse_vote_list, roll_call_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    resp = client.get(LIST_URL)
    print(f"list: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}")
    if resp.status != 200:
        return 1
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    (out / f"showvotes-{stamp}.html.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    listed = parse_vote_list(resp.body)
    files = [r.file for r in listed.rows] + [f"OKH{int(n):05d}.TXT" for n in argv[1:]]
    folder = out / f"{listed.legislature}LEG"
    folder.mkdir(exist_ok=True)
    first = None
    for name in dict.fromkeys(files):
        url = roll_call_url(listed.legislature, name)
        got = client.get(url)
        print(f"{name}: HTTP {got.status}, {len(got.body)} bytes, {got.etag} {got.last_modified}")
        if got.status != 200:
            continue
        (folder / f"{name}.gz").write_bytes(gzip.compress(got.body, mtime=0))
        first = first or (url, got.etag, got.last_modified)
    if first is not None:
        url, etag, modified = first
        again = client.get(url, etag=etag, last_modified=modified)
        print(f"conditional GET of {url}: HTTP {again.status}, {len(again.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
