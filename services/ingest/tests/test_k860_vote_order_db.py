"""K-860. Exercise a restart and a complete rerun on the normalizer's scratch DB."""

from typing import Any

from kestrel_ingest.backfill.vote_order import enqueue, run
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import start_run
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401


def test_resume_and_replay(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ensure_wa(conn, "2025-2026")
    run_id = start_run(conn, "wa-wslws", WA, "backfill")
    cur = conn.cursor()
    for n in (11, 15, 13, 14, 12):
        cur.execute(
            """insert into core.votes
               (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind,
                source_key, last_run_id)
               select id, 'wa-upper', '2026-03-12', 'Appointment', 'other', 'other', 'roll_call',
                      %s, %s from core.sessions where jurisdiction_id = %s
                      and identifier = '2025-2026'""",
            (f"wa-wslws:2025-26:Senate:{n}:2026-03-12", run_id, WA),
        )
    conn.commit()
    enqueue(conn)
    assert run(conn, store, batch=2, limit=1) == 2
    assert run(conn, store, batch=2) == 3
    cur.execute(
        """select day_seq, xmin::text from core.votes where last_run_id = %s
           order by voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc""",
        (run_id,),
    )
    rows = cur.fetchall()
    assert [r[0] for r in rows] == [15, 14, 13, 12, 11]
    enqueue(conn)
    assert run(conn, store, batch=2) == 0
    cur.execute(
        "select day_seq, xmin::text from core.votes where last_run_id = %s order by day_seq desc",
        (run_id,),
    )
    assert cur.fetchall() == rows
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == 0
