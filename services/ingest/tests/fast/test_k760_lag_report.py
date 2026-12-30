"""K-760: the report turns probe lines and stored runs into medians and tiers (decision 0725)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.us_house_floor.parse import SOURCE as HOUSE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.lag_checks import NONE
from kestrel_ingest.fast.lag_report import Change, main, percentiles, render, summary, tier

BASE = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def _bill(conn: Any) -> str:
    ensure_state(conn, "wa")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', false,"
        " '2026-01-12', '2026-03-12') on conflict do nothing",
        ("ocd-jurisdiction/country:us/state:wa/government",),
    )
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'wa-lower', 'bill', 1, 'HB 1', 'A bill', 'in_committee', '\\x00', now()"
        " from core.sessions where jurisdiction_id = %s and identifier = '2026'"
        " returning id::text",
        (
            "ocd-jurisdiction/country:us/state:wa/government",
            "ocd-jurisdiction/country:us/state:wa/government",
        ),
    )
    bill_id = cur.fetchone()[0]
    conn.commit()
    return str(bill_id)


def _run(conn: Any, adapter: str, at: datetime) -> int:
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at,"
        " finished_at, code_version) values (%s, null, 'live', 'succeeded', %s, %s, 'test')"
        " returning id",
        (adapter, at, at),
    )
    run_id = int(cur.fetchone()[0])
    conn.commit()
    return run_id


def _raw(conn: Any, run_id: int, source: str, at: datetime) -> None:
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, fetched_at, http_status, bytes,"
        " sha256, object_key) values (%s, %s, %s, %s, 200, 10, '\\x00', 'raw/test')",
        (run_id, source, f"https://example.gov/{source}", at),
    )
    conn.commit()


def _event(conn: Any, bill_id: str, at: datetime, run_id: int, key: str) -> None:
    cur = conn.cursor()
    cur.execute(
        "insert into core.event_keys (bill_id, type, dedupe_key) values (%s, 'action.added', %s)"
        " returning id",
        (bill_id, key),
    )
    event_id = int(cur.fetchone()[0])
    cur.execute(
        "insert into core.bill_events (event_id, bill_id, type, detected_at, payload, run_id)"
        " values (%s, %s, 'action.added', %s, '{}', %s)",
        (event_id, bill_id, at, run_id),
    )
    conn.commit()


def _line(
    source: str,
    at: datetime,
    *,
    source_time: datetime | None = None,
    changed: bool = True,
    status: int = 200,
    size: int = 10,
) -> dict[str, Any]:
    return {
        "t": at.isoformat(),
        "source": source,
        "url": f"https://example.gov/{source}",
        "status": status,
        "changed": changed,
        "bytes": size,
        "etag": "v",
        "last_modified": None,
        "source_time": source_time.isoformat() if source_time else None,
        "item": None,
    }


def seeded(conn: Any) -> list[dict[str, Any]]:
    bill_id = _bill(conn)
    lines = []
    wa = "wa-wslws"
    for minutes, fetch_s, event_s in ((0, 20, 50), (60, 30, 10)):
        at = BASE + timedelta(minutes=minutes)
        run_id = _run(conn, wa, at)
        _raw(conn, run_id, wa, at + timedelta(seconds=fetch_s))
        _event(conn, bill_id, at + timedelta(seconds=fetch_s + event_s), run_id, f"wa{minutes}")
        lines.append(_line(wa, at))
    at = BASE + timedelta(hours=2)
    run_id = _run(conn, HOUSE, at)
    _raw(conn, run_id, HOUSE, at + timedelta(seconds=40))
    _event(conn, bill_id, at + timedelta(seconds=60), run_id, "house")
    lines.append(_line(HOUSE, at, source_time=at - timedelta(seconds=30)))
    at = BASE + timedelta(hours=3)
    run_id = _run(conn, "nv-nelis", at)
    _raw(conn, run_id, "nv-nelis", at + timedelta(seconds=5))
    _event(conn, bill_id, at + timedelta(seconds=10), run_id, "nv")
    lines.append(_line("nv-nelis", at))
    # Unchanged checks: a 200 with a body and a 304 with none both count in the byte mean.
    lines.append(_line(wa, BASE + timedelta(hours=4), changed=False, size=10))
    lines.append(_line(wa, BASE + timedelta(hours=5), changed=False, status=304, size=0))
    return lines


def test_percentiles_use_nearest_rank() -> None:
    assert percentiles([], 50, 90) == [None, None]
    assert percentiles([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50, 90) == [5.5, 9]


def test_report_prints_the_expected_medians_and_tiers(conn: Any) -> None:
    lines = seeded(conn)
    rows = {
        r["source"]: r
        for r in (summary(source, lines, conn) for source in ("wa-wslws", HOUSE, "nv-nelis"))
    }
    wa = rows["wa-wslws"]
    assert wa["poll_med"] == 25 and wa["event_med"] == 30
    assert wa["source_med"] is None and wa["tier"] == 2
    assert wa["bytes"] == 5  # (10 + 0) / 2: the 304's zero bytes count
    house = rows[HOUSE]
    assert house["source_med"] == 30 and house["poll_med"] == 40
    assert house["event_med"] == 20 and house["tier"] == 1
    nv = rows["nv-nelis"]
    assert nv["kind"] == NONE and nv["tier"] == 3
    text = render(list(rows.values()), "2026-12")
    assert "| wa-wslws | conditional |" in text
    assert text.count("| 2 |") >= 1 and text.count("| 1 |") >= 1 and text.count("| 3 |") >= 1


def test_first_event_ignores_an_earlier_runs_late_event(conn: Any) -> None:
    bill_id = _bill(conn)
    # The earlier run's event is written after the later run's fetch: a time-only lookup would
    # pick it. The event must come from the fetcher's run or a later one.
    early = _run(conn, "wa-wslws", BASE)
    _event(conn, bill_id, BASE + timedelta(hours=1, minutes=20), early, "early")
    at = BASE + timedelta(hours=1)
    fetching = _run(conn, "wa-wslws", at)
    _raw(conn, fetching, "wa-wslws", at + timedelta(seconds=10))
    _event(conn, bill_id, at + timedelta(seconds=40), fetching, "fetching")
    row = summary("wa-wslws", [_line("wa-wslws", at)], conn)
    assert row["event_med"] == 30  # from the fetch at +10 to the right event at +40


def test_a_large_file_with_no_validator_is_tier_2_at_best() -> None:
    at = BASE
    change = Change(at, "nd-legis", "https://example.gov", at - timedelta(seconds=10))
    change.fetched = at + timedelta(seconds=40)
    assert tier("nd-legis", [change]) == 2  # otherwise tier 1: 10 s source, 40 s poll
    row = summary("nd-legis", [_line("nd-legis", at, source_time=at)], None)
    assert row["min_every"] == 300
    text = render([row], "2026-12")
    assert "| 300 s |" in text


def test_report_cli_writes_the_markdown(
    conn: Any, scratch_db: str, tmp_path: Path, monkeypatch: Any
) -> None:
    lines = seeded(conn)
    log = tmp_path / "probe.jsonl"
    log.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    out = tmp_path / "report.md"
    monkeypatch.setenv("KESTREL_DB_NAME", scratch_db)
    assert main(["--log", str(log), "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "# Source lag probe, 2026-12" in text
    assert "| us-house-floor | conditional |" in text
