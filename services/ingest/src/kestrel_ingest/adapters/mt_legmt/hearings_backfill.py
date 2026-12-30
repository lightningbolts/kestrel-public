"""Read every Montana hearing back to January 2025 (K-545).

    python -m kestrel_ingest.adapters.mt_legmt.hearings_backfill

The API lists hearings per bill (`standingCommitteeMeetingBillHearings/findByBillId`), so the
runner sweeps a session's bills and reads each bill's hearing list. Every hearing from `SINCE`
on is written through the shared committer as a backfill run: no events, no deliveries (rule 5).

It is resumable through its own cursor (`<source>:hearings-backfill`), which keeps the session,
the bills found by the sweep, and the next bill to read. `api.legmt.gov` asks for 10 seconds
between requests (`Crawl-delay: 10`), which PoliteClient honors; the User-Agent is the rule 13
one. Every payload is stored raw first (rule 3), each bill cut from its page byte for byte.

A hearing whose bill core does not hold yet is skipped and counted; the live runner writes it
when it first reads the bill. Tests pass their own client, so nothing here reaches the API.
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.mt_legmt import parse as P
from kestrel_ingest.adapters.mt_legmt.live import ensure_session
from kestrel_ingest.fast.live import local_today, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import _commit_hearing
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import (
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import BillSnapshot

ADAPTER = f"{P.SOURCE}-hearings-backfill"
SINCE = date(2025, 1, 1)
CHUNK = 25  # bills between cursor saves
PAGE = 100


def _snap() -> BillSnapshot:
    return BillSnapshot(
        source=P.SOURCE,
        source_key="",
        jurisdiction_id=P.MT,
        session_identifier="",
        bill_type="",
        base_number=0,
        identifier="",
        origin_chamber_id=None,
        title="",
    )


def _bill_id(cur: Any, session_identifier: str, bill_type: str, number: int) -> str | None:
    cur.execute(
        "select b.id::text from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s",
        (P.MT, session_identifier, bill_type, number),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def _session_id(cur: Any, session_identifier: str) -> str | None:
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (P.MT, session_identifier),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def _sessions_to_read(sessions: list[P.Session], today: date) -> list[int]:
    """The regular sessions that ran from `SINCE` on (and any that is still ahead)."""
    out: list[int] = []
    for session in sessions:
        try:
            session.identifier  # noqa: B018  (a special session has no settled identifier)
        except P.ShapeError:
            continue
        if session.start is not None and session.start > today:
            continue
        if session.sine_die is not None and session.sine_die < SINCE:
            continue
        out.append(session.id)
    return sorted(out)


def _bills_of(
    conn: Any, client: Any, store: Any, run_id: int, session: P.Session
) -> list[list[Any]]:
    """Every numbered bill of the session, each cut from its search page (rule 3)."""
    types = client.get(P.BILL_TYPES_URL)
    if types.status != 200:
        raise RuntimeError(f"{P.BILL_TYPES_URL}: HTTP {types.status}")
    type_ids = sorted(P.parse_bill_types(types.body))
    body = P.sweep_body(session.id, type_ids)
    out: list[list[Any]] = []
    page_no = 0
    while True:
        url = P.search_url(PAGE, page_no)
        resp = client.post(url, body, "application/json")
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        page = P.parse_page(resp.body)
        part = RawPart("sweep", url, datetime.now(UTC), 200, "application/json", resp.body)
        store_raw(
            conn,
            store,
            run_id,
            RawObject(RawRef(P.SOURCE, f"sweep/{session.identifier}/{page_no}"), (part,)),
        )
        for bill_id, raw in page.items:
            head = P.bill_head(P.bill_doc(raw))
            if head is not None:
                out.append([bill_id, head.bill_type, head.number, head.identifier])
        if page.last:
            return out
        page_no += 1


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    limit: int | None = None,
) -> RunResult:
    """One backfill start. `limit` stops after that many bills (a test or a short pass)."""
    now = now or datetime.now(UTC)
    today = local_today(now, P.TZ)
    run_id = start_run(conn, ADAPTER, P.MT, "backfill")
    counts: dict[str, int] = {"hearings": 0, "bills": 0, "unknown_bill": 0, "past": 0}
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    snap = _snap()
    value: dict[str, Any] = dict(load_cursor(conn, ADAPTER, P.MT).value)
    resp = client.get(P.SESSIONS_URL)
    if resp.status != 200:
        raise RuntimeError(f"{P.SESSIONS_URL}: HTTP {resp.status}")
    store_raw(
        conn,
        store,
        run_id,
        RawObject(RawRef(P.SOURCE, "sessions"), (part_of("sessions", resp),)),
    )
    parsed = {s.id: s for s in P.parse_sessions(resp.body)}
    if not value.get("sessions"):
        value = {"sessions": _sessions_to_read(list(parsed.values()), today)}
        value["session_index"] = 0
        value["bills"] = []
        value["next"] = 0
    sessions = [int(i) for i in value["sessions"]]
    index = int(value.get("session_index") or 0)
    bills: list[list[Any]] = [list(b) for b in value.get("bills") or []]
    next_bill = int(value.get("next") or 0)
    read = 0

    def save() -> None:
        value["session_index"] = index
        value["bills"] = bills
        value["next"] = next_bill
        save_cursor(conn, ADAPTER, P.MT, Cursor(value))
        conn.commit()

    try:
        while index < len(sessions) and (limit is None or read < limit):
            session = parsed[sessions[index]]
            ensure_session(conn, session)
            if not bills:
                bills = _bills_of(conn, client, store, run_id, session)
                next_bill = 0
                save()
            session_id = _session_id(cur, session.identifier)
            while next_bill < len(bills) and (limit is None or read < limit):
                bill_id, bill_type, number, identifier = bills[next_bill]
                url = P.hearings_url(int(bill_id))
                resp = client.get(url)
                if resp.status != 200:
                    errors.append({"ref": url, "error": f"HTTP {resp.status}"})
                    break
                ids = store_raw(
                    conn,
                    store,
                    run_id,
                    RawObject(
                        RawRef(P.SOURCE, f"{session.identifier}/{bill_id}/hearings"),
                        (part_of("hearings", resp),),
                    ),
                )
                found = P.hearings(resp.body)
                read += 1
                next_bill += 1
                counts["bills"] += 1
                core_bill = _bill_id(cur, session.identifier, str(bill_type), int(number))
                for hearing in found:
                    counts["hearings"] += 1
                    if hearing.starts_at.date() < SINCE:
                        counts["past"] += 1
                        continue
                    if core_bill is None:
                        counts["unknown_bill"] += 1
                        continue
                    _commit_hearing(
                        cur,
                        snap,
                        hearing,
                        core_bill,
                        session_id,
                        ids["hearings"],
                        run_id,
                        "backfill",
                        P.TZ,
                        {"identifier": str(identifier), "source": P.SOURCE},
                    )
                conn.commit()
                if next_bill % CHUNK == 0:
                    save()
            if next_bill >= len(bills):
                index += 1
                bills = []
                next_bill = 0
            save()
            if errors:
                break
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
