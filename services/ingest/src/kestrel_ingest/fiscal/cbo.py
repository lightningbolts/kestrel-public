"""Congressional Budget Office cost estimates as fiscal note links (K-223, decision 0301).

    python -m kestrel_ingest.fiscal.cbo [--congress 119]

BILLSTATUS lists each bill's CBO estimates (`<cboCostEstimates>`: date, title, URL,
description). Kestrel links to them and never fetches cbo.gov, which blocks automated clients
(decision 0301), so every row is `link_only`. This job reads only BILLSTATUS payloads already
stored in R2 by the govinfo adapter and its bulk backfill: no request goes to any source.

The first run reads the stored bulk zips of each Congress given (default: the current one),
then every per-bill file stored after them. Later runs read the per-bill files stored since the
last run (cursor `{"through": <raw_objects id>}`). A link is written only when its fields change
(rule 4). Links write no events: an estimate is news a reader follows from the bill page.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from kestrel_ingest.backfill.rawstore import RawStore, latest_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.backfill.sources import billstatus_urls
from kestrel_ingest.congress.billstatus import read_zip
from kestrel_ingest.congress.identity import parse_congress_bill_id
from kestrel_ingest.fiscal import store
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

ADAPTER = "us-cbo-links"
SOURCE = "us-cbo"
BILLSTATUS_SOURCE = "govinfo-billstatus"


@dataclass(frozen=True)
class Estimate:
    published_on: date | None
    title: str
    url: str
    description: str


@dataclass(frozen=True)
class BillEstimates:
    congress: str
    bill_type: str
    number: int
    identifier: str
    estimates: tuple[Estimate, ...]


def _text(el: ET.Element, path: str) -> str:
    return " ".join((el.findtext(path) or "").split())


def estimates(xml: bytes) -> BillEstimates | None:
    """The bill and its CBO estimates from one BILLSTATUS file; None when it names no bill."""
    bill = ET.fromstring(xml).find("bill")
    if bill is None:
        return None
    kind = _text(bill, "type") or _text(bill, "billType")
    number = _text(bill, "number") or _text(bill, "billNumber")
    congress = _text(bill, "congress")
    if not (kind and number and congress):
        return None
    bill_id = parse_congress_bill_id(f"{kind}{number}")
    found = []
    for item in bill.findall("cboCostEstimates/item"):
        url = _text(item, "url")
        if not url.startswith("https://www.cbo.gov/"):
            continue
        pub = _text(item, "pubDate")
        try:
            on = datetime.fromisoformat(pub.replace("Z", "+00:00")).date() if pub else None
        except ValueError:
            on = None
        found.append(Estimate(on, _text(item, "title"), url, _text(item, "description")))
    return BillEstimates(
        congress, bill_id.bill_type, bill_id.base_number, bill_id.identifier, tuple(found)
    )


def source_key(bill: BillEstimates, est: Estimate) -> str:
    """One estimate of one bill: CBO publishes some estimates for several bills at once."""
    return f"{bill.congress}/{bill.bill_type}{bill.number}/{est.url.rstrip('/').rsplit('/', 1)[-1]}"


def write(conn: Any, run: Run, bill: BillEstimates, raw_object_id: int) -> None:
    cur = conn.cursor()
    bill_id = store.find_state_bill(cur, US, bill.congress, bill.bill_type, bill.number)
    if bill_id is None:
        if bill.estimates:
            run.counts["bill_not_stored"] += 1
        return
    for est in bill.estimates:
        package_id, outcome = store.upsert_source_package(
            cur,
            source=SOURCE,
            source_key=source_key(bill, est),
            bill_id=bill_id,
            version_key=est.description or est.title,
            title=est.title or f"{bill.identifier} cost estimate",
            published_on=est.published_on,
            url=est.url,
            raw_object_id=raw_object_id,
            run_id=run.id,
        )
        if outcome != "unchanged":
            store.set_link_only(cur, package_id, run.id)
        run.counts[outcome] += 1


def _files(payload: bytes, url: str) -> Iterator[bytes]:
    if url.endswith(".zip"):
        for _, xml in read_zip(payload):
            yield xml
    else:
        yield payload


def _read(conn: Any, run: Run, raw_id: int, url: str, payload: bytes) -> None:
    for xml in _files(payload, url):
        with run.item(url):
            bill = estimates(xml)
            if bill is not None:
                write(conn, run, bill, raw_id)
        run.counts["files"] += 1
    conn.commit()


def _stored_files(conn: Any, after: int) -> list[tuple[int, str, str]]:
    """The newest stored copy of each per-bill BILLSTATUS file stored after raw id `after`."""
    cur = conn.cursor()
    cur.execute(
        "select id, url, object_key from ("
        "  select distinct on (url) id, url, object_key from ingest.raw_objects"
        "  where id > %s and source = %s and http_status = 200 and url like '%%.xml'"
        "  order by url, id desc) newest order by id",
        (after, BILLSTATUS_SOURCE),
    )
    rows = [(int(r[0]), str(r[1]), str(r[2])) for r in cur.fetchall()]
    conn.commit()
    return rows


def run_links(
    conn: Any, raw_store: RawStore, congresses: Iterable[int], *, commit_every: int | None = 200
) -> Run:
    cursor = load_cursor(conn, ADAPTER, US)
    run = Run(conn, ADAPTER, "backfill", US, commit_every=commit_every)
    through = int(cursor.value.get("through", 0))
    try:
        if not cursor.value:
            zips = [latest_raw(conn, raw_store, u) for c in congresses for u in billstatus_urls(c)]
            stored = [z for z in zips if z is not None]
            run.counts["zips"] = len(stored)
            for z in stored:
                _read(conn, run, z.id, z.url, z.payload)
            # Per-bill files stored before the zips are older than them.
            through = min((z.id for z in stored), default=0)
        for raw_id, url, key in _stored_files(conn, through):
            if not raw_store.exists(key):
                run.error(url, "stored object missing")
                continue
            _read(conn, run, raw_id, url, raw_store.get(key))
            through = max(through, raw_id)
        save_cursor(conn, ADAPTER, US, Cursor({"through": through}))
    except Exception as e:
        conn.rollback()
        run.error("run", f"{type(e).__name__}: {e}")
        run.finish("failed")
        raise
    run.finish()
    return run


def current_congress(today: date) -> int:
    return (today.year - 1789) // 2 + 1


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.fiscal.cbo")
    parser.add_argument("--congress", type=int, action="append", help="default: the current one")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store

    conn = connect()
    try:
        congresses = args.congress or [current_congress(date.today())]
        run = run_links(conn, default_store(), congresses)
        print(f"run {run.id} {ADAPTER}: {dict(run.counts)} errors={len(run.errors)}", flush=True)
        for e in run.errors[:20]:
            print(f"  {e['where']}: {e['message']}", file=sys.stderr)
        return 1 if run.errors else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
