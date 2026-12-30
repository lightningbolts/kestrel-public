"""K-250: an adapter makes a new session's row from its source's own list, once the source
lists a bill for it, and reads the session's first bills quietly (decision 0325, rule 5).

Every payload is a recorded fixture (rule 14):

* Texas: the 90R folder as it stood on November 27, 2026 (HB 1200, HB 1208 and SB 31 prefiled
  from November 9) and the real `/bills` folder list of November 29 (tests/fixtures/tx_tlo).
* Kentucky: the 27rs bill lists answered 404 on November 29, 2026: Kentucky takes no prefiled
  bills (tests/fixtures/ky_lrc).
* Missouri: the Senate's 2027 list held no bill and the House's 2027 list answered its error
  page on November 29, 2026; prefiling opens December 1 (tests/fixtures/mo_legislature).
* California: the recorded pubinfo dump, whose special-session bills stand in for a session
  that Open States has not made.
* Nevada: the 83rd session's recorded trees, with no 83 row in core.sessions.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ca_leginfo.parse import SOURCE as CA_SOURCE
from kestrel_ingest.adapters.ky_lrc import live as ky_live
from kestrel_ingest.adapters.ky_lrc.parse import KY
from kestrel_ingest.adapters.ky_lrc.parse import SOURCE as KY_SOURCE
from kestrel_ingest.adapters.mo_legislature import endpoints as mo_ep
from kestrel_ingest.adapters.mo_legislature.live import run_live as mo_run
from kestrel_ingest.adapters.mo_legislature.parse import MO
from kestrel_ingest.adapters.mo_legislature.parse import SOURCE as MO_SOURCE
from kestrel_ingest.adapters.nv_nelis.live import regular_session
from kestrel_ingest.adapters.nv_nelis.live import run_live as nv_run
from kestrel_ingest.adapters.nv_nelis.parse import NV
from kestrel_ingest.adapters.tx_tlo.live import run_live as tx_run
from kestrel_ingest.adapters.tx_tlo.parse import SESSION, TX, session_order, session_row
from kestrel_ingest.adapters.tx_tlo.parse import SOURCE as TX_SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.identity import CA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast import test_k109_ca_db as ca_kit
from fast import test_k110_tx_tlo_db as tx_kit
from fast import test_k125_ky_lrc_db as ky_kit
from fast import test_k126_mo_db as mo_kit
from fast.kit import FakeFtp, Recorded, ReplayHttp, count, run_events
from fast.nv_nelis_fixtures import KEYS, SLUG
from fast.nv_nelis_fixtures import routes as nv_routes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOV29 = datetime(2026, 11, 29, 18, 0, tzinfo=UTC)  # noon Central


def session(conn: Any, jurisdiction: str, identifier: str) -> tuple[Any, ...] | None:
    cur = conn.cursor()
    cur.execute(
        "select name, kind, bill_numbering, start_date, end_date from core.sessions"
        " where jurisdiction_id = %s and identifier = %s",
        (jurisdiction, identifier),
    )
    row = cur.fetchone()
    conn.commit()
    return None if row is None else tuple(row)


def session_bills(conn: Any, jurisdiction: str, identifier: str) -> int:
    return count(
        conn,
        "select count(*) from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s",
        jurisdiction,
        identifier,
    )


def session_events(conn: Any, jurisdiction: str, identifier: str) -> int:
    return count(
        conn,
        "select count(*) from core.bill_events e join core.bills b on b.id = e.bill_id"
        " join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s",
        jurisdiction,
        identifier,
    )


# --- Texas ---------------------------------------------------------------------------------------


def test_the_real_texas_folder_list_names_90r_as_the_newest_session() -> None:
    listing = json.loads((FIXTURES / "tx_tlo" / "bills-nlst.json").read_text())["nlst"]
    codes = [p.rsplit("/", 1)[-1] for p in listing]
    assert all(SESSION.match(c) for c in codes)  # 52 folders, 71st Legislature onward
    assert sorted(codes, key=session_order)[-3:] == ["891", "892", "90R"]
    assert session_row("90R") == (
        "90th Legislature (2027)",
        "regular",
        date(2027, 1, 12),  # the second Tuesday in January (Tex. Gov't Code 301.001)
        date(2027, 5, 31),  # the 140th day
    )
    # The 89th's dates match the row Open States made, so either writer gives one row.
    assert session_row("89R")[2:] == (date(2025, 1, 14), date(2025, 6, 2))
    assert session_row("892")[:2] == ("89th Legislature, 2nd Called Session", "special")


def test_texas_prefiled_bills_make_90r_and_are_read_quietly(
    conn: Any, store: LocalRawStore
) -> None:
    tx_kit.seed(conn)
    tx_run(
        conn,
        tx_kit.client(FakeFtp(tx_kit.morning(tx_kit.recorded("891")))),
        store,
        now=tx_kit.MORNING,
    )
    assert session(conn, TX, "90R") is None
    files = {**tx_kit.recorded("891"), **tx_kit.recorded("90R")}
    result = tx_run(conn, tx_kit.client(FakeFtp(files)), store, now=NOV29)
    assert result is not None and result.status == "succeeded"
    assert result.counts["sessions_created"] == 1
    assert session(conn, TX, "90R") == (
        "90th Legislature (2027)",
        "regular",
        True,
        date(2027, 1, 12),
        date(2027, 5, 31),
    )
    # A live run, but the new session's first read is a backfill: no events (rule 5).
    assert run_events(conn, result.run_id) == []
    assert session_bills(conn, TX, "90R") == 3  # HB 1200, HB 1208, SB 31
    # The prefiled session is followed at the in-session pace from its first bill.
    assert fast.prefiling(conn, TX, date(2026, 11, 29)) is True
    assert fast.in_session(conn, TX, date(2026, 11, 29)) is False  # the pace only, not the calendar
    held = load_cursor(conn, TX_SOURCE, TX).value["sessions"]
    assert held["90R"]["ready"] is True


def test_a_texas_folder_with_no_bill_file_makes_no_session(conn: Any, store: LocalRawStore) -> None:
    tx_kit.seed(conn)
    tx_run(
        conn,
        tx_kit.client(FakeFtp(tx_kit.morning(tx_kit.recorded("891")))),
        store,
        now=tx_kit.MORNING,
    )
    lists_only = {
        p: f
        for p, f in tx_kit.recorded("90R").items()
        if p.endswith("history.xml") or p.endswith("history_periodic.xml")
    }
    assert len(lists_only) == 2  # the folder as it stood before November 9: lists, no bills
    result = tx_run(
        conn, tx_kit.client(FakeFtp({**tx_kit.recorded("891"), **lists_only})), store, now=NOV29
    )
    assert result is not None and result.counts["sessions_without_bills"] == 1
    assert session(conn, TX, "90R") is None
    assert fast.prefiling(conn, TX, date(2026, 11, 29)) is False
    # The next day the first prefiled bills are there.
    files = {**tx_kit.recorded("891"), **tx_kit.recorded("90R")}
    later = tx_run(conn, tx_kit.client(FakeFtp(files)), store, now=NOV29 + timedelta(days=1))
    assert later is not None and later.counts["sessions_created"] == 1
    assert run_events(conn, later.run_id) == []
    assert session_bills(conn, TX, "90R") == 3


# --- Kentucky ------------------------------------------------------------------------------------


def test_kentucky_asks_for_the_next_session_only_after_sine_die(
    conn: Any, store: LocalRawStore
) -> None:
    ky_kit.seed(conn)
    http = ReplayHttp(ky_kit.routes())
    ky_live.run_live(conn, http, store, now=ky_kit.APR15)
    assert not any("/27rs/" in u for u in http.urls)  # April 15 is still the session
    out = ReplayHttp(ky_kit.routes())
    result = ky_live.run_live(conn, out, store, now=NOV29)
    assert result is not None and result.counts["sessions_not_posted"] == 1
    assert [u for u in out.urls if "/27rs/" in u] == [
        "https://apps.legislature.ky.gov/record/27rs/house_bills.html",
        "https://apps.legislature.ky.gov/record/27rs/senate_bills.html",
    ]
    assert session(conn, KY, "2027RS") is None  # both 404: no prefiled bills in Kentucky
    assert load_cursor(conn, KY_SOURCE, KY).value["probed"]["2027RS"] == NOV29.isoformat()


# --- Missouri ------------------------------------------------------------------------------------


def mo_seed(conn: Any) -> Any:
    """Missouri and its 2026 session, as the K-126 tests seed them."""
    ensure_state(conn, "mo")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-07', '2026-05-15')",
        (MO,),
    )
    conn.commit()
    return conn


def test_missouri_asks_for_2027_after_sine_die_and_finds_no_bill_yet(
    conn: Any, store: LocalRawStore
) -> None:
    mo = mo_seed(conn)
    may = ReplayHttp(mo_kit.routes(mo_kit.MAY14))
    mo_kit.backfill(mo, store, mo_kit.MAY14)
    mo_run(mo, may, store, now=mo_kit.NOON_MAY14)
    assert not any("year=2027" in u or "/271-" in u for u in may.urls)
    nov = ReplayHttp(mo_kit.routes(date(2026, 11, 26)))
    for day in (27, 28, 29):  # more days with no actions, as November 26
        nov.routes[mo_ep.daily_actions_url(date(2026, 11, day), 2026)] = nov.routes[
            mo_ep.daily_actions_url(date(2026, 11, 26), 2026)
        ]
    result = mo_run(mo, nov, store, now=NOV29)
    assert result is not None and result.counts["sessions_not_posted"] == 1
    assert mo_ep.senate_list_url(2027) in nov.urls and mo_ep.house_list_url(2027) in nov.urls
    assert session(mo, MO, "2027") is None
    assert load_cursor(mo, MO_SOURCE, MO).value["probed"]["2027"] == NOV29.isoformat()


def test_missouri_makes_2027_from_its_first_listed_bill_and_reads_it_next_start(
    conn: Any, store: LocalRawStore
) -> None:
    """The recorded 2026 Senate list stands in for the 2027 list after December 1."""
    mo = mo_seed(conn)
    mo_kit.backfill(mo, store, date(2026, 11, 26), now=mo_kit.NOV26)
    r = mo_kit.routes(date(2026, 11, 26))
    r[mo_ep.daily_actions_url(date(2026, 12, 2), 2026)] = r[
        mo_ep.daily_actions_url(date(2026, 11, 26), 2026)
    ]
    r[mo_ep.senate_list_url(2027)] = Recorded(mo_kit.fixture("senate-list"), "text/html")
    dec2 = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
    result = mo_run(mo, ReplayHttp(r), store, now=dec2)
    assert result is not None and result.counts["sessions_created"] == 1
    assert run_events(mo, result.run_id) == []
    assert session(mo, MO, "2027") == (
        "2027 Regular Session",
        "regular",
        True,
        date(2027, 1, 6),
        date(2027, 5, 30),
    )
    state = load_cursor(mo, MO_SOURCE, MO).value
    assert state["year"] == 2027 and state["fresh"] is True  # the next start is a backfill
    assert state["posted"] == [2027]


# --- California ----------------------------------------------------------------------------------


def test_california_writes_a_new_sessions_bills_quietly_in_a_live_run(
    conn: Any, store: LocalRawStore
) -> None:
    ca_kit.backfill(conn, store)
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and kind = 'special'",
        (CA,),
    )
    special = cur.fetchone()[0]
    # As if Open States had not made the special session: its rows go, its bills are pending.
    cur.execute(
        "delete from core.bills where session_id in (select id from core.sessions"
        " where jurisdiction_id = %s and identifier = %s)",
        (CA, special),
    )
    cur.execute(
        "delete from core.sessions where jurisdiction_id = %s and identifier = %s", (CA, special)
    )
    cur.execute("select max(id) from ingest.raw_objects where source = %s", (CA_SOURCE,))
    raw_id = cur.fetchone()[0]
    cur.execute("select bill_id from ingest.ca_pubinfo_bills where substr(bill_id, 9, 1) <> '0'")
    bills = [r[0] for r in cur.fetchall()]
    conn.commit()
    assert bills
    state = ca_kit.cursor(conn)
    state["pending"] = {b: raw_id for b in bills}
    ca_kit.set_cursor(conn, state)
    # An hour after the first load: the incrementals only, the full dump is not due.
    result = ca_kit.run(conn, store, ReplayHttp(ca_kit.routes()), ca_kit.NOV11 + timedelta(hours=1))
    assert result.counts.get("changed", 0) >= len(bills)
    assert session(conn, CA, special) is not None
    assert session_bills(conn, CA, special) == len(bills)
    assert session_events(conn, CA, special) == 0  # a live run, but the session's first read


# --- Nevada --------------------------------------------------------------------------------------


def test_nevada_regular_session_dates() -> None:
    # The first Monday in February, 120 days (Nev. Const. art. 4, sec. 2); the 84th matches the
    # row Open States made.
    assert regular_session("84th2027") == (
        "84",
        "2027 Regular Session",
        date(2027, 2, 1),
        date(2027, 5, 31),
    )
    assert regular_session("83rd2025") == (
        "83",
        "2025 Regular Session",
        date(2025, 2, 3),
        date(2025, 6, 2),
    )
    assert regular_session("36th2025Special") is None


def test_nevada_makes_its_session_from_the_bill_tree(conn: Any, store: LocalRawStore) -> None:
    ensure_state(conn, "nv")
    conn.commit()
    result = nv_run(conn, nv_routes(sorted(KEYS)), store, now=NOV29, slug=SLUG)
    assert result is not None and result.counts["sessions_created"] == 1
    assert session(conn, NV, "83") == (
        "2025 Regular Session",
        "regular",
        True,
        date(2025, 2, 3),
        date(2025, 6, 2),
    )
    assert run_events(conn, result.run_id) == []
    assert session_bills(conn, NV, "83") == 14
