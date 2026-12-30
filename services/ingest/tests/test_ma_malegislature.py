"""Massachusetts roll calls from malegislature.gov (decision 0095), from recorded fixtures only
(AGENTS.md rule 14): parsing, vote sums, thresholds, name matching, backfill silence,
idempotency, change detection, retries, and relinking.

The fixtures in tests/fixtures/ma_malegislature/194 were recorded once with
`python -m kestrel_ingest.adapters.ma_malegislature.record`: House roll calls 1, 6, 200 and 275,
Senate roll calls 1, 80, 200 and 241 with the roll call pages of their bills, the Senate's list,
and the House leadership page.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.ma_malegislature import live
from kestrel_ingest.adapters.ma_malegislature.live import ADAPTER, MA, _unique, run_votes
from kestrel_ingest.adapters.ma_malegislature.parse import (
    LEADERSHIP_URL,
    bill_roll_calls_url,
    counted_result,
    court_number,
    house_name,
    house_pdf_url,
    house_snap,
    parse_bill_roll_calls,
    parse_house,
    parse_senate_detail,
    parse_senate_list,
    parse_senate_pdf,
    senate_detail_url,
    senate_list_url,
    senate_pdf_url,
    senate_snap,
    speaker_code,
    status_result,
    threshold,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "ma_malegislature" / "194"
HOUSE = [1, 6, 200, 275]
SENATE = [1, 80, 200, 241]  # Senate 1, the President's election, names no bill
SENATE_BILLS = {80: "H4240", 200: "H5555", 241: "H5700"}
BILLS = ["H57", "H5375", "H5699", "H4240", "H5555", "H5700"]
VOTES = 7  # four House and three Senate roll calls on those bills


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def bill_page(bill: str) -> list[Any]:
    return parse_bill_roll_calls(fixture(f"bill-{bill}.html.gz"))


def senate(n: int, person: dict[str, str | None] | None = None) -> Any:
    pdf = parse_senate_pdf(fixture(f"senate-{n}.pdf.gz"))
    casts = parse_senate_detail(fixture(f"senate-{n}.json.gz"))
    [entry] = [r for r in bill_page(SENATE_BILLS[n]) if r.number == n]
    return senate_snap(194, pdf, casts, entry, {}, person or {})


# --- parsing -----------------------------------------------------------------------------------


def test_court_numbers() -> None:
    assert court_number("194th") == 194
    assert court_number("193rd") == 193
    assert court_number("2025") is None


@pytest.mark.parametrize("n", HOUSE)
def test_house_casts_add_up_to_the_printed_counts(n: int) -> None:
    roll = parse_house(fixture(f"house-{n}.pdf.gz"))
    snap = house_snap(194, roll, {})
    assert counts_match(snap) is True
    assert 150 <= len(snap.casts) <= 160
    assert {c.position for c in snap.casts} <= {"aye", "nay", "not_voting", "present"}


def test_a_house_roll_call() -> None:
    roll = parse_house(fixture("house-275.pdf.gz"))
    snap = house_snap(194, roll, {})
    assert roll.bill is not None and roll.bill.key == "H5699"
    assert snap.source_key == "ma-malegislature:194:House:275"
    assert snap.reported_counts == {"aye": 152, "nay": 0, "not_voting": 5}
    assert (snap.motion, snap.motion_kind, snap.result) == (
        "On passing to be engrossed",
        "passage",
        "pass",
    )
    # The House's own date and time, Eastern (rule 7).
    assert snap.voted_on == date(2026, 10, 21) and snap.voted_at is not None
    assert snap.voted_at.hour == 19 and snap.voted_at.utcoffset() is not None
    assert snap.threshold == "majority_voting"


def test_house_thresholds_and_results() -> None:
    loan = house_snap(194, parse_house(fixture("house-200.pdf.gz")), {})
    assert loan.motion == "On Enactment State Loan" and loan.threshold == "two_thirds_present"
    amendment = house_snap(194, parse_house(fixture("house-1.pdf.gz")), {})
    assert amendment.result == "fail" and amendment.reported_counts["nay"] == 126
    chair = house_snap(194, parse_house(fixture("house-6.pdf.gz")), {})
    assert chair.motion_kind == "procedural" and chair.result == "pass"
    assert counted_result({"aye": 20, "nay": 10}, "two_thirds_present") == "pass"
    assert counted_result({"aye": 19, "nay": 10}, "two_thirds_present") == "fail"
    assert counted_result({"aye": 10, "nay": 10}, "majority_voting") == "fail"


def test_house_names() -> None:
    names = [name for name, _ in parse_house(fixture("house-1.pdf.gz")).casts]
    assert {"Mr. Speaker", "Tyler *", "Moran F.", "--Jones--"} <= set(names)
    assert house_name("Moran F.") == ("moran", "f")
    assert house_name("Moran, J. *") == ("moran", "j")
    assert house_name("--Jones--") == ("jones", None)
    assert house_name("Tyler *") == ("tyler", None)
    assert house_name("González") == ("gonzalez", None)


@pytest.mark.parametrize("n", [80, 200, 241])
def test_senate_casts_add_up_to_the_listed_counts(n: int) -> None:
    snap = senate(n)
    assert counts_match(snap) is True
    assert 38 <= len(snap.casts) <= 40
    assert all(c.source_member_id for c in snap.casts)


def test_a_senate_roll_call() -> None:
    snap = senate(241)
    assert snap.source_key == "ma-malegislature:194:Senate:241"
    assert snap.day_seq == 241
    assert snap.voted_on == date(2026, 11, 5) and snap.voted_at is None
    assert snap.reported_counts == {"aye": 35, "nay": 4, "not_voting": 0}
    assert (snap.motion_kind, snap.result, snap.threshold) == ("passage", "pass", "majority_voting")
    assert snap.chamber_id == "ma-upper" and snap.record_kind == "roll_call"


def test_senate_thresholds() -> None:
    override = senate(80)
    assert override.motion_kind == "override" and override.threshold == "two_thirds_present"
    assert senate(200).threshold == "two_thirds_present"  # the Senate marks it (2/3)
    assert threshold("Question on adoption of the amendment") == "majority_voting"
    assert status_result("Prevailed") == "pass" and status_result("Failed") == "fail"


def test_senate_list_pdf_and_leadership() -> None:
    assert parse_senate_list(fixture("senate-list.json.gz"))[-1] == 241
    first = parse_senate_pdf(fixture("senate-1.pdf.gz"))
    assert first.bill is None and "President of the Senate" in first.motion
    assert speaker_code(fixture("leadership.html.gz")) == "R_M1"


def test_one_person_never_takes_two_casts() -> None:
    assert _unique({"Moran": "p-1", "Moran, F.": "p-1", "Jones": "p-2", "X": None}) == {
        "Moran": None,
        "Moran, F.": None,
        "Jones": "p-2",
        "X": None,
    }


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


@pytest.fixture(autouse=True)
def scan_past_gaps(monkeypatch: pytest.MonkeyPatch) -> None:
    """The site numbers House roll calls without gaps; the fixtures keep only four of them."""
    monkeypatch.setattr(live, "LOOKAHEAD", 300)


class Site:
    """Answers GETs from the fixtures at their malegislature.gov URLs; anything else is a 404."""

    def __init__(self) -> None:
        listed = [
            r for r in json.loads(fixture("senate-list.json.gz")) if r["RollCallNumber"] in SENATE
        ]
        self.routes: dict[str, bytes] = {
            LEADERSHIP_URL: fixture("leadership.html.gz"),
            senate_list_url(194): json.dumps(listed).encode(),
        }
        for n in HOUSE:
            self.routes[house_pdf_url(194, n)] = fixture(f"house-{n}.pdf.gz")
        for n in SENATE:
            self.routes[senate_detail_url(194, n)] = fixture(f"senate-{n}.json.gz")
            self.routes[senate_pdf_url(194, n)] = fixture(f"senate-{n}.pdf.gz")
        for bill in SENATE_BILLS.values():
            self.routes[bill_roll_calls_url(194, bill)] = fixture(f"bill-{bill}.html.gz")
        self.calls: list[str] = []

    def get(self, url: str) -> Response:
        self.calls.append(url)
        if url in self.routes:
            return Response(url, 200, "application/octet-stream", self.routes[url])
        return Response(url, 404, "text/html", b"not found")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(one(conn, sql, *args))


# (full name, family, given, chamber, member code)
PEOPLE = [
    ("Ronald Mariano", "Mariano", "Ronald", "ma-lower", "R_M1"),
    ("Frank A. Moran", "Moran", "Frank", "ma-lower", "F_M1"),
    ("John J. Moran", "Moran", "John", "ma-lower", "J_M1"),
    ("Michael J. Moran", "Moran", "Michael", "ma-lower", "M_M1"),
    ("Bradley H. Jones, Jr.", "Jones", "Bradley", "ma-lower", "B_J1"),
    ("Senator DAF0", "DAF0", "Senator", "ma-upper", "DAF0"),
]


def add_person(conn: Any, full: str, family: str, given: str, chamber: str, code: str) -> None:
    person = one(
        conn,
        "insert into core.people (full_name, family_name, given_name, sort_name, links)"
        " values (%s, %s, %s, %s, %s::jsonb) returning id",
        full,
        family,
        given,
        f"{family}, {given}",
        json.dumps([{"url": f"https://malegislature.gov/Legislators/Profile/{code}"}]),
    )
    one(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, %s, 'Democratic', '2025-01-01') returning id",
        person,
        chamber,
    )


def seed(conn: Any, bills: list[str] = BILLS, people: bool = True) -> None:
    ensure_state(conn, "ma")
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        MA,
    )
    session_id = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '194th', '194th General Court', 'regular', true) returning id",
        MA,
    )
    for bill in bills:
        number = int(bill[1:])
        one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
            " last_run_id) values (%s, %s, 'ma-lower', 'H', %s, %s, 'An act', 'introduced',"
            " '2026-11-01', %s, now(), %s) returning id",
            MA,
            session_id,
            number,
            f"H {number}",
            bill.encode(),
            run_id,
        )
    for person in PEOPLE if people else []:
        add_person(conn, *person)


def cursor_of(conn: Any) -> dict[str, Any]:
    value = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    return value if isinstance(value, dict) else json.loads(value)


def live_cursor(conn: Any, backfill: str | None = None, **extra: Any) -> None:
    """The 194th already read, its backfill started at `backfill` (None: every roll call is new)."""
    value = {"courts": {"194": {"backfill": backfill, "house_next": 1}}, "retry": {}, "skip": []}
    save_cursor(conn, ADAPTER, MA, Cursor(value | extra))
    conn.commit()


def events(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key from core.bill_events e join core.event_keys k on k.id = e.event_id"
    )
    keys = sorted(r[0] for r in cur.fetchall())
    conn.commit()
    return keys


MA_VOTES = "select count(*) from core.votes where source_key like 'ma-malegislature:%%'"


def test_the_first_run_backfills_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    results = run_votes(conn, Site(), store)
    assert [r.status for r in results] == ["succeeded", "succeeded"]
    assert count(conn, MA_VOTES) == VOTES
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert count(conn, "select count(*) from core.vote_tallies where casts_match is not true") == 0
    assert events(conn) == []  # rule 5
    # Every page is stored raw before it is parsed (rule 3).
    stored = "select count(*) from ingest.raw_objects where source = 'ma-malegislature'"
    assert count(conn, stored + " and http_status = 200") == 1 + 1 + 4 + 2 * 4 + 3
    # The printed name links each House cast: the Speaker by the leadership page, the three
    # Morans by their initials, and Jones despite the dashes around his name.
    linked = (
        "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.chamber_id = %s and c.person_id is not null and c.party_at_vote = 'Democratic'"
    )
    assert count(conn, linked, "ma-lower") == 5 * 4
    assert count(conn, linked, "ma-upper") == 3  # the member code links each Senate cast
    cursor = cursor_of(conn)
    assert cursor["courts"]["194"]["house_next"] == 276
    assert datetime.fromisoformat(cursor["courts"]["194"]["backfill"])
    assert cursor["retry"] == {} and cursor["skip"] == ["ma-malegislature:194:Senate:1"]


def test_a_second_run_writes_nothing_new(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run_votes(conn, Site(), store)
    site = Site()
    [again] = run_votes(conn, site, store)
    assert again.status == "succeeded" and again.counts["votes_written"] == 0
    # It reads only the leadership page, the next House numbers, and the Senate list.
    assert site.calls == [
        LEADERSHIP_URL,
        *(house_pdf_url(194, n) for n in range(276, 276 + live.LOOKAHEAD)),
        senate_list_url(194),
    ]
    assert events(conn) == []


def test_a_live_run_records_each_new_roll_call(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and run.counts["events"] == VOTES
    assert len(events(conn)) == VOTES


def test_history_is_silent_and_a_newer_vote_alerts(conn: Any, store: LocalRawStore) -> None:
    # The backfill started on July 1, 2026, at 8 AM Eastern. House 275 (October 21) and Senate
    # 241 (November 5) came after it; the rest are history, and the Senate's July 1 roll call,
    # which has a date but no time, counts as history too.
    seed(conn)
    live_cursor(conn, datetime(2026, 7, 1, 12, tzinfo=UTC).isoformat())
    [run] = run_votes(conn, Site(), store)
    assert run.counts["votes_written"] == VOTES and run.counts["events"] == 2
    keys = events(conn)
    assert len(keys) == 2
    assert any(":House:275" in k for k in keys) and any(":Senate:241" in k for k in keys)


def test_a_missing_bill_is_retried_then_stored_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn, bills=[b for b in BILLS if b != "H5700"])
    results = run_votes(conn, Site(), store)
    assert [r.status for r in results] == ["partial", "succeeded"]
    assert cursor_of(conn)["retry"] == {"194/Senate/241": {"attempts": 1}}
    assert count(conn, MA_VOTES) == VOTES - 1

    # The Open States load adds H 5700. The roll call predates the backfill: no alert.
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
        " last_run_id) select jurisdiction_id, session_id, origin_chamber_id, 'H', 5700,"
        " 'H 5700', 'An act', 'introduced', last_action_on, 'H5700', now(), last_run_id"
        " from core.bills limit 1"
    )
    conn.commit()
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and run.counts["votes_written"] == 1
    assert count(conn, MA_VOTES) == VOTES and events(conn) == []
    assert cursor_of(conn)["retry"] == {}


def test_a_roll_call_that_keeps_failing_is_dropped(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    retry = {"194/Senate/241": {"attempts": live.MAX_ATTEMPTS - 1}}
    live_cursor(conn, None, retry=retry)
    site = Site()
    site.routes.pop(senate_pdf_url(194, 241))
    [run] = run_votes(conn, site, store)
    assert run.status == "partial"
    assert any("gave up" in e["error"] for e in run.errors)
    cursor = cursor_of(conn)
    assert cursor["retry"] == {} and "ma-malegislature:194:Senate:241" in cursor["skip"]
    # A skipped roll call is not fetched again.
    site = Site()
    run_votes(conn, site, store)
    assert senate_detail_url(194, 241) not in site.calls


def test_members_added_later_are_linked_to_stored_casts(conn: Any, store: LocalRawStore) -> None:
    seed(conn, people=False)
    run_votes(conn, Site(), store)
    linked = "select count(*) from core.vote_casts where person_id is not null"
    assert count(conn, linked) == 0
    # The people import adds them: the next pass links their casts by printed name and by
    # member code, fetching no roll call again.
    for person in PEOPLE:
        add_person(conn, *person)
    site = Site()
    [run] = run_votes(conn, site, store)
    assert run.counts["casts_relinked"] >= 5 * 4 + 3
    assert count(conn, linked + " and party_at_vote = 'Democratic'") == 5 * 4 + 3
    assert not set(site.calls) & {house_pdf_url(194, n) for n in HOUSE}
    assert not set(site.calls) & {senate_detail_url(194, n) for n in SENATE}
    assert events(conn) == []


def test_a_house_outage_ends_the_scan_and_the_senate_still_runs(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "LOOKAHEAD", 3)
    seed(conn)
    live_cursor(conn)
    site = Site()
    house = {house_pdf_url(194, n) for n in range(1, 400)}
    real_get = site.get

    def get(url: str) -> Response:
        if url in house:
            site.calls.append(url)
            return Response(url, 503, "text/html", b"unavailable")
        return real_get(url)

    site.get = get  # type: ignore[method-assign]
    [run] = run_votes(conn, site, store)
    assert run.status == "partial"
    # Three failures end the House scan, which resumes from the first of them next run.
    assert len([u for u in site.calls if u in house]) == live.LOOKAHEAD
    cursor = cursor_of(conn)
    assert cursor["courts"]["194"]["house_next"] == 1
    assert sorted(cursor["retry"]) == ["194/House/1", "194/House/2", "194/House/3"]
    assert count(conn, MA_VOTES + " and source_key like '%%:Senate:%%'") == 3

    # The House is back: the retried numbers and the rest are read.
    monkeypatch.setattr(live, "LOOKAHEAD", 300)
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and count(conn, MA_VOTES) == VOTES
    assert cursor_of(conn)["retry"] == {}


def test_numbers_missing_after_an_outage_are_read_later(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """House 276 to 278 fail during an outage, then 404 because the House has not voted yet:
    the scan stays at 276 and asks for them again on the next run."""
    seed(conn)
    run_votes(conn, Site(), store)
    assert cursor_of(conn)["courts"]["194"]["house_next"] == 276
    monkeypatch.setattr(live, "LOOKAHEAD", 3)
    site = Site()
    real_get = site.get

    def down(url: str) -> Response:
        if "/HouseRollCall" in url:
            site.calls.append(url)
            return Response(url, 503, "text/html", b"unavailable")
        return real_get(url)

    site.get = down  # type: ignore[method-assign]
    run_votes(conn, site, store)
    assert sorted(cursor_of(conn)["retry"]) == ["194/House/276", "194/House/277", "194/House/278"]

    run_votes(conn, Site(), store)  # back up; nothing new yet
    cursor = cursor_of(conn)
    assert cursor["retry"] == {} and cursor["courts"]["194"]["house_next"] == 276
    site = Site()
    run_votes(conn, site, store)
    assert house_pdf_url(194, 276) in site.calls


RAW = "select count(*) from ingest.raw_objects where source = 'ma-malegislature'"


def past_court(conn: Any, end: str | None) -> None:
    """The 193rd General Court, ended on `end`, with one bill and no roll call on the site."""
    session_id = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " end_date) values (%s, '193rd', '193rd General Court', 'regular', true, %s)"
        " returning id",
        MA,
        end,
    )
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
        " last_run_id) select jurisdiction_id, %s, origin_chamber_id, 'H', 1, 'H 1', 'An act',"
        " 'introduced', last_action_on, 'H1-193', now(), last_run_id from core.bills limit 1"
        " returning id",
        session_id,
    )


def test_k290_a_quiet_hour_stores_nothing_and_a_past_court_is_read_once_a_day(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    past_court(conn, None)

    def site() -> Site:
        s = Site()
        s.routes[senate_list_url(193)] = b"[]"
        return s

    start = datetime(2026, 11, 30, 15, tzinfo=UTC)
    run_votes(conn, site(), store, now=start)
    monkeypatch.setattr(live, "LOOKAHEAD", 3)

    def measure(now: datetime) -> tuple[int, int]:
        s, before = site(), count(conn, RAW)
        results = run_votes(conn, s, store, now=now)
        assert all(r.status == "succeeded" for r in results) and events(conn) == []
        return len(s.calls), count(conn, RAW) - before

    # An hour later: the Speaker, three House numbers and the Senate list of the 194th, all
    # unchanged or missing, so nothing is stored. The 193rd was read today.
    assert measure(start.replace(hour=16)) == (5, 0)
    # The next day the 193rd is read once more; its unchanged list is not stored again.
    assert measure(start + timedelta(days=1, hours=1)) == (9, 0)
    # A court that ended long ago is no longer scanned at all.
    cur = conn.cursor()
    cur.execute("update core.sessions set end_date = '2025-01-06' where identifier = '193rd'")
    conn.commit()
    assert measure(start + timedelta(days=2)) == (5, 0)
    # A changed Senate list and a found House roll call are still stored (rule 3).
    s = site()
    s.routes[senate_list_url(194)] = s.routes[senate_list_url(194)][:-1] + b" ]"
    before = count(conn, RAW)
    run_votes(conn, s, store, now=start + timedelta(days=2, hours=1))
    assert count(conn, RAW) - before == 1
