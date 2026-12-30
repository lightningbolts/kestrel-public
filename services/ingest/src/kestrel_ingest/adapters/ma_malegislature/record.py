"""Record malegislature.gov fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ma_malegislature.record <out dir> <court> \\
        --house <n> [<n> ...] --senate <n> [<n> ...]

for example `... tests/fixtures/ma_malegislature 194 --house 1 275 --senate 1 241`. It writes,
gzipped and exactly as served, into `<out>/<court>/`: `house-<n>.pdf.gz` for each House roll
call; `senate-<n>.json.gz` and `senate-<n>.pdf.gz` for each Senate roll call;
`bill-<bill>.html.gz`, the roll call page of each Senate roll call's bill; `senate-list.json.gz`;
and `leadership.html.gz`. Tests answer the same URLs from these files and never call the site.

A Senate PDF embeds about 1.3 MB of fonts, over the 1 MB file limit (rule 21), so its font
programs are dropped before it is saved. Text extraction reads the font dictionaries, not the
programs, and the recorder refuses a PDF whose extracted text changes.
"""

from __future__ import annotations

import gzip
import io
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

from kestrel_ingest.adapters.ma_malegislature.parse import (
    LEADERSHIP_URL,
    bill_roll_calls_url,
    house_pdf_url,
    parse_senate_pdf,
    pdf_text,
    senate_detail_url,
    senate_list_url,
    senate_pdf_url,
)
from kestrel_ingest.http import PoliteClient, live_user_agent

_FONT_FILES = ("/FontFile", "/FontFile2", "/FontFile3")


def slim_pdf(body: bytes) -> bytes:
    """The PDF without its embedded font programs, checked to extract the same text."""
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(body)))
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
    if pdf_text(out.getvalue()) != pdf_text(body):
        raise SystemExit("dropping the fonts changed the PDF's text")
    return out.getvalue()


def files(court: int, house: list[int], senate: list[int], bills: list[str]) -> dict[str, str]:
    """The fixture file name for each URL."""
    names = {LEADERSHIP_URL: "leadership.html.gz", senate_list_url(court): "senate-list.json.gz"}
    names |= {house_pdf_url(court, n): f"house-{n}.pdf.gz" for n in house}
    names |= {senate_detail_url(court, n): f"senate-{n}.json.gz" for n in senate}
    names |= {senate_pdf_url(court, n): f"senate-{n}.pdf.gz" for n in senate}
    names |= {bill_roll_calls_url(court, b): f"bill-{b}.html.gz" for b in bills}
    return names


def main(argv: list[str]) -> int:
    if len(argv) < 2 or "--house" not in argv or "--senate" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    out, court = Path(argv[0]) / argv[1], int(argv[1])
    h, s = argv.index("--house"), argv.index("--senate")
    house = [int(n) for n in argv[h + 1 : s if s > h else None]]
    senate = [int(n) for n in argv[s + 1 : h if h > s else None]]
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())

    def save(url: str, name: str) -> bytes:
        resp = client.get(url)
        if resp.status != 200:
            raise SystemExit(f"{url}: HTTP {resp.status}")
        body = slim_pdf(resp.body) if name.startswith("senate-") and ".pdf" in name else resp.body
        (out / name).write_bytes(gzip.compress(body, mtime=0))
        print(f"{name}: {url}")
        return resp.body

    bills: list[str] = []
    for url, name in files(court, house, senate, []).items():
        body = save(url, name)
        if name.startswith("senate-") and name.endswith(".pdf.gz"):
            bill = parse_senate_pdf(body).bill
            if bill is not None and bill.key not in bills:
                bills.append(bill.key)
    for b in bills:
        save(bill_roll_calls_url(court, b), f"bill-{b}.html.gz")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
