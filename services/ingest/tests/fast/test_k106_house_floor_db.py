"""K-106 House Clerk floor results against a scratch database (decision 0153).

The floor files were recorded once from `clerk.house.gov/floor/` (tests/fixtures/us_house_floor).
The official record is the recorded BILLSTATUS file of H.R. 4464 (tests/fixtures/k07), which
holds the November 19, 2026 suspension vote the November 19 floor file reports. The bill is first
stored as it stood before that vote: the same file with its actions from November 19 on taken
out. No test calls a live source (rule 14).

Checked here: a result alerts once and names the Clerk; an edited file does not alert twice;
BILLSTATUS confirms a result without a second alert, or corrects it with exactly one; a first run
is a silent backfill; the same file twice writes nothing; and the roll call runner reads only the
roll calls the floor file names, and reads the Senate menu with a conditional GET.
"""

from __future__ import annotations

import gzip
import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.us_house_floor.live import run_live
from kestrel_ingest.adapters.us_house_floor.parse import SOURCE, floor_url
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.congress.live import (
    BILLSTATUS_ADAPTER,
    VOTES_ADAPTER,
    BillstatusAdapter,
    run_votes,
)
from kestrel_ingest.congress.votes import TZ, house_url, senate_menu_url
from kestrel_ingest.pipeline.adapter import Cursor, RawRef
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import finish_run, save_cursor, start_run
from test_k07_live_db import K07, Fixtures, bill_url, billstatus_file, house_clerk

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FLOOR = Path(__file__).resolve().parents[1] / "fixtures" / "us_house_floor"
HR4464 = "BILLSTATUS-119hr4464.xml"
NOV19 = datetime(2026, 11, 19, 16, 0, tzinfo=UTC)  # 11 AM Eastern
NOV12 = datetime(2026, 11, 12, 16, 30, tzinfo=UTC)
PASSAGE = "401 - 0"


# --- fixtures ------------------------------------------------------------------------------------


def floor_file(day: str) -> bytes:
    return gzip.decompress((FLOOR / f"floor-{day}.xml.gz").read_bytes())


def serve(day: date, body: bytes, etag: str | None = None) -> ReplayHttp:
    return ReplayHttp({floor_url(day): Recorded(body, "text/xml", etag=etag)})


def cut(body: bytes, until: str, *, unlink: str | None = None) -> bytes:
    """The floor file as it stood at `until` (an action_time for-search stamp): later actions
    taken out. With `unlink`, that unique-id's action loses its roll call link, as the Clerk first
    posts a vote's result before it links the roll call. Made from the recorded file; the Clerk
    keeps no history."""
    root = ET.fromstring(body)
    actions = root.find("floor_actions")
    assert actions is not None
    for el in list(actions.iter("floor_action")):
        stamp = el.find("action_time")
        assert stamp is not None
        if stamp.get("for-search", "") > until:
            actions.remove(el)
        elif unlink and el.get("unique-id") == unlink:
            desc = el.find("action_description")
            assert desc is not None
            for a in list(desc):
                desc.remove(a)
            desc.text = re.sub(r"\s*$", "", desc.text or "") + "\n"
    return ET.tostring(root, encoding="utf-8")


def hr4464_before_the_vote() -> bytes:
    root = ET.fromstring(billstatus_file(HR4464))
    actions = root.find("./bill/actions")
    assert actions is not None
    for item in list(actions):
        if (item.findtext("actionDate") or "") >= "2026-11-19":
            actions.remove(item)
    return ET.tostring(root, encoding="utf-8")


def billstatus(conn: Any, store: LocalRawStore, body: bytes, kind: str) -> int:
    ensure_congress(conn, 119)
    conn.commit()
    url = bill_url(HR4464)
    adapter = BillstatusAdapter(Fixtures({url: body}), {}, today=date(2026, 11, 20))
    run_id = start_run(conn, BILLSTATUS_ADAPTER, US, kind)  # type: ignore[arg-type]
    result = run_refs(
        conn,
        adapter,
        store,
        run_id,
        kind,  # type: ignore[arg-type]
        [RawRef(adapter.name, url, {"url": url})],
        timezone=TZ,
    )
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == []
    return run_id


def add_bill(conn: Any, bill_type: str, number: int, identifier: str) -> None:
    ensure_congress(conn, 119)
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'us-lower', %s, %s, %s, 'A bill', 'in_committee', '\\x00', now()"
        " from core.sessions where jurisdiction_id = %s and identifier = '119'",
        (US, bill_type, number, identifier, US),
    )
    conn.commit()


def live_cursor(conn: Any, now: datetime) -> None:
    """A cursor from an earlier run that saw none of these files, so the next run is live."""
    save_cursor(conn, SOURCE, US, Cursor({"days": {}, "checked_at": now.isoformat()}))


def floor_live(conn: Any, store: LocalRawStore, client: ReplayHttp, now: datetime) -> RunResult:
    result = run_live(conn, client, store, now=now)
    assert result is not None and result.status == "succeeded", result and result.errors
    return result


def early_rows(conn: Any) -> list[tuple[str, str, str, bool]]:
    cur = conn.cursor()
    cur.execute(
        "select acted_on::text, family, status, announced from core.early_actions"
        " order by acted_on, family"
    )
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out  # type: ignore[return-value]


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


def keys(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " where e.run_id = %s and k.type = 'action.added' order by 1",
        (run_id,),
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def cursor_of(conn: Any, adapter: str) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute("select cursor from ingest.cursors where adapter = %s", (adapter,))
    value = cur.fetchone()[0]
    conn.commit()
    return value if isinstance(value, dict) else json.loads(value)


# --- the floor runner ----------------------------------------------------------------------------


def test_a_result_alerts_once_and_names_the_clerk(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    live_cursor(conn, NOV19)
    result = floor_live(conn, store, serve(date(2026, 11, 19), floor_file("20261119")), NOV19)
    assert_changes(conn, result, [("HR 4464", "action.added")])
    assert keys(conn, result.run_id) == ["early:us-house-floor:2026-11-19:final:yes"]
    (payload,) = payloads(conn, result.run_id)
    assert payload["official"] is True
    assert "note" not in payload  # the Clerk's summary is the House's own record
    assert payload["source_label"] == "House Clerk floor summary"
    assert payload["counts"] == {"yea": 401, "nay": 0}
    assert payload["chamber_id"] == "us-lower"
    assert payload["description"].startswith("On motion to suspend the rules and pass the bill")
    # The raw file was stored before it was parsed (rule 3), and the roll call it names is kept.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 1
    assert cursor_of(conn, SOURCE)["rolls"] == {"2026": 327}


def test_an_edited_file_does_not_alert_twice(conn: Any, store: LocalRawStore) -> None:
    add_bill(conn, "HR", 2102, "H.R. 2102")
    add_bill(conn, "HRES", 1247, "H.Res. 1247")
    live_cursor(conn, NOV12)
    day, real = date(2026, 11, 12), floor_file("20261112")
    # 10:00 AM: the rule (H.Res. 1247) is adopted; H.R. 2102 is still in debate.
    early = floor_live(conn, store, serve(day, cut(real, "20261112T10:00:00"), '"a"'), NOV12)
    assert_changes(conn, early, [("HRES 1247", "action.added")])
    # 10:59 AM: H.R. 2102 passes; the Clerk posts the result before it links the roll call.
    posted = cut(real, "20261112T10:59:31", unlink="46375")
    assert b"Roll no. 323" not in posted
    passed = floor_live(conn, store, serve(day, posted, '"b"'), NOV12)
    assert_changes(conn, passed, [("HR 2102", "action.added")])
    # 11:07 AM and after: the Clerk edits the line (the roll call link) and adds later business.
    # No result is new, so nothing alerts. The row keeps the line subscribers were sent, so
    # BILLSTATUS is later compared with what they saw (decision 0152).
    edited = floor_live(conn, store, serve(day, real, '"c"'), NOV12)
    assert_idempotent(conn, edited)
    assert edited.counts["files_changed"] == 1
    assert count(conn, "select count(*) from core.early_actions") == 2
    linked = "select count(*) from core.early_actions where description like '%%Roll no. 323%%'"
    assert count(conn, linked) == 0


def test_the_same_file_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    live_cursor(conn, NOV19)
    day = date(2026, 11, 19)
    # With an ETag, the second poll is a 304.
    client = serve(day, floor_file("20261119"), '"44bf2bea179dd1:0"')
    floor_live(conn, store, client, NOV19)
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)
    again = floor_live(conn, store, client, NOV19)
    assert_idempotent(conn, again)
    assert again.counts["unchanged"] == 1 and again.counts["changed"] == 0
    # Without one (the same bytes under a new ETag), the bytes are compared: still nothing.
    third = floor_live(conn, store, serve(day, floor_file("20261119"), '"new"'), NOV19)
    assert_idempotent(conn, third)
    assert third.counts["changed"] == 0
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == raws


def test_billstatus_confirms_a_result_without_a_second_alert(
    conn: Any, store: LocalRawStore
) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    live_cursor(conn, NOV19)
    floor_live(conn, store, serve(date(2026, 11, 19), floor_file("20261119")), NOV19)
    assert early_rows(conn) == [("2026-11-19", "final", "pending", True)]
    official = billstatus(conn, store, billstatus_file(HR4464), "live")
    texts = [p["description"] for p in payloads(conn, official)]
    # Both BILLSTATUS rows of the passage (the House row and the LOC row) are dropped; the other
    # new actions still alert.
    assert not any(PASSAGE in t for t in texts)
    assert any(t.startswith("Considered as unfinished business") for t in texts)
    assert not any("corrects" in p for p in payloads(conn, official))
    assert early_rows(conn) == [("2026-11-19", "final", "confirmed", True)]
    assert (
        count(conn, "select count(*) from core.early_actions where official_action_id is null") == 0
    )
    # The stage change comes from the official record only, and still fires.
    assert ("HR 4464", "stage.changed") in run_events(conn, official)


def test_a_wrong_result_gets_exactly_one_correction(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    live_cursor(conn, NOV19)
    wrong = floor_file("20261119").replace(PASSAGE.encode(), b"400 - 1")
    floor_live(conn, store, serve(date(2026, 11, 19), wrong), NOV19)
    official = billstatus(conn, store, billstatus_file(HR4464), "live")
    corrections = [p for p in payloads(conn, official) if "corrects" in p]
    assert len(corrections) == 1  # the House row and the LOC row: one correction, not two
    (c,) = corrections
    assert PASSAGE in c["description"]
    assert c["corrects"]["source_label"] == "House Clerk floor summary"
    assert "400 - 1" in c["corrects"]["description"]
    assert [k for k in keys(conn, official) if k.startswith("early-correction:")] != []
    assert early_rows(conn) == [("2026-11-19", "final", "corrected", True)]


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr4464_before_the_vote(), "backfill")
    result = run_live(conn, serve(date(2026, 11, 19), floor_file("20261119")), store, now=NOV19)
    assert_silent_backfill(conn, result)
    assert early_rows(conn) == [("2026-11-19", "final", "pending", False)]
    # No alert went out, so the official action alerts as usual.
    official = billstatus(conn, store, billstatus_file(HR4464), "live")
    texts = [p["description"] for p in payloads(conn, official)]
    assert any(PASSAGE in t for t in texts)
    assert early_rows(conn) == [("2026-11-19", "final", "confirmed", False)]


def test_a_result_after_billstatus_is_no_news(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, billstatus_file(HR4464), "backfill")
    live_cursor(conn, NOV19)
    result = floor_live(conn, store, serve(date(2026, 11, 19), floor_file("20261119")), NOV19)
    assert_idempotent(conn, result)
    assert early_rows(conn) == [("2026-11-19", "final", "confirmed", False)]


def test_a_bill_kestrel_lacks_is_skipped(conn: Any, store: LocalRawStore) -> None:
    ensure_congress(conn, 119)
    conn.commit()
    live_cursor(conn, NOV19)
    now = datetime(2026, 11, 17, 23, 0, tzinfo=UTC)
    result = floor_live(conn, store, serve(date(2026, 11, 17), floor_file("20261117")), now)
    assert_idempotent(conn, result)
    assert result.counts["unknown_bill"] == 8


def test_a_day_with_no_sitting_and_an_unfinished_day(conn: Any, store: LocalRawStore) -> None:
    add_bill(conn, "HR", 4464, "H.R. 4464")
    nov20 = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)  # 11:30 PM on the 19th, Eastern
    # The 19th still sitting at 11:30 PM: the Clerk has not marked it finished.
    sitting = (
        floor_file("20261119")
        .replace(b"<legislative_day_finished", b"<legislative_day_finished_x")
        .replace(b"</legislative_day_finished>", b"</legislative_day_finished_x>")
    )
    live_cursor(conn, NOV19)
    floor_live(conn, store, serve(date(2026, 11, 19), sitting), nov20)
    assert cursor_of(conn, SOURCE)["days"]["2026-11-19"]["finished"] is False
    # After midnight the runner reads the 19th again (it is unfinished) and the 20th (no file).
    after = datetime(2026, 11, 20, 5, 30, tzinfo=UTC)
    client = ReplayHttp(
        {
            floor_url(date(2026, 11, 19)): Recorded(floor_file("20261119"), "text/xml"),
            floor_url(date(2026, 11, 20)): Recorded(b"Not Found", "text/html", status=404),
        }
    )
    result = floor_live(conn, store, client, after)
    assert client.urls == [floor_url(date(2026, 11, 19)), floor_url(date(2026, 11, 20))]
    assert result.counts["no_file"] == 1
    assert cursor_of(conn, SOURCE)["days"]["2026-11-19"]["finished"] is True


# --- roll calls ----------------------------------------------------------------------------------


def votes_cursor(conn: Any, house_last: int) -> None:
    save_cursor(
        conn,
        VOTES_ADAPTER,
        US,
        Cursor(
            {
                "house": {"year": 2026, "last": house_last},
                "senate": {"congress": 119, "session": 2, "last": 272},
                "retry": {},
            }
        ),
    )
    conn.commit()


def senate_menu(etag: str | None) -> ReplayHttp:
    body = (K07 / "senate" / "vote_menu_119_2.xml").read_bytes()
    return ReplayHttp({senate_menu_url(119, 2): Recorded(body, "application/xml", etag=etag)})


def test_house_roll_calls_follow_the_floor_file(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, billstatus_file(HR4464), "backfill")
    live_cursor(conn, NOV19)
    floor_live(conn, store, serve(date(2026, 11, 19), floor_file("20261119")), NOV19)
    votes_cursor(conn, 325)
    house = house_clerk(326, 327)
    result = run_votes(
        conn, house, senate_menu(None), store, today=date(2026, 11, 19), now=NOV19, sleep=print
    )
    assert result.status == "succeeded", result.errors
    # Up to 327, the highest roll call the floor file names: no probe of 328.
    assert house.calls == [house_url(2026, 326), house_url(2026, 327)]
    assert ("HR 4464", "vote.recorded") in run_events(conn, result.run_id)


def test_a_stale_floor_cursor_falls_back_to_the_blind_probe(
    conn: Any, store: LocalRawStore
) -> None:
    save_cursor(
        conn,
        SOURCE,
        US,
        Cursor({"days": {}, "rolls": {"2026": 326}, "checked_at": NOV19.isoformat()}),
    )
    votes_cursor(conn, 325)
    house = house_clerk(326, 327)
    later = NOV19 + timedelta(hours=2)
    run_votes(conn, house, senate_menu(None), store, today=date(2026, 11, 19), now=later)
    assert house.calls == [house_url(2026, n) for n in (326, 327, 328)]


def test_the_senate_menu_is_read_with_a_conditional_get(conn: Any, store: LocalRawStore) -> None:
    votes_cursor(conn, 327)
    senate = senate_menu('"menu-1"')
    first = run_votes(conn, house_clerk(), senate, store, today=date(2026, 11, 20), now=NOV19)
    assert first.status == "succeeded", first.errors
    raws = count(conn, "select count(*) from ingest.raw_objects where source = 'senate-lis'")
    assert raws == 1
    assert cursor_of(conn, VOTES_ADAPTER)["menus"][senate_menu_url(119, 2)]["etag"] == '"menu-1"'
    second = run_votes(conn, house_clerk(), senate, store, today=date(2026, 11, 20), now=NOV19)
    assert second.status == "succeeded", second.errors
    assert second.counts["menu_unchanged"] == 1
    # A 304 stores nothing (rule 4).
    assert count(conn, "select count(*) from ingest.raw_objects where source = 'senate-lis'") == 1
