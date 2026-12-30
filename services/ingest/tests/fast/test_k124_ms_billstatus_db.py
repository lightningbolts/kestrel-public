"""K-124: the Mississippi fast adapter's runs, on fixtures recorded once from
billstatus.ls.state.ms.us (decision 0165). Nothing here calls the site (rule 14): ReplayHttp
answers only recorded URLs.

The sessions page lists 2026 and 20261E, so both are watched. The 2026 change list is the real
file cut down to the 19 measures whose histories were recorded, so the runner asks for no
history that is not on disk. The before state of the change test is made inside the test from
the real SB 2001 (20261E) history and change list, as `README.md` in the fixture folder says.
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ms_billstatus import live
from kestrel_ingest.adapters.ms_billstatus.parse import HOST, SESSIONS_URL, listing_url
from kestrel_ingest.identity import MS
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ms_billstatus"
LM = {"2026": "Mon, 22 Jun 2026 15:56:51 GMT", "20261E": "Fri, 17 Jul 2026 22:17:11 GMT"}
MISSING = f"{HOST}/2026/pdf/votes/house/1000002.pdf"  # HB 1653's veto line: 404 when recorded
SB2001 = f"{HOST}/20261E/pdf/history/SB/SB2001.xml"
HOUSE_VOTE = f"{HOST}/20261E/pdf/votes/house/0020003.pdf"


def _listing(session: str) -> bytes:
    """The recorded change list, cut to the measures whose histories were recorded."""
    body = gzip.decompress((FIXTURES / session / "allmsrs.xml.gz").read_bytes())
    recorded = {p.stem for p in (FIXTURES / session / "history").glob("*.xml")}
    text = body.decode("latin-1")

    def keep(m: re.Match[str]) -> str:
        link = re.search(r"<ACTIONLINK>[^<]*/(\w+)\.xml</ACTIONLINK>", m[0])
        return m[0] if link and link[1] in recorded else ""

    return re.sub(r"\s*<MSRGROUP>.*?</MSRGROUP>", keep, text, flags=re.S).encode("latin-1")


def recorded_routes() -> dict[str, Recorded]:
    routes = {
        SESSIONS_URL: Recorded((FIXTURES / "sessions.htm").read_bytes(), "text/html"),
        MISSING: Recorded(b"Not Found", "text/html", status=404),
    }
    for session in ("2026", "20261E"):
        routes[listing_url(session)] = Recorded(
            _listing(session), "text/xml", last_modified=LM[session]
        )
        for path in (FIXTURES / session / "history").glob("*.xml"):
            url = f"{HOST}/{session}/pdf/history/{path.stem[:2]}/{path.name}"
            routes[url] = Recorded(path.read_bytes(), "text/xml")
        for path in (FIXTURES / session / "votes").rglob("*.pdf"):
            url = f"{HOST}/{session}/pdf/votes/{path.parent.name}/{path.name}"
            routes[url] = Recorded(path.read_bytes(), "application/pdf")
    return routes


@pytest.fixture
def http() -> Iterator[ReplayHttp]:
    yield ReplayHttp(recorded_routes())


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def ms_bills(conn: Any) -> int:
    return count(conn, "select count(*) from core.bills where jurisdiction_id = %s", MS)


def test_first_run_is_a_silent_backfill(conn: Any, http: ReplayHttp, store: LocalRawStore) -> None:
    result = live.run_live(conn, http, store, now=at("2026-11-27T12:00:00"))
    assert_silent_backfill(conn, result)
    assert result is not None
    assert ms_bills(conn) == 27  # 19 of 2026 and all 8 of 20261E
    assert count(conn, "select count(*) from core.bill_events") == 0  # so no deliveries
    # Every payload was stored raw before it was parsed (rule 3): the page, two lists, 27
    # histories, and 35 roll calls (HB 1653's 36th link answered 404).
    assert (
        count(conn, "select count(*) from ingest.raw_objects where source = 'ms-billstatus'") == 65
    )
    assert result.counts["requests"] == 66
    # The sessions and their dates: the regular session's from the constitution.
    cur = conn.cursor()
    cur.execute(
        "select identifier, kind, start_date::text, end_date::text from core.sessions"
        " where jurisdiction_id = %s order by 1",
        (MS,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        ("2026", "regular", "2026-01-06", "2026-04-05"),
        ("20261E", "special", None, None),
    ]
    conn.commit()
    # Stages from the stage machine, executive action from the history.
    cur.execute(
        "select b.identifier, s.identifier, b.stage, b.executive_action from core.bills b"
        " join core.sessions s on s.id = b.session_id where b.jurisdiction_id = %s"
        " and b.identifier in ('HB 1', 'HB 1648', 'HB 1653', 'SN 1', 'JR 201') order by 2, 1",
        (MS,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        ("HB 1", "2026", "enacted", "signed"),
        ("HB 1648", "2026", "vetoed", "vetoed"),
        ("HB 1653", "2026", "enacted", "partial_veto"),
        ("JR 201", "2026", "dead", None),
        ("SN 1", "2026", "passed_origin", None),
        ("HB 1", "20261E", "enacted", "signed"),
    ]
    conn.commit()
    # Vote sums: every stored roll call's casts by position equal its reported counts.
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s",
            MS,
        )
        == 35
    )
    assert count(conn, "select count(*) from core.vote_tallies where casts_match is not true") == 0


def test_a_quiet_poll_costs_one_request_per_list(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    live.run_live(conn, http, store, sweep=0, now=at("2026-11-27T12:00:00"))
    # Out of session, checked within the day: not due, nothing written.
    assert live.run_live(conn, http, store, sweep=0, now=at("2026-11-27T12:02:00")) is None
    http.urls.clear()
    result = live.run_live(conn, http, store, sweep=0, now=at("2026-11-28T12:00:00"))
    assert_idempotent(conn, result)
    assert result is not None
    # The day's sessions page, then each list with If-Modified-Since: two 304s.
    # (No sweep here: decision 0351's sweep is tested in test_k273_ms_billstatus_incremental.)
    assert http.urls == [SESSIONS_URL, listing_url("2026"), listing_url("20261E")]
    assert result.counts["lists_unchanged"] == 2
    assert result.counts["bills"] == 0


def test_the_same_payloads_twice_write_nothing(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    live.run_live(conn, http, store, now=at("2026-11-27T12:00:00"))
    # Forget what the lists showed and which histories were written (decision 0351), so the
    # next run reads every measure again and hands each to the committer.
    cursor = load_cursor(conn, "ms-billstatus", MS).value
    for entry in cursor["lists"].values():
        entry.update({"lm": None, "digests": {}})
    cursor["seen"] = {}
    save_cursor(conn, "ms-billstatus", MS, type(load_cursor(conn, "ms-billstatus", MS))(cursor))
    http.urls.clear()
    result = live.run_live(conn, http, store, now=at("2026-11-28T12:00:00"))
    assert_idempotent(conn, result)
    assert result is not None
    assert result.counts["bills"] == 27 and result.counts["changed"] == 0
    # The roll calls were read back from the raw store; only the 404 link was asked again.
    assert [u for u in http.urls if u.endswith(".pdf")] == [MISSING]


def _before(http: ReplayHttp) -> None:
    """SB 2001 (20261E) on July 16 at 2 PM: passed the Senate, reported in the House, and not
    yet passed there. Its history stops at "Title Suff Do Pass"; the list says so."""
    real = http.routes[SB2001].body.decode("latin-1")
    cut = real.index("<ACTION>", real.index("07/16 (H) Title Suff Do Pass"))
    end = real.index("<DOCUMENTS>")
    before = real[:cut] + real[end:]
    before = before.replace("07/17/2026 at 15:58", "07/16/2026 at 14:00")
    http.routes[SB2001] = Recorded(before.encode("latin-1"), "text/xml")
    listing = http.routes[listing_url("20261E")].body.decode("latin-1")
    group = re.search(r"<MEASURE>SB2001</MEASURE>.*?</MSRGROUP>", listing, re.S)
    assert group is not None
    old = re.sub(r"<ACTION>[^<]*", "<ACTION>07/16 (H) Title Suff Do Pass", group[0])
    listing = listing.replace(group[0], old).replace("07/17/2026 at 17:17", "07/16/2026 at 14:00")
    http.routes[listing_url("20261E")] = Recorded(
        listing.encode("latin-1"), "text/xml", last_modified="Thu, 16 Jul 2026 19:00:00 GMT"
    )


def test_a_last_action_change_reaches_events_in_one_run(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    after = dict(http.routes)
    _before(http)
    backfill = live.run_live(conn, http, store, sweep=0, now=at("2026-07-16T19:05:00"))
    assert_silent_backfill(conn, backfill)

    # Two minutes later, nothing new: the 20261E list was stamped today, so Mississippi is in
    # session and the run is due at once; it costs one 304 per list.
    http.urls.clear()
    quiet = live.run_live(conn, http, store, sweep=0, now=at("2026-07-16T19:07:00"))
    assert_idempotent(conn, quiet)
    assert http.urls == [listing_url("2026"), listing_url("20261E")]

    # The House passes it, it is enrolled and the Governor signs it. The next start reads the
    # changed list, then only SB 2001's history and its one new roll call.
    http.routes = after
    http.urls.clear()
    result = live.run_live(conn, http, store, sweep=0, now=at("2026-07-17T22:20:00"))
    assert_changes(
        conn,
        result,
        [
            ("SB 2001", "action.added"),  # (H) Passed
            ("SB 2001", "action.added"),  # (H) Returned For Enrolling
            ("SB 2001", "action.added"),  # (S) Enrolled Bill Signed
            ("SB 2001", "action.added"),  # (H) Enrolled Bill Signed
            ("SB 2001", "action.added"),  # Approved by Governor
            ("SB 2001", "bill.enacted"),
            ("SB 2001", "stage.changed"),  # passed_both
            ("SB 2001", "stage.changed"),  # enacted
            ("SB 2001", "vote.recorded"),  # the House roll call, 69 to 31
        ],
    )
    assert http.urls == [
        SESSIONS_URL,
        listing_url("2026"),
        listing_url("20261E"),
        SB2001,
        HOUSE_VOTE,
    ]
    cur = conn.cursor()
    cur.execute(
        "select stage, executive_action, last_action_on::text from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " where s.identifier = '20261E' and b.identifier = 'SB 2001'"
    )
    assert tuple(cur.fetchone()) == ("enacted", "signed", "2026-07-17")
    conn.commit()

    # The same files again write nothing.
    cursor = load_cursor(conn, "ms-billstatus", MS)
    cursor.value["lists"]["20261E"]["digests"].pop("SB2001")
    save_cursor(conn, "ms-billstatus", MS, cursor)
    again = live.run_live(conn, http, store, sweep=0, now=at("2026-07-17T22:22:00"))
    assert_idempotent(conn, again)


def test_a_roll_call_that_is_not_posted_yet_is_waited_for(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    # HB 1653's veto line of April 15 links a roll call that answered 404. Run as of April 15:
    # the bill is written without it and the link is kept for 3 days.
    live.run_live(conn, http, store, now=at("2026-04-15T22:00:00"))
    state = live.State.load(load_cursor(conn, "ms-billstatus", MS).value)
    assert list(state.votes) == ["2026/HB1653"]
    assert state.votes["2026/HB1653"]["urls"] == [MISSING]

    # Five minutes later it is not tried again; ten minutes later it is, and still missing.
    http.urls.clear()
    live.run_live(conn, http, store, now=at("2026-04-15T22:05:00"))
    assert MISSING not in http.urls
    live.run_live(conn, http, store, now=at("2026-04-15T22:11:00"))
    assert MISSING in http.urls

    # It posts: the bill is written again with it. (A stand-in body: the recorded House roll
    # call of the same bill's March 30 conference report, since the real one never posted.)
    http.routes[MISSING] = Recorded(
        (FIXTURES / "2026" / "votes" / "house" / "0840004.pdf").read_bytes(), "application/pdf"
    )
    result = live.run_live(conn, http, store, now=at("2026-04-15T22:22:00"))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert ("HB 1653", "vote.recorded") in run_events(conn, result.run_id)
    state = live.State.load(load_cursor(conn, "ms-billstatus", MS).value)
    assert state.votes == {}


def test_a_missing_roll_call_is_dropped_after_three_days(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    live.run_live(conn, http, store, now=at("2026-04-15T22:00:00"))
    result = live.run_live(conn, http, store, now=at("2026-04-19T22:00:00"))
    assert result is not None and result.counts["votes_not_posted"] == 1
    state = live.State.load(load_cursor(conn, "ms-billstatus", MS).value)
    assert state.votes == {}


def test_a_failed_measure_is_retried_silently_after_a_backfill(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    saved = http.routes.pop(SB2001)
    result = live.run_live(conn, http, store, now=at("2026-11-27T12:00:00"))
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["20261E/SB2001"]
    http.routes[SB2001] = saved
    retried = live.run_live(conn, http, store, now=at("2026-11-28T12:00:00"))
    assert retried is not None and retried.status == "succeeded"
    # Written as a backfill: its history is not news.
    assert run_events(conn, retried.run_id) == []
    assert ms_bills(conn) == 27
    assert live.State.load(load_cursor(conn, "ms-billstatus", MS).value).retry == {}


def test_the_cursor_stays_small() -> None:
    # A regular session's 4,116 measures: one 16-character digest each.
    listing = gzip.decompress((FIXTURES / "2026" / "allmsrs.xml.gz").read_bytes())
    from kestrel_ingest.adapters.ms_billstatus.parse import parse_listing

    parsed = parse_listing(listing, listing_url("2026"))
    assert len(parsed.measures) == 4116
    digests = {m.key: m.digest for m in parsed.measures}
    assert len(json.dumps(digests)) < 150_000
