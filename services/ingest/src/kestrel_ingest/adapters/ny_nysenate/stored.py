"""What the raw store already holds for New York bills (K-282, decision 0360).

Two reads, each one statement for a whole batch of bills:

* `assembly_pages`: the newest stored Assembly vote page of each bill from the last
  `REUSE_DAYS`, with its body read back from the raw store and checked against its SHA-256. The
  live runner uses it in place of a new request when the page cannot have changed.
* `committed`: for each bill, the payloads its committed row was written from: the SHA-256 of
  the Open Legislation response `core.bills.raw_object_id` points to, the code version of the
  run that stored it, and the SHA-256 of the Assembly page that run used (stored in that run, or
  the newest stored before it). A fetch whose bytes equal these, under the same code, cannot
  change the bill, so it writes nothing (rule 4). Anything else goes through the committer.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ny_nysenate.parse import SOURCE
from kestrel_ingest.pipeline.raw_store import RawStore

REUSE_DAYS = 30  # an Assembly page stored this recently may be read back


@dataclass(frozen=True)
class StoredPage:
    url: str
    fetched_at: datetime
    body: bytes


@dataclass(frozen=True)
class Committed:
    bill_sha: bytes
    code_version: str
    assembly_sha: bytes | None


def sha256(body: bytes) -> bytes:
    return hashlib.sha256(body).digest()


def assembly_pages(
    conn: Any, store: RawStore, urls: list[str], now: datetime
) -> dict[str, StoredPage]:
    """The newest stored 200 of each URL from the last `REUSE_DAYS`. A body the store cannot
    give back, or one that does not match its hash, is left out, so the page is fetched."""
    if not urls:
        return {}
    cur = conn.cursor()
    cur.execute(
        "select distinct on (url) url, fetched_at, sha256, object_key from ingest.raw_objects"
        " where source = %s and url = any(%s) and http_status = 200 and fetched_at > %s"
        " order by url, fetched_at desc",
        (SOURCE, urls, now - timedelta(days=REUSE_DAYS)),
    )
    rows = cur.fetchall()
    conn.commit()
    held: dict[str, StoredPage] = {}
    for url, fetched_at, sha, key in rows:
        try:
            body = store.get(key)
        except Exception:  # missing from the store: fetch it again
            continue
        if sha256(body) == bytes(sha):
            held[str(url)] = StoredPage(str(url), fetched_at, body)
    return held


def committed(conn: Any, keys: dict[str, str]) -> dict[str, Committed]:
    """`keys` maps a bill key ('2025/A3005') to its Assembly page URL. Bills whose committed row
    was last written from another source's payload, or never written, are left out."""
    if not keys:
        return {}
    names = list(keys)
    cur = conn.cursor()
    cur.execute(
        "select u.source_key, p.sha256, r.code_version,"
        " (select a.sha256 from ingest.raw_objects a"
        "   where a.source = %s and a.url = u.assembly_url and a.http_status = 200"
        "     and (a.run_id = p.run_id or a.id < p.id)"
        "   order by a.id desc limit 1)"
        " from unnest(%s::text[], %s::text[]) as u(source_key, assembly_url)"
        " join core.bill_source_ids k on k.source = %s and k.source_key = u.source_key"
        " join core.bills b on b.id = k.bill_id"
        " join ingest.raw_objects p on p.id = b.raw_object_id and p.source = %s"
        " join ingest.runs r on r.id = p.run_id",
        (SOURCE, names, [keys[k] for k in names], SOURCE, SOURCE),
    )
    rows = cur.fetchall()
    conn.commit()
    return {
        str(key): Committed(bytes(bill), str(version), bytes(page) if page is not None else None)
        for key, bill, version, page in rows
    }
