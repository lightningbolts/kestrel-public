"""K-156 Vermont milestones from the Bills Passed lists (decision 0246).

The lists were recorded once from `legislature.vermont.gov/bill/loadBillsPassed/2026/house` and
`/senate` (tests/fixtures/vt_legislature/2026, `record_passed`). The site keeps no history of a
list, so a list "before" a day is the recorded list with that day's rows and later ones taken out
(`before`). No test calls the site (rule 14).

Checked here: the parser's snapshot; a first run is a silent backfill; a list that gained rows
alerts once per new passage and names the list; the same lists twice write nothing; an old
passage that turns up late is stored silently; Open States' passage action confirms the hint with
no second alert, and an Open States failure corrects it once; a bill Kestrel lacks is counted;
and a changed shape stops the list, not the run.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.vt_legislature.milestones import VT, biennium_year, run_live
from kestrel_ingest.adapters.vt_legislature.passed import (
    SOURCE,
    ShapeChanged,
    bill_of,
    parse_passed,
    passed_url,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, finish_run, save_cursor, start_run
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "vt_legislature" / "2026"
TZ = "America/New_York"
MAY27 = datetime(2026, 5, 27, 16, 0, tzinfo=UTC)  # noon Eastern
MAY29 = datetime(2026, 5, 29, 16, 0, tzinfo=UTC)
BILLS = [("H", 955), ("H", 727), ("H", 949), ("S", 208)]


# --- fixtures ------------------------------------------------------------------------------------


def recorded(which: str) -> bytes:
    return gzip.decompress((FIXTURES / f"passed-{which}.json.gz").read_bytes())


def before(which: str, day: str, *, drop: tuple[str, ...] = ()) -> bytes:
    """The recorded list without the rows dated `day` or later, and without the bills in `drop`:
    the list as it stood earlier. Made from the recorded list; the site keeps no history."""
    doc = json.loads(recorded(which))
    cut = date.fromisoformat(day)

    def kept(row: dict[str, str]) -> bool:
        m, d, y = (int(x) for x in row["SortMeetingDate"].split("/"))
        return date(y, m, d) < cut and row["BillNumber"] not in drop

    doc["data"] = [r for r in doc["data"] if kept(r)]
    return json.dumps(doc).encode()


def serve(house: bytes, senate: bytes) -> ReplayHttp:
    return ReplayHttp(
        {
            passed_url(2026, "house"): Recorded(house),
            passed_url(2026, "senate"): Recorded(senate),
        }
    )


def seed(conn: Any, bills: list[tuple[str, int]] = BILLS) -> None:
    """Vermont, its 2025-2026 session (in session in May 2026), and these bills."""
    ensure_state(conn, "vt")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Session', 'regular', true,"
        " '2025-01-08', '2026-06-19') returning id",
        (VT,),
    )
    session_id = cur.fetchone()[0]
    for bill_type, number in bills:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'vt-lower', %s, %s, %s, 'An act', 'introduced', %s, now())",
            (VT, session_id, bill_type, number, f"{bill_type} {number}", b"\x00"),
        )
    conn.commit()


def live_cursor(conn: Any) -> None:
    """An earlier run read lists other than these, so the next run is live."""
    save_cursor(conn, SOURCE, VT, Cursor({"shas": {}, "validators": {}}))
    conn.commit()


def run(conn: Any, store: LocalRawStore, client: ReplayHttp, now: datetime) -> RunResult:
    result = run_live(conn, client, store, now=now)
    assert result is not None
    return result


def keys(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select b.identifier || ' ' || k.dedupe_key from core.bill_events e"
        " join core.event_keys k on k.id = e.event_id join core.bills b on b.id = e.bill_id"
        " where e.run_id = %s and k.type = 'action.added' order by 1",
        (run_id,),
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def payloads(conn: Any, run_id: int) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        "select e.payload from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " where e.run_id = %s and k.type = 'action.added' order by k.dedupe_key",
        (run_id,),
    )
    out = [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def hints(conn: Any) -> list[tuple[str, str, str, str, bool]]:
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, e.chamber_id, e.acted_on::text, e.status, e.announced"
        " from core.early_actions e join core.bills b on b.id = e.bill_id order by 1, 2"
    )
    out = cur.fetchall()
    conn.commit()
    return [(str(a), str(b), str(c), str(d), bool(e)) for a, b, c, d, e in out]


def open_states(conn: Any, actions: list[ActionSnap], kind: RunKind) -> RunResult:
    """Open States' copy of H 955 with these actions, committed as the official record."""
    snap = BillSnapshot(
        source="openstates",
        source_key="vt/2025-2026/H 955",
        jurisdiction_id=VT,
        session_identifier="2025-2026",
        bill_type="H",
        base_number=955,
        identifier="H 955",
        origin_chamber_id="vt-lower",
        title="An act relating to next steps in transforming Vermont's education system",
        actions=tuple(actions),
    )
    run_id = start_run(conn, "openstates", VT, kind)
    result = commit_snapshot(
        conn,
        snap,
        run_id=run_id,
        run_kind=kind,
        raw_object_id=None,
        timezone=TZ,
    )
    finish_run(conn, run_id, "succeeded", {}, [])
    return RunResult(run_id, "succeeded", {"events": result.recorded}, [])  # type: ignore[arg-type]


INTRODUCED = ActionSnap(
    acted_on=date(2026, 3, 13),
    chamber_id="vt-lower",
    description="Read first time and referred to the Committee on Education",
    classification=("introduction", "referral-committee"),
)
HOUSE_PASSED = ActionSnap(
    acted_on=date(2026, 4, 17),
    chamber_id="vt-lower",
    description="Read third time and passed",
    classification=("reading-3", "passage"),
)
SENATE_PASSED = ActionSnap(
    acted_on=date(2026, 5, 26),
    chamber_id="vt-upper",
    description="Read 3rd time & passed in concurrence with proposal of amendment",
    classification=("reading-3", "passage"),
)


# --- parsing -------------------------------------------------------------------------------------


def test_the_recorded_lists_parse() -> None:
    house, senate = (
        parse_passed(recorded("house"), "house"),
        parse_passed(recorded("senate"), "senate"),
    )
    assert (len(house), len(senate)) == (236, 223)
    h955 = {r.chamber_id: r for r in house + senate if r.number == "H.955"}
    assert (h955["vt-lower"].acted_on, h955["vt-upper"].acted_on) == (
        date(2026, 4, 17),
        date(2026, 5, 26),
    )
    assert h955["vt-lower"].act == "170"
    assert h955["vt-upper"].description == "Passed the Senate"
    assert h955["vt-upper"].source_ref == "vt-upper:H.955"
    # The House list holds a Senate bill the House passed, with no act number yet.
    (s208,) = [r for r in house if r.number == "S.208"]
    assert (s208.bill.bill_type, s208.bill.number, s208.act) == ("S", 208, None)
    # A proposal of amendment to the constitution.
    assert {r.number for r in house if r.bill.bill_type == "PR"} >= {"PR.3"}
    assert all(r.acted_on.year in (2025, 2026) for r in house + senate)


def test_bill_numbers() -> None:
    assert bill_of("PR.3") is not None and (bill_of("PR.3").bill_type, bill_of("PR.3").number) == (  # type: ignore[union-attr]
        "PR",
        3,
    )
    ref = bill_of("J.R.S.56")
    assert ref is not None and (ref.bill_type, ref.number) == ("JRS", 56)
    assert bill_of("Senate confirmation") is None


def test_an_empty_list_and_a_changed_shape() -> None:
    assert parse_passed(b'{"data":""}', "senate") == []
    for body in (b"<html>", b'{"rows": []}', b'{"data": [{"Bill": "H.1"}]}', b'{"data": 3}'):
        with pytest.raises(ShapeChanged):
            parse_passed(body, "house")
    with pytest.raises(ShapeChanged):
        parse_passed(b'{"data": [{"BillNumber": "H.1", "SortMeetingDate": "2026-05-01"}]}', "house")


def test_the_biennium_year() -> None:
    assert biennium_year(date(2026, 11, 27)) == 2026
    assert biennium_year(date(2027, 1, 6)) == 2028


def test_a_vermont_passage_is_read_by_classification() -> None:
    kind = early.official_kind("vt-upper", SENATE_PASSED.description, SENATE_PASSED.classification)
    assert kind == early.FloorKind("final", True)
    assert early.official_kind("vt-lower", "Read third time", ("reading-3",)) is None
    assert early.official_kind("vt-lower", "Failed of passage", ("failure",)) == early.FloorKind(
        "final", False
    )
    # Congress still reads the wording, not the classification.
    assert early.official_kind("us-lower", "Read third time and passed", ("passage",)) is None


# --- the runner ----------------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = run(conn, store, serve(recorded("house"), recorded("senate")), MAY29)
    assert_silent_backfill(conn, result)
    assert result.counts["changed"] == 8  # four bills, each on both lists
    assert all(not announced for *_, announced in hints(conn))
    # Both lists were stored raw before they were parsed (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 2


def test_new_rows_alert_once_and_name_the_list(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    # The backfill reads the lists as they stood before May 20: six passages, no alerts.
    first = run(
        conn, store, serve(before("house", "2026-05-20"), before("senate", "2026-05-20")), MAY27
    )
    assert_silent_backfill(conn, first)
    assert first.counts["changed"] == 6
    # Later: the Senate passed H 955 on May 26 and the House passed S 208 on May 20.
    second = run(conn, store, serve(recorded("house"), recorded("senate")), MAY27)
    assert_changes(conn, second, [("H 955", "action.added"), ("S 208", "action.added")])
    assert keys(conn, second.run_id) == [
        "H 955 early:vt-legislature-milestones:2026-05-26:final:yes",
        "S 208 early:vt-legislature-milestones:2026-05-20:final:yes",
    ]
    s208, h955 = payloads(conn, second.run_id)  # by key: May 20, then May 26
    assert h955["source_label"] == "Vermont General Assembly, Bills Passed"
    assert h955["official"] is True and "note" not in h955
    assert (h955["description"], h955["chamber_id"], h955["act"]) == (
        "Passed the Senate",
        "vt-upper",
        "170",
    )
    assert h955["classification"] == ["passage"]
    assert (s208["description"], s208["chamber_id"]) == ("Passed the House", "vt-lower")
    assert "act" not in s208


def test_the_same_lists_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    client = serve(recorded("house"), recorded("senate"))
    run(conn, store, client, MAY29)
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)
    again = run(conn, store, client, MAY29)
    assert_idempotent(conn, again)
    assert again.counts["unchanged"] == 2 and again.counts["changed"] == 0
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == raws


def test_an_old_passage_found_late_is_silent(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    # H 949 is missing from the lists the runner saw first, and appears on May 29: its passages
    # (House March 26, Senate April 30) are history.
    first = run(
        conn,
        store,
        serve(
            before("house", "2026-06-01", drop=("H.949",)),
            before("senate", "2026-06-01", drop=("H.949",)),
        ),
        MAY29,
    )
    assert first.status == "succeeded"
    second = run(conn, store, serve(recorded("house"), recorded("senate")), MAY29)
    assert_changes(conn, second, [])
    assert [h for h in hints(conn) if h[0] == "H 949"] == [
        ("H 949", "vt-lower", "2026-03-26", "pending", False),
        ("H 949", "vt-upper", "2026-04-30", "pending", False),
    ]


def test_open_states_confirms_the_passage_without_a_second_alert(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn, [])
    open_states(conn, [INTRODUCED, HOUSE_PASSED], "backfill")
    live_cursor(conn)
    hinted = run(conn, store, serve(before("house", "2026-05-26"), recorded("senate")), MAY27)
    assert keys(conn, hinted.run_id) == [
        "H 955 early:vt-legislature-milestones:2026-05-26:final:yes"
    ]
    # The House passage Open States already holds is stored settled, with no alert.
    assert hints(conn) == [
        ("H 955", "vt-lower", "2026-04-17", "confirmed", False),
        ("H 955", "vt-upper", "2026-05-26", "pending", True),
    ]
    official = open_states(conn, [INTRODUCED, HOUSE_PASSED, SENATE_PASSED], "live")
    assert ("H 955", "action.added") not in run_events(conn, official.run_id)
    assert hints(conn)[1] == ("H 955", "vt-upper", "2026-05-26", "confirmed", True)
    # One alert for the Senate passage in all.
    assert (
        count(
            conn,
            "select count(*) from core.bill_events e join core.event_keys k on k.id = e.event_id"
            " where k.type = 'action.added' and e.occurred_on = '2026-05-26'",
        )
        == 1
    )


def test_an_official_failure_corrects_the_hint_once(conn: Any, store: LocalRawStore) -> None:
    seed(conn, [])
    open_states(conn, [INTRODUCED, HOUSE_PASSED], "backfill")
    live_cursor(conn)
    run(conn, store, serve(before("house", "2026-05-26"), recorded("senate")), MAY27)
    failed = SENATE_PASSED.model_copy(
        update={"description": "Failed of passage", "classification": ("failure",)}
    )
    official = open_states(conn, [INTRODUCED, HOUSE_PASSED, failed], "live")
    (correction,) = payloads(conn, official.run_id)
    assert correction["corrects"]["source"] == SOURCE
    assert correction["corrects"]["description"] == "Passed the Senate"
    assert hints(conn)[1][3] == "corrected"


def test_a_bill_kestrel_lacks_is_counted(conn: Any, store: LocalRawStore) -> None:
    seed(conn, [("H", 955)])
    result = run(conn, store, serve(recorded("house"), recorded("senate")), MAY29)
    assert result.counts["changed"] == 2
    assert result.counts["unknown_bill"] == 236 + 223 - 2


def test_a_changed_shape_stops_that_list_only(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    result = run(conn, store, serve(b'{"rows": []}', recorded("senate")), MAY29)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == [passed_url(2026, "house")]
    assert result.counts["lists_changed"] == 1
    # The bad list was stored raw, and is read again next time.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 2
    again = run(conn, store, serve(recorded("house"), recorded("senate")), MAY29)
    assert again.counts["lists_changed"] == 1 and again.counts["unchanged"] == 1
