"""Record Connecticut General Assembly fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ct_cga.record <out dir> <year> [<vote pdf name> ...]

Over one anonymous, paced FTP login to `ftp.cga.ct.gov` it writes, gzipped:

* the `/pub/data/` CSVs the adapter reads, with their MDTM times in `stamps.json`;
* `vote-h.txt`, `vote-s.txt`, `tob-h.txt` and `tob-s.txt`: the names in `/<year>/vote/h/pdf/`,
  `/<year>/vote/s/pdf/` (roll calls) and `/<year>/tob/h/pdf/`, `/<year>/tob/s/pdf/` (bill text);
* each named roll call PDF, as `votes/<name>.gz`.

A file already in the folder is kept, not fetched again, so a second pass can add roll calls
to a recording. Tests read these files and never call the live server.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.ct_cga.parse import DATA_FILES, LISTINGS, data_url, listing_url
from kestrel_ingest.http import FtpClient, live_user_agent

HOST = "ftp.cga.ct.gov"


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    year = int(argv[1])
    (out / "votes").mkdir(parents=True, exist_ok=True)
    session = FtpClient(live_user_agent()).open(HOST)
    stamps_file = out / "stamps.json"
    stamps: dict[str, str | None] = (
        json.loads(stamps_file.read_text()) if stamps_file.exists() else {}
    )
    try:
        for name in DATA_FILES:
            if (out / f"{name}.gz").exists():  # recorded once: a second pass adds only votes
                continue
            resp = session.get(data_url(name))
            print(f"{name}: {resp.status}, {len(resp.body)} bytes, MDTM {resp.last_modified}")
            if resp.status == 200:
                (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
                stamps[name] = resp.last_modified
        listed: dict[str, str] = {}
        for kind in LISTINGS:
            listing = out / f"{kind}.txt"
            if listing.exists():
                names = listing.read_text().split()
            else:
                names = session.list(listing_url(year, kind))
                listing.write_text("".join(f"{n}\n" for n in names))
            print(f"{listing_url(year, kind)}: {len(names)} files")
            listed.update({n.rsplit("/", 1)[-1]: n for n in names})
        for name in argv[2:]:
            path = listed.get(name)
            if path is None:
                print(f"{name}: not listed")
                continue
            resp = session.get(f"ftp://{HOST}{path}", mdtm=False)
            print(f"{name}: {resp.status}, {len(resp.body)} bytes")
            if resp.status == 200:
                (out / "votes" / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    finally:
        session.close()
    stamps_file.write_text(json.dumps(stamps, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
