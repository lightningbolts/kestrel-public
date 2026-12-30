"""K-151 Senate press gallery hints against a scratch database (decision 0152).

The hints come from floor-log posts recorded once (tests/fixtures/us_senate_press); the official
record is the recorded BILLSTATUS file of H.R. 2347 (tests/fixtures/k07), which holds the same
four Senate votes. The bill is first stored as it stood before those votes: the same file with
its actions from November 9, 2026 on taken out. No test calls a live source (rule 14).

Checked here: a hint alerts once and names its source; an edited post does not alert twice; the
official action confirms a hint without a second alert, or corrects it with exactly one; a first
run is a silent backfill; and a poll that finds the same list writes nothing.
"""

from __future__ import annotations

import gzip
import json
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.us_senate_press.live import _bill, run_live
from kestrel_ingest.adapters.us_senate_press.parse import LIST_URL, SOURCE, hints, parse_posts
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.congress.live import BILLSTATUS_ADAPTER, BillstatusAdapter
from kestrel_ingest.congress.votes import TZ
from kestrel_ingest.pipeline.adapter import Cursor, RawRef
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import finish_run, save_cursor, start_run
from test_k07_live_db import Fixtures, bill_url, billstatus_file
from wa_wslws.conftest import connect

from fast.kit import Recorded, ReplayHttp, assert_silent_backfill, count, run_events

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PRESS = FIXTURES / "us_senate_press"
HR2347 = "BILLSTATUS-119hr2347.xml"
NOW = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)
FIRST_DAY = "2026-11-09"


# --- fixtures ------------------------------------------------------------------------------------


def post_json(name: str) -> dict[str, Any]:
    return json.loads(gzip.decompress((PRESS / name).read_bytes()))


def listing(*posts: dict[str, Any]) -> ReplayHttp:
    """The live list, as the gallery would serve it with these posts in it."""
    body = json.dumps(list(posts), ensure_ascii=False).encode()
    return ReplayHttp({LIST_URL: Recorded(body)})


def hr2347_before_the_votes() -> bytes:
    """The recorded BILLSTATUS file with its actions from November 9, 2026 on taken out."""
    root = ET.fromstring(billstatus_file(HR2347))
    actions = root.find("./bill/actions")
    assert actions is not None
    for item in list(actions):
        if (item.findtext("actionDate") or "") >= FIRST_DAY:
            actions.remove(item)
    return ET.tostring(root, encoding="utf-8")


def billstatus(conn: Any, store: LocalRawStore, body: bytes, kind: str) -> int:
    """Commit H.R. 2347 from `body` in a run of `kind`; returns the run id."""
    ensure_congress(conn, 119)
    conn.commit()
    url = bill_url(HR2347)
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


def live_cursor(conn: Any) -> None:
    """A cursor from an earlier run that saw none of these posts, so the next run is live."""
    save_cursor(conn, SOURCE, US, Cursor({"sha": "", "posts": {}, "checked_at": NOW.isoformat()}))


def hints_live(conn: Any, store: LocalRawStore, *names: str) -> RunResult:
    for name in names:
        result = run_live(conn, listing(post_json(name)), store, now=NOW)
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


# --- tests ---------------------------------------------------------------------------------------


def test_each_hint_alerts_once_and_names_its_source(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    result = hints_live(conn, store, "post-91347.json.gz")
    assert run_events(conn, result.run_id) == [("HR 2347", "action.added")]
    assert keys(conn, result.run_id) == ["early:us-senate-press:2026-11-09:cloture_proceed:yes"]
    (payload,) = payloads(conn, result.run_id)
    assert payload["official"] is False
    assert payload["source_label"] == "Senate Periodical Press Gallery"
    assert payload["note"] == "Not yet the official record"
    assert payload["counts"] == {"yea": 73, "nay": 25}
    assert payload["chamber_id"] == "us-upper"
    # The raw list was stored before it was parsed (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 1


def test_an_edited_post_does_not_alert_twice(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    # S. 1135 passed by unanimous consent in the first published post; Kestrel holds it.
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'us-upper', 'S', 1135, 'S. 1135', 'Bonneville Shoreline Trail',"
        " 'in_committee', '\\x00', now() from core.sessions"
        " where jurisdiction_id = %s and identifier = '119'",
        (US, US),
    )
    conn.commit()
    live_cursor(conn)
    first = hints_live(conn, store, "post-91402.first.json.gz")
    assert run_events(conn, first.run_id) == [("S 1135", "action.added")]
    # The gallery edits the post: a new modified_gmt, the same S. 1135 line, and the H.R. 2347
    # passage added. Only the new line alerts.
    edited = hints_live(conn, store, "post-91402.json.gz")
    assert run_events(conn, edited.run_id) == [("HR 2347", "action.added")]
    assert keys(conn, edited.run_id) == ["early:us-senate-press:2026-11-19:final:yes"]
    # The same edit with a changed tally only: still no second alert.
    changed = post_json("post-91402.json.gz")
    changed["modified_gmt"] = "2026-11-20T05:00:00"
    changed["content"]["rendered"] = changed["content"]["rendered"].replace("62-33", "62-34")
    again = run_live(conn, listing(changed), store, now=NOW)
    assert again is not None and run_events(conn, again.run_id) == []
    # The row keeps the tally subscribers were sent, for the official record to check.
    assert count(conn, "select count(*) from core.early_actions where nays = 34") == 0
    assert count(conn, "select count(*) from core.early_actions where nays = 33") == 1


def test_the_same_list_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    hints_live(conn, store, "post-91355.json.gz")
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)
    second = hints_live(conn, store, "post-91355.json.gz")
    assert run_events(conn, second.run_id) == []
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == raws
    assert second.counts["changed"] == 0


def test_the_official_record_confirms_hints_without_a_second_alert(
    conn: Any, store: LocalRawStore
) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    hints_live(
        conn,
        store,
        "post-91347.json.gz",
        "post-91355.json.gz",
        "post-91392.json.gz",
        "post-91402.json.gz",
    )
    assert [r[2] for r in early_rows(conn)] == ["pending"] * 4
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    added = payloads(conn, official)
    # The four votes the hints announced write no action.added; the other new actions do.
    texts = [p["description"] for p in added]
    assert not any("Yea-Nay Vote. 73 - 25" in t for t in texts)
    assert not any("Yea-Nay Vote. 62 - 21" in t for t in texts)
    assert not any("Yea-Nay Vote. 65 - 31" in t for t in texts)
    assert not any("Yea-Nay Vote. 62 - 33" in t for t in texts)
    assert any(t.startswith("Motion to waive") for t in texts)  # no hint for the waiver
    assert not any("corrects" in p for p in added)
    assert early_rows(conn) == [
        ("2026-11-09", "cloture_proceed", "confirmed", True),
        ("2026-11-10", "proceed", "confirmed", True),
        ("2026-11-18", "cloture", "confirmed", True),
        ("2026-11-19", "final", "confirmed", True),
    ]
    # Stage changes come from the official record only, and still fire.
    assert ("HR 2347", "stage.changed") in run_events(conn, official)
    assert (
        count(conn, "select count(*) from core.early_actions where official_action_id is null") == 0
    )


def test_a_wrong_hint_gets_exactly_one_correction(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    wrong = post_json("post-91402.json.gz")
    wrong["content"]["rendered"] = wrong["content"]["rendered"].replace("62-33", "61-34")
    run_live(conn, listing(wrong), store, now=NOW)
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    corrections = [p for p in payloads(conn, official) if "corrects" in p]
    # The Senate row and the LOC row both record the passage: one correction, not two.
    assert len(corrections) == 1
    (c,) = corrections
    assert "62 - 33" in c["description"]
    assert c["corrects"]["source_label"] == "Senate Periodical Press Gallery"
    assert c["corrects"]["description"].startswith("Passed, 61-34:")
    assert [k for k in keys(conn, official) if k.startswith("early-correction:")] != []
    assert ("2026-11-19", "final", "corrected", True) in early_rows(conn)


def test_a_silent_tally_fix_still_gets_its_correction(conn: Any, store: LocalRawStore) -> None:
    # The gallery posts 61-34 (the alert goes out), then quietly fixes it to 62-33. The
    # official 62-33 must still correct what subscribers were sent.
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    wrong = post_json("post-91402.json.gz")
    wrong["content"]["rendered"] = wrong["content"]["rendered"].replace("62-33", "61-34")
    sent = run_live(conn, listing(wrong), store, now=NOW)
    assert sent is not None and keys(conn, sent.run_id) != []
    fixed = post_json("post-91402.json.gz")
    fixed["modified_gmt"] = "2026-11-20T05:00:00"
    quiet = run_live(conn, listing(fixed), store, now=NOW)
    assert quiet is not None and run_events(conn, quiet.run_id) == []
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    corrections = [p for p in payloads(conn, official) if "corrects" in p]
    assert len(corrections) == 1
    assert corrections[0]["corrects"]["description"].startswith("Passed, 61-34:")
    assert ("2026-11-19", "final", "corrected", True) in early_rows(conn)


def test_the_press_poll_locks_the_bill_it_writes(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    # A BILLSTATUS commit holds the bill row while it writes and settles. The press poll takes
    # the same lock, so neither misses the other's uncommitted rows and both alert.
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    (p,) = parse_posts(gzip.decompress((PRESS / "post-91402.json.gz").read_bytes()))
    hint = next(h for h in hints(p) if h.bill.identifier == "H.R. 2347")
    other = connect(scratch_db)
    try:
        other.cursor().execute("select id from core.bills for update")
        cur = conn.cursor()
        cur.execute("set lock_timeout = '200ms'")
        with pytest.raises(pg8000.dbapi.DatabaseError, match="lock"):
            _bill(cur, hint)
        conn.rollback()
    finally:
        other.rollback()
        other.close()


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    result = run_live(conn, listing(post_json("post-91347.json.gz")), store, now=NOW)
    assert_silent_backfill(conn, result)
    assert early_rows(conn) == [("2026-11-09", "cloture_proceed", "pending", False)]
    # No alert went out for the hint, so the official action alerts as usual.
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    texts = [p["description"] for p in payloads(conn, official)]
    assert any("Yea-Nay Vote. 73 - 25" in t for t in texts)
    assert early_rows(conn) == [("2026-11-09", "cloture_proceed", "confirmed", False)]


def test_an_edit_after_the_backfill_alerts_only_the_new_line(
    conn: Any, store: LocalRawStore
) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'us-upper', 'S', 1135, 'S. 1135', 'Bonneville Shoreline Trail',"
        " 'in_committee', '\\x00', now() from core.sessions"
        " where jurisdiction_id = %s and identifier = '119'",
        (US, US),
    )
    conn.commit()
    first = run_live(conn, listing(post_json("post-91402.first.json.gz")), store, now=NOW)
    assert_silent_backfill(conn, first)
    # The gallery adds the H.R. 2347 line; S. 1135, read by the backfill, stays silent.
    edited = hints_live(conn, store, "post-91402.json.gz")
    assert run_events(conn, edited.run_id) == [("HR 2347", "action.added")]


def test_a_hint_after_the_official_record_is_no_news(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, billstatus_file(HR2347), "backfill")
    live_cursor(conn)
    result = hints_live(conn, store, "post-91392.json.gz")
    assert run_events(conn, result.run_id) == []
    assert early_rows(conn) == [("2026-11-18", "cloture", "confirmed", False)]


def test_a_bill_kestrel_lacks_is_skipped(conn: Any, store: LocalRawStore) -> None:
    ensure_congress(conn, 119)
    conn.commit()
    live_cursor(conn)
    result = hints_live(conn, store, "post-91402.json.gz")
    assert run_events(conn, result.run_id) == []
    assert result.counts["unknown_bill"] == 13
