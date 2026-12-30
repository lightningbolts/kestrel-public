"""K-155 Idaho fast adapter against a scratch database (decision 0149, section 1; decision 0245).

Every page was recorded once from the Legislature (tests/fixtures/id_legislature/README.md). The
tests replay the 2026 session at the runner's own URLs:

* March 9, 12:00 Boise: the first run, a silent backfill. The journals through March 6 are in.
* March 11, 08:00: a live run. The journals of March 9 and 10 have posted: the Senate passed
  H 500 and failed H 610, the House sent H 674 to the Senate, and a Senate committee reported
  SCR 114.

The site keeps no history, so each run is served the recorded pages as they stood at its time:
history rows after the last posted journal day are taken out, a measure not yet introduced is
left off the list, and a measure whose history was cut gets a stand-in status that names its
last row, so its list row changes when its history does. The list is cut to the fixture
measures, so a fetch of any other measure is unrecorded and fails the test. No test calls the
site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.id_legislature import endpoints
from kestrel_ingest.adapters.id_legislature.live import State, run_live
from kestrel_ingest.adapters.id_legislature.parse import ID, SOURCE, TZ, ShapeChanged, parse_bill
from kestrel_ingest.adapters.id_legislature.record import BILLS
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from kestrel_ingest.snapshot import BillSnapshot

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "id_legislature"
BOISE = ZoneInfo(TZ)
YEAR = 2026
T0 = (datetime(2026, 3, 9, 12, 0), date(2026, 3, 6))  # (run time, last journal day posted)
T1 = (datetime(2026, 3, 11, 8, 0), date(2026, 3, 10))
T2 = (datetime(2026, 4, 10, 12, 0), date(2026, 4, 9))  # after sine die

_HISTORY = re.compile(
    rb'(<table class="bill-table">)((?:(?!</table>).)*?<td width="3%">.*?)(</table>)', re.S
)
_ROW = re.compile(rb"<tr>.*?</tr>", re.S)
_DAY = re.compile(rb'nowrap="true" valign="top" align="left">\s*(\d{2})/(\d{2})\s*</td>')
_MINI = re.compile(rb'<table class="mini-data-table">\s*<tr id="bill([A-Z]+\d+)".*?</table>', re.S)


def utc(local: datetime) -> datetime:
    return local.replace(tzinfo=BOISE).astimezone(UTC)


def page(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def bill_page(number: str, through: date) -> tuple[bytes, int, int]:
    """The page with history rows dated after `through` taken out, and (kept, all) rows."""
    body = page(f"bill-{number}")
    m = _HISTORY.search(body)
    assert m is not None, number
    rows = _ROW.findall(m[2])
    kept, day = [], None
    for row in rows:
        if d := _DAY.search(row):
            day = date(YEAR, int(d[1]), int(d[2]))
        if day is not None and day <= through:
            kept.append(row)
    history = m[1] + b"\n" + b"\n".join(kept) + b"\n" + m[3]
    return body[: m.start()] + history + body[m.end() :], len(kept), len(rows)


def list_page(through: date) -> bytes:
    """The status list as of `through`, cut to the fixture measures."""
    body = page(f"list-{YEAR}")
    first = body.find(b'<table class="mini-data-table">')
    last = body.find(b"Subject Index")
    tables = []
    for m in _MINI.finditer(body, first, last):
        number = m[1].decode()
        if number not in BILLS:
            continue
        _, kept, total = bill_page(number, through)
        if kept == 0:
            continue  # not introduced yet
        table = m[0]
        if kept < total:  # a stand-in status that moves with the history
            table = re.sub(
                rb'(text-align:right; font-family: Verdana, sans-serif;" nowrap="true">)[^<]*',
                rb"\g<1>as of row " + str(kept).encode(),
                table,
                count=1,
            )
        tables.append(table)
    # Keep the closing part of the last table's container: the digest reads up to "Subject Index".
    return body[:first] + b"\n".join(tables) + b"\n" + body[last - 200 :]


def http(at: tuple[datetime, date]) -> ReplayHttp:
    _, through = at
    routes = {endpoints.status_list(YEAR): Recorded(list_page(through), "text/html")}
    for number in BILLS:
        routes[endpoints.bill(YEAR, number)] = Recorded(bill_page(number, through)[0], "text/html")
    return ReplayHttp(routes)


def fetched(replay: ReplayHttp) -> list[str]:
    """The measures a run read."""
    return sorted(u.rstrip("/").rsplit("/", 1)[1] for u in replay.urls if u.count("/") > 6)


def run(conn: Any, store: LocalRawStore, at: tuple[datetime, date], **kw: Any) -> Any:
    replay = http(at)
    result = run_live(conn, replay, store, now=utc(at[0]), **kw)
    return result, replay


def seed(conn: Any) -> None:
    """Idaho and its 2026 regular session, as the Open States backstop stores them."""
    ensure_state(conn, "id")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-12', '2026-04-03')",
        (ID,),
    )
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> Any:
    seed(conn)
    result, _ = run(conn, store, T0)
    assert_silent_backfill(conn, result)
    return result


def stages(conn: Any) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute("select identifier, stage from core.bills where jurisdiction_id = %s", (ID,))
    out = {str(r[0]): str(r[1]) for r in cur.fetchall()}
    conn.commit()
    return out


def forget_checked(conn: Any) -> None:
    value = load_cursor(conn, SOURCE, ID).value
    value["checked_at"] = None
    save_cursor(conn, SOURCE, ID, State.load(value).cursor())


# --- the required tests ------------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    listed = sorted(State.load(load_cursor(conn, SOURCE, ID).value).lists["2026"])
    # S 1422, S 1441 and H 968 were introduced after March 6.
    assert listed == sorted(set(BILLS) - {"S1422", "S1441", "H0968"})
    assert result.counts["changed"] == len(listed)
    assert result.counts["requests"] == 1 + len(listed)  # the list and one request a measure
    # No events, so no deliveries: every delivery comes from one event (rule 5).
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", ID) == len(
        listed
    )
    # Raw first (rule 3): the list and each page, each with its raw_objects row.
    assert count(
        conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE
    ) == 1 + len(listed)
    assert State.load(load_cursor(conn, SOURCE, ID).value).backfill is None
    # Every roll call so far is stored, and adds up (section 6, vote sums).
    assert count(conn, "select count(*) from core.votes") > 0
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert stages(conn)["S 1221"] == "enacted"


def test_a_live_run_writes_exactly_the_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    result, replay = run(conn, store, T1, rotate=0)
    # Only the measures whose status changed are read.
    assert fetched(replay) == ["H0500", "H0610", "H0674", "SCR114"]
    assert result.counts["requests"] == 5
    assert_changes(
        conn,
        result,
        [
            ("H 500", "action.added"),  # passed the Senate
            ("H 500", "action.added"),  # returned to the House
            ("H 500", "sponsor.changed"),  # Ricks, its Senate floor sponsor (K-364)
            ("H 500", "stage.changed"),
            ("H 500", "vote.recorded"),
            ("H 610", "action.added"),  # failed in the Senate
            ("H 610", "sponsor.changed"),  # Bernt, its Senate floor sponsor (K-364)
            ("H 610", "stage.changed"),
            ("H 610", "vote.recorded"),
            ("H 674", "action.added"),  # received in the Senate
            ("H 674", "action.added"),  # introduced and referred there
            ("H 674", "stage.changed"),
            ("SCR 114", "action.added"),  # reported out of committee
            ("SCR 114", "stage.changed"),
        ],
    )
    final = stages(conn)
    assert final["H 500"] == "passed_both" and final["H 610"] == "dead"
    assert final["H 674"] == "in_second_chamber" and final["SCR 114"] == "passed_committee"
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run(conn, store, T1, rotate=0)
    stored = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)

    # The same list again: its measure table is unchanged, so nothing is stored or read.
    again, replay = run(conn, store, T1, rotate=0)
    assert_idempotent(conn, again)
    assert fetched(replay) == [] and again.counts["requests"] == 1
    assert again.counts["list_unchanged"] == 1
    assert (
        count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == stored
    )

    # Forgotten, the whole year is listed again: every measure is read and committed again, and
    # writes no event. The page digests are forgotten too (K-274), else no page reaches the
    # committer.
    value = load_cursor(conn, SOURCE, ID).value
    value.update(lists={}, tables={}, pages={})
    save_cursor(conn, SOURCE, ID, State.load(value).cursor())
    replay_run, replay = run(conn, store, T1, rotate=0)
    assert_idempotent(conn, replay_run)
    assert len(fetched(replay)) == replay_run.counts["unchanged"] > 10


def test_the_rotation_reads_a_measure_whose_status_did_not_move(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run(conn, store, T1, rotate=0)
    # The same list: with a rotation of 2, two measures are read anyway, recently changed first.
    rotated, replay = run(conn, store, T1, rotate=2)
    assert_idempotent(conn, rotated)
    assert rotated.counts["rotated"] == 2 and len(fetched(replay)) == 2
    assert set(fetched(replay)) <= {"H0500", "H0610", "H0674", "SCR114"}


def test_out_of_session_it_runs_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    first, _ = run(conn, store, T2)
    assert first is not None and first.status == "succeeded"
    # New measures introduced after the backfill alert as new bills.
    assert ("S 1441", "bill.introduced") in run_events(conn, first.run_id)
    later = (datetime(2026, 4, 10, 12, 2), T2[1])
    assert run(conn, store, later)[0] is None
    tomorrow = (datetime(2026, 4, 11, 12, 0), T2[1])
    assert run(conn, store, tomorrow)[0] is not None


def test_a_changed_shape_stops_the_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    before = load_cursor(conn, SOURCE, ID).value
    replay = http(T1)
    broken = bill_page("H0500", T1[1])[0].replace(b'class="bill-table"', b'class="x"', 1)
    replay.routes[endpoints.bill(YEAR, "H0500")] = Recorded(broken, "text/html")
    with pytest.raises(ShapeChanged, match="bill tables"):
        run_live(conn, replay, store, now=utc(T1[0]), rotate=0)
    assert load_cursor(conn, SOURCE, ID).value == before  # nothing moved
    cur = conn.cursor()
    cur.execute(
        "select status from ingest.runs where adapter = %s order by id desc limit 1", (SOURCE,)
    )
    assert cur.fetchone()[0] == "failed"
    conn.commit()
    # Once the page is in the known shape again, the next run writes the events.
    result, _ = run(conn, store, T1, rotate=0)
    assert ("H 500", "stage.changed") in run_events(conn, result.run_id)


# --- source precedence with the Open States backstop (decision 0014) ------------------------------


def open_states_copy(snap: BillSnapshot) -> BillSnapshot:
    """The bill as the Open States backstop might store it: the same history lines from the same
    pages, under its own key, with no votes or sponsors."""
    return snap.model_copy(
        update={
            "source": "openstates",
            "source_key": f"ocd-bill/id-{snap.bill_type.lower()}{snap.base_number}",
            "votes": (),
            "sponsors": (),
            "versions": (),
        }
    )


def commit_open_states(conn: Any, at: tuple[datetime, date], kind: str) -> int:
    snap = parse_bill(bill_page("H0610", at[1])[0], YEAR, "H0610")
    run_id = start_run(conn, "openstates", ID, kind)  # type: ignore[arg-type]
    commit_snapshot(
        conn,
        open_states_copy(snap),
        run_id=run_id,
        run_kind=kind,  # type: ignore[arg-type]
        raw_object_id=None,
        timezone=TZ,
    )
    finish_run(conn, run_id, "succeeded", {}, [])
    return run_id


def test_open_states_and_the_fast_adapter_write_each_event_once(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    commit_open_states(conn, T0, "backfill")  # the backstop's earlier run
    result, _ = run(conn, store, T0)
    assert_silent_backfill(conn, result)
    assert count(conn, "select count(*) from core.bills where identifier = 'H 610'") == 1

    # The fast adapter sees the Senate's vote first and alerts.
    first, _ = run(conn, store, T1, rotate=0)
    assert ("H 610", "action.added") in run_events(conn, first.run_id)
    # The backstop's later run of the same history writes nothing new.
    os_run = commit_open_states(conn, T1, "live")
    assert run_events(conn, os_run) == []
