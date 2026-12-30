"""The fiscal notes a Louisiana bill page names (K-468, decision 0521).

The bill page the adapter fetches for every bill (`BillInfo.aspx?s=<code>&b=<bill>`) has a
"Notes" document menu. It lists the Legislative Fiscal Office's notes, one per version of the
bill ('Fiscal Note - HB4 ReReEngrossed'), each a `ViewDocument.aspx?d=<id>` link, and may list
other notes (an actuarial note), which are not taken. Like every menu, it shows at most 20 entries
and then links to its full list (`BillDocs.aspx?i=<instrument>&t=notes`), which the adapter then
fetches and reads instead, as it does for the floor votes. Kestrel links to the notes and does not
read them (decision 0301's link-only tier). A note is keyed by its document id ('26RS/1473014').
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

if TYPE_CHECKING:
    from kestrel_ingest.adapters.la_legis.parse import Link

# 'Fiscal Note - HB4 ReReEngrossed'; the BillDocs list may put a comma after the bill.
_LABEL = re.compile(
    r"^Fiscal Note\b\s*(?:[-–]\s*)?(?:[HS][A-Z]*\s?\d+,?)?\s*(?P<version>.*?)\s*$", re.I
)
_DOC = re.compile(r"ViewDocument\.aspx\?(?:.*&)?d=(?P<id>\d+)", re.I)


def fiscal_links(notes: Iterable[Link], code: str) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes among a bill's Notes menu links, keyed '<session code>/<document id>'."""
    out: dict[str, FiscalLinkSnap] = {}
    for link in notes:
        label = _LABEL.match(link.label)
        doc = _DOC.search(link.url)
        if label is None or doc is None:  # another kind of note, or not a document
            continue
        key = f"{code}/{doc['id']}"
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="la-lfo",
                source_key=key,
                title=link.label or "Fiscal Note",
                url=link.url,
                version_key=label["version"] or None,
            ),
        )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.la_legis import endpoints
    from kestrel_ingest.adapters.la_legis.parse import (
        LA,
        SOURCE,
        NotABill,
        full_menu,
        notes_docs,
        parse_bill_page,
    )

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, LA)]
    conn.commit()
    for key in keys:  # '2026/HB 4'
        session, bill = key.split("/", 1)
        code = endpoints.session_code(session)
        if code is None:
            continue
        url = endpoints.bill_info(code, bill.replace(" ", ""))
        raw = latest_raw(cur, SOURCE, url)
        conn.commit()
        if raw is None:
            continue
        raw_id, object_key = raw
        try:
            page = parse_bill_page(store.get(object_key), url)
            docs: dict[str, bytes] = {}
            for docs_url in notes_docs(page):  # the full list, when the menu was cut short
                held = latest_raw(cur, SOURCE, docs_url)
                conn.commit()
                if held is None:
                    raise KeyError(f"the Notes list {docs_url} was not stored")
                docs[docs_url] = store.get(held[1])
            yield Found(key, raw_id, fiscal_links(full_menu(page, "Notes", docs), code))
        except NotABill:
            continue
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")


READER = Reader("la-legis", "ocd-jurisdiction/country:us/state:la/government", _read)
