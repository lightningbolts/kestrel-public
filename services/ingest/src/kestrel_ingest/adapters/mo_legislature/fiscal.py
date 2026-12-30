"""The fiscal notes a Missouri House bill XML names (K-468, decision 0521).

The House file the adapter reads for every House bill (`documents.house.mo.gov/xml/261-HB2292.xml`)
lists, under `BillInformation`, one `<FiscalNote><FiscalNoteLink>` per note the Oversight Division
of the Committee on Legislative Research prepared: a PDF under
`/billtracking/bills<code>/fiscal/fispdf/`, named by the bill version's LR number, a version
letter, and 'ORG' (the original note) or 'COR' (a corrected one): '4920H.02I.ORG.pdf'. A bill
carries one note per version that had one, so a file lists several. Kestrel links to them and does
not read them (decision 0301's link-only tier), so nothing more is fetched.

A note is keyed by the session year and its file stem ('2026/4920H.02I.ORG'). Its version key is
the `DocumentName` of the `BillText` with the same LR number ('4920H.02I' -> 'Introduced'), when
the file lists one; else none, and the LR number stays in the title.

Senate bills: the Senate's bill page opens its fiscal notes in a modal that needs a request of its
own, so the adapter, which fetches nothing for the notes, links none for a Senate bill.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

_NOTE = re.compile(
    r"/fiscal/fispdf/(?P<stem>(?P<lr>\d+[HS]\.\d+[A-Z])\.(?P<kind>[A-Z]+))\.pdf$", re.I
)


def _t(el: ET.Element, path: str) -> str:
    return " ".join((el.findtext(path) or "").split())


def fiscal_links(info: ET.Element, year: int) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes a House bill's `BillInformation` names, keyed '<year>/<file stem>'."""
    versions = {
        _t(t, "LRNumber").upper(): _t(t, "DocumentName")
        for t in info.findall("BillText")
        if _t(t, "LRNumber") and _t(t, "DocumentName")
    }
    out: dict[str, FiscalLinkSnap] = {}
    for note in info.findall("FiscalNote"):
        url = _t(note, "FiscalNoteLink")
        m = _NOTE.search(url)
        if not m:
            continue
        stem, lr = m["stem"].upper(), m["lr"].upper()
        key = f"{year}/{stem}"
        version = versions.get(lr)
        title = f"Fiscal Note ({version or lr})"
        if m["kind"].upper() == "COR":
            title += ", corrected"
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="mo-oversight",
                source_key=key,
                title=title,
                url=url,
                version_key=version or None,
            ),
        )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.mo_legislature import endpoints as ep
    from kestrel_ingest.adapters.mo_legislature.parse import ShapeChanged, _xml, bill_ref

    cur = conn.cursor()
    keys = [k for _, k in bill_keys(cur, ep.SOURCE, ep.MO)]
    conn.commit()
    for key in keys:
        year, _, ident = key.partition("/")
        try:
            ref = bill_ref(ident.replace(" ", ""))
        except ShapeChanged:
            continue
        if ref.senate or not year.isdigit():
            continue  # the Senate's notes are not in the payload the adapter stores
        raw = latest_raw(cur, ep.SOURCE, ep.house_bill_url(int(year), ref.bill_type, ref.number))
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored House bill file")
            continue
        raw_id, object_key = raw
        try:
            info = _xml(store.get(object_key)).find("BillInformation")
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        if info is None:
            yield Missing(key, "no BillInformation")
            continue
        yield Found(key, raw_id, fiscal_links(info, int(year)))


READER = Reader("mo-legislature", "ocd-jurisdiction/country:us/state:mo/government", _read)
