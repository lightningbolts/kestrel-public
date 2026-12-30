"""Record the New Hampshire dump fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.nh_gencourt.record <out dir>

Loads the dump's index page (which regenerates the files), then fetches each file the runner
reads, at the host's `Crawl-delay: 11`, and writes `<out>/<file>.gz`, gzipped. Prints each
file's status, size, ETag and Last-Modified, and writes them to `<out>/headers.json`. A second,
conditional GET of the Docket checks that the host answers 304 while the index is not loaded
again. Tests read these files and never call the General Court.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.nh_gencourt.parse import FILES, INDEX_URL, url
from kestrel_ingest.http import PoliteClient, live_user_agent


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    index = client.get(INDEX_URL)
    print(f"index: HTTP {index.status}, {len(index.body)} bytes")
    headers: dict[str, dict[str, str | int | None]] = {}
    for name, file in FILES.items():
        resp = client.get(url(name))
        print(
            f"{file}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            continue
        (out / f"{file}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        headers[file] = {"etag": resp.etag, "last_modified": resp.last_modified}
    (out / "headers.json").write_text(json.dumps(headers, indent=2, sort_keys=True) + "\n")
    held = headers.get(FILES["docket"])
    if held:
        again = client.get(
            url("docket"), etag=str(held["etag"] or ""), last_modified=str(held["last_modified"])
        )
        print(f"conditional GET of {FILES['docket']}: HTTP {again.status}, {len(again.body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
