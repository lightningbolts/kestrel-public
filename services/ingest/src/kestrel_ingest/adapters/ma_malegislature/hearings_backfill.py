"""Read every Massachusetts hearing back to January 2025 (K-545).

    python -m kestrel_ingest.adapters.ma_malegislature.hearings_backfill

The hearing list (`/api/Hearings`) names every hearing of the General Court; each hearing
(`/api/Hearings/<id>`) carries its committee, time, room, status and the bills on its agenda.
This runner reads each one from `SINCE` on and writes the hearing and its agenda items through
the shared committer, as the live bill runner does, but as a backfill run: no events and no
deliveries (rule 5).

It is resumable through its own cursor (`<source>:hearings-backfill`), which keeps the hearing
ids and the next one to read. A hearing whose agenda names a bill core does not hold yet is
skipped; the live runner links it when it first reads the hearing. Requests go through
PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second per host.

Every payload is stored raw before it is parsed (rule 3). Tests pass their own client, so
nothing here reaches the live site.
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.ma_malegislature import bills as B
from kestrel_ingest.adapters.ma_malegislature import hearings as H
from kestrel_ingest.adapters.ma_malegislature.live import _courts
from kestrel_ingest.fast.live import part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import (
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)

ADAPTER = f"{B.SOURCE}-hearings-backfill"
SINCE = date(2025, 1, 1)
CHUNK = 25  # hearings between cursor saves


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    limit: int | None = None,
) -> RunResult:
    """One backfill start. `limit` stops after that many hearings (a test or a short pass)."""
    now = now or datetime.now(UTC)
    courts = _courts(conn)
    if not courts:
        raise LookupError(f"no Massachusetts General Court in core: {B.MA}")
    court = max(courts)
    session_identifier = courts[court]
    run_id = start_run(conn, ADAPTER, B.MA, "backfill")
    counts: dict[str, int] = {"hearings": 0, "bills": 0, "skipped_no_bill": 0, "past": 0}
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    session = H.session_id(cur, session_identifier)
    value = load_cursor(conn, ADAPTER, B.MA).value
    if value.get("court") != court or not value.get("ids"):
        resp = client.get(B.HEARINGS_URL)
        if resp.status != 200:
            finish_run(
                conn,
                run_id,
                "failed",
                counts,
                [{"ref": B.HEARINGS_URL, "error": f"HTTP {resp.status}"}],
            )
            return RunResult(run_id, "failed", Counter(counts), errors)
        ids = B.parse_hearing_ids(resp.body)
        raw = RawObject(RawRef(B.SOURCE, f"hearings/{court}"), (part_of("hearings", resp),))
        store_raw(conn, store, run_id, raw)
        value = {"court": court, "ids": ids, "next": 0}
    ids = [int(i) for i in value["ids"]]
    index = int(value.get("next") or 0)
    read = 0

    def save() -> None:
        value["next"] = index
        save_cursor(conn, ADAPTER, B.MA, Cursor(value))
        conn.commit()

    try:
        while index < len(ids) and (limit is None or read < limit):
            event_id = ids[index]
            url = B.hearing_url(event_id)
            resp = client.get(url)
            if resp.status == 404:
                index += 1
                read += 1
                continue
            if resp.status != 200:
                errors.append({"ref": url, "error": f"HTTP {resp.status}"})
                break
            ids_stored = store_raw(
                conn,
                store,
                run_id,
                RawObject(RawRef(B.SOURCE, f"hearing/{event_id}"), (part_of("hearing", resp),)),
            )
            h = B.parse_hearing(resp.body, court)
            read += 1
            index += 1
            counts["hearings"] += 1
            if h.starts_at is not None and h.starts_at.date() < SINCE:
                counts["past"] += 1
                continue
            item = B.hearing_snap(h)
            if item is None:
                continue
            for key in sorted(h.bills):
                pk = H.bill_id(cur, session_identifier, key)
                if pk is None:
                    counts["skipped_no_bill"] += 1
                    continue
                H.write(cur, item, pk, session, ids_stored["hearing"], run_id, key)
                counts["bills"] += 1
            conn.commit()
            if index % CHUNK == 0:
                save()
        save()
    except BaseException as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", counts, [*errors, {"ref": "", "error": repr(e)}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, counts, errors)
    return RunResult(run_id, status, Counter(counts), errors)


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(normalizer_url())
    try:
        result = run(conn, PoliteClient(live_user_agent()), raw_store())
    finally:
        conn.close()
    print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
    for error in result.errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
