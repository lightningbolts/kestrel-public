"""Cut the committed fixtures from a recording (AGENTS.md rule 14; CI's 1 MB file limit).

    python -m kestrel_ingest.adapters.nd_legis.trim <recorded dir> <out dir> <bill key> ...

Keeps the files' own top-level fields and, of `bills.json`, only the named bills (by the file's
key, '1001'); of `roll_call.json`, only the roll calls those bills' actions link or that name
those bills. Bodies are copied as parsed JSON, unchanged otherwise, and written gzipped.
"""

from __future__ import annotations

import gzip
import json
import shutil
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    src, out, keys = Path(argv[0]), Path(argv[1]), argv[2:]
    out.mkdir(parents=True, exist_ok=True)
    bills = json.loads(gzip.decompress((src / "bills.json.gz").read_bytes()))
    rolls = json.loads(gzip.decompress((src / "roll_call.json.gz").read_bytes()))
    kept = {k: bills["bills"][k] for k in keys}
    names = {" ".join(b["name"].split()).upper() for b in kept.values()}
    linked = {
        str(a["roll_call"]["id"])
        for b in kept.values()
        for a in b["actions"]
        if isinstance(a.get("roll_call"), dict) and a["roll_call"].get("id")
    }
    bills["bills"] = kept
    rolls["roll_call"] = [
        r
        for r in rolls["roll_call"]
        if str(r["id"]) in linked or " ".join(str(r.get("bill") or "").split()).upper() in names
    ]
    for name, body in (("bills", bills), ("roll_call", rolls)):
        data = json.dumps(body, ensure_ascii=False).encode()
        (out / f"{name}.json.gz").write_bytes(gzip.compress(data, mtime=0))
        print(f"{name}: {len(data)} bytes")
    shutil.copyfile(src / "assemblies.json.gz", out / "assemblies.json.gz")
    shutil.copyfile(src / "headers.json", out / "headers.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
