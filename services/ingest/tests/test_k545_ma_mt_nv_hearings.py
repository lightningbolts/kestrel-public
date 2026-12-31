"""K-545: Massachusetts, Montana and Nevada hearings reach core (decision 0595).

The three adapters parsed hearings before this task but none of their rows reached
`core.hearings`:

* Massachusetts parsed each hearing only to make its agenda bills hot; no snapshot or committer
  call ever carried it.
* Montana and Nevada put hearings on the bill snapshot, but a hearing's committee was named
  without a key, so the stored row had no committee. Their live cursors also had no way to read
  a past hearing again.

This file uses the fixtures recorded once for each adapter (rule 14): the Massachusetts bill
fixtures, the Montana API fixtures and the Nevada NELIS fixtures. Nothing here calls a live
source.

Checked here: each state stores its hearings with the correct chamber, committee, local time
zone and agenda bill; the same payload twice writes no new row and no event; and each
`hearings_backfill` run writes the past hearings as a backfill with zero events and zero
deliveries, resuming through its cursor.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast import kit
from fast import test_k121_ma_bills_db as ma
from fast import test_k135_nv_nelis_db as nv
from fast import test_k141_mt_legmt_db as mt
from fast.kit import ReplayHttp
from kestrel_ingest.adapters.ma_malegislature import hearings_backfill as ma_backfill
from kestrel_ingest.adapters.mt_legmt import hearings_backfill as mt_backfill
from kestrel_ingest.adapters.nv_nelis import hearings_backfill as nv_backfill
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

# Pytest registers these imported fixtures under their aliased names; the wrappers below give
# them the plain names the tests use without shadowing them with parameter names (ruff F811).
_FIXTURES = (_conn, _scratch_db, _store)


@pytest.fixture()
def conn(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def store(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return request.getfixturevalue("_scratch_db")


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


def rows_for(conn: Any, key: str) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select h.source_key, h.chamber_id, h.status, h.starts_at, h.location,"
        " c.name, h.committee_id is not null"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        key,
    )


def items(conn: Any, key: str) -> list[str]:
    return [
        str(r[0])
        for r in rows(
            conn,
            "select b.identifier from core.hearing_items i"
            " join core.hearings h on h.id = i.hearing_id"
            " left join core.bills b on b.id = i.bill_id"
            " where h.source_key = %s order by b.identifier",
            key,
        )
    ]


def clear_hearings(conn: Any) -> None:
    conn.cursor().execute("delete from core.hearing_items")
    conn.cursor().execute("delete from core.hearings")
    conn.commit()


def deliveries(database: str) -> int:
    """The normalizer role cannot read app.deliveries, so ask the local superuser."""
    c = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        cur.execute(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
        )
        return int(cur.fetchone()[0])
    finally:
        c.close()


# --- Massachusetts ------------------------------------------------------------------------------


def test_ma_live_stores_hearings_with_committee_and_agenda(conn: Any, store: LocalRawStore) -> None:
    ma.seed(conn)
    ma.backfill(conn, store)
    state = ma.state(conn)
    state.hearing_max, state.upcoming = 0, {}  # as if none had been seen yet
    ma.put_state(conn, state)
    result = ma.run(conn, store, ReplayHttp(ma.routes()))
    assert result.status == "succeeded", result.errors
    housing = rows_for(conn, "ma-malegislature-bills:hearing:5818")
    ((_key, chamber, status, starts_at, location, committee, linked),) = housing
    assert (chamber, status, location) == ("ma-joint", "scheduled", "Written Testimony Only")
    assert committee == "Joint Committee on Housing" and linked is True
    assert starts_at.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M") == (
        "2026-12-07 12:00"
    )
    assert items(conn, "ma-malegislature-bills:hearing:5818") == ["H 5668"]
    assert items(conn, "ma-malegislature-bills:hearing:5820") == ["H 5296"]
    # A live run tells each agenda bill about its new hearing once, as every adapter does.
    scheduled = [e for e in kit.run_events(conn, result.run_id) if e[1].startswith("hearing.")]
    assert scheduled == [("H 5296", "hearing.scheduled"), ("H 5668", "hearing.scheduled")]


def test_ma_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    ma.seed(conn)
    ma.backfill(conn, store)
    state = ma.state(conn)
    state.hearing_max, state.upcoming = 0, {}
    ma.put_state(conn, state)
    ma.run(conn, store, ReplayHttp(ma.routes()))
    before = kit.count(conn, "select count(*) from core.hearings")
    again = ma.run(conn, store, ReplayHttp(ma.routes()), ma.NOW + timedelta(minutes=2))
    kit.assert_idempotent(conn, again)
    assert kit.count(conn, "select count(*) from core.hearings") == before


def test_ma_hearings_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    ma.seed(conn)
    ma.backfill(conn, store)
    clear_hearings(conn)
    first = ma_backfill.run(conn, ReplayHttp(ma.routes()), store, limit=2)
    assert kit.run_kind(conn, first.run_id) == "backfill"
    assert first.counts["hearings"] == 2
    assert kit.count(conn, "select count(*) from core.hearings") == 1  # 5793 has no bill
    rest = ma_backfill.run(conn, ReplayHttp(ma.routes()), store)
    assert kit.run_kind(conn, rest.run_id) == "backfill"
    assert kit.count(conn, "select count(*) from core.hearings") == 2
    assert kit.run_events(conn, first.run_id) == []
    assert kit.run_events(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = kit.count(conn, "select count(*) from core.hearings")
    again = ma_backfill.run(conn, ReplayHttp(ma.routes()), store)
    kit.assert_idempotent(conn, again)
    assert kit.count(conn, "select count(*) from core.hearings") == before


# --- Montana ------------------------------------------------------------------------------------


def test_mt_live_stores_hearings_with_committee_and_agenda(conn: Any, store: LocalRawStore) -> None:
    mt.run(conn, store, mt.api(), mt.NOV27)
    (row,) = rows_for(conn, "mt-legmt/hearing/180")
    (_key, chamber, status, starts_at, location, committee, linked) = row
    assert (chamber, status, location) == ("mt-lower", "scheduled", "Room 172")
    assert committee == "Business and Labor" and linked is True
    assert starts_at.astimezone(ZoneInfo("America/Denver")).strftime("%Y-%m-%d %H:%M") == (
        "2025-01-16 08:00"
    )
    assert items(conn, "mt-legmt/hearing/180") == ["HB 135"]


def test_mt_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    mt.run(conn, store, mt.api(), mt.NOV27)
    before = kit.count(conn, "select count(*) from core.hearings")
    again = mt.run(conn, store, mt.api(), mt.NOV27 + timedelta(days=1))
    kit.assert_idempotent(conn, again)
    assert kit.count(conn, "select count(*) from core.hearings") == before


def test_mt_hearings_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    mt.run(conn, store, mt.api(), mt.NOV27)
    expected = kit.count(conn, "select count(*) from core.hearings")
    clear_hearings(conn)
    first = mt_backfill.run(conn, mt.api(), store, limit=2)
    assert kit.run_kind(conn, first.run_id) == "backfill"
    assert first.counts["bills"] == 2
    rest = mt_backfill.run(conn, mt.api(), store)
    assert kit.run_kind(conn, rest.run_id) == "backfill"
    assert kit.count(conn, "select count(*) from core.hearings") == expected
    assert kit.run_events(conn, first.run_id) == []
    assert kit.run_events(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = kit.count(conn, "select count(*) from core.hearings")
    again = mt_backfill.run(conn, mt.api(), store)
    kit.assert_idempotent(conn, again)
    assert kit.count(conn, "select count(*) from core.hearings") == before


# --- Nevada -------------------------------------------------------------------------------------


def test_nv_live_stores_hearings_with_committee_and_agenda(conn: Any, store: LocalRawStore) -> None:
    nv.seed(conn)
    nv.run(conn, nv.routes(nv.ALL), store, nv.NOV26)
    (row,) = rows_for(conn, "nv-nelis:83rd2025:meeting:14276")
    (_key, chamber, status, starts_at, location, committee, linked) = row
    assert (chamber, status, location) == ("nv-lower", "held", None)
    assert committee == "Assembly Government Affairs" and linked is True
    assert starts_at.astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d %H:%M") == (
        "2025-02-19 08:00"
    )
    assert items(conn, "nv-nelis:83rd2025:meeting:14276") == ["AB 1"]


def test_nv_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    nv.seed(conn)
    nv.run(conn, nv.routes(nv.ALL), store, nv.NOV26)
    before = kit.count(conn, "select count(*) from core.hearings")
    again = nv.run(conn, nv.routes(nv.ALL), store, nv.NOV26 + timedelta(days=1))
    kit.assert_idempotent(conn, again)
    assert kit.count(conn, "select count(*) from core.hearings") == before


def test_nv_hearings_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    nv.seed(conn)
    nv.run(conn, nv.routes(nv.ALL), store, nv.NOV26)
    expected = kit.count(conn, "select count(*) from core.hearings")
    clear_hearings(conn)
    first = nv_backfill.run(conn, nv.routes(nv.ALL), store, now=nv.NOV26, slug=nv.SLUG, limit=2)
    assert kit.run_kind(conn, first.run_id) == "backfill"
    assert first.counts["bills"] == 2
    rest = nv_backfill.run(conn, nv.routes(nv.ALL), store, now=nv.NOV26, slug=nv.SLUG)
    assert kit.run_kind(conn, rest.run_id) == "backfill"
    assert kit.count(conn, "select count(*) from core.hearings") == expected
    assert kit.run_events(conn, first.run_id) == []
    assert kit.run_events(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = kit.count(conn, "select count(*) from core.hearings")
    again = nv_backfill.run(conn, nv.routes(nv.ALL), store, now=nv.NOV26, slug=nv.SLUG)
    kit.assert_idempotent(conn, again)
    assert kit.count(conn, "select count(*) from core.hearings") == before
