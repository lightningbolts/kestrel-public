"""Record ALISON fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.al_alison.record <out dir> <operation> <variables> ...

for example `... tests/fixtures/al_alison alBillParts '{"session": "2026SS1", "bills": ["HB1"]}'`.
A REST GET (K-432, decision 0490) is the operation `GET` with the path as its variables:
`... GET '{"path": "instruments/2026RS/HB1"}'`.
Each response is written gzipped as `<out>/<operation>-<key>.json.gz`, and `<out>/index.json`
maps each key to its operation, variables, file, SHA-256 and fetch time. The key is
`replay_key(operation, variables)`, so a test answers the same query from the file and never
calls the site. Requests go through PoliteClient: robots.txt, the recording User-Agent
(`FIXTURE_RECORDING_USER_AGENT`, which names the project and holds no contact address), one
request a second, and the `X-Requested-With` header every adapter request carries (decision
0459).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.adapters.al_alison import rest
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def replay_key(operation: str, variables: dict[str, Any]) -> str:
    text = json.dumps([operation, variables], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def main(argv: list[str]) -> int:
    if len(argv) < 3 or len(argv) % 2 == 0:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / "index.json"
    index: dict[str, Any] = json.loads(index_path.read_text()) if index_path.exists() else {}
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for operation, raw in zip(argv[1::2], argv[2::2], strict=True):
        variables = json.loads(raw)
        status = 200
        if operation == "GET":
            part = rest.get(client, variables["path"])
            status, body = part.http_status, part.body
        else:
            body = q.post(client, operation, variables)[-1].body
        key = replay_key(operation, variables)
        name = f"{operation}-{key}.json.gz"
        (out / name).write_bytes(gzip.compress(body, mtime=0))
        index[key] = {
            "operation": operation,
            "variables": variables,
            "file": name,
            "sha256": hashlib.sha256(body).hexdigest(),
            "bytes": len(body),
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if status != 200:
            index[key]["status"] = status
        print(f"{name}: {status}, {len(body)} bytes")
    index_path.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
