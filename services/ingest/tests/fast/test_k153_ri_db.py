"""K-153 Rhode Island roll calls and text versions against a scratch database (decision 0187).

Every response is a recorded one (tests/fixtures/ri_rilegislature; see test_k153_ri_parse). The
day lists are served cut down to the days recorded, and a "before" page is the recorded page
with its later cards or rows taken out: the site keeps no history. No test calls the source
(rule 14).

Checked here: a first run is a silent backfill that still stores the roll calls and versions; the
same payloads twice write nothing; a day page and a text index that gain cards and rows write
exactly the expected `vote.recorded` and `version.added` events within one poll; a roll call
whose bill core lacks waits without a request; Open States' copy of a roll call is taken over
without a second alert, and Open States adds no version the feed already lists (nor the feed
one Open States lists); and a page whose shape changed fails the run.
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ri_rilegislature.live import RI, run_live
from kestrel_ingest.adapters.ri_rilegislature.parse import SOURCE, ShapeChanged
from kestrel_ingest.adapters.ri_rilegislature.urls import (
    day_url,
    list_url,
    report_url,
    text_index_url,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor, start_run, store_raw
from kestrel_ingest.snapshot import BillSnapshot, CastSnap, VersionSnap, VoteSnap

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ri_rilegislature"
DAYS = {"House": ["20260303"], "Senate": ["20260303", "20260414", "20261105"]}
ETAGS = {
    "House": ('"c4a9d118f27cdd1:0"', "Wed, 25 Nov 2026 15:31:53 GMT"),
    "Senate": ('"e5b97d24f27cdd1:0"', "Wed, 25 Nov 2026 15:32:12 GMT"),
}
# The bills the fixture days vote on, as Open States keys them ('SB 2955').
BILLS = ["HB 7373", "SB 2341", "SB 2955", "SB 2985", "SB 2749", "SB 2994"]
NOV27 = datetime(2026, 11, 27, 17, 0, tzinfo=UTC)
APR14 = datetime(2026, 4, 14, 22, 0, tzinfo=UTC)  # 6 PM Eastern, the evening of the sitting
# 4:20 PM Eastern: the SB 2955 roll call (4:19:34 PM) is posted, SB 2985 (4:20:55 PM) not yet.
MID_SITTING = datetime(2026, 4, 14, 20, 20, tzinfo=UTC)
RI_VOTES = "select count(*) from core.votes where source_key like 'ri-rilegislature:%%'"
FEED_VERSIONS = (
    "select count(*) from core.bill_versions v join ingest.raw_objects r"
    " on r.id = v.raw_object_id where r.source = 'ri-rilegislature'"
)


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def cut_list(house: str) -> bytes:
    """The recorded day list with only the recorded days still linked."""
    keep = set(DAYS[house])

    def link(m: re.Match[str]) -> str:
        return m[0] if m[1] in keep else "--"

    text = body(f"list-{house}").decode()
    return re.sub(r'<a href="/Votes/\w+/Session/(\d{8})">[^<]*</a>', link, text).encode()


def cut_day(house: str, day: str, cards: int) -> bytes:
    """The recorded day page with only its first `cards` roll call cards."""
    text = body(f"day-{house}-{day}").decode()
    starts = [m.start() for m in re.finditer(r'<div[^>]*class="col-lg-4', text)]
    if cards >= len(starts):
        return text.encode()
    footer = text.rfind("<div", 0, text.index('id="myfooter"'))
    return (text[: starts[cards]] + text[footer:]).encode()


def cut_index(house: str, drop: set[str]) -> bytes:
    text = body(f"text-{house}-2026").decode("latin-1")
    for stem in drop:
        text = re.sub(
            rf'<tr class="bill_row(?:_alt)?"><td class="bill_col1">{stem}</td>.*?</tr>', "", text
        )
    return text.encode("latin-1")


def routes(
    *,
    days: dict[tuple[str, str], bytes] | None = None,
    index: dict[str, bytes] | None = None,
) -> ReplayHttp:
    r: dict[str, Recorded] = {}
    for house, listed in DAYS.items():
        r[list_url(house)] = Recorded(cut_list(house), "text/html")
        for day in listed:
            page = (days or {}).get((house, day)) or body(f"day-{house}-{day}")
            r[day_url(house, date(int(day[:4]), int(day[4:6]), int(day[6:])))] = Recorded(
                page, "text/html"
            )
    for f in FIXTURES.glob("report-*.html.gz"):
        _, house, rid = f.name.split(".")[0].split("-")
        r[report_url(house, int(rid))] = Recorded(gzip.decompress(f.read_bytes()), "text/html")
    for house in ("House", "Senate"):
        recorded = (index or {}).get(house)
        etag, modified = ETAGS[house] if recorded is None else (None, None)
        r[text_index_url(house, 2026)] = Recorded(
            recorded or body(f"text-{house}-2026"), "text/html", etag, modified
        )
    return ReplayHttp(r)


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def seed(conn: Any, skip: tuple[str, ...] = ()) -> None:
    """Rhode Island, its 2026 session as Open States dates it, the bills, and one senator."""
    ensure_state(conn, "ri")
    conn.commit()
    run_id = start_run(conn, "openstates", RI, "backfill")
    session = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-02', '2026-06-30') returning id",
        RI,
    )
    for bill in BILLS:
        if bill in skip:
            continue
        kind, number = bill.split()
        one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at, last_run_id)"
            " values (%s, %s, %s, %s, %s, %s, 'An act', 'introduced', %s, now(), %s)"
            " returning id",
            RI,
            session,
            "ri-lower" if kind == "HB" else "ri-upper",
            kind,
            int(number),
            bill,
            bill.encode(),
            run_id,
        )
    person = one(
        conn,
        "insert into core.people (full_name, family_name, given_name, sort_name, links)"
        " values ('Dawn Euer', 'Euer', 'Dawn', 'Euer, Dawn', '[]'::jsonb) returning id",
    )
    one(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, 'ri-upper', 'Democratic', '2017-01-03') returning id",
        person,
    )


def add_bill(conn: Any, bill: str) -> None:
    kind, number = bill.split()
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'ri-upper', %s, %s, %s, 'An act', 'introduced', %s, now()"
        " from core.sessions where identifier = '2026' returning id",
        RI,
        kind,
        int(number),
        bill,
        bill.encode(),
    )


def report_urls(http: ReplayHttp) -> set[str]:
    return {u for u in http.urls if "/Report/" in u}


# --- the first run -----------------------------------------------------------------------------


def test_a_first_run_is_a_silent_backfill(conn: Any, store: Any) -> None:
    seed(conn)
    http = routes()
    result = run_live(conn, http, store, now=NOV27)
    assert_silent_backfill(conn, result)
    assert result is not None
    # Six roll calls on bills; attendance and the consent calendar name none and cost nothing.
    assert count(conn, RI_VOTES) == 6
    assert result.counts["no_bill_ref"] == 8
    assert report_urls(http) == {
        report_url("House", 22413),
        report_url("Senate", 17353),
        *(report_url("Senate", n) for n in (17424, 17425, 17426, 17427)),
    }
    # The versions of the seeded bills: S2341 and its Sub A, one each for the rest.
    assert count(conn, FEED_VERSIONS) == 7
    assert result.counts["versions_waiting"] > 3000  # bills core does not hold
    # Each stored version gets its text job behind live work (decision 0312), and no event.
    assert count(
        conn,
        "select count(*) from ingest.jobs where kind = 'fetch_text' and priority between 6 and 8",
    ) == count(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'")
    assert count(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'") > 0
    assert count(conn, "select count(*) from core.bill_events") == 0
    # A cast linked by surname; the recused senator is present.
    assert (
        one(
            conn,
            "select count(*) from core.vote_casts c join core.people p on p.id = c.person_id"
            " where p.family_name = 'Euer'",
        )
        == 5  # the five Senate roll calls
    )
    assert (
        one(
            conn,
            "select c.position from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.source_key = 'ri-rilegislature:S:17424'"
            " and c.source_member_id = 'Bissaillon'",
        )
        == "present"
    )
    assert (
        one(
            conn,
            "select voted_on::text from core.votes where source_key = 'ri-rilegislature:S:17424'",
        )
        == "2026-04-14"
    )
    cursor = load_cursor(conn, SOURCE, RI).value
    assert cursor["backfill_open"] is False
    assert "status.rilegislature.gov" not in " ".join(http.urls)


def test_the_same_payloads_twice_write_nothing(conn: Any, store: Any) -> None:
    seed(conn)
    run_live(conn, routes(), store, now=NOV27)
    # A day later (out of session, so once a day): the indexes answer 304, and the daily sweep
    # reads the old days again (decision 0363); the same pages store nothing and fetch no report.
    raws = count(conn, "select count(*) from ingest.raw_objects")
    http = routes()
    again = run_live(conn, http, store, now=NOV27 + timedelta(days=1))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["text_unchanged"] == 2
    assert again.counts["days_unchanged"] == again.counts["days_swept"] == 4
    assert report_urls(http) == set()
    assert count(conn, "select count(*) from ingest.raw_objects") == raws
    # Forget what the cursor knows, so every page is read and parsed again: still nothing new.
    cursor = load_cursor(conn, SOURCE, RI)
    value = dict(cursor.value)
    value.update(days={}, text={}, validators={}, lists={}, checked_at=None)
    save_cursor(conn, SOURCE, RI, type(cursor)(value))
    conn.commit()
    votes = count(conn, RI_VOTES)
    third = run_live(conn, routes(), store, now=NOV27 + timedelta(days=2))
    assert_idempotent(conn, third)
    assert third is not None and third.counts["versions_known"] == 7
    assert count(conn, RI_VOTES) == votes


def test_an_unchanged_poll_stores_nothing(conn: Any, store: Any) -> None:
    seed(conn)
    run_live(conn, routes(), store, now=APR14)
    raws = count(conn, "select count(*) from ingest.raw_objects")
    run_live(conn, routes(), store, now=APR14 + timedelta(minutes=5))
    # In session: the lists and the recent day are read again, the same bytes store nothing.
    assert count(conn, "select count(*) from ingest.raw_objects") == raws


# --- one poll's changes ------------------------------------------------------------------------


def test_new_roll_calls_and_versions_alert_once(conn: Any, store: Any) -> None:
    """The April 14 Senate sitting, first polled at 4:20 PM Eastern: the page had its first roll
    call on a bill, and the text index lacked S2985. Five minutes later both are on the site."""
    seed(conn)
    before = routes(
        days={("Senate", "20260414"): cut_day("Senate", "20260414", 3)},
        index={"Senate": cut_index("Senate", {"S2985"})},
    )
    backfill = run_live(conn, before, store, now=MID_SITTING)
    assert_silent_backfill(conn, backfill)
    assert count(conn, RI_VOTES) == 3
    http = routes()
    result = run_live(conn, http, store, now=MID_SITTING + timedelta(minutes=5))
    assert_changes(
        conn,
        result,
        [
            ("SB 2985", "vote.recorded"),
            ("SB 2749", "vote.recorded"),
            ("SB 2994", "vote.recorded"),
            ("SB 2985", "version.added"),
        ],
    )
    assert report_urls(http) == {report_url("Senate", n) for n in (17425, 17426, 17427)}
    # The new version's text is read by a worker job (rule 24), at live priority; the
    # backfill's versions were queued behind it at their tiers (decision 0312).
    assert (
        count(conn, "select count(*) from ingest.jobs where kind = 'fetch_text' and priority = 5")
        == 1
    )
    url = one(
        conn,
        "select v.url from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.identifier = 'SB 2985'",
    )
    assert url == "https://webserver.rilegislature.gov/Billtext26/SenateText26/S2985.pdf"
    # A third poll with nothing new alerts nothing.
    assert_idempotent(
        conn, run_live(conn, routes(), store, now=MID_SITTING + timedelta(minutes=10))
    )


def test_a_roll_call_waits_for_its_bill(conn: Any, store: Any) -> None:
    seed(conn, skip=("SB 2994",))
    http = routes()
    first = run_live(conn, http, store, now=APR14)
    assert first is not None and first.counts["waiting_for_bill"] == 1
    assert report_url("Senate", 17427) not in report_urls(http)
    add_bill(conn, "SB 2994")
    later = run_live(conn, routes(), store, now=APR14 + timedelta(minutes=5))
    # The day was first read by the backfill, so its roll call is history (rule 5).
    assert_idempotent(conn, later)
    assert count(conn, RI_VOTES) == 6


def test_a_failing_report_holds_up_no_other(conn: Any, store: Any) -> None:
    seed(conn)
    http = routes()
    http.routes[report_url("Senate", 17425)] = Recorded(b"", "text/html", status=500)
    first = run_live(conn, http, store, now=APR14)
    assert first is not None and first.status == "partial"
    assert count(conn, RI_VOTES) == 5
    later = run_live(conn, routes(), store, now=APR14 + timedelta(minutes=5))
    assert later is not None and later.status == "succeeded"
    assert count(conn, RI_VOTES) == 6


# --- Open States beside the feed ---------------------------------------------------------------


def _openstates(conn: Any, store: Any, snap: BillSnapshot) -> int:
    run_id = start_run(conn, "openstates", RI, "live")
    raw = RawObject(
        RawRef("openstates", snap.source_key),
        (
            RawPart(
                "body",
                f"test://openstates/{snap.source_key}",
                datetime.now(UTC),
                200,
                "application/json",
                snap.model_dump_json().encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    commit_snapshot(
        conn,
        snap,
        run_id=run_id,
        run_kind="live",
        raw_object_id=raw_id,
        timezone="America/New_York",
    )
    return run_id


def _os_snap(versions: tuple[VersionSnap, ...], votes: tuple[VoteSnap, ...] = ()) -> BillSnapshot:
    return BillSnapshot(
        source="openstates",
        source_key="ocd-bill/ri-2026-sb2955",
        jurisdiction_id=RI,
        session_identifier="2026",
        bill_type="SB",
        base_number=2955,
        identifier="SB 2955",
        origin_chamber_id="ri-upper",
        title="An act",
        versions=versions,
        votes=votes,
    )


OS_VERSION = VersionSnap(
    source_version_key="S 2955|",
    version_label="S 2955",
    url="http://webserver.rilin.state.ri.us/BillText26/SenateText26/S2955.pdf",
    media_type="application/pdf",
)


def test_open_states_adds_no_version_the_feed_lists(conn: Any, store: Any) -> None:
    seed(conn)
    run_live(conn, routes(), store, now=NOV27)
    run_id = _openstates(conn, store, _os_snap((OS_VERSION,)))
    assert ("SB 2955", "version.added") not in run_events(conn, run_id)
    assert (
        count(
            conn,
            "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
            " where b.identifier = 'SB 2955'",
        )
        == 1
    )


def test_the_feed_adds_no_version_open_states_lists(conn: Any, store: Any) -> None:
    seed(conn)
    _openstates(conn, store, _os_snap((OS_VERSION,)))
    result = run_live(conn, routes(), store, now=NOV27)
    assert result is not None and result.counts["versions_known"] == 1
    assert count(conn, FEED_VERSIONS) == 6


def test_the_feed_takes_over_open_states_roll_call(conn: Any, store: Any) -> None:
    """Open States' copy of the April 14 SB 2955 roll call (31 to 0) is taken over by the feed's
    with no second alert (decision 0095)."""
    seed(conn)
    before = routes(days={("Senate", "20260414"): cut_day("Senate", "20260414", 2)})
    # The backfill at 4:19 PM Eastern, before the vote (4:19:34 PM): the vote is news.
    early = datetime(2026, 4, 14, 20, 19, tzinfo=UTC)
    run_live(conn, before, store, now=early)
    os_vote = VoteSnap(
        source_key="ocd-vote/ri-sb2955-passage",
        chamber_id="ri-upper",
        voted_on=date(2026, 4, 14),
        motion="Passage",
        motion_kind="passage",
        threshold="other",
        reported_counts={"yes": 31, "no": 0, "other": 7},
        casts=(CastSnap(name_raw="Euer", position="aye"),),
    )
    os_run = _openstates(conn, store, _os_snap((), (os_vote,)))
    assert ("SB 2955", "vote.recorded") in run_events(conn, os_run)
    result = run_live(conn, routes(), store, now=early + timedelta(minutes=5))
    assert result is not None
    found = run_events(conn, result.run_id)
    assert ("SB 2985", "vote.recorded") in found  # the later roll calls alert
    assert ("SB 2955", "vote.recorded") not in found
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.identifier = 'SB 2955' and v.removed_at is null",
        )
        == 1
    )


# --- a changed page ----------------------------------------------------------------------------


def test_a_changed_page_fails_the_run(conn: Any, store: Any) -> None:
    seed(conn)
    http = routes()
    http.routes[day_url("Senate", date(2026, 4, 14))] = Recorded(
        b"<html>new look</html>", "text/html"
    )
    with pytest.raises(ShapeChanged):
        run_live(conn, http, store, now=NOV27)
    assert one(conn, "select status from ingest.runs where adapter = %s", SOURCE) == "failed"
    assert count(conn, "select count(*) from core.bill_events") == 0
