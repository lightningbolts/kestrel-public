"""The fiscal estimates a Wisconsin bill page names (K-477, decision 0529).

The proposal page the adapter fetches for every bill (`docs.legis.wisconsin.gov/<year>/
proposals/<ab3>`) links, once a fiscal estimate has been received, the bill's "Fiscal Estimates
and Reports" page (`/document/fiscalestimates/<year>/REG/<AB3>`): the Legislative Reference
Bureau's list of every agency's estimate and the Legislative Fiscal Bureau's reports on the bill
(`/2025/related/fe/ab3/ab3_dpi.pdf`, "AB3: Fiscal Estimate From DPI"). The history rows
"Fiscal estimate received" link the same page. robots.txt disallows only search, feed and frame
paths. Kestrel links to that list and does not read it (decision 0301's link-only tier), so
nothing more is fetched: one link a bill, keyed by its path ('2025/REG/AB3'), dated by the first
"Fiscal estimate received" row.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

BASE = "https://docs.legis.wisconsin.gov"
_LIST = re.compile(
    r'<a href="(?P<path>/document/fiscalestimates/(?P<key>\d{4}/[A-Z0-9]+/[A-Z]{2,3}\d+))"[^>]*>'
    r"(?P<text>[^<]*)</a>"
)
_RECEIVED = re.compile(
    r'<td class="date">(?P<day>\d{1,2}/\d{1,2}/\d{4})[^<]*<abbr[^>]*>[^<]*</abbr></td>'
    r'<td class="entry"><a [^>]*href="/document/fiscalestimates/[^"]+"[^>]*>'
    r"Fiscal estimate received</a>"
)


def fiscal_links(page: bytes) -> tuple[FiscalLinkSnap, ...]:
    """The bill's fiscal estimates list, when the page links it."""
    body = page.decode("utf-8", errors="replace")
    found = next(
        (m for m in _LIST.finditer(body) if "Fiscal Estimates" in html.unescape(m["text"])), None
    )
    if found is None:
        return ()
    received = _RECEIVED.search(body)
    return (
        FiscalLinkSnap(
            source="wi-lrb",
            source_key=found["key"],
            title="Fiscal Estimates and Reports",
            url=BASE + found["path"],
            published_on=(
                datetime.strptime(received["day"], "%m/%d/%Y").date() if received else None
            ),
        ),
    )


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.wi_legis.parse import SOURCE, WI, bill_ref, proposal_url

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, WI)]
    conn.commit()
    for key in keys:  # '2025/AB3'
        year, code = key.split("/", 1)
        bill = bill_ref(code)
        if not year.isdigit() or bill is None:
            continue
        raw = latest_raw(cur, SOURCE, proposal_url(int(year), bill))
        conn.commit()
        if raw is None:
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body))


READER = Reader("wi-legis", "ocd-jurisdiction/country:us/state:wi/government", _read)
