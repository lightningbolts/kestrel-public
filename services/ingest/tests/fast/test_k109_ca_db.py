"""K-109 California daily adapter against a scratch database (decision 0160).

The zips were recorded once from downloads.leginfo.legislature.ca.gov and cut to a few bills
(tests/fixtures/ca_leginfo). Each is served at its recorded URL with its recorded ETag and
Last-Modified, so a conditional GET answers 304 as the host does. No test calls the host
(rule 14).

The "before" full dump is made here from the recorded one: every row dated after September 9,
2026 is taken out, and SB 16 loses its chapter, as both bills stood before the governor acted.
The recorded Thursday and Friday incrementals (November 12 and 13) then resend AB 1039's veto
and SB 16's signing, and the recorded full dump of November 26 carries SB 16's chaptered
version, which the Friday zip left out.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ca_leginfo import live
from kestrel_ingest.adapters.ca_leginfo.parse import SOURCE
from kestrel_ingest.adapters.ca_leginfo.pubinfo import Row, read_zip
from kestrel_ingest.adapters.ca_leginfo.record import write_zip
from kestrel_ingest.fast.registry import FAST_ADAPTERS
from kestrel_ingest.identity import CA
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.precedence import PRIMARY_SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ca_leginfo"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())["files"]
CUTOFF = "2026-09-10"
BEFORE_DUMP = f"{live.HOST}/pubinfo_daily_Tue.zip"
BEFORE_STAMP = "Wed, 11 Nov 2026 05:23:00 GMT"
NOV11 = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)  # noon Pacific
NOV25 = datetime(2026, 11, 25, 20, 0, tzinfo=UTC)
NOV27 = datetime(2026, 11, 27, 20, 0, tzinfo=UTC)
ZIP = "application/zip"


# --- fixtures ------------------------------------------------------------------------------------


def recorded(name: str) -> Recorded:
    m = MANIFEST[name]
    body = (FIXTURES / name).read_bytes()
    return Recorded(body, ZIP, etag=m["etag"], last_modified=m["last_modified"])


def before_dump() -> bytes:
    """The recorded full dump as it stood on September 9, 2026."""
    tables = read_zip((FIXTURES / "pubinfo_daily_Thu.zip").read_bytes())
    dated = {
        "BILL_HISTORY_TBL": "action_date",
        "BILL_VERSION_TBL": "bill_version_action_date",
        "BILL_SUMMARY_VOTE_TBL": "vote_date_time",
        "BILL_DETAIL_VOTE_TBL": "vote_date_time",
        "COMMITTEE_HEARING_TBL": "hearing_date",
    }
    for table, column in dated.items():
        tables[table] = [r for r in tables[table] if (r[column] or "") < CUTOFF]
    kept = {r["bill_version_id"] for r in tables["BILL_VERSION_TBL"]}
    tables["BILL_VERSION_AUTHORS_TBL"] = [
        r for r in tables["BILL_VERSION_AUTHORS_TBL"] if r["bill_version_id"] in kept
    ]
    for row in tables["BILL_TBL"]:
        _rewind(row, kept)
    return write_zip(tables)


def _rewind(row: Row, versions: set[str | None]) -> None:
    if row["latest_bill_version_id"] not in versions:
        prefix = str(row["latest_bill_version_id"])[:-5]
        # Version numbers count down: 99 is the introduced text, 90 the chaptered one.
        row["latest_bill_version_id"] = min(v for v in versions if v and v.startswith(prefix))
    if row["bill_id"] == "202520260SB16":  # chaptered September 18
        for column in ("chapter_year", "chapter_type", "chapter_session_num", "chapter_num"):
            row[column] = None


def routes(*, full: tuple[str, Recorded] | None = None) -> dict[str, Recorded]:
    out = {live.incremental_url(day): recorded(f"pubinfo_{day}.zip") for day in live.DAYS}
    if full is not None:
        out[full[0]] = full[1]
    return out


def before() -> tuple[str, Recorded]:
    return BEFORE_DUMP, Recorded(before_dump(), ZIP, etag='"before"', last_modified=BEFORE_STAMP)


def after() -> tuple[str, Recorded]:
    return f"{live.HOST}/pubinfo_daily_Thu.zip", recorded("pubinfo_daily_Thu.zip")


def run(conn: Any, store: LocalRawStore, client: Any, now: datetime) -> RunResult:
    result = live.run_live(conn, client, store, now=now)
    assert result is not None
    return result


def cursor(conn: Any) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute("select cursor from ingest.cursors where adapter = %s", (SOURCE,))
    value = cur.fetchone()[0]
    conn.commit()
    return value if isinstance(value, dict) else json.loads(value)


def set_cursor(conn: Any, value: dict[str, Any]) -> None:
    live._save_cursor(conn, value)
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> RunResult:
    return run(conn, store, ReplayHttp(routes(full=before())), NOV11)


# --- the checks ----------------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert_silent_backfill(conn, result)
    assert result.counts["bills_loaded"] == 11
    assert result.counts["skipped"] == 1  # the GRP row is not a bill
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", CA) == 10
    sessions = "select count(*) from core.sessions where jurisdiction_id = %s"
    assert count(conn, sessions, CA) == 2  # the regular session and Special Session 1
    # The dump went to raw storage before it was read (rule 3); no incremental was fetched.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 1
    assert (
        count(
            conn,
            "select count(*) from core.bill_events e join core.bills b on"
            " b.id = e.bill_id where b.jurisdiction_id = %s",
            CA,
        )
        == 0
    )
    state = cursor(conn)
    assert state["pending"] == {} and "backfill" not in state
    assert state["loaded_through"] == "2026-11-11T05:23:00+00:00"


def test_the_incrementals_record_the_governors_actions(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    client = ReplayHttp(routes(full=before()))
    result = run(conn, store, client, NOV25)
    assert_changes(conn, result, EXPECTED_LIVE)
    # Wednesday's and Saturday's files are older than the dump the rows were loaded from.
    assert (result.counts["zips_applied"], result.counts["zips_older"]) == (4, 2)
    # The full check was due, but the newest dump is the one already read (304).
    assert result.counts["full_not_modified"] == 1
    assert cursor(conn)["loaded_through"] == "2026-11-25T05:20:04+00:00"


EXPECTED_LIVE = [
    ("AB 1039", "action.added"),  # Vetoed by the Governor.
    ("AB 1039", "bill.vetoed"),
    ("AB 1039", "stage.changed"),
    ("SB 16", "action.added"),  # Approved by the Governor.
    ("SB 16", "action.added"),  # Chaptered by Secretary of State.
    ("SB 16", "bill.enacted"),
    ("SB 16", "stage.changed"),
]


def test_the_same_zips_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    client = ReplayHttp(routes(full=before()))
    run(conn, store, client, NOV25)
    # Every file answers 304 the second time.
    again = run(conn, store, client, NOV25)
    assert_idempotent(conn, again)
    assert again.counts["not_modified"] == 6 and again.counts["zips_applied"] == 0
    # With the validators lost, the same bytes are read and applied again: still nothing.
    state = cursor(conn)
    state.update(validators={}, loaded_through="2026-11-11T05:23:00+00:00")
    set_cursor(conn, state)
    third = run(conn, store, ReplayHttp(routes(full=before())), NOV25)
    assert_idempotent(conn, third)
    assert third.counts["zips_applied"] == 4 and third.counts["changed"] == 0


def test_the_weekly_dump_finds_what_the_incrementals_left_out(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run(conn, store, ReplayHttp(routes(full=before())), NOV25)
    result = run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    assert_changes(conn, result, EXPECTED_FULL)
    assert result.counts["full_check_differences"] == 1
    assert result.counts["full_check_absent"] == 0
    assert cursor(conn)["loaded_through"] == "2026-11-27T05:23:45+00:00"
    # The next week's check reads nothing new.
    again = run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    assert_idempotent(conn, again)


# SB 16's chaptered text: the Friday zip resent its bill row and history but not its versions.
EXPECTED_FULL = [("SB 16", "version.added")]


def test_a_stopped_backfill_resumes_from_its_pending_bills(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = commit_snapshot

    def flaky(c: Any, snap: Any, **kw: Any) -> Any:
        if snap.identifier == "SB 16":
            raise RuntimeError("the database went away")
        return real(c, snap, **kw)

    monkeypatch.setattr(live, "commit_snapshot", flaky)
    first = backfill(conn, store)
    assert first.status == "partial"
    assert [e["ref"] for e in first.errors] == ["202520260SB16"]
    state = cursor(conn)
    assert list(state["pending"]) == ["202520260SB16"] and state["backfill"] is True
    monkeypatch.setattr(live, "commit_snapshot", real)
    # The resumed run reads nothing from the host and is still a backfill.
    resumed = run(conn, store, ReplayHttp({}), NOV11)
    assert_silent_backfill(conn, resumed)
    assert resumed.counts["changed"] == 1
    assert cursor(conn)["pending"] == {} and "backfill" not in cursor(conn)


def test_california_is_registered_with_its_target() -> None:
    (entry,) = [a for a in FAST_ADAPTERS if a.source == SOURCE]
    assert entry.jurisdiction_id == CA and entry.primary and entry.in_session_only
    assert entry.module == "kestrel_ingest.adapters.ca_leginfo.live"
    assert PRIMARY_SOURCE[CA] == SOURCE
