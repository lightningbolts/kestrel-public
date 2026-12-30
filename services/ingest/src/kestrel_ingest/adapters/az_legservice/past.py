"""Arizona's past sessions: versions and JLBC fiscal notes for the bills Open States wrote
(K-498, decision 0549).

    python -m kestrel_ingest.adapters.az_legservice.past [--session <identifier> ...]
        [--limit N] [--dry-run]

The runner follows only the session the Legislature is in (decision 0540), so the bills of the
sessions before it are as Open States wrote them: versions from Open States' guesses at `legtext`
paths, and no fiscal note. This reads each such bill's `BillInfo` once, at the service's one call
a second (its own pacing key, decision 0545), stores the answer raw first (rule 3), and writes
from it, as one `backfill` run of `az-legservice`:

* **Versions** through `commit.commit_feed_versions`, the writer that adds versions to a bill
  another source owns and touches nothing else (not the bill row, its hash, its actions, or a
  version another source wrote). A document the bill already has under its file name, compared
  without case (`precedence.doc_name`), is not added again: Open States stores
  `legtext/57leg/2r/bills/hb2001p.pdf` where the service names `legtext/57leg/2R/...`, and
  www.azleg.gov's paths are caseless (`host_moves.CASELESS_PATHS`, decision 0546). Each bill is
  found by its exact type and number: HB 2001, HCR 2001 and HR 2001 are three bills.
* **Fiscal notes** (`az-jlbc`, link-only) through `commit.write_fiscal_links`, as the adapter
  and `link_fill az-legservice` write them.

A backfill writes no event (rule 5); a new version's text job waits behind live work (decision
0312). A bill whose `BillInfo` the raw store already holds is written from it with no request,
so a stopped run resumes where it stopped and a second run calls nothing and writes nothing.

`--session` names a session (any number of times); by default every Arizona session the service
has an ID for that holds Open States bills, except the one the runner follows. `--limit` caps
the calls of one run. `--dry-run` calls nothing, writes nothing and opens no run: it counts the
bills, the answers already stored, and the calls a run would make.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.adapters.az_legservice.live import Caller
from kestrel_ingest.adapters.az_legservice.parse import (
    AZ,
    SOURCE,
    TZ,
    fiscal_links,
    info_versions,
    regular_session,
)
from kestrel_ingest.fiscal.link_fill import latest_raw
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import FeedBill, commit_feed_versions, write_fiscal_links
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw

MODULE = "kestrel_ingest.adapters.az_legservice.past"


def past_sessions(conn: Any, store: RawStore, today: date) -> list[str]:
    """The sessions with Open States bills and a SessionID, except the one the runner follows."""
    from kestrel_ingest.adapters.az_legservice.fiscal import session_ids

    cur = conn.cursor()
    ids = session_ids(cur, store)
    cur.execute(
        "select s.identifier from core.sessions s where s.jurisdiction_id = %s"
        " and exists (select 1 from core.bills b join core.bill_source_ids k on k.bill_id = b.id"
        "   where b.session_id = s.id and k.source = 'openstates')"
        " order by s.identifier",
        (AZ,),
    )
    found = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    followed = regular_session(today)[0]
    return [s for s in found if s in ids and s != followed]


def session_bills(conn: Any, session: str) -> list[tuple[str, str, int]]:
    """(bill id, bill type, number) of every live bill of the session."""
    cur = conn.cursor()
    cur.execute(
        "select b.id::text, b.bill_type, b.base_number from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.removed_at is null"
        " order by b.bill_type, b.base_number",
        (AZ, session),
    )
    rows = [(str(i), str(t), int(n)) for i, t, n in cur.fetchall()]
    conn.commit()
    return rows


def run_past(
    conn: Any,
    client: Caller | None,
    store: RawStore,
    *,
    sessions: Sequence[str] | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
) -> RunResult:
    from kestrel_ingest.adapters.az_legservice.fiscal import session_ids

    now = now or datetime.now(UTC)
    today = now.astimezone(ZoneInfo(TZ)).date()
    cur = conn.cursor()
    ids = session_ids(cur, store)
    conn.commit()
    names = list(sessions) if sessions else past_sessions(conn, store, today)
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    run_id = None if dry_run else start_run(conn, SOURCE, AZ, "backfill")
    try:
        for session in names:
            sid = ids.get(session)
            if sid is None:
                errors.append({"ref": session, "error": "no SessionID for this session"})
                continue
            for bill_id, bill_type, number in session_bills(conn, session):
                name = f"{bill_type}{number}"
                ref = f"{session}/{name}"
                counts["bills"] += 1
                url = endpoints.call_url(endpoints.BILL_INFO, {"SessionID": sid, "BillNum": name})
                held = latest_raw(cur, SOURCE, url)
                conn.commit()
                if held is not None:
                    counts["answers_stored"] += 1
                    raw_id, object_key = held
                    try:
                        body = store.get(object_key)
                    except Exception as e:  # noqa: BLE001 - never a new crawl for a lost object
                        errors.append({"ref": ref, "error": f"stored answer: {e}"})
                        continue
                elif dry_run or (limit is not None and counts["calls"] >= limit):
                    counts["calls_due"] += 1
                    continue
                else:
                    assert client is not None and run_id is not None
                    try:
                        resp = client.call(endpoints.BILL_INFO, {"SessionID": sid, "BillNum": name})
                    except endpoints.CredentialsRejected:
                        raise
                    except Exception as e:  # noqa: BLE001 - the next run asks again
                        errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
                        continue
                    counts["calls"] += 1
                    if resp.status != 200:
                        errors.append({"ref": ref, "error": f"HTTP {resp.status}"})
                        continue
                    part = RawPart(
                        endpoints.BILL_INFO,
                        url,
                        datetime.now(UTC),
                        resp.status,
                        resp.media_type,
                        resp.body,
                    )
                    raw = RawObject(RawRef(SOURCE, ref, {}), (part,))
                    raw_id = store_raw(conn, store, run_id, raw)[endpoints.BILL_INFO]
                    body = resp.body
                try:
                    versions = info_versions(body)
                    links = fiscal_links(body, session)
                except Exception as e:  # noqa: BLE001 - an answer of another shape
                    errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
                    continue
                counts["versions_named"] += len(versions)
                counts["notes_named"] += len(links)
                if dry_run:
                    continue
                assert run_id is not None
                feed = FeedBill(session, bill_type[0], number, bill_type)
                done = commit_feed_versions(
                    conn,
                    [(feed, v) for v in versions],
                    source=SOURCE,
                    jurisdiction_id=AZ,
                    run_id=run_id,
                    run_kind="backfill",
                    raw_object_id=raw_id,
                )
                counts["versions_added"] += done.added
                counts["versions_known"] += done.known
                if done.missing:
                    errors.append({"ref": ref, "error": "the bill is not stored once"})
                    continue
                counts["notes_written"] += write_fiscal_links(
                    conn.cursor(), SOURCE, links, bill_id, raw_id, run_id
                )
                conn.commit()
    except Exception as e:
        conn.rollback()
        if run_id is not None:
            finish_run(
                conn, run_id, "failed", dict(counts), [*errors, {"ref": "", "error": f"{e}"}]
            )
        raise
    if run_id is None:
        return RunResult(0, "dry_run", counts, errors)
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}")
    parser.add_argument("--session", action="append", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast import live as fast
    from kestrel_ingest.http import live_user_agent

    client: Caller | None = None
    if not args.dry_run:
        creds = endpoints.credentials()
        if creds is None:
            # Decision 0045: a source whose credentials are missing is skipped, not failed.
            print(f"{SOURCE} past: skipped: no credentials ({endpoints.USER_VAR},"
                  f" {endpoints.PASSWORD_VAR})")  # fmt: skip
            return 0
        client = endpoints.AzLegHttp(live_user_agent(), *creds)
    conn = connect(fast.normalizer_url())
    try:
        result = run_past(
            conn,
            client,
            fast.raw_store(),
            sessions=args.session,
            limit=args.limit,
            dry_run=args.dry_run,
        )
    finally:
        conn.close()
    label = "dry run" if args.dry_run else f"run {result.run_id}"
    print(f"{label} {SOURCE} past sessions: {result.status} {dict(result.counts)}")
    for e in result.errors[:20]:
        print(f"  {e['ref']}: {e['error']}", file=sys.stderr)
    return 0 if result.status in ("succeeded", "dry_run") else 1


if __name__ == "__main__":
    import importlib

    sys.exit(importlib.import_module(MODULE).main(sys.argv[1:]))
