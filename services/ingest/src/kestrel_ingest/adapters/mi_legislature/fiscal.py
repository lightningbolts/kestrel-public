"""The House and Senate Fiscal Agency analyses a Michigan bill page lists (K-478, decision 0530).

Michigan's fiscal notes are the analyses of the two nonpartisan fiscal agencies: the Senate
Fiscal Agency's (`billanalysis/Senate/`, HTML and PDF, one per stage: 'SUMMARY OF BILL REPORTED
FROM COMMITTEE (Date Completed: 10-22-25)') and the House Fiscal Agency's (`billanalysis/House/`,
PDF: 'Summary of H-1 Substitute (09/25/2025)'). Each has a Fiscal Impact section. The
LITWebServices calls the adapter makes do not name them; the bill page
(`Bills/Bill?ObjectName=2025-HB-4135`, the page the change feed links) lists them under
"Analysis", so the adapter reads that page with each bill (a fifth request, stored raw first,
rule 3). legislature.mi.gov has no robots.txt (404) and its Automated Data Collection Policy
allows one request a second. The Legislative Service Bureau's compiler notes, listed in the same
section, are not fiscal analyses and are left out.

Kestrel links each analysis and does not read it (decision 0301's link-only tier). An analysis
of several bills is listed on each bill's page, so it is keyed by the biennium, the bill, and the
file's stem ('2025-2026/HB4961/2025-HLA-4180-RKCTL62W'): one package per bill. Its date is the
one in the label.

Bills the adapter read before K-478 have no stored page: `python -m kestrel_ingest.fiscal.page_fill
mi-legislature` fetches the page of each such bill once and writes its links; the bills' next
reads keep them current.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date
from typing import Any

from kestrel_ingest.adapters.mi_legislature.parse import HOST, MI, SOURCE, BillName, clean
from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

_SECTION = re.compile(r'<div id="(?P<who>[A-Z]+)AnalysisSection"')
_OFFICE = {"SFA": "mi-sfa", "HFA": "mi-hfa"}
_ROW = re.compile(r'<div class="billDocRow">(.*?)(?=<div class="billDocRow">|\Z)', re.S)
_HREF = re.compile(r"<a href=\"?(/documents/[^\s\">]+/billanalysis/[^\s\">]+)\"?>")
_LABEL = re.compile(r"<strong>(.*?)</strong>", re.S)
_STEM = re.compile(r"/([^/]+)\.(?:pdf|htm)$", re.I)
_DATE = re.compile(
    r"\((?:Date Completed: )?(?P<m>\d{1,2})[-/](?P<d>\d{1,2})[-/](?P<y>\d{2}(?:\d{2})?)\)\s*$"
)


def page_url(name: BillName) -> str:
    """The bill page. The site pads a number under 1000 to four digits ('2025-SB-0001')."""
    return f"{HOST}/Bills/Bill?ObjectName={name.year}-{name.bill_type}-{name.number:04d}"


def _date(label: str) -> date | None:
    m = _DATE.search(label)
    if not m:
        return None
    y = int(m["y"])
    try:
        return date(y + 2000 if y < 100 else y, int(m["m"]), int(m["d"]))
    except ValueError:
        return None


def fiscal_links(body: bytes, name: BillName) -> tuple[FiscalLinkSnap, ...]:
    """The SFA and HFA analyses a bill page lists, in page order."""
    text = body.decode("utf-8", "replace")
    heads = list(_SECTION.finditer(text))
    out: dict[str, FiscalLinkSnap] = {}
    for i, head in enumerate(heads):
        office = _OFFICE.get(head["who"])
        if office is None:
            continue  # the LSB's compiler notes
        end = heads[i + 1].start() if i + 1 < len(heads) else text.find("<h2>", head.end())
        section = text[head.end() : end if end > 0 else len(text)]
        for row in _ROW.findall(section):
            hrefs = _HREF.findall(row)
            if not hrefs:
                continue
            href = hrefs[0]  # the PDF; the SFA also prints an HTML copy of the same analysis
            stem = _STEM.search(href)
            if stem is None:
                continue
            label = _LABEL.search(row)
            title = clean(re.sub(r"<[^>]+>", "", label[1])) if label else ""
            key = f"{name.biennium}/{name.bill_type}{name.number}/{stem[1]}"
            out.setdefault(
                key,
                FiscalLinkSnap(
                    source=office,  # type: ignore[arg-type]
                    source_key=key,
                    title=title or stem[1],
                    url=f"{HOST}{href}",
                    published_on=_date(title),
                ),
            )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    cur = conn.cursor()
    keys = [k for _, k in bill_keys(cur, SOURCE, MI)]
    conn.commit()
    for key in keys:
        name = BillName.parse(key)
        if name is None:
            continue
        raw = latest_raw(cur, SOURCE, page_url(name))
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored bill page")
            continue
        raw_id, object_key = raw
        try:
            links = fiscal_links(store.get(object_key), name)
        except Exception as e:  # a page the store lost
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, links)


def pages(conn: Any) -> list[tuple[str, str]]:
    """(source key, bill page URL) of every bill the adapter holds: the page fill's list."""
    cur = conn.cursor()
    keys = [k for _, k in bill_keys(cur, SOURCE, MI)]
    conn.commit()
    return [(k, page_url(n)) for k in keys if (n := BillName.parse(k)) is not None]


READER = Reader(SOURCE, MI, _read)
