"""The fiscal notes Pennsylvania's Bill History XML names (K-468, decision 0521).

Each `<bill>` of the export the adapter reads has `<supportingDocuments>`: per printer's number,
the House and Senate Appropriations Committees' fiscal notes, PDFs under `/LI/BI/FN/` (House)
and `/LI/BI/SFN/` (Senate). Kestrel links to them and does not read them (decision 0301's
link-only tier), so nothing more is fetched. A note is keyed by its file name, which carries the
bill and printer's number ('2025-2026/FN/HB0017P0002').
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import date
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

_NOTE = re.compile(r"/LI/BI/(?P<office>FN|SFN)/\d{4}/\d+/(?P<stem>[A-Z]+\d+P\d+)\.pdf$", re.I)


def fiscal_links(bill: ET.Element, session: str) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes one `<bill>` names, keyed '<session>/<FN|SFN>/<file stem>'."""
    out: dict[str, FiscalLinkSnap] = {}
    for group in bill.findall("supportingDocuments/pnSupportingDocuments"):
        pn = (group.get("relatedPN") or "").strip()
        for doc in group.findall("document"):
            url = (doc.get("documentUrl") or "").strip()
            m = _NOTE.search(url)
            if not m:  # not a fiscal note
                continue
            office = m["office"].upper()
            key = f"{session}/{office}/{m['stem'].upper()}"
            text = " ".join((doc.text or "").split())
            house = "House" if office == "FN" else "Senate"
            out.setdefault(
                key,
                FiscalLinkSnap(
                    source="pa-approp",
                    source_key=key,
                    title=text or f"{house} Fiscal Note",
                    url=url,
                    version_key=f"PN {int(pn)}" if pn.isdigit() else None,
                ),
            )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.pa_palegis.parse import (
        PA,
        SOURCE,
        bill_snapshot,
        history_bills,
        history_url,
        session_code,
        unzip_history,
    )
    from kestrel_ingest.pipeline.runs import load_cursor

    # The session the runner read last (its cursor), else the one under way.
    code = str(load_cursor(conn, SOURCE, PA).value.get("session") or session_code(date.today()))
    cur = conn.cursor()
    raw = latest_raw(cur, SOURCE, history_url(code))
    conn.commit()
    if raw is None:
        return
    raw_id, object_key = raw
    try:
        body = store.get(object_key)
    except Exception as e:
        yield Missing(code, f"{type(e).__name__}: {e}")
        return
    for item in history_bills(unzip_history(body)):
        snap = bill_snapshot(item)
        yield Found(snap.source_key, raw_id, snap.fiscal_links)


READER = Reader("pa-palegis", "ocd-jurisdiction/country:us/state:pa/government", _read)
