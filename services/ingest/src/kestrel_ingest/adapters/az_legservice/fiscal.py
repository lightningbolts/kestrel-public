"""The fiscal notes an Arizona bill's stored BillInfo answer names (K-496, decision 0546).

The adapter reads `BillInfo` for every bill it follows. Its `DOC`s of type F are the Joint
Legislative Budget Committee's fiscal notes (`legtext/57leg/2R/fiscal/SB1216.DOCX.pdf`), which
Kestrel links to and does not read (decision 0301's link-only tier). The adapter writes them with
each bill it commits; this reader gives them to the bills it already holds, from the BillInfo
answers the raw store holds (rule 3: no request to the Legislature):

    python -m kestrel_ingest.fiscal.link_fill az-legservice [--dry-run]

A bill is found under the key-free URL its BillInfo call was stored under, which needs the
session's SessionID: from the stored `Sessions` answer, else the IDs the runner knows.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore


def session_ids(cur: Any, store: RawStore) -> dict[str, int]:
    """Session identifier -> SessionID: the runner's known IDs, overridden by the stored
    `Sessions` answer when the raw store holds one that parses."""
    from kestrel_ingest.adapters.az_legservice import endpoints
    from kestrel_ingest.adapters.az_legservice.live import KNOWN_SESSION_IDS
    from kestrel_ingest.adapters.az_legservice.parse import SOURCE, sessions

    out = dict(KNOWN_SESSION_IDS)
    held = latest_raw(cur, SOURCE, endpoints.call_url(endpoints.SESSIONS, {}))
    if held is not None:
        try:
            out.update(sessions(store.get(held[1])))
        except Exception:  # noqa: BLE001 - a lost or changed answer leaves the known IDs
            pass
    return out


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.az_legservice import endpoints
    from kestrel_ingest.adapters.az_legservice.parse import AZ, SOURCE, fiscal_links

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, AZ)]
    ids = session_ids(cur, store)
    conn.commit()
    for key in keys:  # '58th-1st-regular/HB2001'
        session, _, name = key.partition("/")
        sid = ids.get(session)
        if sid is None or not name:
            continue
        url = endpoints.call_url(endpoints.BILL_INFO, {"SessionID": sid, "BillNum": name})
        raw = latest_raw(cur, SOURCE, url)
        conn.commit()
        if raw is None:
            continue
        raw_id, object_key = raw
        try:
            links = fiscal_links(store.get(object_key), session)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, links)


READER = Reader("az-legservice", "ocd-jurisdiction/country:us/state:az/government", _read)
