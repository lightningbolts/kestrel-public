"""The fiscal note a Nebraska bill page names (K-468, decision 0521).

The bill page the adapter fetches for every bill (`bills/view_bill.php?DocumentID=<id>`) lists,
among its extra documents, the Legislative Fiscal Office's note: a link to
`bills/view_fiscal.php?DocumentID=<id>`, an HTML page that holds the bill's fiscal note (the page
prints the link twice, for wide and narrow screens). Kestrel links to it and does not read it
(decision 0301's link-only tier), so nothing more is fetched. The note is keyed by the Document ID
its link carries ('109/63128').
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

BASE = "https://nebraskalegislature.gov"
_NOTE = re.compile(
    r"""<a\s[^>]*href=['"](?P<href>[^'"]*view_fiscal\.php\?DocumentID=(?P<id>\d+))['"][^>]*>"""
    r"(?P<text>.*?)</a>",
    re.S | re.I,
)


def fiscal_links(page: bytes, legislature: int) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal note the bill page links, keyed '<legislature>/<Document ID>'."""
    out: dict[str, FiscalLinkSnap] = {}
    for m in _NOTE.finditer(page.decode("utf-8", "replace")):
        key = f"{legislature}/{m['id']}"
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", "", m["text"])).split())
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="ne-lfo",
                source_key=key,
                title=text or "Fiscal Note",
                url=urljoin(BASE + "/bills/", html.unescape(m["href"])),
            ),
        )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.ne_legislature.live import State
    from kestrel_ingest.adapters.ne_legislature.parse import NE, SOURCE, bill_url
    from kestrel_ingest.pipeline.runs import load_cursor

    # A bill page is fetched by its Document ID, which only the cursor maps from the bill's
    # name: the documents of the legislature the adapter reads now.
    state = State.load(load_cursor(conn, SOURCE, NE).value)
    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, NE)]
    conn.commit()
    for key in keys:  # '109/LB737'
        legislature, name = key.split("/", 1)
        if legislature != str(state.legislature) or name not in state.docs:
            continue
        raw = latest_raw(cur, SOURCE, bill_url(state.docs[name]))
        conn.commit()
        if raw is None:
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body, state.legislature))


READER = Reader("ne-legislature", "ocd-jurisdiction/country:us/state:ne/government", _read)
