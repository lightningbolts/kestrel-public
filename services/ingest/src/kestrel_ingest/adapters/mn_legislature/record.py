"""Record Minnesota Legislature fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.mn_legislature.record <out dir> \\
        --house <session>:<bill> [...] --senate <journal> [...]

for example `... tests/fixtures/mn_legislature --house 2025-2026:HF0124 2025s1:HF0001 --senate
20250428026 2025060901_ss1`. It writes, gzipped, into `<out>/`: `house/sessions.html.gz` (the
House's session list), `house/list-<key>.json.gz` (each named session's vote list),
`house/<key>-<bill>.html.gz` (each bill's vote page), `senate/journal-list.html.gz`, and
`senate/<journal>.pdf.gz`. Tests answer the same URLs from these files and never call the site.

The House pages are saved exactly as served. A Senate journal runs to 12 MB, over the 1 MB
file limit (rule 21), so it is saved slimmed: its embedded font programs are dropped, and so
are the pages that are not near a roll call. Text extraction reads the font dictionaries, not
the programs, and the recorder refuses a journal whose roll calls, read the same way the
runner reads them, change.
"""

from __future__ import annotations

import dataclasses
import gzip
import io
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

from kestrel_ingest.adapters.mn_legislature.parse import (
    HOUSE_LIST_URL,
    HOUSE_SUMMARY_URL,
    JOURNAL_LIST_URL,
    house_details_url,
    house_list_body,
    parse_house_sessions,
    parse_journal,
    parse_journal_list,
)
from kestrel_ingest.http import PoliteClient, live_user_agent

_FONT_FILES = ("/FontFile", "/FontFile2", "/FontFile3")
MAX_BYTES = 1_000_000


def _roll_calls(body: bytes) -> list[dict[str, Any]]:
    """The journal's roll calls without the page each starts on, which slimming changes."""
    return [dataclasses.asdict(r) | {"page": 0} for r in parse_journal(body)]


def _keep(body: bytes, pages: set[int]) -> bytes:
    writer = PdfWriter()
    for i, page in enumerate(PdfReader(io.BytesIO(body)).pages):
        if i in pages:
            writer.add_page(page)
    for page in writer.pages:
        resources: Any = page["/Resources"]
        for ref in resources.get("/Font", {}).values():
            font: Any = ref.get_object()
            parts: list[Any] = [font, *(d.get_object() for d in font.get("/DescendantFonts", []))]
            for part in parts:
                desc = part.get("/FontDescriptor")
                for key in _FONT_FILES if desc is not None else ():
                    desc.get_object().pop(key, None)
    writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def slim_journal(body: bytes) -> bytes:
    """The journal with only the pages within `reach` of a roll call, the smallest reach whose
    roll calls read the same as the whole journal's, and no font programs."""
    want = _roll_calls(body)
    starts = {r.page for r in parse_journal(body)}
    total = len(PdfReader(io.BytesIO(body)).pages)
    for reach in (1, 2, 3, 5, 8):
        pages = {p for s in starts for p in range(s - reach, s + reach + 1) if 0 <= p < total}
        slim = _keep(body, pages)
        if _roll_calls(slim) == want and len(gzip.compress(slim)) < MAX_BYTES:
            return slim
    raise SystemExit("no slimmed journal reads the same roll calls under 1 MB")


def main(argv: list[str]) -> int:
    if not argv or "--house" not in argv or "--senate" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    h, s = argv.index("--house"), argv.index("--senate")
    house = [a.split(":") for a in argv[h + 1 : s if s > h else None]]
    senate = argv[s + 1 : h if h > s else None]
    client = PoliteClient(live_user_agent())

    def save(name: str, body: bytes) -> None:
        packed = gzip.compress(body, mtime=0)
        if len(packed) >= MAX_BYTES:
            raise SystemExit(f"{name}: {len(packed)} bytes gzipped")
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(packed)
        print(f"{name}: {len(packed)} bytes")

    def ok(body: bytes, status: int, url: str) -> bytes:
        if status != 200:
            raise SystemExit(f"{url}: HTTP {status}")
        return body

    resp = client.get(HOUSE_SUMMARY_URL)
    keys = parse_house_sessions(ok(resp.body, resp.status, HOUSE_SUMMARY_URL))
    save("house/sessions.html.gz", resp.body)
    for session in sorted({session for session, _ in house}):
        resp = client.post(HOUSE_LIST_URL, house_list_body(keys[session]), "application/json")
        save(f"house/list-{keys[session]}.json.gz", ok(resp.body, resp.status, HOUSE_LIST_URL))
    for session, bill in house:
        url = house_details_url(keys[session], bill)
        resp = client.get(url)
        save(f"house/{keys[session]}-{bill}.html.gz", ok(resp.body, resp.status, url))

    resp = client.get(JOURNAL_LIST_URL)
    journals = {j.stem: j for j in parse_journal_list(ok(resp.body, resp.status, JOURNAL_LIST_URL))}
    save("senate/journal-list.html.gz", resp.body)
    for stem in senate:
        resp = client.get(journals[stem].url)
        save(f"senate/{stem}.pdf.gz", slim_journal(ok(resp.body, resp.status, journals[stem].url)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
