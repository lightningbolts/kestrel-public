"""PostgreSQL integration tests for nationwide live caption early hints (K-876)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pg8000.dbapi
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.benchmark.collect import collect
from kestrel_ingest.early_captions.live import run_chamber
from kestrel_ingest.early_captions.registry import BY_CHAMBER
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.commit import Event
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import HOST, conn, scratch_db  # noqa: F401

FIXTURES = Path(__file__).parent / "fixtures" / "early_captions"


class _FakeClient:
    def __init__(self, responses: dict[str, tuple[int, bytes]]) -> None:
        self._responses = responses

    def get(self, url: str) -> Any:
        status, body = self._responses[url]
        return SimpleNamespace(status=status, body=body, media_type="text/vtt")


def test_early_captions_db_end_to_end(conn: Any, scratch_db: Any, tmp_path: Any) -> None:  # noqa: F811
    ensure_state(conn, "ca")
    ca_jid = jurisdiction_id(BY_ABBR["ca"])
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions"
        " (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)"
        " values (%s, '20272028', '2027-2028', 'regular', true, '2027-01-04', null) returning id",
        (ca_jid,),
    )
    sid = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values"
        " (%s, %s, 'AB', 55, 'AB 55', 'Clean Grid', 'introduced', 'h1', now()),"
        " (%s, %s, 'AB', 104, 'AB 104', 'Tax Bill', 'introduced', 'h2', now()) returning id",
        (ca_jid, sid, ca_jid, sid),
    )
    ab55_id, ab104_id = [r[0] for r in cur.fetchall()]
    conn.commit()

    stream = BY_CHAMBER["ca-lower"]
    url = "https://stream.assembly.ca.gov/live/captions.vtt"
    empty_vtt = b"WEBVTT\n\n"
    live_vtt = (FIXTURES / "ca_assembly_floor.vtt").read_bytes()
    store = LocalRawStore(tmp_path)
    now = datetime(2027, 4, 15, 17, 1, 0, tzinfo=UTC)

    # 1. Failed first poll must not mark chamber ready.
    run_chamber(conn, stream, url, _FakeClient({url: (503, b"")}), store, now)
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == 0

    # 2. First successful poll is silent backfill (rule 5).
    run_chamber(conn, stream, url, _FakeClient({url: (200, empty_vtt)}), store, now)
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == 0

    # 3. Live poll emits 2 unofficial events with occurred_at, raw_object_id, and caveat note.
    res = run_chamber(conn, stream, url, _FakeClient({url: (200, live_vtt)}), store, now)
    assert res["events"] == 2
    cur.execute(
        "select bill_id, payload->>'source', (payload->>'official')::boolean,"
        " payload->>'note', payload->>'occurred_at', (payload->>'raw_object_id')::bigint"
        " from core.bill_events order by bill_id"
    )
    rows = cur.fetchall()
    assert len(rows) == 2
    for row in rows:
        assert row[1] == "live-floor-captions"
        assert row[2] is False
        assert row[3] == "Not yet the official record"
        assert row[4] is not None
        assert row[5] is not None

    # 4. Repeating the same caption body is skipped via SHA-256 hash.
    res_repeat = run_chamber(conn, stream, url, _FakeClient({url: (200, live_vtt)}), store, now)
    assert res_repeat["unchanged"] == 1
    assert res_repeat["events"] == 0

    # 5. Official action settles AB 55 with zero duplicate alert.
    official = Event(
        type="action.added",
        dedupe_key="official-ab55-pass",
        occurred_on=date(2027, 4, 15),
        payload={
            "chamber_id": "ca-lower",
            "description": "Read third time. Passed. Ordered to the Senate.",
            "classification": ["passage"],
        },
    )
    remaining = early.settle(cur, ab55_id, [official])
    assert remaining == []
    conn.commit()
    cur.execute(
        "select status from core.early_actions where bill_id = %s",
        (ab55_id,),
    )
    assert cur.fetchone()[0] == "confirmed"

    # 6. Benchmark collect captures both live-floor-captions events with occurred_at + fetched_at.
    ingest_conn = pg8000.dbapi.connect(
        host=HOST, database=scratch_db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        assert collect(ingest_conn) >= 2
        icur = ingest_conn.cursor()
        icur.execute(
            "select count(*) from ingest.latency_samples"
            " where adapter = 'live-floor-captions'"
            " and occurred_at is not null and fetched_at is not null"
        )
        assert icur.fetchone()[0] == 2
    finally:
        ingest_conn.close()
    assert ab104_id is not None
