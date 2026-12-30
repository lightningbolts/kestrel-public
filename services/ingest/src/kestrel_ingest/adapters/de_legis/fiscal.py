"""The fiscal notes and fee impact statements a Delaware bill page names (K-468, decision 0521).

The BillDetail page the adapter reads for a bill and each of its substitutes has a "Fiscal
Note/Fee Impact" row. When the Controller General's statement is filed it reads
`<span class="fiscalNoteType">F/N</span> <span class="fiscalNoteStatus">(Complete)</span>` with
a "View PDF" link to `/json/BillDetail/GetPdfDocument?fileAttachmentId=<id>`; `F/N` is a fiscal
note and `F/I` a fee impact statement. "Not Required", and a note still "(Incomplete)", have no
link and give nothing. Kestrel links to the PDF and does not read it (decision 0301's link-only
tier), so nothing more is fetched. A statement is keyed by its file attachment id:
'153/648028'.

A Delaware bill and its substitutes are one bill (decision 0186), so the snapshot carries every
member's statements; a substitute's carry its short name ('HS 1') as the version.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import load_cursor
from kestrel_ingest.snapshot import FiscalLinkSnap

BASE = "https://legis.delaware.gov"
TITLES = {"F/N": "Fiscal note", "F/I": "Fee impact statement"}
_NOTE = re.compile(
    r'<div class="fiscalNote">\s*<span class="fiscalNoteType">(?P<type>[^<]*)</span>'
    r"(?P<rest>.*?)</div>",
    re.S,
)
_PDF = re.compile(r'href="(?P<href>[^"]*GetPdfDocument\?fileAttachmentId=(?P<id>\d+)[^"]*)"')
_SUBSTITUTE = re.compile(r"^(House|Senate) Substitute (\d+) for\b")


def version_of(heading: str) -> str | None:
    """'House Substitute 1 for House Bill 183' -> 'HS 1'; the bill itself -> None."""
    m = _SUBSTITUTE.match(" ".join(heading.split()))
    return f"{m[1][0]}S {m[2]}" if m else None


def fiscal_links(
    page: bytes, ga: int, version_key: str | None = None
) -> tuple[FiscalLinkSnap, ...]:
    """The statements one BillDetail page links, keyed '<ga>/<file attachment id>'."""
    out: dict[str, FiscalLinkSnap] = {}
    for m in _NOTE.finditer(page.decode("utf-8", "replace")):
        kind = " ".join(html.unescape(m["type"]).split())
        pdf = _PDF.search(m["rest"])
        if pdf is None:  # 'Not Required', or a note not yet complete
            continue
        key = f"{ga}/{pdf['id']}"
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="de-cg",
                source_key=key,
                title=TITLES.get(kind, "Fiscal note"),
                url=BASE + html.unescape(pdf["href"])
                if pdf["href"].startswith("/")
                else html.unescape(pdf["href"]),
                version_key=version_key,
            ),
        )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    """Each bill's page as stored last, and its substitutes' pages, from the legislation id the
    adapter's cursor keeps per bill (`ids`)."""
    from kestrel_ingest.adapters.de_legis.family import MAX_PAGES
    from kestrel_ingest.adapters.de_legis.parse import DE, SOURCE, bill_url, parse_bill_page

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, DE)]
    conn.commit()
    ids: dict[str, int] = dict(load_cursor(conn, SOURCE, DE).value.get("ids") or {})
    for key in keys:
        if key not in ids:
            yield Missing(key, "the cursor holds no legislation id")
            continue
        links: dict[str, FiscalLinkSnap] = {}
        raw_id: int | None = None
        todo, seen = [int(ids[key])], set[int]()
        error: str | None = None
        while todo and len(seen) < MAX_PAGES:
            lid = todo.pop(0)
            if lid in seen:
                continue
            seen.add(lid)
            raw = latest_raw(cur, SOURCE, bill_url(lid))
            conn.commit()
            if raw is None:
                error = f"no stored page for legislation {lid}"
                break
            try:
                body = store.get(raw[1])
                page = parse_bill_page(lid, body)
            except Exception as e:  # noqa: BLE001 - one bill's error, never a fetch
                error = f"{type(e).__name__}: {e}"
                break
            raw_id = raw[0] if raw_id is None else raw_id  # the bill's own page
            if not page.is_amendment:
                for link in fiscal_links(body, page.ga, version_of(page.heading)):
                    links.setdefault(link.source_key, link)
            todo += [s for s in page.substitute_ids if s not in seen]
        if error is not None or raw_id is None:
            yield Missing(key, error or "no stored page")
            continue
        yield Found(key, raw_id, tuple(links.values()))


READER = Reader("de-legis", "ocd-jurisdiction/country:us/state:de/government", _read)
