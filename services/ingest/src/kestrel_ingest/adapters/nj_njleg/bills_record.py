"""Record the New Jersey bill fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.nj_njleg.bills_record fetch <out dir> <session>
    python -m kestrel_ingest.adapters.nj_njleg.bills_record cut <full zip> <out zip> <bill> ...
    python -m kestrel_ingest.adapters.nj_njleg.bills_record history <out dir> <bill> ...

* `fetch` writes a Legislature's text database as served, `DB<year>_TEXT.zip`, with its ETag and
  Last-Modified in `DB<year>_TEXT.headers`. Keep the full file outside the repo (1.5 MB).
* `cut` writes a copy that keeps only the named bills' rows in each bill table, in the file's
  own order, and the COMMITTEE and ROSTER tables whole. The tests read these copies.
* `history` writes the site's own history for each bill, the `billHistory` API answer behind
  its bill page, gzipped as `history-<bill>.json.gz`. The tests check each action's wording
  against it.

Tests answer the same URLs from these files and never call the site.
"""

from __future__ import annotations

import csv
import gzip
import io
import sys
import zipfile
from pathlib import Path

from kestrel_ingest.adapters.nj_njleg.bills import text_zip_url
from kestrel_ingest.adapters.nj_njleg.parse import parse_bill
from kestrel_ingest.http import PoliteClient, live_user_agent

HISTORY = "https://www.njleg.state.nj.us/api/billDetail/billHistory"
BILL_TABLES = ("MAINBILL", "BILLHIST", "BILLSPON", "BILLWP", "BILLSUBJ")
WHOLE_TABLES = ("COMMITTEE", "ROSTER")


def history_url(bill: str, year: int) -> str:
    return f"{HISTORY}/{bill}/{year}"


def _records(text: str) -> list[str]:
    """The file's records as their own text: a quoted field may span lines, so a record ends at
    a line end outside quotes."""
    out: list[str] = []
    held = ""
    for line in text.splitlines(keepends=True):
        held += line
        if held.count('"') % 2 == 0:
            out.append(held)
            held = ""
    if held:
        out.append(held)
    return out


def cut(body: bytes, bills: set[tuple[str, int]]) -> bytes:
    """The zip with only these bills' rows. Lines are kept byte for byte."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(body)) as z,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w,
    ):
        for info in z.infolist():
            table = info.filename.upper().rsplit(".", 1)[0]
            if table in WHOLE_TABLES:
                w.writestr(info, z.read(info))
                continue
            if table not in BILL_TABLES:
                continue
            records = _records(z.read(info).decode("cp1252"))
            header = next(csv.reader([records[0]]))
            t, n = header.index("BillType"), header.index("BillNumber")
            kept = [records[0]]
            for record in records[1:]:
                row = next(csv.reader(io.StringIO(record, newline="")))
                if (row[t].strip(), int(row[n])) in bills:
                    kept.append(record)
            w.writestr(info, "".join(kept).encode("cp1252"))
    return out.getvalue()


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[0] not in ("fetch", "cut", "history"):
        print(__doc__, file=sys.stderr)
        return 2
    command, args = argv[0], argv[1:]
    if command == "cut":
        bills = {(b.bill_type, b.number) for b in map(parse_bill, args[2:])}
        Path(args[1]).write_bytes(cut(Path(args[0]).read_bytes(), bills))
        print(f"{args[1]}: {len(bills)} bills")
        return 0
    out = Path(args[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    if command == "fetch":
        url = text_zip_url(args[1])
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        name = url.rsplit("/", 1)[-1]
        (out / name).write_bytes(resp.body)
        (out / name.replace(".zip", ".headers")).write_text(
            f"etag: {resp.etag}\nlast-modified: {resp.last_modified}\n"
        )
        print(f"{name}: {len(resp.body)} bytes, Last-Modified {resp.last_modified}")
        return 0
    for bill in args[1:]:
        resp = client.get(history_url(bill, 2026))
        if resp.status != 200:
            raise SystemExit(f"{resp.url}: HTTP {resp.status}")
        (out / f"history-{bill}.json.gz").write_bytes(gzip.compress(resp.body, mtime=0))
    print(f"{len(args) - 1} histories")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
