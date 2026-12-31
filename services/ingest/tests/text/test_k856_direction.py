"""K-856 policy direction, using the recorded HB 1128 and a fake model."""

import json
from typing import Any

import pytest
from kestrel_ingest.jobs import run_pending
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import backfill, direction, worker

from .conftest import FakeModel, FixtureFetcher
from .test_k234_text_everywhere import _backfill, _superuser_count
from .test_text_jobs import _rows


def test_clean() -> None:
    answer = FakeModel().generate_json("", direction.SCHEMA)
    kept = direction.clean(json.dumps({**answer, "topic": "x" * 300}))
    assert set(kept) == {"topic", "object", "direction", "confidence", "basis"}
    assert len(kept["topic"]) == 80
    for bad in ({"direction": "up"}, {"confidence": "certain"}, {"basis": " "}, {"object": 3}):
        with pytest.raises(ValueError):
            direction.clean({**answer, **bad})
    with pytest.raises(ValueError):
        direction.clean("invalid JSON")


def test_direction_once(conn: Any, store: LocalRawStore) -> None:
    _backfill(conn, store)
    model = FakeModel()
    worker.run(conn, store, FixtureFetcher(), model)
    [(bill, version)] = _rows(
        conn,
        "select bill_id::text, id::text from core.bill_versions"
        " order by ordinal desc, version_date desc nulls last, id desc limit 1",
    )
    sql = (
        "select bill_id::text, version_id::text, prompt_version, topic, object, direction,"
        " confidence, basis, created_at from core.policy_directions"
    )
    [row] = _rows(conn, sql)
    assert row[:-1] == (
        bill,
        version,
        "k856-v1",
        "tenant notice",
        "notice requirements",
        "expands",
        "high",
        'The summary says "Requires notice by certified mail."',
    )
    assert not direction.classify(conn, model, bill)
    assert _rows(conn, sql) == [row]
    [prompt] = model.direction_prompts
    assert "Detailed summary" in prompt and "Requires notice by certified mail." in prompt
    assert len(prompt) < 3000


def test_backfill_retry_and_silence(conn: Any, store: LocalRawStore, scratch_db: str) -> None:
    _backfill(conn, store)
    model = FakeModel()
    worker.run(conn, store, FixtureFetcher(), model)
    conn.cursor().execute("delete from core.policy_directions")
    conn.commit()
    assert not backfill.due_extras(conn, "direction", backfill.jurisdiction_id("or"), 1)
    ids = backfill.due_extras(conn, "direction", backfill.jurisdiction_id("wa"), 1)
    assert len(ids) == 1
    assert backfill.queue_extras(conn, "direction", ids) == 1
    assert backfill.queue_extras(conn, "direction", ids) == 0
    worker.run(conn, store, FixtureFetcher(), None)

    class BadModel(FakeModel):
        def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
            return {**super().generate_json(prompt, schema), "direction": "up"}

    assert run_pending(conn, worker.direction_handlers(conn, BadModel())) == {"pending": 1}
    assert _rows(conn, "select count(*) from core.policy_directions") == [(0,)]
    assert _rows(
        conn,
        "select priority, attempts, run_after > now() from ingest.jobs"
        " where kind = 'policy_direction' and status = 'pending'",
    ) == [(backfill.PRIORITY + 1, 1, True)]
    conn.cursor().execute("update ingest.jobs set run_after = now() where status = 'pending'")
    conn.commit()
    assert run_pending(conn, worker.direction_handlers(conn, model)) == {"done": 1}
    assert not backfill.due_extras(conn, "direction", None, None)
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]
    assert (
        _superuser_count(
            scratch_db,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
        == 0
    )
