"""Record Virginia LIS fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.va_lis.record <out dir> <session code> <LegislationID> ...

Writes, gzipped:

* `bills-<session>.csv.gz` and `history-<session>.csv.gz`: the session's BILLS.CSV and
  HISTORY.CSV from the LIS blob. A second, conditional GET of each checks whether the blob
  answers 304 to its own ETag.
* `events-<id>-<session>.json.gz`: the keyless public history of each LegislationID, read under
  the session code.
* `negotiate.json` and `poll-*.bin`: one anonymous negotiate of the SignalR hub, the JSON
  handshake, and two long polls (the handshake answer and an idle poll). Listen only: no hub
  method is invoked.

It prints each response's status, size, ETag and Last-Modified. Tests read these files and never
call LIS.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.va_lis.hub import HANDSHAKE, hub_url, negotiate_url
from kestrel_ingest.adapters.va_lis.parse import csv_url, events_url
from kestrel_ingest.http import PoliteClient, live_user_agent


def _save(out: Path, name: str, body: bytes) -> None:
    (out / name).write_bytes(gzip.compress(body, mtime=0) if name.endswith(".gz") else body)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out, session, ids = Path(argv[0]), argv[1], argv[2:]
    out.mkdir(parents=True, exist_ok=True)
    agent = live_user_agent()
    client = PoliteClient(agent)
    for name, file in (("bills", "BILLS.CSV"), ("history", "HISTORY.CSV")):
        url = csv_url(session, file)
        resp = client.get(url)
        print(
            f"{file}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status == 200:
            _save(out, f"{name}-{session}.csv.gz", resp.body)
            again = client.get(url, etag=resp.etag, last_modified=resp.last_modified)
            print(f"  conditional GET: HTTP {again.status}, {len(again.body)} bytes")
    for raw in ids:
        resp = client.get(events_url(int(raw), session))
        print(f"events {raw}: HTTP {resp.status}, {len(resp.body)} bytes")
        _save(out, f"events-{raw}-{session}.json.gz", resp.body)
    poller = PoliteClient(agent, timeout=120.0)
    neg = poller.post(negotiate_url(), b"", "text/plain;charset=UTF-8")
    print(f"negotiate: HTTP {neg.status}, {neg.body[:120]!r}")
    _save(out, "negotiate.json", neg.body)
    token = json.loads(neg.body)["connectionToken"]
    first = poller.get(hub_url(token))
    print(f"first poll: HTTP {first.status}, {first.body!r}")
    shake = poller.post(hub_url(token), HANDSHAKE, "text/plain;charset=UTF-8")
    print(f"handshake: HTTP {shake.status}")
    for n in (1, 2):
        poll = poller.get(hub_url(token))
        print(f"poll {n}: HTTP {poll.status}, {len(poll.body)} bytes, {poll.body[:80]!r}")
        _save(out, f"poll-{n}-{poll.status}.bin", poll.body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
