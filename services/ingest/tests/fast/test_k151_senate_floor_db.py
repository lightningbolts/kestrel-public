"""K-151 Senate LIS floor results against a scratch database (decision 0244).

The floor files were recorded once from `senate.gov/legislative/LIS/floor_activity/`
(tests/fixtures/us_senate_floor). The official record is the recorded BILLSTATUS file of
H.R. 2347 (tests/fixtures/k07), which holds the same four Senate votes the November 9, 10, 18 and
19 files report; the press gallery posts (tests/fixtures/us_senate_press) report them too. The
bill is first stored as it stood before those votes. No test calls a live source (rule 14).

Checked here: a result alerts once and names LIS; an edited file does not alert twice;
BILLSTATUS confirms a result without a second alert, or corrects it with exactly one; a result
BILLSTATUS already has is no news; a first run is a silent backfill; the same file twice writes
nothing; and LIS settles a press gallery hint, and a later gallery line, without a second alert.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.us_senate_floor.live import _days, run_live
from kestrel_ingest.adapters.us_senate_floor.parse import SOURCE, floor_url
from kestrel_ingest.adapters.us_senate_press.live import run_live as press_run
from kestrel_ingest.adapters.us_senate_press.parse import SOURCE as PRESS_SOURCE

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import save_cursor
from test_k07_live_db import billstatus_file

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)
from fast.test_k151_senate_press_db import (
    HR2347,
    billstatus,
    hr2347_before_the_votes,
    keys,
    listing,
    payloads,
    post_json,
)

FLOOR = Path(__file__).resolve().parents[1] / "fixtures" / "us_senate_floor"
# Each file is read the next morning, 10 AM Eastern.
MORNING = {
    "20261109": datetime(2026, 11, 10, 15, 0, tzinfo=UTC),
    "20261110": datetime(2026, 11, 11, 15, 0, tzinfo=UTC),
    "20261118": datetime(2026, 11, 19, 15, 0, tzinfo=UTC),
    "20261119": datetime(2026, 11, 20, 15, 0, tzinfo=UTC),
}
PASSAGE = "Yea-Nay Vote. 62 - 33"
PRESS_NOW = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)


def floor_file(name: str) -> bytes:
    return gzip.decompress((FLOOR / f"floor-{name}.xml.gz").read_bytes())


def not_found() -> bytes:
    """senate.gov's "file not found" page, which a day not posted yet redirects to."""
    return gzip.decompress((FLOOR / "missing-20261127.htm.gz").read_bytes())


def serve(name: str, body: bytes | None = None, etag: str | None = None) -> ReplayHttp:
    """The morning after `name`: its file (the recorded one, or `body`), and the not-found page
    for the other days the runner reads."""
    today = MORNING[name].date()
    routes = {floor_url(d): Recorded(not_found(), "text/html") for d in _days(today)}
    day = date(int(name[:4]), int(name[4:6]), int(name[6:8]))
    routes[floor_url(day)] = Recorded(
        floor_file(name) if body is None else body, "text/xml", etag=etag
    )
    return ReplayHttp(routes)


def live_cursor(conn: Any) -> None:
    """A cursor from an earlier run that saw none of these files, so the next run is live."""
    earlier = datetime(2026, 11, 1, tzinfo=UTC).isoformat()
    save_cursor(conn, SOURCE, US, Cursor({"days": {}, "checked_at": earlier}))
    conn.commit()


def floor_live(
    conn: Any, store: LocalRawStore, name: str, body: bytes | None = None, etag: str | None = None
) -> RunResult:
    result = run_live(conn, serve(name, body, etag), store, now=MORNING[name])
    assert result is not None and result.status == "succeeded", result and result.errors
    return result


def press_live(conn: Any, store: LocalRawStore, post: dict[str, Any]) -> RunResult:
    result = press_run(conn, listing(post), store, now=PRESS_NOW)
    assert result is not None and result.status == "succeeded", result and result.errors
    return result


def press_cursor(conn: Any) -> None:
    cursor = Cursor({"sha": "", "posts": {}, "checked_at": PRESS_NOW.isoformat()})
    save_cursor(conn, PRESS_SOURCE, US, cursor)
    conn.commit()


def rows(conn: Any) -> list[tuple[str, str, str, str, bool]]:
    cur = conn.cursor()
    cur.execute(
        "select source, acted_on::text, family, status, announced from core.early_actions"
        " order by acted_on, family, source"
    )
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out  # type: ignore[return-value]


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


def without_document(body: bytes, docnum: str) -> bytes:
    """The file with one measure's document taken out: the file as LIS first posted it, before
    an edit added that measure. Made from the recorded file; LIS keeps no history."""
    text = body.decode()
    start = text.index(f"<docnum> {docnum}</docnum>")
    open_at = text.rindex("<document>", 0, start)
    close_at = text.index("</document>", start) + len("</document>")
    return (text[:open_at] + text[close_at:]).encode()


# --- the floor runner ----------------------------------------------------------------------------


def test_a_result_alerts_once_and_names_lis(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    result = floor_live(conn, store, "20261119")
    assert_changes(conn, result, [("HR 2347", "action.added")])
    assert keys(conn, result.run_id) == ["early:us-senate-floor:2026-11-19:final:yes"]
    (payload,) = payloads(conn, result.run_id)
    assert payload["official"] is True
    assert "note" not in payload  # LIS is the Senate's own record
    assert payload["source_label"] == "Senate floor activity file"
    assert payload["counts"] == {"yea": 62, "nay": 33}
    assert payload["chamber_id"] == "us-upper"
    assert payload["description"].startswith("Passed Senate with an amendment")
    # The three other days were not posted: nothing stored for them. The file was stored raw
    # before it was parsed (rule 3).
    assert result.counts["no_file"] == 3
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 1


def test_an_edited_file_does_not_alert_twice(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    add_bill(conn, "HR", 973, "H.R. 973")
    live_cursor(conn)
    real = floor_file("20261119")
    first = without_document(real, "H.R. 2347")
    assert b"H.R. 2347" not in first
    posted = floor_live(conn, store, "20261119", first, '"a"')
    assert_changes(conn, posted, [("HR 973", "action.added")])
    # LIS edits the file and adds H.R. 2347: only the new result alerts.
    edited = floor_live(conn, store, "20261119", real, '"b"')
    assert_changes(conn, edited, [("HR 2347", "action.added")])
    # Another edit changes the tally only: no second alert. The row keeps the tally subscribers
    # were sent, so BILLSTATUS is compared with what they saw (decision 0152).
    again = floor_live(conn, store, "20261119", real.replace(b"62 - 33", b"62 - 34"), '"c"')
    assert_idempotent(conn, again)
    assert again.counts["files_changed"] == 1
    assert count(conn, "select count(*) from core.early_actions where nays = 33") == 1
    assert count(conn, "select count(*) from core.early_actions where nays = 34") == 0


def test_the_same_file_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    client = serve("20261119", etag='"417d-660b626eea72d"')
    run_live(conn, client, store, now=MORNING["20261119"])
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)
    # With the ETag, the second poll is a 304.
    again = run_live(conn, client, store, now=MORNING["20261119"] + timedelta(minutes=15))
    assert again is not None
    assert_idempotent(conn, again)
    assert again.counts["unchanged"] == 1 and again.counts["changed"] == 0
    # The same bytes under a new ETag: the bytes are compared, and still nothing.
    third = floor_live(conn, store, "20261119", None, '"new"')
    assert_idempotent(conn, third)
    assert third.counts["changed"] == 0
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == raws


def test_billstatus_confirms_results_without_a_second_alert(
    conn: Any, store: LocalRawStore
) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    for name in MORNING:
        floor_live(conn, store, name)
    assert [r[3:] for r in rows(conn)] == [("pending", True)] * 4
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    added = payloads(conn, official)
    texts = [p["description"] for p in added]
    # The four votes LIS announced write no action.added; the other new actions still do.
    for tally in ("73 - 25", "62 - 21", "65 - 31", "62 - 33"):
        assert not any(f"Yea-Nay Vote. {tally}" in t for t in texts), tally
    assert any(t.startswith("Motion to waive") for t in texts)
    assert not any("corrects" in p for p in added)
    assert rows(conn) == [
        ("us-senate-floor", "2026-11-09", "cloture_proceed", "confirmed", True),
        ("us-senate-floor", "2026-11-10", "proceed", "confirmed", True),
        ("us-senate-floor", "2026-11-18", "cloture", "confirmed", True),
        ("us-senate-floor", "2026-11-19", "final", "confirmed", True),
    ]
    assert (
        count(conn, "select count(*) from core.early_actions where official_action_id is null") == 0
    )
    # Stage changes come from the official record only, and still fire.
    assert ("HR 2347", "stage.changed") in run_events(conn, official)


def test_a_wrong_result_gets_exactly_one_correction(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    floor_live(conn, store, "20261119", floor_file("20261119").replace(b"62 - 33", b"61 - 34"))
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    corrections = [p for p in payloads(conn, official) if "corrects" in p]
    assert len(corrections) == 1  # the Senate row and the LOC row: one correction, not two
    (c,) = corrections
    assert PASSAGE in c["description"]
    assert c["corrects"]["source_label"] == "Senate floor activity file"
    assert "61 - 34" in c["corrects"]["description"]
    assert ("us-senate-floor", "2026-11-19", "final", "corrected", True) in rows(conn)


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    result = run_live(conn, serve("20261119"), store, now=MORNING["20261119"])
    assert_silent_backfill(conn, result)
    assert rows(conn) == [("us-senate-floor", "2026-11-19", "final", "pending", False)]
    # No alert went out, so the official action alerts as usual.
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    texts = [p["description"] for p in payloads(conn, official)]
    assert any(PASSAGE in t for t in texts)
    assert rows(conn) == [("us-senate-floor", "2026-11-19", "final", "confirmed", False)]


def test_a_result_billstatus_already_has_is_no_news(conn: Any, store: LocalRawStore) -> None:
    # BILLSTATUS is often first: the audit saw it beat the LIS file by an hour (decision 0151).
    billstatus(conn, store, billstatus_file(HR2347), "backfill")
    live_cursor(conn)
    result = floor_live(conn, store, "20261119")
    assert_idempotent(conn, result)
    assert rows(conn) == [("us-senate-floor", "2026-11-19", "final", "confirmed", False)]


def test_a_bill_kestrel_lacks_is_skipped(conn: Any, store: LocalRawStore) -> None:
    ensure_congress(conn, 119)
    conn.commit()
    live_cursor(conn)
    result = floor_live(conn, store, "20261119")
    assert_idempotent(conn, result)
    assert result.counts["unknown_bill"] == 18


def test_a_morning_before_the_file_is_posted_stores_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    live_cursor(conn)
    today = MORNING["20261119"].date()
    client = ReplayHttp({floor_url(d): Recorded(not_found(), "text/html") for d in _days(today)})
    result = run_live(conn, client, store, now=MORNING["20261119"])
    assert result is not None and result.status == "succeeded", result.errors
    assert_idempotent(conn, result)
    assert result.counts["no_file"] == 4
    assert client.urls == [floor_url(d) for d in _days(today)]  # never today's file
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 0


# --- with the press gallery's hints ---------------------------------------------------------------


def test_lis_confirms_a_press_hint_without_a_second_alert(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    press_cursor(conn)
    live_cursor(conn)
    sent = press_live(conn, store, post_json("post-91402.json.gz"))
    assert keys(conn, sent.run_id) == ["early:us-senate-press:2026-11-19:final:yes"]
    # The next morning LIS carries the same passage: no second alert.
    lis = floor_live(conn, store, "20261119")
    assert_idempotent(conn, lis)
    assert rows(conn) == [
        ("us-senate-floor", "2026-11-19", "final", "pending", True),
        ("us-senate-press", "2026-11-19", "final", "confirmed", True),
    ]
    # Then BILLSTATUS: still no second alert for the passage, and LIS's row is confirmed.
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    added = payloads(conn, official)
    assert not any(PASSAGE in p["description"] for p in added)
    assert not any("corrects" in p for p in added)
    assert ("us-senate-floor", "2026-11-19", "final", "confirmed", True) in rows(conn)


def test_lis_corrects_a_wrong_press_hint_once(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    press_cursor(conn)
    live_cursor(conn)
    wrong = post_json("post-91402.json.gz")
    wrong["content"]["rendered"] = wrong["content"]["rendered"].replace("62-33", "61-34")
    press_live(conn, store, wrong)
    lis = floor_live(conn, store, "20261119")
    (c,) = payloads(conn, lis.run_id)
    assert keys(conn, lis.run_id)[0].startswith("early-correction:")
    assert PASSAGE in c["description"]
    assert c["source_label"] == "Senate floor activity file"
    assert c["corrects"]["source_label"] == "Senate Periodical Press Gallery"
    assert c["corrects"]["description"].startswith("Passed, 61-34:")
    assert ("us-senate-press", "2026-11-19", "final", "corrected", True) in rows(conn)
    # The email and Slack line reads as a correction, though LIS is itself an early result.
    if EventLine is not None and describe is not None:
        line = EventLine(1, "action.added", c, date(2026, 11, 19), MORNING["20261119"], "Senate")
        text = describe(line, "us", ZoneInfo("America/New_York"))
        assert text.startswith("Correction: Passed Senate with an amendment")
        assert "the Senate Periodical Press Gallery had reported: Passed, 61-34:" in text
    # BILLSTATUS agrees with LIS: nothing more is sent.
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    added = payloads(conn, official)
    assert not any(PASSAGE in p["description"] for p in added)
    assert not any("corrects" in p for p in added)


def test_a_press_line_after_lis_is_no_news(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    press_cursor(conn)
    live_cursor(conn)
    lis = floor_live(conn, store, "20261119")
    assert run_events(conn, lis.run_id) == [("HR 2347", "action.added")]
    press = press_live(conn, store, post_json("post-91402.json.gz"))
    assert ("HR 2347", "action.added") not in run_events(conn, press.run_id)
    assert ("us-senate-press", "2026-11-19", "final", "confirmed", False) in rows(conn)


def test_a_backfill_leaves_press_hints_to_billstatus(conn: Any, store: LocalRawStore) -> None:
    billstatus(conn, store, hr2347_before_the_votes(), "backfill")
    press_cursor(conn)
    wrong = post_json("post-91402.json.gz")
    wrong["content"]["rendered"] = wrong["content"]["rendered"].replace("62-33", "61-34")
    press_live(conn, store, wrong)
    # LIS's first run is a backfill: it sends nothing and settles nothing (rule 5).
    first = run_live(conn, serve("20261119"), store, now=MORNING["20261119"])
    assert_silent_backfill(conn, first)
    assert ("us-senate-press", "2026-11-19", "final", "pending", True) in rows(conn)
    # BILLSTATUS still corrects what the gallery sent, once.
    official = billstatus(conn, store, billstatus_file(HR2347), "live")
    corrections = [p for p in payloads(conn, official) if "corrects" in p]
    assert len(corrections) == 1
    assert json.dumps(corrections[0]["corrects"]).count("Periodical Press Gallery") == 1
