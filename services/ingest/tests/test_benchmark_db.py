from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

import pg8000.dbapi
import pytest
from kestrel_ingest.benchmark.collect import collect, record
from kestrel_ingest.benchmark.probe import observe
from kestrel_ingest.benchmark.report import report
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw
from latency_oracle import SAMPLES, summarize
from wa_wslws.conftest import HOST, conn, scratch_db  # noqa: F401


def test_reconcile(conn, scratch_db, tmp_path):  # noqa: F811
    ensure_wa(conn, "2025-2026")
    run = start_run(conn, "wa-wslws", WA, "live")
    store = LocalRawStore(tmp_path)
    part = RawPart(
        "action",
        "https://leg.wa.gov",
        datetime.now(UTC),
        200,
        "application/json",
        b'{"id":"abcd","updatedAt":"2026-02-11T19:15:00Z"}',
    )
    raw = store_raw(conn, store, run, RawObject(RawRef("wa-wslws", "key"), (part,)))["action"]
    cur = conn.cursor()
    cur.execute(
        """insert into core.bills
        (jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,
         content_hash,changed_at)
        select jurisdiction_id,id,'HB',1104,'HB 1104','Test','introduced','x',now()
        from core.sessions where jurisdiction_id=%s and identifier='2025-2026' returning id""",
        (WA,),
    )
    bill = cur.fetchone()[0]
    cur.execute(
        """insert into core.bill_actions(bill_id,ordinal,acted_on,description,
             action_hash,raw_object_id,last_run_id) values
             (%s,1,'2026-02-11','Placed on second reading.',decode('abcd','hex'),%s,%s)""",
        (bill, raw, run),
    )
    cur.execute(
        """select core.record_event(%s,'action.added','abcd','2026-02-11',
        %s::jsonb,%s)""",
        (
            bill,
            '{"description":"Rules Committee relieved of further consideration. '
            'Placed on second reading."}',
            run,
        ),
    )
    event = cur.fetchone()[0]
    finish_run(conn, run, "succeeded", {}, [])
    worker = pg8000.dbapi.connect(
        host=HOST, database=scratch_db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        now = datetime.now(UTC) - timedelta(minutes=2)
        fixture = (Path(__file__).parent / "fixtures/benchmark/wa.xml").read_bytes()
        for i, body in enumerate([b"[]", fixture, fixture]):
            observe(worker, WA, "wa-wslws", "https://leg.wa.gov", body, now + timedelta(seconds=i))
        assert collect(worker, store=store) == 1
        cursor = worker.cursor()
        cursor.execute("select fetched_at,source_reported_at from ingest.latency_samples")
        assert tuple(cursor.fetchone()) == (
            part.fetched_at,
            datetime(2026, 2, 11, 19, 15, tzinfo=UTC),
        )
        record(worker, f"event:{event}", now)
        assert collect(worker) == 0
        result = report(worker, save=True)["overall"]
        assert result["samples"] == 1
        assert result["metrics"]["actual_to_posted_ms"]["p50"] == 1000
        assert result["metrics"]["queued_to_delivered_ms"]["count"] == 0
    finally:
        worker.close()


def test_the_report_counts_in_the_database(conn, scratch_db):  # noqa: F811
    """K-1132: one statement gives what counting every sample here gave."""
    ensure_wa(conn, "2025-2026")
    worker = pg8000.dbapi.connect(
        host=HOST, database=scratch_db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        cur = worker.cursor()
        cur.execute(
            """select t.adapter, j.id from ingest.freshness_targets t
            join core.jurisdictions j on t.jurisdiction_id in ('', j.id) order by 1, 2"""
        )
        sources = [*cur.fetchall(), ("no-target", WA)]
        rng = Random(1132)
        end = datetime(2026, 2, 20, 12, tzinfo=UTC)

        def near(at, spread):
            return None if rng.random() < 0.3 else at + timedelta(seconds=rng.uniform(-60, spread))

        for i in range(400):
            at = end - timedelta(minutes=rng.uniform(1, 40_000))
            day = None if rng.random() < 0.3 else at.date() - timedelta(days=rng.randrange(-3, 40))
            clocks = [near(at, s) for s in (600, 200, 60, 90, 400)]
            cur.execute(
                """insert into ingest.latency_samples (sample_key, jurisdiction_id, adapter,
                event_type, bill_id, occurred_on, detected_at, occurred_at, source_posted_at,
                fetched_at, queued_at, delivered_at) values
                (%s,%s,%s,'action.added',gen_random_uuid(),%s,%s,%s,%s,%s,%s,%s)""",
                (f"t{i}", *rng.choice(sources)[::-1], day, at, *clocks),
            )
        worker.commit()
        cur.execute(SAMPLES, (end,))
        names = [d[0] for d in cur.description]
        expected = summarize(dict(zip(names, r, strict=True)) for r in cur.fetchall())
        got = report(worker, until=end)
        assert got["overall"]["samples"] == 400
        assert got["overall"]["compared"] and got["overall"]["date_lag_historical_count"]
        assert list(got)[0] == "overall" and set(got) == set(expected)
        for name, want in expected.items():
            assert {k: v for k, v in got[name].items() if k != "metrics"} == {
                k: v for k, v in want.items() if k != "metrics"
            }
            assert got[name]["metrics"].keys() == want["metrics"].keys()
            for hop, figures in want["metrics"].items():
                # Both round to a microsecond; the last place may fall either way.
                assert got[name]["metrics"][hop] == pytest.approx(figures, abs=0.0011), (name, hop)
        none = report(worker, until=datetime(2000, 1, 1, tzinfo=UTC))
        assert list(none) == ["overall"] and none["overall"]["samples"] == 0
        assert none["overall"]["metrics"]["posted_to_detected_ms"]["p50"] is None
    finally:
        worker.close()
