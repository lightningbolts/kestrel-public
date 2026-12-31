"""K-352 Combined vote buckets match the casts they cover (decision 0423).

The counts below are production votes stored with `counts_match = false` (2026-12-01): South
Carolina, Colorado and Florida print one bucket for every member who did not vote aye or nay,
while the casts name the reason. Hawaii and Michigan are real mismatches and stay flagged.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.maintenance import main, recount_false_votes
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.commit import counts_match, write_vote
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import CastSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k352_test"
SC = JURISDICTIONS["sc"]


def casts(**by_position: int) -> tuple[CastSnap, ...]:
    return tuple(
        CastSnap(name_raw=f"{position} {i}", position=position)
        for position, n in by_position.items()
        for i in range(n)
    )


def vote(counts: dict[str, int], cast: tuple[CastSnap, ...], key: str = "k352") -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id="sc-lower",
        voted_on=date(2025, 3, 4),
        motion="Third reading",
        motion_kind="passage",
        threshold="majority_voting",
        result="pass",
        reported_counts=counts,
        casts=cast,
    )


# --- no database --------------------------------------------------------------------------------


def test_sc_other_covers_excused_and_not_voting() -> None:
    v = vote({"yes": 95, "no": 15, "other": 14}, casts(aye=95, nay=15, excused=10, not_voting=4))
    assert counts_match(v) is True


def test_co_other_covers_excused() -> None:
    v = vote({"yes": 36, "no": 26, "other": 3}, casts(aye=36, nay=26, excused=3))
    assert counts_match(v) is True


def test_fl_not_voting_alone_covers_excused() -> None:
    v = vote({"yes": 36, "no": 1, "not voting": 2}, casts(aye=36, nay=1, excused=1, not_voting=1))
    assert counts_match(v) is True


def test_hi_and_mi_mismatches_stay_flagged() -> None:
    hi = vote({"yes": 48, "no": 1, "not voting": 2}, casts(aye=1, nay=1, not_voting=2))
    assert counts_match(hi) is False
    mi = vote({"yes": 100, "no": 3, "not voting": 7}, casts(aye=100, nay=3))
    assert counts_match(mi) is False


def test_a_bucket_that_does_not_add_up_fails() -> None:
    v = vote({"yes": 95, "no": 15, "other": 14}, casts(aye=95, nay=15, excused=10, not_voting=3))
    assert counts_match(v) is False
    # Aye and nay still match exactly: a bucket never absorbs them.
    v = vote({"yes": 94, "no": 15, "other": 15}, casts(aye=95, nay=15, excused=10, not_voting=4))
    assert counts_match(v) is False


def test_a_label_printed_on_its_own_matches_exactly() -> None:
    # Excused beside not voting: not voting is no longer a bucket.
    split = {"yes": 36, "no": 1, "excused": 1, "not voting": 1}
    assert counts_match(vote(split, casts(aye=36, nay=1, excused=1, not_voting=1))) is True
    assert counts_match(vote(split, casts(aye=36, nay=1, excused=2))) is False
    # Other beside excused covers only what excused does not.
    split = {"yes": 95, "no": 15, "excused": 10, "other": 4}
    assert counts_match(vote(split, casts(aye=95, nay=15, excused=10, absent=4))) is True
    assert counts_match(vote(split, casts(aye=95, nay=15, excused=9, absent=5))) is False


def test_an_unknown_label_still_fails() -> None:
    v = vote({"yes": 3, "no": 1, "paired": 1}, casts(aye=3, nay=1, not_voting=1))
    assert counts_match(v) is False


# --- database ----------------------------------------------------------------------------------


def admin(sql: str, database: str = "postgres") -> list[tuple[Any, ...]]:
    conn = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        cur = conn.cursor()
        cur.execute(sql)
        return [tuple(r) for r in cur.fetchall()] if cur.description else []
    finally:
        conn.close()


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_jurisdiction(c, SC, {})
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def session(conn: Any) -> Any:
    rows = query(conn, "select id from core.sessions where jurisdiction_id = %s", SC.id)
    if rows:
        return rows[0][0]
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, '2025-2026', '2025-2026 Session', 'regular', true,"
        " '2025-01-14') returning id",
        SC.id,
    )
    return sid


def stored_false(conn: Any, key: str, counts: dict[str, int], cast: tuple[CastSnap, ...]) -> str:
    """A vote stored before K-352: its check failed."""
    run_id = start_run(conn, "openstates", SC.id, "backfill")
    snap = vote(counts, cast, key)
    vote_id = write_vote(conn.cursor(), snap, None, session(conn), {}, None, run_id)
    query(conn, "update core.votes set counts_match = false where id = %s", vote_id)
    return str(vote_id)


def matched(conn: Any, vote_id: str) -> Any:
    return query(conn, "select counts_match from core.votes where id = %s", vote_id)[0][0]


def test_recount_flips_unannounced_votes_and_lists_announced_ones(
    conn: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sc = {"yes": 95, "no": 15, "other": 14}
    sc_casts = casts(aye=95, nay=15, excused=10, not_voting=4)
    quiet = stored_false(conn, "ocd-vote/k352-quiet", sc, sc_casts)
    announced = stored_false(conn, "ocd-vote/k352-announced", sc, sc_casts)
    wrong = stored_false(
        conn,
        "ocd-vote/k352-wrong",
        {"yes": 48, "no": 1, "not voting": 2},
        casts(aye=1, nay=1, not_voting=2),
    )
    ((bill_id,),) = query(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'sc-lower', 'H', 9352, 'H 9352', 'A bill', 'introduced',"
        " '\\x00', now()) returning id",
        SC.id,
        session(conn),
    )
    query(
        conn,
        "insert into core.event_keys (bill_id, type, dedupe_key) values (%s, 'vote.recorded', %s)",
        bill_id,
        "ocd-vote/k352-announced",
    )
    events = admin("select count(*) from core.bill_events", SCRATCH)
    deliveries = admin(
        "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        SCRATCH,
    )

    dry = recount_false_votes(conn, dry_run=True)
    assert dict(dry.matched) == {"sc-lower": 1}
    assert dict(dry.held) == {"sc-lower": 1}
    assert matched(conn, quiet) is False

    # Another state's votes are left alone.
    assert recount_false_votes(conn, jurisdiction="co").matched.total() == 0
    assert matched(conn, quiet) is False

    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{SCRATCH}",
    )
    assert main(["recount-votes", "--jurisdiction", "SC"]) == 0
    out = capsys.readouterr().out
    assert "sc-lower: set counts_match true on 1; 1 add up but hold an alert" in out
    assert f"sc-lower {announced} ocd-vote/k352-announced" in out
    assert matched(conn, quiet) is True
    assert matched(conn, announced) is False
    assert matched(conn, wrong) is False
    assert admin("select count(*) from core.bill_events", SCRATCH) == events
    assert (
        admin(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
            SCRATCH,
        )
        == deliveries
    )

    # A second run changes nothing.
    again = recount_false_votes(conn)
    assert again.matched.total() == 0
    assert dict(again.held) == {"sc-lower": 1}
    assert matched(conn, announced) is False
