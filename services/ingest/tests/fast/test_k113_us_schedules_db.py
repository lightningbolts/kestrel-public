"""K-113 House floor schedule and committee meetings against a scratch database (decision 0253).

Every response is replayed from tests/fixtures/us_schedules, recorded once on 2026-11-27 from
docs.house.gov and senate.gov; no test calls a live source (rule 14). The sources keep no
history, so each earlier state a test needs is made from the recorded file inside the test:

* Bills This Week of Nov 30 as first published (Nov 24): the file without the items its
  `publish-date` stamps show were added on Nov 25.
* The Rules Committee's Nov 30 meeting before its last edit: the same XML at 3:00 PM and with
  its last two measures taken out, and the feed's `pubDate` set back.
* The Senate list before and after a meeting is added or dropped: the recorded list with one
  `<meeting>` taken out.

The bills are seeded as BILLSTATUS would hold them; this adapter never makes a bill.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.us_schedules.live import run_live
from kestrel_ingest.adapters.us_schedules.parse import SENATE_URL, SOURCE, feed_url
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.congress.identity import parse_congress_bill_id
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "us_schedules"
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)  # Friday, 10 AM Eastern
WEEK = "https://docs.house.gov/floor/Download.aspx?file=/billsthisweek/20261130/20261130.xml"
RULES = "https://docs.house.gov/Meetings/RU/RU00/20261130/118863/HMTG-119-RU00-20261130.xml"
HELD = [
    "H.R. 2347",
    "H.R. 11142",
    "H.R. 3495",
    "H.R. 5267",
    "H.R. 2332",
    "S. 3296",
    "S. 5289",
    "S. 5239",
]


# --- fixtures ------------------------------------------------------------------------------------


def recorded() -> dict[str, Recorded]:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    routes = {}
    for url, e in manifest.items():
        body = gzip.decompress((FIXTURES / e["file"]).read_bytes()) if "file" in e else b""
        routes[url] = Recorded(
            body, e.get("media_type") or "text/xml", e.get("etag"), e.get("last_modified")
        )
    return routes


def week_as_first_published(body: bytes) -> bytes:
    first = re.search(rb'orig-publish-date="([^"]+)"', body)
    assert first is not None
    out = re.sub(
        rb"\s*<floor-item [^>]*publish-date=\"(?P<p>[^\"]+)\">.*?</floor-item>",
        lambda m: m[0] if m["p"] <= first[1] else b"",
        body,
        flags=re.S,
    )
    assert out.count(b"<floor-item ") == 19
    return out


def rules_before_the_edit(body: bytes) -> bytes:
    """The Rules meeting at 3:00 PM with only its first two measures."""
    docs = list(re.finditer(rb"\s*<meeting-document type=\"BR\".*?</meeting-document>", body, re.S))
    names = [re.search(rb"<description>(.*?)</description>", d[0], re.S)[1] for d in docs]  # type: ignore[index]
    cut = [d for d, n in zip(docs, names, strict=True) if b"5267" in n or b"3495" in n]
    for d in reversed(cut):  # their "::" report lines stay; they name no measure
        body = body[: d.start()] + body[d.end() :]
    return body.replace(b"<start-time>16:00:00</start-time>", b"<start-time>15:00:00</start-time>")


def without_meeting(body: bytes, identifier: str) -> bytes:
    out = re.sub(
        rb"\s*<meeting>\s*<identifier>" + identifier.encode() + rb"</identifier>.*?</meeting>",
        b"",
        body,
        flags=re.S,
    )
    assert out != body
    return out


def seed_bills(conn: Any, identifiers: list[str]) -> None:
    ensure_congress(conn, 119)
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '119'", (US,)
    )
    session_id = cur.fetchone()[0]
    for raw in identifiers:
        bill = parse_congress_bill_id(raw)
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (US, session_id, bill.chamber_id, bill.bill_type, bill.base_number, bill.identifier,
             f"Title of {bill.identifier}"),
        )  # fmt: skip
    conn.commit()


def run(conn: Any, store: LocalRawStore, routes: dict[str, Recorded], now: datetime) -> Any:
    return run_live(conn, ReplayHttp(routes), store, now=now)


def hearing(conn: Any, source_key: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.kind, c.source_key,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (source_key,),
    )
    row = cur.fetchone()
    conn.commit()
    return tuple(row)


def events_of(conn: Any, run_id: int) -> list[tuple[str, str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, e.type, e.payload->>'hearing' from core.bill_events e"
        " join core.bills b on b.id = e.bill_id where e.run_id = %s order by 3, 1, 2",
        (run_id,),
    )
    rows = [(str(r[0]), str(r[1]), str(r[2])) for r in cur.fetchall()]
    conn.commit()
    return rows


# --- tests ---------------------------------------------------------------------------------------


def test_a_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    result = run(conn, store, routes, NOW)
    assert_silent_backfill(conn, result)
    # No event, so no delivery: every delivery comes from one event (rule 5).
    assert count(conn, "select count(*) from core.event_keys") == 0
    assert count(conn, "select count(*) from ingest.jobs where kind = 'match_event'") == 0
    # 2 weeks, the Senate list, 23 feeds, and the 12 meetings dated from Nov 26 on.
    assert result.counts["requests"] == 2 + 1 + 23 + 12
    assert result.counts["weeks_unposted"] == 1  # the Thanksgiving week has no file
    floor = hearing(conn, f"{SOURCE}:house-floor:2026-11-30")
    assert floor[0] == "scheduled" and floor[2] == "floor"
    assert floor[4] == ["H.R. 2332", "S. 3296", "H.R. 2347", "H.R. 11142", "H.R. 3495", "H.R. 5267"]
    rules = hearing(conn, f"{SOURCE}:house:118863")
    assert rules[1] == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    assert rules[3] == "govinfo/hsru00"
    assert rules[4] == ["H.R. 2347", "H.R. 11142", "H.R. 3495", "H.R. 5267"]
    assert hearing(conn, f"{SOURCE}:senate:338905")[4] == ["S. 5289"]
    assert hearing(conn, f"{SOURCE}:house:119610")[0] == "cancelled"  # postponed
    # A floor line about a bill Kestrel lacks keeps its text, with no bill.
    assert (
        count(
            conn,
            "select count(*) from core.hearing_items i join core.hearings h on h.id = i.hearing_id"
            " where h.source_key = %s and i.bill_id is null and i.description like 'H.R. 3100 %%'",
            f"{SOURCE}:house-floor:2026-11-30",
        )
        == 1
    )
    # A hearing on a subject keeps the subject as its one line.
    assert (
        count(
            conn,
            "select count(*) from core.hearing_items i join core.hearings h on h.id = i.hearing_id"
            " where h.source_key = %s and i.description like '%%Surveillance%%'",
            f"{SOURCE}:house:119621",
        )
        == 1
    )


def test_the_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    run(conn, store, routes, NOW)
    raws = count(conn, "select count(*) from ingest.raw_objects")
    hearings = count(conn, "select count(*) from core.hearings")
    # 20 minutes on: the weeks, the Senate list (a 304), and every feed are read again.
    again = run(conn, store, routes, NOW + timedelta(minutes=20))
    assert_idempotent(conn, again)
    assert again.counts["requests"] == 2 + 1 + 23  # no meeting XML: no pubDate moved
    assert count(conn, "select count(*) from ingest.raw_objects") == raws  # rule 4
    assert count(conn, "select count(*) from core.hearings") == hearings
    # 5 minutes later the House feeds are not due: only the weeks and the Senate list.
    third = run(conn, store, routes, NOW + timedelta(minutes=25))
    assert third.counts["requests"] == 3
    assert run_events(conn, third.run_id) == []


def test_a_bills_this_week_update_alerts_the_added_bills(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    real = routes[WEEK].body
    routes[WEEK] = Recorded(week_as_first_published(real), "text/xml")
    run(conn, store, routes, NOW)
    routes[WEEK] = Recorded(real, "text/xml")
    result = run(conn, store, routes, NOW + timedelta(minutes=5))
    floor = f"{SOURCE}:house-floor:2026-11-30"
    assert events_of(conn, result.run_id) == [
        ("H.R. 11142", "hearing.scheduled", floor),
        ("H.R. 2347", "hearing.scheduled", floor),
        ("H.R. 3495", "hearing.scheduled", floor),
        ("H.R. 5267", "hearing.scheduled", floor),
    ]
    assert_changes(
        conn,
        result,
        [(b, "hearing.scheduled") for b in ("HR 11142", "HR 2347", "HR 3495", "HR 5267")],
    )
    cur = conn.cursor()
    cur.execute(
        "select e.payload from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where e.run_id = %s and b.identifier = 'H.R. 2347'",
        (result.run_id,),
    )
    payload = cur.fetchone()[0]
    conn.commit()
    assert payload["kind"] == "floor" and payload["source"] == SOURCE
    assert payload["starts_at"] == "2026-11-30T00:00:00-05:00"


def test_a_bill_dropped_from_the_floor_week_alerts_once(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    real = routes[WEEK].body
    run(conn, store, routes, NOW)
    dropped = re.sub(
        rb'(<floor-item id="409849" add-date="[^"]+" remove-date=")(")',
        rb"\g<1>2026-11-27T09:00:00.000\2",
        real,
    )
    assert dropped != real
    routes[WEEK] = Recorded(dropped, "text/xml")
    result = run(conn, store, routes, NOW + timedelta(minutes=5))
    assert_changes(conn, result, [("HR 2332", "hearing.changed")])
    assert "H.R. 2332" not in hearing(conn, f"{SOURCE}:house-floor:2026-11-30")[4]
    again = run(conn, store, routes, NOW + timedelta(minutes=10))
    assert_idempotent(conn, again)


def test_an_edited_house_meeting(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    real_meeting = routes[RULES].body
    real_feed = routes[feed_url("RU00")].body
    routes[RULES] = Recorded(rules_before_the_edit(real_meeting), "text/xml")
    routes[feed_url("RU00")] = Recorded(
        real_feed.replace(b"Wed, 25 Nov 2026 16:59:27 GMT", b"Wed, 25 Nov 2026 15:10:00 GMT"),
        "text/xml",
    )
    run(conn, store, routes, NOW)
    key = f"{SOURCE}:house:118863"
    assert hearing(conn, key)[4] == ["H.R. 2347", "H.R. 11142"]
    routes[RULES] = Recorded(real_meeting, "text/xml")
    routes[feed_url("RU00")] = Recorded(real_feed, "text/xml")
    result = run(conn, store, routes, NOW + timedelta(minutes=15))
    # The new time tells the bills already on the agenda; the added bills are scheduled. The
    # floor week names these bills too, but it did not change, so it sends nothing.
    assert events_of(conn, result.run_id) == [
        ("H.R. 11142", "hearing.changed", key),
        ("H.R. 2347", "hearing.changed", key),
        ("H.R. 3495", "hearing.scheduled", key),
        ("H.R. 5267", "hearing.scheduled", key),
    ]
    assert result.counts["requests"] == 2 + 1 + 23 + 1  # one meeting XML, the one that moved
    assert hearing(conn, key)[1] == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    assert hearing(conn, key)[4] == ["H.R. 2347", "H.R. 11142", "H.R. 3495", "H.R. 5267"]


def test_senate_meetings_added_and_cancelled(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    real = routes[SENATE_URL]
    routes[SENATE_URL] = Recorded(without_meeting(real.body, "338905"), "text/xml", '"a"')
    run(conn, store, routes, NOW)
    assert count(conn, "select count(*) from core.hearings where source_key like %s",
                 f"{SOURCE}:senate:%") == 14  # fmt: skip
    routes[SENATE_URL] = real
    added = run(conn, store, routes, NOW + timedelta(minutes=5))
    assert events_of(conn, added.run_id) == [
        ("S. 5289", "hearing.scheduled", f"{SOURCE}:senate:338905")
    ]
    # The Governmental Affairs business meeting on S. 5239 leaves the list before Dec 1.
    routes[SENATE_URL] = Recorded(without_meeting(real.body, "338902"), "text/xml", '"b"')
    gone = run(conn, store, routes, NOW + timedelta(minutes=10))
    assert events_of(conn, gone.run_id) == [
        ("S. 5239", "hearing.changed", f"{SOURCE}:senate:338902")
    ]
    assert hearing(conn, f"{SOURCE}:senate:338902")[0] == "cancelled"
    # It comes back: one change, back to scheduled.
    routes[SENATE_URL] = real
    back = run(conn, store, routes, NOW + timedelta(minutes=15))
    assert hearing(conn, f"{SOURCE}:senate:338902")[0] == "scheduled"
    assert run_events(conn, back.run_id) == [("S 5239", "hearing.changed")]


def test_a_bad_payload_is_logged_and_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed_bills(conn, HELD)
    routes = recorded()
    routes[RULES] = Recorded(
        routes[RULES].body.replace(b"<current-status>S<", b"<current-status>Z<"), "text/xml"
    )
    result = run(conn, store, routes, NOW)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["meeting/118863"]
    assert count(conn, "select count(*) from core.hearings where source_key = %s",
                 f"{SOURCE}:house:118863") == 0  # fmt: skip
    # The feed is read again on the next sweep, so the meeting is not lost.
    routes = recorded()
    later = run(conn, store, routes, NOW + timedelta(minutes=15))
    assert later.status == "succeeded"
    assert hearing(conn, f"{SOURCE}:house:118863")[4] == [
        "H.R. 2347",
        "H.R. 11142",
        "H.R. 3495",
        "H.R. 5267",
    ]
