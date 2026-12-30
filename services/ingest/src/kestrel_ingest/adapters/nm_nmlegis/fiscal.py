"""The Fiscal Impact Report a New Mexico measure page names (K-468, decision 0521).

The page the adapter reads for every measure (`/Legislation/Legislation?chamber=H&legType=B&...`)
has an Analysis tab whose first button links the Legislative Finance Committee's Fiscal Impact
Report, a PDF in the session's `firs` folder (`/Sessions/26%20Regular/firs/HB0153.PDF`). The LFC
writes it, and it is New Mexico's fiscal note. The tab's other entries are not: the Legislative
Education Study Committee's analysis is a policy review, and the "Agency Analysis List" links a
page of executive agencies' bill analyses, not an LFC note. Kestrel links to the report and does
not read it (decision 0301's link-only tier), so nothing more is fetched.

A report is keyed by the session folder and its file stem ('26 Regular/HB0153'). A report on a
committee substitute or an amended version would carry a suffix after the bill id
('HB0153S1'); that suffix is kept as its version key. Every report seen so far has none.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote, urljoin

from kestrel_ingest.adapters.nm_nmlegis.endpoints import HOST
from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

_HREF = re.compile(r'<a [^>]*href="([^"]+)"', re.S)
_FIR = re.compile(
    r"/Sessions/(?P<folder>[^/]+)/firs/(?P<stem>(?P<bill>[A-Z]+\d+)(?P<ver>[A-Z0-9]*))\.pdf$",
    re.I,
)
TITLE = "Fiscal Impact Report"


def fiscal_links(body: bytes) -> tuple[FiscalLinkSnap, ...]:
    """The Fiscal Impact Reports the measure page names, keyed '<session folder>/<file stem>'."""
    page = body.decode("utf-8", "replace")
    out: dict[str, FiscalLinkSnap] = {}
    for href in _HREF.findall(page):
        href = html.unescape(href)
        m = _FIR.search(unquote(href).split("?", 1)[0])
        if not m:
            continue  # bill texts, votes, amendments, messages, the agency analysis list
        stem = m["stem"].upper()
        key = f"{m['folder']}/{stem}"
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="nm-lfc",
                source_key=key,
                title=TITLE,
                url=urljoin(HOST + "/", href),
                version_key=m["ver"].upper() or None,
            ),
        )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.nm_nmlegis import endpoints
    from kestrel_ingest.adapters.nm_nmlegis.listing import NM, SOURCE
    from kestrel_ingest.adapters.nm_nmlegis.live import parse_key

    cur = conn.cursor()
    keys = [k for _, k in bill_keys(cur, SOURCE, NM)]
    conn.commit()
    for key in keys:
        try:
            year, bill_type, number = parse_key(key)
        except ValueError:
            continue
        raw = latest_raw(cur, SOURCE, endpoints.bill(year, bill_type, number))
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored measure page")
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body))


READER = Reader("nm-nmlegis", "ocd-jurisdiction/country:us/state:nm/government", _read)
