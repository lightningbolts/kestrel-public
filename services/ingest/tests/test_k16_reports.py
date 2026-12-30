"""K-16 reports (spec section 7, "Report"; decision 0021): a saved query plus a template rendered
to PDF, DOCX, or CSV by render_report jobs, on demand or on a schedule.

The report worker runs as kestrel_ingest against a scratch database with 50 Washington bills.
Files go to a local folder standing in for the R2 bucket; nothing reaches the network.
"""

from __future__ import annotations

import csv
import io
import json
import time
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import pytest
from k16_seed import Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest import jobs
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.reports import job, render_pdf, schedule
from kestrel_ingest.reports.__main__ import run_once
from kestrel_ingest.reports.model import Document, Paragraphs, Table
from pypdf import PdfReader

# The budget from TASKS.md K-16: a 50-bill report renders in under 60 seconds.
BUDGET_SECONDS = 60.0
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@pytest.fixture
def data(scratch: str) -> Iterator[Seed]:  # noqa: F811
    s = seed(scratch)
    try:
        yield s
    finally:
        s.conn.close()


@pytest.fixture
def worker(scratch: str) -> Iterator[Any]:  # noqa: F811
    c = connect(scratch, "kestrel_ingest")
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def files(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "reports")


def report(
    s: Seed,
    kind: str = "bill_status",
    fmt: str = "pdf",
    params: dict[str, Any] | None = None,
    client: str | None = None,
    schedule_text: str | None = None,
) -> str:
    return str(
        one(
            s.conn,
            "insert into app.reports (workspace_id, client_id, name, kind, params, format,"
            " schedule, created_by, created_at) values (%s, %s, %s, %s, %s::jsonb, %s, %s, %s,"
            " '2026-01-01') returning id",
            (
                s.workspace,
                client,
                "Weekly client update" if kind == "weekly_activity" else "Bill status",
                kind,
                json.dumps(params or {}),
                fmt,
                schedule_text,
                s.owner,
            ),
        )
    )


def queue(s: Seed, report_id: str, input_: dict[str, Any] | None = None) -> str:
    """What the web app does for "Run now": a job and a run that points at it."""
    run_id = str(one(s.conn, "select uuid_v7()"))
    job_id = one(
        s.conn,
        "insert into ingest.jobs (kind, payload, dedupe_key) values ('render_report',"
        " %s::jsonb, %s) returning id",
        (json.dumps({"run_id": run_id}), f"render_report:{run_id}"),
    )
    s.conn.cursor().execute(
        "insert into app.report_runs (id, workspace_id, report_id, job_id, input, requested_by)"
        " values (%s, %s, %s, %s, %s::jsonb, %s)",
        (run_id, s.workspace, report_id, job_id, json.dumps(input_) if input_ else None, s.owner),
    )
    return run_id


def run_row(s: Seed, run_id: str) -> tuple[Any, ...]:
    cur = s.conn.cursor()
    cur.execute(
        "select status, object_key, render_ms, last_error from app.report_runs where id = %s",
        (run_id,),
    )
    return tuple(cur.fetchone())


def render_all(worker: Any, files: LocalRawStore) -> dict[str, int]:
    return jobs.run_pending(worker, {"render_report": job.handle(worker, files)})


def test_fifty_bill_report_renders_in_every_format_within_budget(
    data: Seed, worker: Any, files: LocalRawStore, record_property: Any
) -> None:
    for fmt in ("pdf", "docx", "csv"):
        for kind in ("bill_status", "weekly_activity"):
            run_id = queue(data, report(data, kind, fmt))
            started = time.monotonic()
            assert render_all(worker, files) == {"done": 1}
            elapsed = time.monotonic() - started
            status, key, render_ms, error = run_row(data, run_id)
            assert (status, error) == ("done", None)
            assert key == f"reports/{data.workspace}/{run_id}.{fmt}"
            assert elapsed < BUDGET_SECONDS
            record_property(f"{kind}_{fmt}_seconds", round(elapsed, 3))
            print(f"K-16 timing: 50-bill {kind} {fmt} rendered in {elapsed:.3f} s ({render_ms} ms)")
            body = files.get(key)
            if fmt == "pdf":
                pdf = PdfReader(io.BytesIO(body))
                text = "".join(p.extract_text() for p in pdf.pages)
                assert "Page 1 of" in text
                assert "Washington Legislative Web Services, as of" in text
                if kind == "bill_status":
                    assert "HB 1000" in text and "HB 1049" in text
            elif fmt == "docx":
                z = zipfile.ZipFile(io.BytesIO(body))
                assert z.testzip() is None
                root = ElementTree.fromstring(z.read("word/document.xml"))
                text = "".join(t.text or "" for t in root.iter(f"{W}t"))
                if kind == "bill_status":
                    assert "HB 1000" in text and "HB 1049" in text
                    assert len(list(root.iter(f"{W}tr"))) == 51
            else:
                rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
                if kind == "bill_status":
                    assert rows[0][:3] == ["Bill", "Title", "Stage"]
                    assert len([r for r in rows if r and r[0].startswith("HB ")]) == 50
                assert rows[-1][0].startswith("Kestrel. Generated")


def test_client_report_reads_only_that_clients_bills(
    data: Seed, worker: Any, files: LocalRawStore
) -> None:
    run_id = queue(data, report(data, fmt="csv", client=data.client))
    render_all(worker, files)
    rows = list(csv.reader(io.StringIO(files.get(run_row(data, run_id)[1]).decode("utf-8-sig"))))
    bills = [r for r in rows if r and r[0].startswith("HB ")]
    assert len(bills) == 25
    # K-88: a Reason column follows Position, so Client moved one place right.
    assert {r[5] for r in bills} == {"Acme Timber"}
    # The client report shows the position held for that client, with its reason (0141).
    assert {r[3] for r in bills} == {"Support", "Monitor"}
    assert all(r[4].startswith("Reason ") for r in bills)


def test_client_report_takes_a_position_held_from_another_list(
    data: Seed, worker: Any, files: LocalRawStore
) -> None:
    """K-88 (decision 0143): a position is per bill and client, so a client report also takes a
    tracked bill the client holds a position on when no list of theirs tracks it."""
    basin_bill = data.bills[1]
    data.conn.cursor().execute(
        "insert into app.positions (workspace_id, bill_id, client_id, grade, reason, tags, set_by)"
        " values (%s, %s, %s, 'strong_oppose', 'Cost shift', '{}', %s)",
        (data.workspace, basin_bill, data.client, data.owner),
    )
    run_id = queue(data, report(data, fmt="csv", client=data.client))
    render_all(worker, files)
    rows = list(csv.reader(io.StringIO(files.get(run_row(data, run_id)[1]).decode("utf-8-sig"))))
    bills = [r for r in rows if r and r[0].startswith("HB ")]
    assert len(bills) == 26
    assert {r[5] for r in bills} == {"Acme Timber"}
    assert [r[3:5] for r in bills if r[3] == "Strong oppose"] == [["Strong oppose", "Cost shift"]]
    # Basin Growers' own position on that bill never shows in Acme's report.
    assert "Basin Growers" not in files.get(run_row(data, run_id)[1]).decode("utf-8-sig")


def test_saved_filter_on_amend_reads_support_if_amended(
    data: Seed, worker: Any, files: LocalRawStore
) -> None:
    """A saved query from before K-88 that filters on amend still matches (decision 0141)."""
    run_id = queue(data, report(data, fmt="csv", params={"positions": ["amend"]}))
    render_all(worker, files)
    rows = list(csv.reader(io.StringIO(files.get(run_row(data, run_id)[1]).decode("utf-8-sig"))))
    bills = [r for r in rows if r and r[0].startswith("HB ")]
    assert bills
    assert {r[3] for r in bills} == {"Support if amended"}


def test_saved_query_filters(data: Seed, worker: Any, files: LocalRawStore) -> None:
    params = {"positions": ["oppose"], "stages": ["in_committee", "passed_origin"]}
    run_id = queue(data, report(data, fmt="csv", params=params))
    render_all(worker, files)
    rows = list(csv.reader(io.StringIO(files.get(run_row(data, run_id)[1]).decode("utf-8-sig"))))
    bills = [r for r in rows if r and r[0].startswith("HB ")]
    assert bills
    assert {r[3] for r in bills} == {"Oppose"}
    assert {r[2] for r in bills} <= {"In committee", "Passed origin chamber"}


def test_weekly_activity_lists_events_and_skips_backfill(
    data: Seed, worker: Any, files: LocalRawStore
) -> None:
    today = datetime.now(UTC).date()
    data.event(data.bills[0], "stage.changed", {"from": "introduced", "to": "in_committee"}, today)
    data.event(
        data.bills[1],
        "vote.recorded",
        {"motion": "Third reading, final passage", "counts": {"yea": 60, "nay": 38}},
        today,
    )
    backfill = one(
        data.conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-wslws', %s, 'backfill', 'succeeded', 't') returning id",
        ("ocd-jurisdiction/country:us/state:wa/government",),
    )
    data.conn.cursor().execute(
        "select core.record_event(%s, 'action.added', 'old', %s, %s::jsonb, %s)",
        (data.bills[2], today, json.dumps({"description": "History only"}), backfill),
    )
    run_id = queue(data, report(data, "weekly_activity", "csv"))
    render_all(worker, files)
    text = files.get(run_row(data, run_id)[1]).decode("utf-8-sig")
    assert "Third reading, final passage, 60 Aye to 38 Nay" in text
    assert "In committee (was introduced)" in text
    assert "History only" not in text


def test_amendment_draft_word_export_is_a_valid_docx(
    data: Seed, worker: Any, files: LocalRawStore
) -> None:
    rid = report(data, "amendment_draft", "docx", params={"draft_id": "d1"}, client=data.client)
    snapshot = {
        "kind": "amendment_draft",
        "draft": {
            "title": "Striking amendment to HB 1000",
            "identifier": "HB 1000",
            "billTitle": "Concerning item 1000",
            "versionLabel": "Substitute House Bill 1000",
            "clientName": "Acme Timber",
            "status": "In review",
            "effect": "Removes the sunset date & keeps the <reporting> rule.",
        },
        "lines": [
            {"heading": "Sec. 2", "page": 2, "line": 5,
             "text": 'On page 2, line 5, after "the" strike "department" and insert "agency"'},
            {"heading": "Sec. 4", "page": 3, "line": 12,
             "text": 'On page 3, line 12, strike "2027" and insert "2029"'},
        ],
        "source": "Washington Legislative Web Services, as of Nov 20, 2026, 10:04 AM PST",
        "savedAt": "2026-11-20T18:00:00.000Z",
    }  # fmt: skip
    run_id = queue(data, rid, snapshot)
    assert render_all(worker, files) == {"done": 1}
    body = files.get(run_row(data, run_id)[1])
    z = zipfile.ZipFile(io.BytesIO(body))
    assert z.testzip() is None
    names = set(z.namelist())
    assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"} <= names
    for name in names:
        if name.endswith((".xml", ".rels")):
            ElementTree.fromstring(z.read(name))  # every part is well-formed XML
    root = ElementTree.fromstring(z.read("word/document.xml"))
    text = "\n".join(t.text or "" for t in root.iter(f"{W}t"))
    assert "Striking amendment to HB 1000" in text
    assert '1. On page 2, line 5, after "the" strike "department" and insert "agency"' in text
    assert "2. On page 3, line 12" in text
    assert "keeps the <reporting> rule" in text


def test_a_draft_run_without_its_snapshot_fails_once(
    data: Seed, worker: Any, files: LocalRawStore
) -> None:
    run_id = queue(data, report(data, "amendment_draft", "docx"))
    assert render_all(worker, files) == {"dead": 1}
    status, key, _, error = run_row(data, run_id)
    assert (status, key) == ("failed", None)
    assert "snapshot" in error


def test_a_repeated_job_renders_once(data: Seed, worker: Any, files: LocalRawStore) -> None:
    run_id = queue(data, report(data, fmt="csv"))
    render_all(worker, files)
    assert job.render_run(worker, files, run_id) == "skipped"


def test_schedule_queues_each_slot_once(data: Seed, worker: Any, files: LocalRawStore) -> None:
    rid = report(data, fmt="pdf", schedule_text="0 7 * * 1")  # 7 AM Mondays, Pacific
    la = ZoneInfo("America/Los_Angeles")
    monday = datetime(2026, 11, 16, 7, 30, tzinfo=la)
    assert schedule.queue_due(worker, monday) == {"queued": 1}
    assert schedule.queue_due(worker, monday) == {}
    assert one(
        data.conn, "select scheduled_for from app.report_runs where report_id = %s", (rid,)
    ) == datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
    # Hours later the same slot is still the latest: nothing new. The next Monday queues again.
    assert schedule.queue_due(worker, datetime(2026, 11, 16, 23, 0, tzinfo=la)) == {}
    assert schedule.queue_due(worker, datetime(2026, 11, 23, 7, 1, tzinfo=la)) == {"queued": 1}
    # A fixed clock, so a run on a Monday after 7 AM Pacific queues no third slot.
    counts = run_once(worker, files, datetime(2026, 11, 23, 8, 0, tzinfo=la))
    assert counts.get("render_done") == 2
    # A plan without scheduled reports queues nothing.
    data.conn.cursor().execute(
        "update app.workspaces set plan = 'advocate' where id = %s", (data.workspace,)
    )
    assert schedule.queue_due(worker, datetime(2026, 11, 30, 7, 1, tzinfo=la)) == {}


def test_cron_parsing() -> None:
    la = ZoneInfo("America/Los_Angeles")
    c = schedule.Cron.parse("*/15 8-18 * * 1-5")
    assert c.matches(datetime(2026, 11, 20, 8, 45, tzinfo=la))  # a Friday
    assert not c.matches(datetime(2026, 11, 21, 8, 45, tzinfo=la))  # Saturday
    assert not c.matches(datetime(2026, 11, 20, 8, 50, tzinfo=la))
    sunday = schedule.Cron.parse("0 9 * * 7")
    assert sunday.matches(datetime(2026, 11, 22, 9, 0, tzinfo=la))
    either = schedule.Cron.parse("0 9 1 * 1")  # the 1st, or any Monday
    assert either.matches(datetime(2026, 12, 1, 9, 0, tzinfo=la))
    assert either.matches(datetime(2026, 11, 23, 9, 0, tzinfo=la))
    for bad in ["* * * *", "61 * * * *", "a * * * *", "*/0 * * * *", "5-1 * * * *"]:
        with pytest.raises(schedule.CronError):
            schedule.Cron.parse(bad)


def test_pdf_wraps_long_cells_and_escapes_text() -> None:
    doc = Document(
        title="Report (draft) \\ test",
        subtitle="Café § 1 — “quoted”",
        sources=["Open States, as of Nov 20, 2026"],
        generated="Generated now",
        sections=[
            Table("Bills", ["Bill", "Notes"], [["HB 1", "word " * 400], ["HB 2", "x" * 500]]),
            Paragraphs("Notes", ["A line with (parentheses)."]),
        ],
    )
    pdf = PdfReader(io.BytesIO(render_pdf.render(doc)))
    text = "".join(p.extract_text() for p in pdf.pages)
    assert "Report (draft) \\ test" in text
    assert "Café § 1" in text
    assert "A line with (parentheses)." in text
    assert f"Page 1 of {len(pdf.pages)}" in text
