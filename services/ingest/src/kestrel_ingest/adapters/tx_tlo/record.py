"""Record Texas Legislature Online fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.tx_tlo.record <out dir> <session> [<bill id> ...]

For the session (`891`, `90R`), records both change lists and every bill they name, plus each
bill id given ('HB 2'), from the TLC's anonymous FTP site through `FtpClient`: one login, 1
request per second, the rule 13 contact address as the password. Writes
`<out>/<session>/history.xml.gz`, `history_periodic.xml.gz` and `<id>.xml.gz` (gzipped) and
`<out>/<session>/stamps.json` (each file's FTP path and MDTM time). Tests read these files and
never call the site.

    python -m kestrel_ingest.adapters.tx_tlo.record journals <out dir> <journal URL> ...

Records House and Senate journal pages (K-354) through `PoliteClient` (1 request per second,
the rule 13 User-Agent): `<out>/journals/<file name>.gz`, the body exactly as served, gzipped,
and `<out>/journals/statuses.json` (each URL's HTTP status).
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.tx_tlo.parse import HOST, bill_path, list_url, parse_change_list
from kestrel_ingest.http import FtpClient, PoliteClient, live_user_agent


def journals(out: Path, urls: list[str]) -> int:
    out = out / "journals"
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    statuses: dict[str, int] = {}
    for url in urls:
        resp = client.get(url)
        name = url.rsplit("/", 1)[-1]
        print(f"{name}: {resp.status}, {len(resp.body)} bytes")
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        statuses[url] = resp.status
    (out / "statuses.json").write_text(json.dumps(statuses, indent=1, sort_keys=True) + "\n")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "journals":
        return journals(Path(argv[1]), argv[2:])
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, session = Path(argv[0]) / argv[1], argv[1]
    out.mkdir(parents=True, exist_ok=True)
    ftp = FtpClient(live_user_agent()).open(HOST)
    stamps: dict[str, dict[str, str | None]] = {}
    wanted = list(argv[2:])
    try:
        for daily in (True, False):
            url = list_url(session, daily)
            resp = ftp.get(url)
            name = url.rsplit("/", 1)[-1]
            print(f"{name}: {resp.status}, {len(resp.body)} bytes, MDTM {resp.last_modified}")
            (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
            stamps[name] = {"path": url.split(HOST, 1)[1], "mdtm": resp.last_modified}
            wanted += [x.bill_id for x in parse_change_list(resp.body)]
        for bill_id in dict.fromkeys(wanted):
            path = bill_path(session, bill_id)
            resp = ftp.get(f"ftp://{HOST}{path}")
            print(f"{bill_id}: {resp.status}, {len(resp.body)} bytes, MDTM {resp.last_modified}")
            if resp.status != 200:
                continue
            (out / f"{bill_id}.xml.gz").write_bytes(gzip.compress(resp.body, mtime=0))
            stamps[f"{bill_id}.xml"] = {"path": path, "mdtm": resp.last_modified}
    finally:
        ftp.close()
    (out / "stamps.json").write_text(json.dumps(stamps, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
