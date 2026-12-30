"""K-208 The congress-legislators import fills party on linked casts (decision 0296).

On production, House roll calls written while the import was loading the members linked every
cast by Bioguide id before the member's House role was stored, so the casts kept no party and
the vote page counted all 433 as independents. The roll calls are not written again, and only
the Open States people import refilled casts. These tests use the real K-92 entries for two
senators; they run as kestrel_normalizer in one transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill import sources
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_congress
from kestrel_ingest.congress.legislators import import_legislators

FIXTURES = Path(__file__).parent / "fixtures" / "k92"
BEFORE = FIXTURES / "appointees-2026-10-05.yaml"
CURRENT_URL, HISTORICAL_URL = sources.legislators_urls()
DAY = date(2026, 11, 25)


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def run_import(conn: Any, store: DirStore, url: str) -> Run:
    run = Run(conn, "congress-legislators", "backfill", commit_every=None)
    raws = [record_raw(conn, store, run.id, "congress-legislators", url, BEFORE.read_bytes())]
    import_legislators(conn, run, raws, today=DAY)
    run.finish()
    assert run.errors == []
    return run


def senate_vote(conn: Any) -> Any:
    """A Senate roll call whose two casts were linked by Bioguide id with no party, as the vote
    writer leaves them when the member's role is not stored yet."""
    session_id = ensure_congress(conn, 119)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, kind, code_version) values ('k208-test', 'live',"
        " 'test') returning id"
    )
    run_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, source_key, last_run_id) values (%s, 'us-upper',"
        " '2026-11-19', 'On Passage', 'passage', 'majority_voting', 'roll_call',"
        " 'us-senate-k208-test', %s) returning id",
        (session_id, run_id),
    )
    vote_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.vote_casts (vote_id, person_id, name_raw, position)"
        " select %s, id, family_name, 'aye' from core.people"
        " where bioguide_id in ('H001104', 'M001244')",
        (vote_id,),
    )
    assert cur.rowcount == 2
    # Clear the copies the K-225 trigger filled: these casts stand for rows stored before it
    # (decision 0306). The trigger fires on person_id only, so this sticks.
    cur.execute(
        "update core.vote_casts set party_at_vote = null, district_at_vote = null"
        " where vote_id = %s",
        (vote_id,),
    )
    return vote_id


def parties(conn: Any, vote_id: Any) -> list[str | None]:
    cur = conn.cursor()
    cur.execute(
        "select party_at_vote from core.vote_casts where vote_id = %s order by name_raw",
        (vote_id,),
    )
    return [r[0] for r in cur.fetchall()]


def test_a_rerun_with_no_role_change_fills_casts_left_with_no_party(
    conn: Any, tmp_path: Path
) -> None:
    store = DirStore(tmp_path)
    run_import(conn, store, CURRENT_URL)
    vote_id = senate_vote(conn)
    assert parties(conn, vote_id) == [None, None]
    again = run_import(conn, store, CURRENT_URL)
    assert again.counts["roles_replaced"] == 0
    assert again.counts["casts_filled"] == 2
    assert parties(conn, vote_id) == ["Republican", "Republican"]
    # Filled once: a further run writes nothing.
    assert run_import(conn, store, CURRENT_URL).counts["casts_filled"] == 0


def test_a_role_change_refreshes_the_persons_casts(conn: Any, tmp_path: Path) -> None:
    store = DirStore(tmp_path)
    # Read as historical, the appointed terms end; read as current, they stay open: a change.
    run_import(conn, store, HISTORICAL_URL)
    vote_id = senate_vote(conn)
    cur = conn.cursor()
    cur.execute("update core.vote_casts set party_at_vote = 'Stale' where vote_id = %s", (vote_id,))
    changed = run_import(conn, store, CURRENT_URL)
    assert changed.counts["roles_replaced"] == 2
    assert changed.counts["casts_filled"] == 2
    assert parties(conn, vote_id) == ["Republican", "Republican"]
