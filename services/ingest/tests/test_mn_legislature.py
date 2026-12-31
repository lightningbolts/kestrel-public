"""Minnesota roll calls from house.mn.gov and mnsenate.gov (decision 0097), from recorded fixtures
only (AGENTS.md rule 14): parsing, vote sums, thresholds, name matching, backfill silence,
idempotency, live events, the history cutoff, retries, relinking, and the Open States copy.

The fixtures in tests/fixtures/mn_legislature were recorded once with
`python -m kestrel_ingest.adapters.mn_legislature.record`: the House's session list, its vote
lists for the 2025-2026 session and the 2025 special session, the vote pages of HF 124, SF 1552,
and HF 1 (special session), the Senate's journal list, and four slimmed Senate journals.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import re
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.mn_legislature import live
from kestrel_ingest.adapters.mn_legislature.live import ADAPTER, MN, Member, Roster, run_votes
from kestrel_ingest.adapters.mn_legislature.parse import (
    HOUSE_LIST_URL,
    HOUSE_SUMMARY_URL,
    JOURNAL_LIST_URL,
    BillRef,
    counted_result,
    house_details_url,
    house_list_body,
    house_name,
    house_snap,
    is_bonding,
    outcome_result,
    parse_house_details,
    parse_house_list,
    parse_house_sessions,
    parse_journal,
    parse_journal_list,
    senate_snap,
    session_identifier,
    threshold,
)

try:
    from kestrel_ingest.alerts.holds import held
except ModuleNotFoundError:
    held = None  # type: ignore[assignment]
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import PoliteClient, RobotsDisallowed
from kestrel_ingest.http import Response as HttpResponse
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "mn_legislature"
TODAY = date(2026, 11, 24)
SESSION = "2025-2026"
HOUSE_BILLS = ["HF0124", "SF1552"]  # the 2025-2026 House vote pages recorded
JOURNALS = ["20250410020", "20250428026", "20260514075"]  # the 2025-2026 journals recorded
BILLS = ["HF124", "SF1552", "HF1355", "SF2370", "SF2511", "HF1163", "SF5073", "HF3426"]
HOUSE_VOTES = 3  # HF 124 twice, SF 1552 once
SENATE_VOTES = 2 + 6 + 2
VOTES = HOUSE_VOTES + SENATE_VOTES
MN_VOTES = "select count(*) from core.votes where source_key like 'mn-legislature:%%'"


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def journal(stem: str) -> Any:
    [found] = [
        j for j in parse_journal_list(fixture("senate/journal-list.html.gz")) if j.stem == stem
    ]
    return found


def senate(stem: str) -> list[Any]:
    return [
        senate_snap(found.session, found, roll, {})
        for found in [journal(stem)]
        for roll in parse_journal(fixture(f"senate/{stem}.pdf.gz"))
    ]


# --- parsing -----------------------------------------------------------------------------------


def test_session_names() -> None:
    assert session_identifier("2025 - 2026 Regular Session") == "2025-2026"
    assert session_identifier("2025 Special Session") == "2025s1"
    assert session_identifier("2020 Seventh Special Session") == "2020s7"
    assert session_identifier("Senate Rules") is None
    keys = parse_house_sessions(fixture("house/sessions.html.gz"))
    assert keys["2025-2026"] == 302 and keys["2025s1"] == 304 and keys["2023-2024"] == 300


def test_the_house_vote_list() -> None:
    days = parse_house_list(fixture("house/list-302.json.gz"))
    assert len(days) > 200
    # Each "/Date(ms)/" is midnight Central: the day itself, not the day before in UTC.
    assert days["HF0124"] == [date(2025, 3, 6), date(2025, 4, 22)]
    assert parse_house_list(fixture("house/list-304.json.gz"))["HF0001"] == [date(2025, 6, 9)]


@pytest.mark.parametrize("page", ["302-HF0124", "302-SF1552", "304-HF0001"])
def test_house_casts_add_up_to_the_printed_counts(page: str) -> None:
    for roll in parse_house_details(fixture(f"house/{page}.html.gz")):
        snap = house_snap(SESSION, roll, {})
        assert counts_match(snap) is True
        assert 120 <= len(snap.casts) <= 134
        assert {c.position for c in snap.casts} == {"aye", "nay"} or snap.reported_counts[
            "nay"
        ] == 0


def test_a_house_roll_call() -> None:
    first, second = parse_house_details(fixture("house/302-HF0124.html.gz"))
    snap = house_snap(SESSION, second, {})
    assert snap.source_key == "mn-legislature:house:2025-2026:HF0124:20250422:1"
    assert snap.day_seq == 2416
    assert snap.voted_on == date(2025, 4, 22) and snap.voted_at is None
    assert snap.motion == "Repassage, as amended by the Senate"
    assert (snap.motion_kind, snap.threshold, snap.result) == (
        "passage",
        "majority_elected",
        "pass",
    )
    assert snap.reported_counts == {"aye": 134, "nay": 0}
    assert snap.chamber_id == "mn-lower" and snap.record_kind == "roll_call"
    assert first.voted_on == date(2025, 3, 6) and first.question == "Passage"


def test_two_house_roll_calls_on_one_bill_and_day() -> None:
    amendment, passage = parse_house_details(fixture("house/304-HF0001.html.gz"))
    a = house_snap("2025s1", amendment, {})
    p = house_snap("2025s1", passage, {})
    assert a.source_key.endswith(":HF0001:20250609:1") and p.source_key.endswith(":20250609:2")
    assert a.motion == "Amendment H0001A3 (Sencer-Mura)"
    assert (a.motion_kind, a.threshold, a.result) == ("amendment", "majority_voting", "fail")
    # 68 ayes is a majority of the 134 members elected (Minn. Const. art. IV, s. 22).
    assert p.reported_counts == {"aye": 68, "nay": 65} and p.result == "pass"


def test_thresholds_and_results() -> None:
    assert threshold("override", "Repassage, the objections of the Governor notwithstanding") == (
        "two_thirds_elected"
    )
    assert threshold("procedural", "Senator Murphy moved that an urgency be declared") == "other"
    assert counted_result({"aye": 67, "nay": 60}, "majority_elected", 134) == "fail"
    assert counted_result({"aye": 68, "nay": 0}, "majority_elected", 134) == "pass"
    assert counted_result({"aye": 34, "nay": 33}, "majority_elected", 67) == "pass"
    assert counted_result({"aye": 89, "nay": 0}, "two_thirds_elected", 134) == "fail"
    assert counted_result({"aye": 90, "nay": 0}, "two_thirds_elected", 134) == "pass"
    assert counted_result({"aye": 45, "nay": 0}, "two_thirds_elected", 67) == "pass"
    assert counted_result({"aye": 44, "nay": 0}, "two_thirds_elected", 67) == "fail"
    assert counted_result({"aye": 10, "nay": 10}, "majority_voting", 67) == "fail"
    assert counted_result({"aye": 10, "nay": 1}, "other", 67) is None
    assert outcome_result("The motion did not prevail. So the amendment was not adopted.") == "fail"
    assert outcome_result("So the bill passed and its title was agreed to.") == "pass"
    assert outcome_result("The motion prevailed.") == "pass"


def test_a_bonding_bill_needs_three_fifths_to_pass() -> None:
    title = (
        "A bill for an act relating to capital investment; ... authorizing the sale and\n"
        "issuance of state bonds; appropriating money"
    )
    assert is_bonding(title)
    assert not is_bonding("authorizing the sale and issuance of state appropriation bonds")
    assert not is_bonding("A bill for an act relating to taxes") and not is_bonding(None)
    assert threshold("passage", "Third reading", bonding=True) == "three_fifths_elected"
    assert threshold("amendment", "moved to amend", bonding=True) == "majority_voting"
    assert threshold("override", "Repassage", bonding=True) == "two_thirds_elected"
    assert counted_result({"aye": 41, "nay": 26}, "three_fifths_elected", 67) == "pass"
    assert counted_result({"aye": 40, "nay": 0}, "three_fifths_elected", 67) == "fail"
    assert counted_result({"aye": 81, "nay": 53}, "three_fifths_elected", 134) == "pass"
    assert counted_result({"aye": 80, "nay": 0}, "three_fifths_elected", 134) == "fail"


def test_house_names() -> None:
    names = {n for n, _ in parse_house_details(fixture("house/304-HF0001.html.gz"))[1].casts}
    assert {"Anderson, P. E.", "Anderson, P. H.", "Lee, F.", "Lee, K.", "Pérez-Vega"} <= names
    assert house_name("Anderson, P. E.") == ("anderson", "p")
    assert house_name("Lee, F.") == ("lee", "f")
    assert house_name("Pérez-Vega") == ("perez vega", None)
    assert house_name("Johnson Stewart") == ("johnson stewart", None)


@pytest.mark.parametrize("stem", [*JOURNALS, "2025060901_ss1"])
def test_senate_names_add_up_to_the_printed_counts(stem: str) -> None:
    rolls = parse_journal(fixture(f"senate/{stem}.pdf.gz"))
    assert rolls and all(r.names_match for r in rolls)
    for snap in senate(stem):
        assert counts_match(snap) is True and snap.voted_on == journal(stem).day
        assert all(c.source_member_id == c.name_raw for c in snap.casts)


def test_a_senate_journal() -> None:
    first, second = senate("20250410020")
    assert (first.day_seq, second.day_seq) == (1, 2)
    assert first.source_key == "mn-legislature:senate:2025-2026:20250410020:HF1355:1"
    assert first.motion == "The question was taken on the passage of the bill, as amended."
    assert (first.reported_counts, first.result) == ({"aye": 54, "nay": 10}, "pass")
    assert second.reported_counts == {"aye": 63, "nay": 0}
    bills = [r.bill for r in parse_journal(fixture("senate/20250410020.pdf.gz"))]
    assert bills == [BillRef("HF", 1355), BillRef("HF", 124)]
    names = parse_journal(fixture("senate/20250410020.pdf.gz"))[1].ayes
    assert {"Johnson Stewart", "Maye Quade"} <= set(names)  # two-word surnames are one name


def test_senate_amendments_and_questions() -> None:
    rolls = parse_journal(fixture("senate/20250428026.pdf.gz"))
    assert [r.bill.key if r.bill else None for r in rolls] == [
        "SF2370",
        "SF2370",
        "SF2370",
        "SF2370",
        "SF2511",
        "HF1163",
    ]
    snaps = senate("20250428026")
    # "The question was taken on the adoption of the amendment." names the motion it puts.
    assert snaps[1].motion == "Senator Nelson moved to amend S.F. 2370 (A13)"
    assert [s.motion_kind for s in snaps] == ["amendment"] * 3 + ["passage"] * 3
    assert [s.result for s in snaps] == ["fail", "fail", "fail", "pass", "pass", "pass"]
    assert snaps[3].reported_counts == {"aye": 34, "nay": 32}
    # Keys count roll calls per bill, so one added on another bill moves none of these.
    assert [s.source_key.rsplit(":", 2)[1:] for s in snaps] == [
        ["SF2370", "1"],
        ["SF2370", "2"],
        ["SF2370", "3"],
        ["SF2370", "4"],
        ["SF2511", "1"],
        ["HF1163", "1"],
    ]


def test_the_special_session_journal() -> None:
    rolls = parse_journal(fixture("senate/2025060901_ss1.pdf.gz"))
    assert len(rolls) == 45 and journal("2025060901_ss1").session == "2025s1"
    assert rolls[0].bill is None  # the adoption of a resolution names no bill
    urgency = senate("2025060901_ss1")[1]
    assert rolls[1].bill == BillRef("SF", 1)
    assert (urgency.motion_kind, urgency.threshold, urgency.result) == (
        "procedural",
        "other",
        "pass",
    )


def test_a_journal_whose_names_do_not_add_up_keeps_its_counts_only() -> None:
    roll = parse_journal(fixture("senate/20250410020.pdf.gz"))[0]
    short = dataclasses.replace(roll, ayes=roll.ayes[:-1])
    assert not short.names_match
    snap = senate_snap(SESSION, journal("20250410020"), short, {})
    assert snap.casts == () and snap.reported_counts == {"aye": 54, "nay": 10}
    assert counts_match(snap) is False and snap.result == "pass"
    assert "count_failed" not in snap.model_dump()  # never part of a content hash


def test_the_journal_list() -> None:
    journals = parse_journal_list(fixture("senate/journal-list.html.gz"))
    assert len(journals) > 90 and {j.session for j in journals} == {"2025-2026", "2025s1"}
    assert len({j.stem for j in journals}) == len(journals)
    j = journal("20250410020")
    assert j.day == date(2025, 4, 10) and j.url.endswith("/journals//2025-2026/20250410020.pdf")


ROSTER = [
    # (full name, family, given, chamber)
    ("Patti Anderson", "Anderson", "Patti", "mn-lower"),
    ("Paul Anderson", "Anderson", "Paul", "mn-lower"),
    ("Fue Lee", "Lee", "Fue", "mn-lower"),
    ("Kim Lee", "Lee", "Kim", "mn-lower"),
    ("María Isa Pérez-Vega", "Pérez-Vega", "María Isa", "mn-lower"),
    ("Bruce Anderson", "Anderson", "Bruce", "mn-upper"),
    ("Mark Johnson", "Johnson", "Mark", "mn-upper"),
    ("Ann Johnson Stewart", "Johnson Stewart", "Ann", "mn-upper"),
    ("Erin Maye Quade", "Maye Quade", "Erin", "mn-upper"),
]


def roster() -> Roster:
    from kestrel_ingest.adapters.mn_legislature.parse import fold

    return Roster(
        [
            Member(full, fold(family), fold(full), fold(given)[:1], ch, date(2025, 1, 1), None)
            for full, family, given, ch in ROSTER
        ]
    )


def test_name_matching() -> None:
    r, on = roster(), date(2025, 6, 9)
    assert r.by_name("Lee, F.", "mn-lower", on) == "Fue Lee"
    assert r.by_name("Lee, K.", "mn-lower", on) == "Kim Lee"
    assert r.by_name("Pérez-Vega", "mn-lower", on) == "María Isa Pérez-Vega"
    # Patti and Paul Anderson share the initial: neither is guessed.
    assert r.by_name("Anderson, P. E.", "mn-lower", on) is None
    assert r.by_name("Anderson", "mn-upper", on) == "Bruce Anderson"
    assert r.by_name("Johnson", "mn-upper", on) == "Mark Johnson"
    assert r.by_name("Johnson Stewart", "mn-upper", on) == "Ann Johnson Stewart"
    assert r.by_name("Lee", "mn-lower", on) is None  # two Lees and no initial
    assert r.by_name("Lee, F.", "mn-lower", date(2024, 12, 31)) is None  # not serving yet


def test_one_person_never_takes_two_casts() -> None:
    people = roster().people(
        ["Lee, F.", "Lee, F", "Lee, K.", "Nobody"], "mn-lower", date(2025, 6, 9)
    )
    assert people == {"Lee, F.": None, "Lee, F": None, "Lee, K.": "Kim Lee", "Nobody": None}


# --- PoliteClient.post -------------------------------------------------------------------------


def test_a_post_honors_robots_and_sends_its_body() -> None:
    got: list[tuple[str, str, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b"User-agent: *\nDisallow: /private/\n" if self.path == "/robots.txt" else b""
            self.send_response(200 if body else 404)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            n = int(self.headers["Content-Length"])
            got.append(
                (self.headers["Content-Type"], self.headers["User-Agent"], self.rfile.read(n))
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        client = PoliteClient("Kestrel/test", min_interval=0)
        resp = client.post(f"{base}/Votes/GetVoteSummary", house_list_body(302), "application/json")
        assert (resp.status, resp.body) == (200, b"[]")
        assert got == [
            ("application/json", "Kestrel/test", b'{"SessionKey": 302, "sortOption": "Date"}')
        ]
        with pytest.raises(RobotsDisallowed):
            client.post(f"{base}/private/x", b"{}", "application/json")
    finally:
        server.shutdown()


# --- the runner, against a scratch database ---------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    """A scratch copy of the migrated database, as kestrel_normalizer (rule 2)."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


class Site:
    """Answers the fixtures at their URLs; anything else is a 404. The House list and the
    journal list keep only the bills and journals recorded."""

    def __init__(self) -> None:
        rows = [
            r for r in json.loads(fixture("house/list-302.json.gz")) if r["Number"] in HOUSE_BILLS
        ]
        page = fixture("senate/journal-list.html.gz").decode()
        page = re.sub(
            r'href="/journals/+[^"]*?/(\w+)\.pdf"',
            lambda m: m[0] if m[1] in JOURNALS else 'href="#"',
            page,
        )
        self.routes: dict[str, bytes] = {
            HOUSE_SUMMARY_URL: fixture("house/sessions.html.gz"),
            JOURNAL_LIST_URL: page.encode(),
        }
        self.posts: dict[tuple[str, bytes], bytes] = {
            (HOUSE_LIST_URL, house_list_body(302)): json.dumps(rows).encode()
        }
        for bill in HOUSE_BILLS:
            self.routes[house_details_url(302, bill)] = fixture(f"house/302-{bill}.html.gz")
        for stem in JOURNALS:
            self.routes[journal(stem).url] = fixture(f"senate/{stem}.pdf.gz")
        self.calls: list[str] = []

    def get(self, url: str) -> HttpResponse:
        self.calls.append(url)
        if url in self.routes:
            return HttpResponse(url, 200, "application/octet-stream", self.routes[url])
        return HttpResponse(url, 404, "text/html", b"not found")

    def post(self, url: str, body: bytes, content_type: str) -> HttpResponse:
        self.calls.append(url)
        if (url, body) in self.posts:
            return HttpResponse(url, 200, "application/json", self.posts[(url, body)])
        return HttpResponse(url, 404, "text/html", b"not found")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(one(conn, sql, *args))


def add_person(conn: Any, full: str, family: str, given: str, chamber: str) -> None:
    person = one(
        conn,
        "insert into core.people (full_name, family_name, given_name, sort_name)"
        " values (%s, %s, %s, %s) returning id",
        full,
        family,
        given,
        f"{family}, {given}",
    )
    one(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, %s, 'Democratic-Farmer-Labor', '2025-01-01') returning id",
        person,
        chamber,
    )


def add_bill(conn: Any, bill: str) -> None:
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
        " last_run_id) select %s, s.id, %s, %s, %s, %s, 'A bill', 'introduced', '2026-05-01',"
        " %s, now(), (select max(id) from ingest.runs) from core.sessions s"
        " where s.jurisdiction_id = %s and s.identifier = %s returning id",
        MN,
        "mn-lower" if bill.startswith("H") else "mn-upper",
        bill[:2],
        int(bill[2:]),
        f"{bill[:2]} {int(bill[2:])}",
        bill.encode(),
        MN,
        SESSION,
    )


def seed(conn: Any, bills: list[str] = BILLS, people: bool = True) -> None:
    ensure_state(conn, "mn")
    one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        MN,
    )
    one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, '2025-2026 Regular Session', 'regular', true) returning id",
        MN,
        SESSION,
    )
    for bill in bills:
        add_bill(conn, bill)
    for person in ROSTER if people else []:
        add_person(conn, *person)


def cursor_of(conn: Any) -> dict[str, Any]:
    value = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    return value if isinstance(value, dict) else json.loads(value)


def live_cursor(conn: Any, backfill: str | None = None, **extra: Any) -> None:
    """The 2025-2026 session already backfilled at `backfill` (None: every roll call is new),
    with nothing read since."""
    value = {"sessions": {SESSION: {"backfill": backfill}}, "retry": {}}
    save_cursor(conn, ADAPTER, MN, Cursor(value | extra))
    conn.commit()


def events(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key from core.bill_events e join core.event_keys k on k.id = e.event_id"
    )
    keys = sorted(r[0] for r in cur.fetchall())
    conn.commit()
    return keys


LINKED = (
    "select p.full_name from core.vote_casts c join core.votes v on v.id = c.vote_id"
    " join core.people p on p.id = c.person_id where v.source_key = %s and c.name_raw = %s"
)


def test_nothing_runs_without_minnesota_bills(conn: Any, store: LocalRawStore) -> None:
    ensure_state(conn, "mn")
    site = Site()
    assert run_votes(conn, site, store, today=TODAY) == [] and site.calls == []


def test_the_first_run_backfills_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    results = run_votes(conn, Site(), store, today=TODAY)
    assert [r.status for r in results] == ["succeeded", "succeeded"]
    assert count(conn, MN_VOTES) == VOTES
    assert count(conn, MN_VOTES + " and source_key like '%%:house:%%'") == HOUSE_VOTES
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert events(conn) == []  # rule 5
    # Every page is stored raw before it is parsed (rule 3): the two lists, the House's vote
    # list, two bill pages, and three journals.
    stored = "select count(*) from ingest.raw_objects where source = 'mn-legislature'"
    assert count(conn, stored + " and http_status = 200") == 2 + 1 + 2 + 3
    assert count(
        conn, "select count(*) from core.chambers where seats is not null and id like 'mn-%%'"
    )
    # Names link by surname, with the initial when two share one; Patti and Paul Anderson
    # share it, so their casts stay unlinked.
    house = "mn-legislature:house:2025-2026:HF0124:20250422:1"
    assert one(conn, LINKED, house, "Lee, F.") == "Fue Lee"
    assert one(conn, LINKED, house, "Pérez-Vega") == "María Isa Pérez-Vega"
    assert one(conn, LINKED, house, "Anderson, P. E.") is None
    senate_key = "mn-legislature:senate:2025-2026:20250410020:HF0124:1"
    assert one(conn, LINKED, senate_key, "Johnson Stewart") == "Ann Johnson Stewart"
    assert one(conn, LINKED, senate_key, "Anderson") == "Bruce Anderson"
    cursor = cursor_of(conn)
    state = cursor["sessions"][SESSION]
    assert datetime.fromisoformat(state["backfill"])
    assert sorted(state["house"]) == HOUSE_BILLS and sorted(state["senate"]) == JOURNALS
    assert cursor["retry"] == {}


def test_a_second_run_writes_nothing_new(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run_votes(conn, Site(), store, today=TODAY)
    site = Site()
    [again] = run_votes(conn, site, store, today=TODAY)
    assert again.status == "succeeded" and again.counts["votes_written"] == 0
    # Only the three lists are read: no bill's days changed and no journal is recent.
    assert site.calls == [HOUSE_SUMMARY_URL, JOURNAL_LIST_URL, HOUSE_LIST_URL]
    assert events(conn) == []


def test_a_journal_posted_again_writes_no_second_vote(conn: Any, store: LocalRawStore) -> None:
    """A journal read again, even with new bytes (the permanent journal), keeps its votes'
    keys: the votes are rewritten in place, with no new event."""
    seed(conn)
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.counts["events"] == VOTES
    site = Site()
    url = journal("20250428026").url
    site.routes[url] = site.routes[url] + b"\n% re-issued\n"
    live_cursor(conn, None)  # forget what was read, as if every page were new
    [again] = run_votes(conn, site, store, today=TODAY)
    assert again.counts["votes_written"] == 6 and again.counts["events"] == 0
    assert count(conn, MN_VOTES) == VOTES and len(events(conn)) == VOTES


def test_a_live_run_records_each_new_roll_call(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "succeeded" and run.counts["events"] == VOTES
    assert len(events(conn)) == VOTES


def test_history_is_silent_and_a_newer_vote_alerts(conn: Any, store: LocalRawStore) -> None:
    # The backfill started on January 1, 2026. Only the May 14, 2026, journal's two roll calls
    # came after it.
    seed(conn)
    live_cursor(conn, datetime(2026, 1, 1, 18, tzinfo=UTC).isoformat())
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.counts["votes_written"] == VOTES and run.counts["events"] == 2
    keys = events(conn)
    assert len(keys) == 2


def test_a_vote_from_the_backfill_day_is_history(conn: Any, store: LocalRawStore) -> None:
    # Votes carry a date only: one on the day the backfill started counts as history.
    seed(conn)
    live_cursor(conn, datetime(2026, 5, 14, 23, tzinfo=UTC).isoformat())  # 6 PM Central
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.counts["events"] == 0


def test_a_recent_bill_and_journal_are_read_again(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run_votes(conn, Site(), store, today=date(2026, 5, 15))
    site = Site()
    run_votes(conn, site, store, today=date(2026, 5, 16))
    assert journal("20260514075").url in site.calls  # three days old or less
    assert journal("20250428026").url not in site.calls
    site = Site()
    run_votes(conn, site, store, today=date(2026, 5, 16))
    assert journal("20260514075").url not in site.calls  # once a day
    site = Site()
    run_votes(conn, site, store, today=date(2026, 5, 18))
    assert journal("20260514075").url not in site.calls  # four days old


def test_a_missing_bill_is_retried_then_stored_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn, bills=[b for b in BILLS if b != "SF5073"])
    results = run_votes(conn, Site(), store, today=TODAY)
    assert [r.status for r in results] == ["partial", "succeeded"]
    ref = f"senate/{SESSION}/20260514075"
    assert cursor_of(conn)["retry"] == {
        ref: {"attempts": 1, "no_bill": True, "tried": TODAY.isoformat()}
    }
    assert count(conn, MN_VOTES) == VOTES - 1  # HF 3426, in the same journal, is stored

    # The same day, a page whose bill is missing is not tried again.
    site = Site()
    run_votes(conn, site, store, today=TODAY)
    assert journal("20260514075").url not in site.calls

    # The Open States load adds SF 5073; the next day's pass stores it, as history: no alert.
    add_bill(conn, "SF5073")
    [run] = run_votes(conn, Site(), store, today=date(2026, 11, 25))
    assert run.status == "succeeded" and run.counts["votes_written"] == 1
    assert count(conn, MN_VOTES) == VOTES and events(conn) == []
    assert cursor_of(conn)["retry"] == {}


def test_a_page_that_keeps_failing_is_dropped(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    ref = f"house/{SESSION}/SF1552"
    live_cursor(conn, None, retry={ref: {"attempts": live.MAX_ATTEMPTS - 1}})
    site = Site()
    site.routes.pop(house_details_url(302, "SF1552"))
    [run] = run_votes(conn, site, store, today=TODAY)
    assert run.status == "partial"
    assert any("gave up" in e["error"] for e in run.errors)
    cursor = cursor_of(conn)
    assert ref not in cursor["retry"] and "SF1552" in cursor["sessions"][SESSION]["house"]
    # A dropped page is read again only when the House lists a new vote day for it.
    site = Site()
    run_votes(conn, site, store, today=TODAY)
    assert house_details_url(302, "SF1552") not in site.calls


def test_a_house_outage_is_retried_and_the_senate_still_runs(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    live_cursor(conn)
    site = Site()
    for bill in HOUSE_BILLS:
        site.routes.pop(house_details_url(302, bill))
    [run] = run_votes(conn, site, store, today=TODAY)
    assert run.status == "partial"
    cursor = cursor_of(conn)
    assert sorted(cursor["retry"]) == [f"house/{SESSION}/{b}" for b in HOUSE_BILLS]
    assert "house" not in cursor["sessions"][SESSION] or not cursor["sessions"][SESSION]["house"]
    assert count(conn, MN_VOTES) == SENATE_VOTES
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "succeeded" and count(conn, MN_VOTES) == VOTES
    assert cursor_of(conn)["retry"] == {}


def test_senate_names_that_do_not_add_up_are_stored_as_counts(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def short(body: bytes) -> list[Any]:
        rolls = parse_journal(body)
        return [dataclasses.replace(rolls[0], ayes=rolls[0].ayes[:-1]), *rolls[1:]]

    monkeypatch.setattr(live, "parse_journal", short)
    seed(conn)
    results = run_votes(conn, Site(), store, today=TODAY)
    assert results[0].status == "partial"
    assert results[0].counts["senate_names_mismatch"] == len(JOURNALS)
    assert any("stored without casts" in e["error"] for e in results[0].errors)
    key = "mn-legislature:senate:2025-2026:20250410020:HF1355:1"
    assert count(conn, "select count(*) from core.votes where source_key = %s", key) == 1
    casts = (
        "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key = %s"
    )
    assert count(conn, casts, key) == 0
    assert one(conn, "select reported_counts from core.votes where source_key = %s", key) in (
        {"aye": 54, "nay": 10},
        '{"aye": 54, "nay": 10}',
    )
    assert one(conn, "select counts_match from core.votes where source_key = %s", key) is False


def test_a_new_senate_vote_whose_names_do_not_add_up_holds_its_alerts(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def short(body: bytes) -> list[Any]:
        rolls = parse_journal(body)
        return [dataclasses.replace(rolls[0], ayes=rolls[0].ayes[:-1]), *rolls[1:]]

    monkeypatch.setattr(live, "parse_journal", short)
    seed(conn)
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store, today=TODAY)
    key = "mn-legislature:senate:2025-2026:20250410020:HF1355:1"
    assert key in events(conn)
    if held is not None:
        held_now = f"select count(*) from core.event_keys k where k.dedupe_key = %s and {held('k')}"
        assert count(conn, held_now, key) == 1
        # One shortened roll call per journal is held, and nothing else.
        every = f"select count(*) from core.event_keys k where {held('k')}"
        assert count(conn, every) == len(JOURNALS) and run.counts["events"] == VOTES


def test_a_bonding_bill_passage_needs_three_fifths(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    one(
        conn,
        "update core.bills set title = 'A bill for an act relating to capital investment;"
        " authorizing the sale and issuance of state bonds' where bill_type = 'HF'"
        " and base_number = 1355 returning id",
    )
    run_votes(conn, Site(), store, today=TODAY)
    cur = conn.cursor()
    cur.execute(
        "select v.motion_kind, v.threshold from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.base_number = 1355"
    )
    rows = {tuple(r) for r in cur.fetchall()}
    conn.commit()
    assert ("passage", "three_fifths_elected") in rows
    assert ("passage", "majority_elected") not in rows


def test_members_added_later_are_linked_to_stored_casts(conn: Any, store: LocalRawStore) -> None:
    seed(conn, people=False)
    run_votes(conn, Site(), store, today=TODAY)
    linked = "select count(*) from core.vote_casts where person_id is not null"
    assert count(conn, linked) == 0
    for person in ROSTER:
        add_person(conn, *person)
    site = Site()
    [run] = run_votes(conn, site, store, today=TODAY)
    filled = count(conn, linked + " and party_at_vote = 'Democratic-Farmer-Labor'")
    assert filled > 0 and run.counts["casts_relinked"] >= filled
    house = "mn-legislature:house:2025-2026:HF0124:20250422:1"
    assert one(conn, LINKED, house, "Lee, K.") == "Kim Lee"
    assert one(conn, LINKED, house, "Anderson, P. H.") is None
    assert not set(site.calls) & {house_details_url(302, b) for b in HOUSE_BILLS}
    assert events(conn) == []


def test_the_open_states_copy_is_retired_without_a_second_event(
    conn: Any, store: LocalRawStore
) -> None:
    """Open States stored the Senate's HF 124 roll call first (same chamber, date, and counts).
    The legislature's copy takes it over and announces nothing again (decision 0095)."""
    seed(conn)
    os_vote = one(
        conn,
        "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, result, reported_counts, source_key)"
        " select b.session_id, 'mn-upper', b.id, '2025-04-10', 'Third reading', 'passage',"
        " 'majority_voting', 'roll_call', 'pass', '{\"yes\": 63, \"no\": 0}'::jsonb,"
        " 'ocd-vote/mn-hf124-senate' from core.bills b where b.identifier = 'HF 124'"
        " returning id",
    )
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "succeeded"
    assert one(conn, "select removed_at is not null from core.votes where id = %s", os_vote)
    assert run.counts["events"] == VOTES - 1  # no second vote.recorded for that roll call
    live_votes = (
        "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.identifier = 'HF 124' and v.chamber_id = 'mn-upper' and v.removed_at is null"
    )
    assert count(conn, live_votes) == 1


RAW = "select count(*) from ingest.raw_objects where source = 'mn-legislature'"


def test_k290_unchanged_lists_are_not_stored_and_an_ended_session_is_read_once_a_day(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run_votes(conn, Site(), store, today=TODAY)

    def measure(today: date) -> tuple[int, int]:
        site, before = Site(), count(conn, RAW)
        results = run_votes(conn, site, store, today=today)
        assert all(r.status == "succeeded" for r in results) and events(conn) == []
        return len(site.calls), count(conn, RAW) - before

    # The next hourly pass reads the three lists; their bytes are unchanged, so none is stored.
    assert measure(TODAY) == (3, 0)
    # The session adjourned: it is read once a day, on the day's first pass, and today's
    # passes have read it.
    cur = conn.cursor()
    cur.execute(
        "update core.sessions set end_date = '2026-05-18' where identifier = %s", (SESSION,)
    )
    conn.commit()
    assert measure(TODAY) == (0, 0)
    assert measure(TODAY + timedelta(days=1)) == (3, 0)
    assert measure(TODAY + timedelta(days=1)) == (0, 0)
    # A changed list is stored before it is parsed (rule 3).
    site, before = Site(), count(conn, RAW)
    site.routes[JOURNAL_LIST_URL] += b"\n"
    run_votes(conn, site, store, today=TODAY + timedelta(days=2))
    assert count(conn, RAW) - before == 1
