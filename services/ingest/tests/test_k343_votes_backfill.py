"""K-343: the Congress roll call backfill of a past session (decision 0415).

`python -m kestrel_ingest.congress.live votes-backfill <congress> <session>` loads every House
roll call of the session's year and every Senate vote on its menu as a backfill run (rule 5),
through the live runner's own `_VoteRun` methods, and never reads or writes the live cursor.

The stubs serve the recorded K-07 fixtures (tests/fixtures/k07, 119th Congress, second
session); "today" is in the 120th Congress, so the 119th's second session is a past session.
No test calls a live source (rule 14)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.congress import live as congress_live
from kestrel_ingest.congress.live import VOTES_ADAPTER, run_votes_backfill
from kestrel_ingest.congress.votes import house_url
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from test_k07_live_db import (
    DB,
    HOST,
    K07,
    US,
    Fixtures,
    admin_sql,
    count,
    rows,
    seed_bills,
    seed_people,
    senate_lis,
)

from scripts.testing import scratch_db as scratch_dbs

LATER = date(2027, 2, 1)  # the 120th Congress, first session
# The House Clerk's recorded roll calls, served at consecutive numbers from 1 as a past year's
# file list is; the number after the last answers with the Clerk's not-posted page.
HOUSE_ROLLS = (1, 300, 326, 327)
SENATE_VOTES = (267, 268, 269, 270, 271, 272)
LIVE_CURSOR = {
    "house": {"year": 2027, "last": 12},
    "senate": {"congress": 120, "session": 1, "last": 9},
    "retry": {"house/2027/13": {"source": "house-clerk", "url": "u", "attempts": 1}},
    "menus": {},
}


@pytest.fixture
def db() -> Iterator[tuple[Any, str]]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c, name
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def house_clerk_2026() -> Fixtures:
    routes = {
        house_url(2026, i): (K07 / "house" / f"roll{n:03d}.xml").read_bytes()
        for i, n in enumerate(HOUSE_ROLLS, start=1)
    }
    return Fixtures(routes, missing=(200, (K07 / "house" / "not-posted.xml").read_bytes()))


def deliveries(name: str) -> int:
    """app.deliveries, read as the superuser (the normalizer has no grant on app)."""
    c = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        cur.execute(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
        )
        return int(cur.fetchone()[0])
    finally:
        c.close()


def cursor_value(conn: Any) -> Any:
    found = rows(conn, "select cursor from ingest.cursors where adapter = %s", VOTES_ADAPTER)
    return found[0][0] if found else None


def no_sleep(_: float) -> None:
    return None


def test_a_past_session_loads_silently_and_leaves_the_live_cursor(
    db: tuple[Any, str], store: LocalRawStore, tmp_path: Path
) -> None:
    conn, name = db
    seed_people(conn, tmp_path)
    seed_bills(conn, store, "BILLSTATUS-119hr4464.xml", "BILLSTATUS-119hr2347.xml")
    save_cursor(conn, VOTES_ADAPTER, US, Cursor(LIVE_CURSOR))
    conn.commit()
    house, senate = house_clerk_2026(), senate_lis(*SENATE_VOTES)

    result = run_votes_backfill(
        conn, house, senate, store, congress=119, session=2, today=LATER, sleep=no_sleep
    )

    # Every posted House roll call of 2026, from 1 to the first not posted, and every vote
    # on the session's Senate menu.
    assert house.calls == [house_url(2026, n) for n in range(1, len(HOUSE_ROLLS) + 2)]
    assert len(senate.calls) == 1 + len(SENATE_VOTES)
    assert rows(conn, "select kind, adapter from ingest.runs where id = %s", result.run_id) == [
        ("backfill", VOTES_ADAPTER)
    ]
    keys = [k for (k,) in rows(conn, "select source_key from core.votes order by source_key")]
    assert keys == [
        "us-house-119-2-1",
        "us-house-119-2-300",
        "us-house-119-2-326",
        "us-house-119-2-327",
        "us-senate-119-2-267",
        "us-senate-119-2-268",
        "us-senate-119-2-269",
        "us-senate-119-2-270",
        "us-senate-119-2-271",
        "us-senate-119-2-272",
    ]
    # Votes on bills attach to them; a vote whose bill is not stored waits for no later run
    # (the backfill keeps no retry list): it is stored on no bill, and the run says so.
    assert count(conn, "select count(*) from core.votes where bill_id is not null") == 4
    # Rolls 300 and 326 (served at numbers 2 and 3) and Senate vote 269 are on bills not stored.
    assert sorted(e["ref"] for e in result.errors) == [
        "house/2026/2",
        "house/2026/3",
        "senate/119/2/269",
    ]
    assert result.status == "partial"
    # Rule 5: no events, no deliveries. Rule 3: every vote has its raw payload.
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert deliveries(name) == 0
    assert count(conn, "select count(*) from core.votes where raw_object_id is null") == 0
    # The live runner's cursor is untouched.
    assert cursor_value(conn) == LIVE_CURSOR

    before = {
        t: count(conn, f"select count(*) from {t}")
        for t in ("core.votes", "core.vote_casts", "core.bill_events")
    }
    again = run_votes_backfill(
        conn,
        house_clerk_2026(),
        senate_lis(*SENATE_VOTES),
        store,
        congress=119,
        session=2,
        today=LATER,
        sleep=no_sleep,
    )
    assert again.counts["votes_written"] == 0
    assert again.counts["votes_on_no_bill"] == 0
    after = {t: count(conn, f"select count(*) from {t}") for t in before}
    assert after == before
    assert deliveries(name) == 0
    assert cursor_value(conn) == LIVE_CURSOR


@pytest.mark.parametrize(
    ("congress", "session"),
    [(120, 1), (120, 2), (121, 1), (119, 3), (119, 0), (118, 2)],
)
def test_the_current_a_future_or_an_unknown_session_is_refused(
    db: tuple[Any, str], store: LocalRawStore, congress: int, session: int
) -> None:
    conn, _ = db
    house, senate = Fixtures({}), Fixtures({})
    with pytest.raises(ValueError):
        run_votes_backfill(
            conn,
            house,
            senate,
            store,
            congress=congress,
            session=session,
            today=LATER,
            sleep=no_sleep,
        )
    assert house.calls == senate.calls == []
    assert count(conn, "select count(*) from ingest.runs where adapter = %s", VOTES_ADAPTER) == 0


def test_a_congress_before_the_119th_needs_its_session_row(
    db: tuple[Any, str], store: LocalRawStore
) -> None:
    from kestrel_ingest.backfill.seed import ensure_congress

    conn, _ = db
    ensure_congress(conn, 118)
    conn.commit()
    result = run_votes_backfill(
        conn,
        Fixtures({}, missing=(404, b"")),
        Fixtures({}),
        store,
        congress=118,
        session=2,
        today=LATER,
        sleep=no_sleep,
    )
    assert rows(conn, "select kind from ingest.runs where id = %s", result.run_id) == [
        ("backfill",)
    ]


def test_the_command_refuses_the_current_session(monkeypatch: pytest.MonkeyPatch) -> None:
    today = congress_live.eastern_today()
    current = congress_live.congress_session(today)
    monkeypatch.setattr(congress_live, "connect", lambda _url: pytest.fail("no database"))
    assert congress_live.main(["votes-backfill", *map(str, current)]) != 0
    assert congress_live.main(["votes-backfill", "119"]) != 0
    assert congress_live.main(["votes-backfill", "x", "1"]) != 0


# --- infra/worker/job.sh congress-votes-backfill-start ----------------------------------------

JOB = Path(__file__).resolve().parents[3] / "infra" / "worker" / "job.sh"


def test_the_job_starts_the_2025_load_detached_under_its_own_lock(tmp_path: Path) -> None:
    """job.sh, copied into a tree whose run.sh only records its arguments, starts
    `congress.live votes-backfill 119 1` under the backfill lock and logs to votes-backfill.log;
    a second start while the lock is held does not start another."""
    if shutil.which("flock") is None or shutil.which("setsid") is None:
        pytest.skip("flock and setsid are needed")
    worker = tmp_path / "root" / "infra" / "worker"
    worker.mkdir(parents=True)
    shutil.copy(JOB, worker / "job.sh")
    seen = tmp_path / "args"
    (worker / "run.sh").write_text(f'#!/bin/sh\necho "$@" > {seen}\nsleep 6\n')
    (worker / "run.sh").chmod(0o755)
    logs, lock = tmp_path / "logs", tmp_path / "votes-backfill.lock"
    env = {**os.environ, "KESTREL_LOG_DIR": str(logs), "VOTES_BACKFILL_LOCK": str(lock)}

    def start() -> str:
        out = subprocess.run(
            ["bash", str(worker / "job.sh"), "congress-votes-backfill-start"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert out.returncode == 0, out.stderr
        return out.stdout

    first = start()
    assert "started" in first and "did not start" not in first
    for _ in range(50):
        if seen.exists():
            break
        time.sleep(0.1)
    assert seen.read_text().split() == [
        "python",
        "-m",
        "kestrel_ingest.congress.live",
        "votes-backfill",
        "119",
        "1",
    ]
    assert (logs / "votes-backfill.log").exists()
    assert "did not start" in start()
