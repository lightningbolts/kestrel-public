"""Record the Minnesota bill action fixtures once (AGENTS.md rule 14, K-130).

    python -m kestrel_ingest.adapters.mn_legislature.revisor_record <out dir> \\
        --house <stem> [...] --senate <stem> [...] [--bill <session>:<HF10> ...]

for example `... tests/fixtures/mn_revisor --house J0514075 --senate 20260514075`. It writes,
gzipped, into `<out>/`: `house/journals.html.gz` (the House journal index), `house/<stem>.htm.gz`,
`senate/journal-list.html.gz`, `senate/<stem>.pdf.gz`, `bills/<session>/<HF0010>.xml.gz` for
every bill the named journals name (and each `--bill`), and `missing.html.gz` (the API's answer
for a bill that does not exist). `manifest.json` gives each file's URL, status, validators and
the User-Agent sent. Tests answer the same URLs from these files and never call the sites.

The User-Agent is the rule 13 form from KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL; without an
email it says "contact omitted", as earlier recordings did (decision 0009).
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path
from typing import Any

from kestrel_ingest import __version__
from kestrel_ingest.adapters.mn_legislature.parse import (
    JOURNAL_LIST_URL,
    BillRef,
    parse_journal_list,
)
from kestrel_ingest.adapters.mn_legislature.revisor import (
    HOUSE_JOURNALS_URL,
    bill_url,
    house_journal_bills,
    is_bill,
    parse_house_journals,
    revisor_session,
    senate_journal_bills,
)
from kestrel_ingest.http import PoliteClient, Response

MAX_BYTES = 1_000_000


def agent() -> str:
    domain = os.environ.get("KESTREL_BOT_DOMAIN", "").strip()
    if not domain:
        raise SystemExit("set KESTREL_BOT_DOMAIN (rule 13)")
    email = os.environ.get("SCRAPER_CONTACT_EMAIL", "").strip() or "contact omitted"
    return f"Kestrel/{__version__} (+https://{domain}/bot; {email})"


def _args(argv: list[str], flag: str) -> list[str]:
    if flag not in argv:
        return []
    rest = argv[argv.index(flag) + 1 :]
    stop = next((i for i, a in enumerate(rest) if a.startswith("--")), len(rest))
    return rest[:stop]


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("--"):
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    ua = agent()
    client = PoliteClient(ua)
    manifest: dict[str, Any] = {"user_agent": ua, "files": {}}

    def save(name: str, resp: Response) -> bytes:
        packed = gzip.compress(resp.body, mtime=0)
        if len(packed) >= MAX_BYTES:
            raise SystemExit(f"{name}: {len(packed)} bytes gzipped")
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(packed)
        manifest["files"][name] = {
            "url": resp.url,
            "status": resp.status,
            "media_type": resp.media_type,
            "etag": resp.etag,
            "last_modified": resp.last_modified,
        }
        print(f"{name}: {resp.status} {len(packed)} bytes")
        return resp.body

    def ok(resp: Response) -> Response:
        if resp.status != 200:
            raise SystemExit(f"{resp.url}: HTTP {resp.status}")
        return resp

    wanted: dict[tuple[str, BillRef], int] = {}
    index = save("house/journals.html.gz", ok(client.get(HOUSE_JOURNALS_URL)))
    house = {j.stem: j for j in parse_house_journals(index)}
    for stem in _args(argv, "--house"):
        j = house[stem]
        for bill in house_journal_bills(save(f"house/{stem}.htm.gz", ok(client.get(j.url)))):
            wanted.setdefault((j.session, bill), j.day.year)
    listing = save("senate/journal-list.html.gz", ok(client.get(JOURNAL_LIST_URL)))
    senate = {j.stem: j for j in parse_journal_list(listing)}
    for stem in _args(argv, "--senate"):
        s = senate[stem]
        for bill in senate_journal_bills(save(f"senate/{stem}.pdf.gz", ok(client.get(s.url)))):
            wanted.setdefault((s.session, bill), s.day.year)
    for spec in _args(argv, "--bill"):
        named_session, _, name = spec.partition(":")
        wanted.setdefault((named_session, BillRef(name[:2], int(name[2:]))), 0)

    for (session_id, bill), hint in sorted(wanted.items(), key=lambda kv: (kv[0][0], kv[0][1].key)):
        session = revisor_session(session_id)
        if session is None:
            raise SystemExit(f"session {session_id}")
        years = [y for y in (hint,) if y in session.years]
        years += [y for y in session.years if y not in years]
        for year in years:
            resp = client.get(bill_url(session, year, bill))
            if is_bill(resp.status, resp.body):
                save(f"bills/{session_id}/{bill.key}.xml.gz", resp)
                break
        else:
            print(f"{session_id} {bill.key}: not served")
    missing = revisor_session("2025-2026")
    assert missing is not None
    save("missing.html.gz", client.get(bill_url(missing, 2025, BillRef("HF", 99999))))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
