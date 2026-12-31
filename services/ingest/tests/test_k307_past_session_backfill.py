"""K-307 (decision 0380): a past session's Open States scrape, written as a silent backfill.

The fixtures are Michigan rows in `os` as openstates-core writes them (`fixtures/k307/`): SB 1
of 2023-2024, a session that has ended, with two Senate roll calls whose casts are names run
together (decision 0376), and HB 4001 of 2025-2026, the current session. The module walks the
production order: the K-03 history and the state's silent baseline (decision 0043), then the
fixed scraper's rescrape of 2023-2024 together with a scheduled scrape's change to HB 4001,
then `live run --session 2023-2024 --backfill`, then the next scheduled live run.
No test runs the scraper or calls a live source (rule 14).
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.live import (
    BACKFILLED,
    NotPastSession,
    changed_since,
    check_past_session,
    is_baseline,
    live_state,
    main,
    past_os_session,
    past_session_state,
)
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k307_test"
ROOT = Path(__file__).parents[3]
FIXTURES = Path(__file__).parent / "fixtures"
MI = JURISDICTIONS["mi"]
TODAY = date(2026, 11, 30)
PAST = "2023-2024"
PAST_OS = "6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023"
SB_1 = "ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1"
SB_2 = "ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a2"
HB_4001 = "ocd-bill/8e4d2b21-3c5f-4a6b-8d7e-2025000000b1"
# Roll call 640: other counts once corrected. Roll call 641: the same counts.
OLD_640, NEW_640 = (
    "ocd-vote/d1000000-0000-4000-8000-0000000000a1",
    "ocd-vote/d2000000-0000-4000-8000-0000000000a2",
)
OLD_641, NEW_641 = (
    "ocd-vote/d1000000-0000-4000-8000-0000000000b1",
    "ocd-vote/d2000000-0000-4000-8000-0000000000b2",
)
ENROLLED = (
    "https://www.legislature.mi.gov/documents/2023-2024/billenrolled/Senate/pdf/2023-SNB-0001.pdf"
)
INTRODUCED = (
    "https://www.legislature.mi.gov/documents/2023-2024/billintroduced/Senate/pdf/2023-SIB-0001.pdf"
)


def connect(user: str, database: str = SCRATCH) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def execute(sql: str, *params: Any) -> list[tuple[Any, ...]]:
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
        conn.commit()
        return rows
    finally:
        conn.close()


def run_sql(path: Path) -> None:
    conn = connect("kestrel")
    try:
        conn.cursor().execute(path.read_text())
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def db() -> Iterator[None]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    run_sql(FIXTURES / "openstates" / "os_tables.sql")
    run_sql(FIXTURES / "k307" / "os_rows.sql")
    yield
    scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def scrape_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("scrape") / "mi"
    path.mkdir()
    (path / "jurisdiction_mi.json").write_text('{"name": "Michigan"}')
    (path / "bill_sb1.json").write_text('{"identifier": "SB 1"}')
    return path


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


def pair() -> tuple[Any, Any]:
    # Production reads os and writes core as kestrel_normalizer (the scraper grants it select).
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    source.autocommit = True
    return source, target


def run_live(store: LocalRawStore, scrape_dir: Path) -> dict[str, Any]:
    source, target = pair()
    try:
        return live_state(source, target, MI, store, scrape_dir)
    finally:
        source.close()
        target.close()


def run_past(store: LocalRawStore, scrape_dir: Path) -> dict[str, Any]:
    source, target = pair()
    try:
        return past_session_state(source, target, MI, store, scrape_dir, PAST, today=TODAY)
    finally:
        source.close()
        target.close()


def events_of(run_id: int) -> list[str]:
    return sorted(
        r[0] for r in execute("select type from core.bill_events where run_id = %s", run_id)
    )


def cursor_value() -> dict[str, Any]:
    conn = connect("kestrel_normalizer")
    try:
        return dict(load_cursor(conn, "openstates", MI.id).value)
    finally:
        conn.close()


def vote_row(key: str) -> tuple[Any, ...] | None:
    rows = execute(
        "select id, removed_at, reported_counts from core.votes where source_key = %s", key
    )
    return rows[0] if rows else None


def casts_of(vote_id: Any) -> list[tuple[str, str]]:
    return [
        (r[0], r[1])
        for r in execute(
            "select name_raw, position from core.vote_casts where vote_id = %s order by name_raw",
            vote_id,
        )
    ]


def jobs_for(url: str) -> list[int]:
    return [
        r[0]
        for r in execute(
            "select j.priority from ingest.jobs j join core.bill_versions v"
            " on j.payload ->> 'version_id' = v.id::text where j.kind = 'fetch_text'"
            " and v.url = %s",
            url,
        )
    ]


def snapshot() -> dict[str, list[tuple[Any, ...]]]:
    """Everything a past-session run may write, to compare one run with the next."""
    return {
        "bills": execute("select id, changed_at, content_hash from core.bills order by id"),
        "votes": execute(
            "select id, source_key, removed_at, reported_counts from core.votes order by id"
        ),
        "casts": execute(
            "select vote_id, name_raw, position, person_id from core.vote_casts"
            " order by vote_id, name_raw"
        ),
        "versions": execute("select id, url, removed_at from core.bill_versions order by id"),
        "actions": execute("select id, removed_at from core.bill_actions order by id"),
        "jobs": execute("select id from ingest.jobs order by id"),
        "events": execute("select event_id from core.bill_events order by event_id"),
    }


@pytest.fixture(scope="module")
def baseline(db: None, store: LocalRawStore, scrape_dir: Path) -> dict[str, Any]:
    """Production's state before the fix: K-03 loaded Michigan's history (a finished backfill
    run), then the first live run was a silent baseline that stored SB 1 with the roll calls
    run together and set the cursor (decision 0043)."""
    execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version, status)"
        " values ('openstates', %s, 'backfill', 'test', 'succeeded')",
        MI.id,
    )
    run = run_live(store, scrape_dir)
    assert run["baseline"] == 1 and run["status"] == "succeeded", run
    assert events_of(run["run_id"]) == []
    assert cursor_value().get("updated_at")
    return run


@pytest.fixture(scope="module")
def past(baseline: dict[str, Any], store: LocalRawStore, scrape_dir: Path) -> dict[str, Any]:
    """The fixed scraper rescrapes 2023-2024 (`scheduled-run.sh mi --session 2023-2024`), and a
    scheduled scrape of the current session has also changed HB 4001; then the backfill run."""
    before = {
        "640": vote_row(OLD_640),
        "641": vote_row(OLD_641),
        "introduced_jobs": len(jobs_for(INTRODUCED)),
        "deliveries": execute(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
        )[0][0],
        "hb_4001_actions": hb_4001_actions(),
    }
    run_sql(FIXTURES / "k307" / "rescrape.sql")
    run_sql(FIXTURES / "k307" / "current_change.sql")
    run = run_past(store, scrape_dir)
    return {"run": run, "before": before}


def hb_4001_actions() -> int:
    ((n,),) = execute(
        "select count(*) from core.bill_actions a join core.bill_source_ids s"
        " on s.bill_id = a.bill_id where s.source = 'openstates' and s.source_key = %s",
        HB_4001,
    )
    return int(n)


def test_the_backfill_writes_bills_votes_and_casts_and_no_events(past: dict[str, Any]) -> None:
    run = past["run"]
    assert run["status"] == "succeeded", run
    ((kind, status, counts),) = execute(
        "select kind, status, counts from ingest.runs where id = %s", run["run_id"]
    )
    assert (kind, status) == ("backfill", "succeeded")
    assert counts["past_session"] == 1
    # Every bill of the session; SB 2 is new, SB 1 changed (its roll calls and a version).
    assert (run["os_bills"], run["bills"], run["inserted"], run["updated"]) == (2, 2, 1, 1)
    sb_2 = execute(
        "select b.identifier from core.bills b join core.bill_source_ids s on s.bill_id = b.id"
        " where s.source = 'openstates' and s.source_key = %s",
        SB_2,
    )
    assert sb_2 == [("SB 2",)]
    new = vote_row(NEW_640)
    assert new is not None and len(casts_of(new[0])) == 5
    # Rule 5: no events, so no deliveries.
    assert events_of(run["run_id"]) == []
    assert execute(
        "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
    ) == [(past["before"]["deliveries"],)]
    assert past["before"]["deliveries"] == 0
    # The raw payload was stored first (rule 3), and the run's rows point at it.
    ((raw_id,),) = execute("select id from ingest.raw_objects where run_id = %s", run["run_id"])
    assert execute("select raw_object_id from core.votes where source_key = %s", NEW_640) == [
        (raw_id,)
    ]
    # The current session is not this run's: HB 4001's new action waits for the live run.
    assert hb_4001_actions() == past["before"]["hb_4001_actions"]


def test_a_corrected_roll_call_with_other_counts_replaces_the_stored_one(
    past: dict[str, Any],
) -> None:
    old_id = past["before"]["640"][0]
    old = vote_row(OLD_640)
    assert old is not None and old[0] == old_id and old[1] is not None  # removed_at set
    new = vote_row(NEW_640)
    assert new is not None and new[0] != old_id and new[1] is None
    assert new[2] == {"yes": 4, "no": 1}
    assert casts_of(new[0]) == [
        ("Albert", "aye"),
        ("Bellino", "nay"),
        ("Geiss", "aye"),
        ("McMorrow", "aye"),
        ("Moss", "aye"),
    ]


def test_a_corrected_roll_call_with_the_same_counts_is_updated_in_place(
    past: dict[str, Any],
) -> None:
    old_id = past["before"]["641"][0]
    assert vote_row(OLD_641) is None  # the stored row took the new key
    new = vote_row(NEW_641)
    assert new is not None and new[0] == old_id and new[1] is None
    assert casts_of(old_id) == [
        ("Albert", "aye"),
        ("Bellino", "nay"),
        ("Bumstead", "aye"),
        ("Daley", "aye"),
    ]


def test_past_session_versions_queue_text_only_for_new_documents(past: dict[str, Any]) -> None:
    """A version the past session gains has no text, so it gets one text job, behind live work
    (decision 0312); a stored one gets none again; neither is announced."""
    assert jobs_for(INTRODUCED) and len(jobs_for(INTRODUCED)) == past["before"]["introduced_jobs"]
    priorities = jobs_for(ENROLLED)
    assert len(priorities) == 1 and 6 <= priorities[0] <= 8, priorities
    assert "version.added" not in events_of(past["run"]["run_id"])


def test_the_next_live_run_does_not_reread_the_past_session(
    past: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """The leak case. The rescrape moved `updated_at` on the past session's rows past the
    cursor. The backfill recorded their watermark, so the scheduled live run reads only the
    current session's change, and announces it."""
    cursor = cursor_value()
    assert cursor[BACKFILLED].keys() == {PAST_OS}
    conn = connect("kestrel_normalizer")
    try:
        bills, _, _ = changed_since(conn, MI, Cursor(cursor))
        assert bills == {HB_4001}
        # Without the watermark the live run would read the past session as news.
        bare = {k: v for k, v in cursor.items() if k != BACKFILLED}
        bills, _, _ = changed_since(conn, MI, Cursor(bare))
        assert bills == {SB_1, SB_2, HB_4001}
    finally:
        conn.close()
    run = run_live(store, scrape_dir)
    assert run["status"] == "succeeded" and "baseline" not in run, run
    assert (run["os_changed_bills"], run["bills"], run["updated"]) == (1, 1, 1)
    # The committee report is a new action and moves HB 4001's stage: both are news.
    assert events_of(run["run_id"]) == ["action.added", "stage.changed"]
    ((key,),) = execute(
        "select distinct s.source_key from core.bill_events e join core.bill_source_ids s"
        " on s.bill_id = e.bill_id and s.source = 'openstates' where e.run_id = %s",
        run["run_id"],
    )
    assert key == HB_4001
    # The cursor is past the watermark now, so the watermark is gone.
    assert BACKFILLED not in cursor_value()
    assert run_live(store, scrape_dir)["os_changed_bills"] == 0


def test_the_same_backfill_twice_writes_nothing(
    past: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    before = snapshot()
    cursor = cursor_value()
    again = run_past(store, scrape_dir)
    assert again["status"] == "succeeded", again
    assert (again["bills"], again["unchanged"]) == (2, 2)
    assert again.get("inserted", 0) == again.get("updated", 0) == 0
    assert events_of(again["run_id"]) == []
    assert snapshot() == before
    # The rows are behind the live cursor already: nothing to record.
    assert cursor_value() == cursor


def test_only_a_session_that_has_ended_is_written_as_a_backfill(baseline: dict[str, Any]) -> None:
    conn = connect("kestrel_normalizer")
    conn.autocommit = True
    try:
        assert past_os_session(conn, MI, PAST, TODAY) == PAST_OS
        with pytest.raises(NotPastSession, match="ends 2026-12-31"):
            past_os_session(conn, MI, "2025-2026", TODAY)
        with pytest.raises(NotPastSession, match="no session"):
            past_os_session(conn, MI, "1999-2000", TODAY)
        # On its last day a session is not past yet.
        with pytest.raises(NotPastSession):
            past_os_session(conn, MI, PAST, date(2024, 12, 31))
    finally:
        conn.close()


def test_a_session_only_the_dump_loaded_is_checked_against_core(
    baseline: dict[str, Any],
) -> None:
    """K-310: a past session whose history came from the K-03 dump is not in os until the
    scrape imports it, so check-session reads its end date from core.sessions."""
    execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2021-2022', '2021-2022', 'biennium', true,"
        " '2021-01-13', '2022-12-28'), (%s, '2027-2028', '2027-2028', 'biennium', true,"
        " '2027-01-13', '2028-12-31'), (%s, '2019-2020', '2019-2020', 'biennium', true,"
        " null, null) on conflict do nothing",
        MI.id,
        MI.id,
        MI.id,
    )
    source, target = pair()
    try:
        # In os: os decides, as before.
        check_past_session(source, target, MI, PAST, TODAY)
        with pytest.raises(NotPastSession, match="ends 2026-12-31"):
            check_past_session(source, target, MI, "2025-2026", TODAY)
        # Only in core.sessions: its end date decides.
        assert past_os_session_missing(source, "2021-2022")
        check_past_session(source, target, MI, "2021-2022", TODAY)
        with pytest.raises(NotPastSession, match="ends 2028-12-31"):
            check_past_session(source, target, MI, "2027-2028", TODAY)
        with pytest.raises(NotPastSession, match="no end date"):
            check_past_session(source, target, MI, "2019-2020", TODAY)
        with pytest.raises(NotPastSession, match="no session .* in os or core.sessions"):
            check_past_session(source, target, MI, "1999-2000", TODAY)
    finally:
        source.close()
        target.close()


def past_os_session_missing(source: Any, identifier: str) -> bool:
    with pytest.raises(NotPastSession, match="no session"):
        past_os_session(source, MI, identifier, TODAY)
    return True


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--state", "mi", "--scrape-dir", "/x", "--session", PAST],
        ["run", "--state", "mi", "--scrape-dir", "/x", "--backfill"],
        ["due", "--state", "mi", "--session", PAST, "--backfill"],
        ["check-session", "--state", "mi"],
    ],
)
def test_session_and_backfill_go_together(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_:
        main(argv)
    assert exit_.value.code == 2


def test_a_past_session_run_is_not_the_dump_history(baseline: dict[str, Any]) -> None:
    """is_baseline looks for the K-03 history; a past-session run is not it, so a state with no
    live cursor does not turn its first live run silent because of one."""
    j = JURISDICTIONS["oh"]
    conn = connect("kestrel_normalizer")
    try:
        execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version, status,"
            " counts) values ('openstates', %s, 'backfill', 'test', 'succeeded',"
            " '{\"past_session\": 1}')",
            j.id,
        )
        assert not is_baseline(conn, j, Cursor())
        assert not is_baseline(conn, j, Cursor({BACKFILLED: {"x": "2026-11-30T00:00:00+00:00"}}))
    finally:
        conn.close()


# --- infra/openstates/scheduled-run.sh -----------------------------------------------------

SCRIPT = ROOT / "infra" / "openstates" / "scheduled-run.sh"
STUB = """#!/usr/bin/env bash
echo "$(basename "$0") $*" >> "$STUB_LOG"
case "$*" in
  *check-session*) exit "${STUB_CHECK:-0}" ;;
  *" run "*|*"live run"*) exit "${STUB_RUN:-0}" ;;
  *" due "*|*"live due"*) exit 3 ;;
esac
exit 0
"""


def shell(tmp: Path, *args: str, **env: str) -> tuple[int, list[str], str]:
    log = tmp / "log"
    log.write_text("")
    for name in ("worker", "scraper"):
        stub = tmp / name
        stub.write_text(STUB)
        stub.chmod(0o755)
    (tmp / "scrape").mkdir(exist_ok=True)
    done = subprocess.run(
        ["bash", str(SCRIPT), *args],
        env={
            "PATH": os.environ["PATH"],
            "KESTREL_ENV_FILE": "/nonexistent",
            "OPENSTATES_SCRAPE_DIR": str(tmp / "scrape"),
            "OPENSTATES_WORKER_RUN": str(tmp / "worker"),
            "OPENSTATES_SCRAPER_RUN": str(tmp / "scraper"),
            "STUB_LOG": str(log),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, log.read_text().splitlines(), done.stdout + done.stderr


def test_the_script_scrapes_the_named_session_and_writes_it_as_a_backfill(tmp_path: Path) -> None:
    rc, calls, out = shell(tmp_path, "ct", "--session", "2023", "bills", "votes")
    assert rc == 0, out
    assert calls == [
        "worker python -m kestrel_ingest.openstates.live check-session --state ct --session 2023",
        "scraper ct bills session=2023 votes session=2023",
        "worker python -m kestrel_ingest.openstates.live run --state ct --scrape-dir "
        f"{tmp_path}/scrape/_data/ct --session 2023 --backfill",
    ]
    assert not (tmp_path / "scrape" / ".past-session-ct").exists()
    # The scrapers default to bills.
    rc, calls, out = shell(tmp_path, "mi", "--session", PAST)
    assert rc == 0 and calls[1] == f"scraper mi bills session={PAST}", out


def test_the_script_refuses_a_session_that_has_not_ended_before_scraping(tmp_path: Path) -> None:
    rc, calls, _ = shell(tmp_path, "mi", "--session", "2025-2026", STUB_CHECK="2")
    assert rc == 2 and len(calls) == 1 and "check-session" in calls[0]


def test_a_failed_backfill_holds_the_state_scheduled_runs(tmp_path: Path) -> None:
    """Between the scrape and the saved watermark, a scheduled live run would read the past
    session as news, so the state's scheduled runs wait until the backfill gets through."""
    rc, _, _ = shell(tmp_path, "mi", "--session", PAST, STUB_RUN="1")
    assert rc == 1
    assert (tmp_path / "scrape" / ".past-session-mi").read_text().strip() == PAST
    rc, calls, out = shell(tmp_path, "mi", "bills")
    assert rc == 0 and calls == [] and "held" in out, out
    # Repeating the backfill clears it; a partial run (4) has saved its watermark too.
    rc, _, _ = shell(tmp_path, "mi", "--session", PAST, STUB_RUN="4")
    assert rc == 4 and not (tmp_path / "scrape" / ".past-session-mi").exists()
    rc, calls, _ = shell(tmp_path, "mi", "bills")
    assert rc == 0 and calls == ["worker python -m kestrel_ingest.openstates.live due --state mi"]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_command_is_documented_and_not_scheduled() -> None:
    readme = (ROOT / "infra" / "openstates" / "README.md").read_text()
    assert "--session" in readme and "0380" in readme
    crontab = (ROOT / "infra" / "cron" / "crontab").read_text()
    assert "--session" not in crontab
    assert "--session" not in (ROOT / "infra" / "openstates" / "scheduled-all.sh").read_text()


def test_fixture_rows_are_sql_as_open_states_writes_them() -> None:
    # Rule 14: the os rows are recorded once, as SQL over the os tables' own columns.
    for name in ("os_rows.sql", "rescrape.sql", "current_change.sql"):
        text = (FIXTURES / "k307" / name).read_text()
        assert "insert into os." in text or "update os." in text
