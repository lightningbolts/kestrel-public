"""Record legislature.vermont.gov fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.vt_legislature.record <out dir> <year> <n> [<n> ...]

for example `... tests/fixtures/vt_legislature 2026 1 100 150 175 188 189 190 191 192`. It
writes, gzipped, into `<out>/<year>/`: `roll-call-<n>.html.gz` for each roll call summary, as
served; `<journal>.pdf.gz` for each journal those summaries link (or the day's journal when the
link is broken); and `people-House.json.gz` and `people-Senate.json.gz`, as served. Tests
answer the same URLs from these files and never call the site.

A day's journal runs to a few hundred pages and embeds its fonts, over the 1 MB file limit
(rule 21). The recorder drops the font programs and empties every page but those around the
recorded roll calls, keeping the page count so the summaries' `#page=` links still point at
the right page. It refuses a journal whose recorded roll calls then parse differently.

The site's robots.txt asks for 30 seconds between requests; PoliteClient waits them out.
"""

from __future__ import annotations

import gzip
import io
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

from kestrel_ingest.adapters.vt_legislature.parse import (
    Summary,
    find_block,
    find_casts,
    journal_blocks,
    journal_name,
    journal_url,
    parse_summary,
    people_url,
    roll_call_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent

_FONT_FILES = ("/FontFile", "/FontFile2", "/FontFile3")


def _casts(body: bytes, summaries: list[Summary]) -> list[Any]:
    chamber = summaries[0].chamber
    blocks = journal_blocks(body, chamber)
    return [find_casts(blocks, s) for s in summaries]


def slim_journal(body: bytes, summaries: list[Summary]) -> bytes:
    """The journal without its font programs, and with only the pages around the summaries'
    roll calls, checked to give the same names for each."""
    chamber = summaries[0].chamber
    blocks = journal_blocks(body, chamber)
    keep: set[int] = set()
    for s in summaries:
        block = find_block(blocks, s)
        around = block.page if block is not None else (s.page - 1 if s.page else None)
        if around is not None:
            keep |= set(range(around - 1, around + 4))
    writer = PdfWriter()
    for number, source in enumerate(PdfReader(io.BytesIO(body)).pages):
        if number not in keep:
            writer.add_blank_page(float(source.mediabox.width), float(source.mediabox.height))
            continue
        page = writer.add_page(source)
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
    if _casts(out.getvalue(), summaries) != _casts(body, summaries):
        raise SystemExit("slimming the journal changed its roll calls")
    return out.getvalue()


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    year = int(argv[1])
    out = Path(argv[0]) / str(year)
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())

    def fetch(url: str) -> bytes:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        return resp.body

    def save(name: str, body: bytes, url: str) -> None:
        (out / name).write_bytes(gzip.compress(body, mtime=0))
        print(f"{name}: {url} ({len(body)} bytes)")

    journals: dict[str, list[Summary]] = {}
    for n in [int(a) for a in argv[2:]]:
        url = roll_call_url(year, n)
        body = fetch(url)
        save(f"roll-call-{n}.html.gz", body, url)
        summary = parse_summary(body, n)
        if summary is not None and summary.bill is not None:
            journals.setdefault(journal_name(summary), []).append(summary)
    for name, summaries in journals.items():
        url = journal_url(year, name)
        save(f"{name}.pdf.gz", slim_journal(fetch(url), summaries), url)
    for chamber in ("House", "Senate"):
        url = people_url(year, chamber)
        save(f"people-{chamber}.json.gz", fetch(url), url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
