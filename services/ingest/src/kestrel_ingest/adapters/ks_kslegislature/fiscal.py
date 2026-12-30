"""The fiscal notes a Kansas bill's `bill_status` row names (K-468, decision 0521).

Each version of a bill in the API's `bill_status` answer has `associated_documents`, and the
`fiscal_note` there is the Division of the Budget's note: a PDF under
`/bills/download/?apn=<biennium>/ds_docs_li/fisc_note_<bill>_<version>/...`. The supplemental
note beside it is the Revisor's summary, not a fiscal note, and is left out. Kestrel links to the
note and does not read it (decision 0301's link-only tier), so nothing more is fetched.

A note is keyed by its folder ('b2025_26/fisc_note_hb2001_00_0000'), with the file name after it
when that differs from the folder ('b2025_26/fisc_note_sb316_00_0000_2versions/
fisc_note_sb316_00_0000_1st_version'). The API sometimes lists one note under two versions; it is
taken once, on the earlier version.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

HOST = "https://kslegislature.gov"
_NOTE = re.compile(
    r"[?&]apn=(?P<biennium>b\d{4}_\d\d)/ds_docs_li/(?P<folder>[^/?&#]+)/(?P<stem>[^/?&#]+)\.pdf$",
    re.I,
)


def fiscal_links(row: Mapping[str, Any]) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes one bill_status row names, keyed '<biennium>/<folder>[/<file stem>]'."""
    out: dict[str, FiscalLinkSnap] = {}
    # The API lists the newest version first; a note listed twice is the earlier version's.
    for version in reversed(row.get("versions") or []):
        docs = version.get("associated_documents") or {}
        href = str(docs.get("fiscal_note") or "").strip()
        m = _NOTE.search(href)
        if not m:
            continue
        key = f"{m['biennium']}/{m['folder']}"
        if m["stem"] != m["folder"]:
            key += f"/{m['stem']}"
        label = " ".join(str(version.get("VERSION") or "").split()).strip("{}").strip()
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="ks-dob",
                source_key=key,
                title="Fiscal note",
                url=HOST + href if href.startswith("/") else href,
                version_key=label or None,
            ),
        )
    return tuple(out.values())


def _stored(cur: Any, source: str, url: str) -> list[tuple[int, str, datetime]]:
    """Every raw object stored under this URL, newest first: (id, object key, fetched at)."""
    cur.execute(
        "select id, object_key, fetched_at from ingest.raw_objects where url = %s and source = %s"
        " order by fetched_at desc, id desc",
        (url, source),
    )
    return [(int(a), str(b), c) for a, b, c in cur.fetchall()]


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    """Each bill's newest stored row. The adapter stores every list page it reads in full, then
    each changed bill's row again under the page's URL, and a bill it reads alone under its detail
    URL. So per page URL the objects are read newest first down to the newest full page (the rows
    above it are newer copies of some of its bills), and a bill's detail answer counts when it is
    newer than its row."""
    from kestrel_ingest.adapters.ks_kslegislature.parse import (
        BILLS_PAGE,
        KS,
        SOURCE,
        _json,
        bill_url,
        bills_url,
    )

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, KS)]
    conn.commit()
    newest: dict[str, tuple[datetime, int, Mapping[str, Any]]] = {}

    def take(key: str, at: datetime, raw_id: int, row: Mapping[str, Any]) -> None:
        if key not in newest or at > newest[key][0]:
            newest[key] = (at, raw_id, row)

    for biennium in sorted({k.split("/", 1)[0] for k in keys}):
        offset = 0
        while stored := _stored(cur, SOURCE, bills_url(biennium, offset)):
            conn.commit()
            for raw_id, object_key, at in stored:
                try:
                    doc = _json(store.get(object_key))
                except Exception as e:  # noqa: BLE001 - one page's error, never a fetch
                    yield Missing(f"{biennium}/bills/{offset}", f"{type(e).__name__}: {e}")
                    continue
                if isinstance(doc, dict) and "BILLNO" in doc:  # one bill's row
                    take(f"{biennium}/{doc['BILLNO']}", at, raw_id, doc)
                    continue
                for row in doc.get("results") or []:
                    take(f"{biennium}/{row['BILLNO']}", at, raw_id, row)
                break  # the newest full page: everything older is older
            offset += BILLS_PAGE
        conn.commit()

    for key in keys:
        biennium, _, billno = key.partition("/")
        detail = _stored(cur, SOURCE, bill_url(biennium, billno))[:1]
        conn.commit()
        if detail and (key not in newest or detail[0][2] > newest[key][0]):
            raw_id, object_key, at = detail[0]
            try:
                results = _json(store.get(object_key)).get("results") or []
            except Exception as e:  # noqa: BLE001 - its page row, if any, still counts
                if key not in newest:
                    yield Missing(key, f"{type(e).__name__}: {e}")
                    continue
                results = []
            if len(results) == 1:
                take(key, at, raw_id, results[0])
        if key not in newest:
            yield Missing(key, "no stored bill_status row")
            continue
        _, raw_id, row = newest[key]
        yield Found(key, raw_id, fiscal_links(row))


READER = Reader("ks-kslegislature", "ocd-jurisdiction/country:us/state:ks/government", _read)
