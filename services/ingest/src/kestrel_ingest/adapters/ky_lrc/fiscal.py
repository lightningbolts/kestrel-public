"""The fiscal impact statements a Kentucky bill page names (K-468, decision 0521).

The Record's bill page (`<type><number>.html`), which the adapter reads for every bill, has a
"Fiscal Impact Statement(s)" row for the bill as introduced and one for each committee substitute
or amendment under "Proposed Amendments". Each names PDFs under `recorddocuments/note/<session>/
<bill>/`: fiscal notes (`HCS1FN.pdf`), local mandate statements (`LM.pdf`), and the other
statements the Legislative Research Commission files there (corrections impact, actuarial
analysis). Only links in a fiscal impact row are taken. Kestrel links to them and does not read
them (decision 0301's link-only tier), so nothing more is fetched. A statement is keyed by its
path: '26RS/hb311/HCS1LM'.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urljoin

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

_ROW = re.compile(r"<th>\s*Fiscal Impact Statements?\s*</th>\s*<td>(.*?)</td>", re.S | re.I)
_ANCHOR = re.compile(r'<a href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_NOTE = re.compile(
    r"/recorddocuments/note/(?P<session>[^/]+)/(?P<bill>[^/]+)/(?P<stem>[A-Za-z0-9]+)\.pdf$",
    re.I,
)
# 'HCS1FN' is the fiscal note to House Committee Substitute 1; 'LM' alone is on the bill as
# introduced.
_VERSION = re.compile(r"^(?P<kind>[A-Z]+?)(?P<n>\d+)[A-Z]+$")
BASE = "https://apps.legislature.ky.gov/record/"


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def fiscal_links(body: bytes) -> tuple[FiscalLinkSnap, ...]:
    """The statements the page's fiscal impact rows name, keyed '<session>/<bill>/<stem>'."""
    out: dict[str, FiscalLinkSnap] = {}
    for row in _ROW.finditer(body.decode("utf-8", "replace")):
        for href, label in _ANCHOR.findall(row[1]):
            url = urljoin(BASE, html.unescape(href))
            m = _NOTE.search(url)
            if not m:  # 'Additional Fiscal Impact Statements Exist' jumps down the page
                continue
            key = f"{m['session']}/{m['bill']}/{m['stem']}"
            version = _VERSION.match(m["stem"].upper())
            out.setdefault(
                key,
                FiscalLinkSnap(
                    source="ky-lrc",
                    source_key=key,
                    title=_text(label) or "Fiscal impact statement",
                    url=url,
                    version_key=f"{version['kind']} {version['n']}" if version else None,
                ),
            )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.ky_lrc.parse import KY, SOURCE, page_url

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, KY)]
    conn.commit()
    for key in keys:  # '26RS/HB 1' -> the page 'hb1.html' of 26RS
        code, _, identifier = key.partition("/")
        page = identifier.replace(" ", "").lower() + ".html"
        raw = latest_raw(cur, SOURCE, page_url(code, page))
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored bill page")
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:  # noqa: BLE001 - one bill's error, never a fetch
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body))


READER = Reader("ky-lrc", "ocd-jurisdiction/country:us/state:ky/government", _read)
