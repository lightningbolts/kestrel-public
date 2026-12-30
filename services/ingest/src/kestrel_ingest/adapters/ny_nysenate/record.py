"""Record New York fixtures once (AGENTS.md rule 14, decision 0207).

    python -m kestrel_ingest.adapters.ny_nysenate.record <out dir> <session> <print no> [...]
        [--updates <from> <to>] [--text]

For each bill (base print number, `A3005`) it writes `bill-<session>-<print no>.json` from Open
Legislation and `assembly-<session>-<print no>.html` from the Assembly site. With `--updates`
(New York wall times, `2026-01-07T10:00:00`), it also writes the update feed for that window,
`updates-1.json` and on. With `--text` it also writes `bill-text-<session>-<print no>.json`, the
bill with every version's plain full text (K-247, decision 0327). Open Legislation needs
`NEW_YORK_API_KEY` (decision 0045): without it only the Assembly pages are written. The key is
never written: every file is the response body, and the printed lines carry the key-free URL.
Tests read these files and never call either host.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate.parse import update_page
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


def main(argv: list[str]) -> int:
    with_text = "--text" in argv
    argv = [a for a in argv if a != "--text"]
    updates: tuple[str, str] | None = None
    if "--updates" in argv:
        i = argv.index("--updates")
        updates = (argv[i + 1], argv[i + 2])
        argv = argv[:i] + argv[i + 3 :]
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    session = int(argv[1])
    plain = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    key = endpoints.api_key()
    api = endpoints.KeyedClient(plain, key) if key else None
    if api is None:
        print(f"no {endpoints.KEY_VAR}: Open Legislation skipped, Assembly pages only")

    def save(name: str, url: str, client: object) -> bytes | None:
        resp = client.get(url)  # type: ignore[attr-defined]
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.url}")
        if resp.status != 200:
            return None
        (out / name).write_bytes(resp.body)
        return bytes(resp.body)

    for print_no in argv[2:]:
        if api is not None:
            save(f"bill-{session}-{print_no}.json", endpoints.bill(session, print_no), api)
            if with_text:
                save(
                    f"bill-text-{session}-{print_no}.json",
                    endpoints.bill_text(session, print_no),
                    api,
                )
        save(
            f"assembly-{session}-{print_no}.html",
            endpoints.assembly_votes(session, print_no),
            plain,
        )
    if updates is not None and api is not None:
        start, end = (datetime.fromisoformat(t) for t in updates)
        offset, page = 1, 1
        while True:
            body = save(f"updates-{page}.json", endpoints.updates(start, end, offset), api)
            if body is None:
                break
            items, total, last = update_page(body)
            if not items or last >= total:
                break
            offset, page = last + 1, page + 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
