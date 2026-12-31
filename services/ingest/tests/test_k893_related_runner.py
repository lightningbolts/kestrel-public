# ruff: noqa: F811
"""K-893: the related-only worker (decision 0796) drains the priority-9 related_bills rebuild on
its own runner, leaving fetch_text and summarize jobs to the main text worker."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import kestrel_ingest.text.worker as worker
import pytest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import backfill, related
from test_k706_read_efficiency import _session
from text.conftest import FakeModel, FixtureFetcher
from text.test_k54_jobs import _add_bill, _rows
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401

TEXT = (
    "Every licensed water supplier shall publish monthly measurements of lead concentrations "
    "collected at public schools. Parents may request an independent sample from any drinking "
    "fountain used by students without paying a fee."
)


def test_related_only_runs_only_related_jobs(conn: Any, store: LocalRawStore) -> None:
    wa = backfill.jurisdiction_id("wa")
    ensure_state(conn, "wa")
    session = _session(conn, wa, "2026")
    bill = _add_bill(conn, store, wa, session, 1, TEXT)  # queues a related_bills job
    [(version_id,)] = _rows(
        conn, "select id::text from core.bill_versions where bill_id = %s", (bill,)
    )

    cur = conn.cursor()
    cur.execute("update ingest.jobs set priority = 9 where kind = %s", (related.KIND,))
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('fetch_text', %s::jsonb, 'fetch_text:test', 9)",
        (json.dumps({"version_id": version_id}),),
    )
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('summarize', %s::jsonb, 'summarize:test', 9)",
        (json.dumps({"version_id": version_id}),),
    )
    conn.commit()

    model = FakeModel()
    counts = worker.run(conn, store, FixtureFetcher(), model, related_only=True)
    assert counts == {"done": 1}
    assert model.prompts == [] and model.json_prompts == []
    statuses = dict(_rows(conn, "select kind, status from ingest.jobs"))
    assert statuses["related_bills"] == "done"
    assert statuses["fetch_text"] == "pending"
    assert statuses["summarize"] == "pending"
    # Only the related_bills job ran; every other kind stays as queued.
    assert {kind for kind, status in statuses.items() if status == "done"} == {"related_bills"}


def test_related_only_flag_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _Conn:
        def close(self) -> None:
            pass

    def fake_run(conn: Any, store: Any, fetcher: Any, model: Any, **kw: Any) -> dict[str, int]:
        captured["model"] = model
        captured.update(kw)
        return {}

    monkeypatch.setattr(worker, "leased", lambda url: _Conn())
    monkeypatch.setattr(worker, "live_user_agent", lambda: "Kestrel/test (+https://x/bot; x@y)")
    monkeypatch.setattr(worker, "PoliteClient", lambda ua: object())
    monkeypatch.setattr(worker, "LeasedFetcher", lambda inner, lease: object())
    monkeypatch.setattr(worker, "run", fake_run)
    assert worker.main(["--related-only", "--limit", "7"]) == 0
    assert captured["model"] is None
    assert captured["related_only"] is True
    assert captured["fetch_only"] is False
    assert captured["limit"] == 7


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_crontab_has_one_related_runner_line() -> None:
    # K-894 (decision 0797): the runner keeps its own lock and slot.sh, under its own module.
    crontab = (Path(__file__).resolve().parents[3] / "infra" / "cron" / "crontab").read_text()
    lines = [
        line
        for line in crontab.splitlines()
        if not line.startswith("#")
        and ("--related-only" in line or "kestrel_ingest.text.related_runner" in line)
    ]
    assert len(lines) == 1, lines
    (line,) = lines
    assert "flock -n /tmp/kestrel-related.lock" in line
    assert "slot.sh" in line
    assert "python -m kestrel_ingest.text.related_runner --limit 3000" in line
