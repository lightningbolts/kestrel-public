"""Vermont roll calls from legislature.vermont.gov (decision 0098), from recorded fixtures only
(AGENTS.md rule 14): parsing, vote sums, thresholds, name matching, backfill silence,
idempotency, live events, the history cutoff, retries, relinking, and the takeover of Open
States' copy.

The fixtures in tests/fixtures/vt_legislature/2026 were recorded once with
`python -m kestrel_ingest.adapters.vt_legislature.record`: roll call summaries 1, 100, 150, 175,
and 188 to 192, the journals they link (slimmed), and the House and Senate member lists.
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
from kestrel_ingest.adapters.vt_legislature import live
from kestrel_ingest.adapters.vt_legislature.live import ADAPTER, VT, _unique, run_votes
from kestrel_ingest.adapters.vt_legislature.parse import (
    find_casts,
    fold,
    journal_blocks,
    journal_name,
    journal_url,
    match_member,
    parse_bill,
    parse_people,
    parse_summary,
    people_url,
    roll_call_url,
    session_year,
    threshold,
    vote_snap,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor, start_run, store_raw
from kestrel_ingest.snapshot import VoteSnap
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "vt_legislature" / "2026"
ROLL_CALLS = [1, 100, 150, 175, 188, 189, 190, 191, 192]  # 1, a confirmation, names no bill
JOURNALS = ["hj260310", "hj260529", "sj260513", "sj260526"]
BILLS = [("H", 545), ("H", 660), ("H", 727), ("H", 949), ("H", 955), ("S", 208), ("JRS", 56)]
VOTES = 8


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def summary(n: int) -> Any:
    return parse_summary(fixture(f"roll-call-{n}.html.gz"), n)


def names(n: int) -> Any:
    s = summary(n)
    return find_casts(journal_blocks(fixture(f"{journal_name(s)}.pdf.gz"), s.chamber), s)


def snap(n: int) -> VoteSnap:
    return vote_snap(2026, summary(n), [(name, pos, None, None) for name, pos in names(n)])


# --- parsing -----------------------------------------------------------------------------------


def test_session_years_and_bills() -> None:
    assert session_year("2025-2026") == 2026
    assert session_year("2021.1") is None and session_year("2021S1") is None
    assert parse_bill("H.727 An act relating to") is not None
    assert parse_bill("J.R.S.56 Joint resolution") == parse_bill("J.R.S. 56")
    ref = parse_bill("J.R.S.56")
    assert ref is not None and (ref.bill_type, ref.number) == ("JRS", 56)
    assert parse_bill(" ") is None


def test_a_summary() -> None:
    s = summary(188)
    assert s.bill is not None and s.bill.key == "H.727"
    assert (s.chamber, s.journal, s.page, s.passed) == ("House", "hj260529", 17, False)
    assert s.counts == {"aye": 83, "nay": 52, "absent": 15}
    # The site's own time, Eastern (rule 7).
    assert s.voted_at.isoformat() == "2026-05-29T13:36:06-04:00"


def test_a_confirmation_names_no_bill() -> None:
    s = summary(1)
    assert s.bill is None and s.chamber == "Senate" and s.journal is None


def test_a_broken_journal_link_falls_back_to_the_days_journal() -> None:
    s = summary(100)
    assert (s.journal, s.page, s.chamber) == ("hj260310", None, "House")
    assert journal_name(s) == "hj260310"


@pytest.mark.parametrize("n", [n for n in ROLL_CALLS if n != 1])
def test_journal_names_add_up_to_the_summary(n: int) -> None:
    vote = snap(n)
    assert counts_match(vote) is True
    assert {c.position for c in vote.casts} <= {"aye", "nay", "absent"}
    # The House has 150 seats, the Senate 30; a presiding Speaker who does not vote is in no list.
    assert len(vote.casts) in ((30,) if vote.chamber_id == "vt-upper" else (149, 150))


def test_a_row_drawn_across_the_columns() -> None:
    # The March 10 journal draws the first row of its absent list left to right.
    absent = [name for name, pos in names(100) if pos == "absent"]
    assert absent[:3] == ["Christie of Hartford", "Hooper of Randolph", "O'Brien of Tunbridge"]
    assert len(absent) == 12


def test_a_town_that_wraps_to_the_next_line() -> None:
    house = [name for name, _ in names(100)]
    assert {"Krasnow of South Burlington", "Carris Duncan of Whitingham"} <= set(house)
    assert "Burlington" not in house


def test_thresholds_motions_and_results() -> None:
    override = snap(188)
    assert (override.motion_kind, override.threshold, override.result) == (
        "override",
        "two_thirds_present",
        "fail",
    )
    rules = snap(191)
    assert (rules.motion_kind, rules.threshold) == ("procedural", "other")
    third = snap(175)
    assert (third.chamber_id, third.motion_kind, third.threshold, third.result) == (
        "vt-upper",
        "passage",
        "majority_voting",
        "pass",
    )
    assert snap(192).result == "pass"
    assert threshold("Shall the bill pass?") == "majority_voting"


def test_member_names() -> None:
    house = parse_people(fixture("people-House.json.gz"))
    senate = parse_people(fixture("people-Senate.json.gz"))
    milton = [match_member(f"Morgan, {i}. of Milton", "House", house) for i in "LM"]
    assert all(milton) and milton[0] != milton[1]
    assert match_member("Morgan of Milton", "House", house) is None  # two share it
    vyhovsky = match_member("V yhovsky", "Senate", senate)  # the journal's stray space
    assert vyhovsky is not None and vyhovsky.last == "Vyhovsky"
    assert match_member("Nobody", "Senate", senate) is None
    assert fold("O'Brien of Tunbridge") == "obrienoftunbridge"
    # Every name in the recorded journals matches exactly one member.
    for n in ROLL_CALLS[1:]:
        s = summary(n)
        members = house if s.chamber == "House" else senate
        missed = [name for name, _ in names(n) if match_member(name, s.chamber, members) is None]
        assert missed == [], (n, missed)


def test_one_person_never_takes_two_casts() -> None:
    assert _unique(["p-1", "p-1", "p-2", None]) == [None, None, "p-2", None]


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
    """The site numbers roll calls without gaps; the fixtures keep only some of them."""
    monkeypatch.setattr(live, "LOOKAHEAD", 100)


class Site:
    """Answers GETs from the fixtures at their legislature.vermont.gov URLs; anything else is a
    404."""

    def __init__(self) -> None:
        self.routes: dict[str, bytes] = {
            people_url(2026, c): fixture(f"people-{c}.json.gz") for c in ("House", "Senate")
        }
        for n in ROLL_CALLS:
            self.routes[roll_call_url(2026, n)] = fixture(f"roll-call-{n}.html.gz")
        for name in JOURNALS:
            self.routes[journal_url(2026, name)] = fixture(f"{name}.pdf.gz")
        self.calls: list[str] = []

    def get(self, url: str) -> Response:
        self.calls.append(url)
        if url in self.routes:
            return Response(url, 200, "application/octet-stream", self.routes[url])
        return Response(url, 404, "text/html", b"Page not found")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(one(conn, sql, *args))


def add_people(conn: Any) -> int:
    """Every member on the site's lists, as the people import writes them: a core link to the
    member's page carries the site's PersonID."""
    added = 0
    for chamber, chamber_id in (("House", "vt-lower"), ("Senate", "vt-upper")):
        for m in parse_people(fixture(f"people-{chamber}.json.gz")):
            person = one(
                conn,
                "insert into core.people (full_name, family_name, given_name, sort_name, links)"
                " values (%s, %s, %s, %s, %s::jsonb) returning id",
                f"{m.first} {m.last}",
                m.last,
                m.first,
                f"{m.last}, {m.first}",
                json.dumps(
                    [{"url": f"https://legislature.vermont.gov/people/single/2026/{m.person_id}"}]
                ),
            )
            one(
                conn,
                "insert into core.person_roles (person_id, chamber_id, party, start_date)"
                " values (%s, %s, 'Democratic', '2025-01-01') returning id",
                person,
                chamber_id,
            )
            added += 1
    return added


def add_bill(conn: Any, session_id: Any, run_id: Any, bill_type: str, number: int) -> None:
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
        " last_run_id) values (%s, %s, 'vt-lower', %s, %s, %s, 'An act', 'introduced',"
        " '2026-05-01', %s, now(), %s) returning id",
        VT,
        session_id,
        bill_type,
        number,
        f"{bill_type} {number}",
        f"{bill_type}{number}".encode(),
        run_id,
    )


def seed(conn: Any, bills: list[tuple[str, int]] = BILLS, people: bool = True) -> None:
    ensure_state(conn, "vt")
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        VT,
    )
    session_id = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025-2026', '2025-2026 Session', 'regular', true) returning id",
        VT,
    )
    for bill_type, number in bills:
        add_bill(conn, session_id, run_id, bill_type, number)
    if people:
        add_people(conn)


def cursor_of(conn: Any) -> dict[str, Any]:
    value = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    return value if isinstance(value, dict) else json.loads(value)


def live_cursor(conn: Any, backfill: str | None = None, **extra: Any) -> None:
    """2026 already read, its backfill started at `backfill` (None: every roll call is new)."""
    value = {"years": {"2026": {"backfill": backfill, "next": 1}}, "retry": {}, "skip": []}
    save_cursor(conn, ADAPTER, VT, Cursor(value | extra))
    conn.commit()


def events(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key from core.bill_events e join core.event_keys k on k.id = e.event_id"
    )
    keys = sorted(r[0] for r in cur.fetchall())
    conn.commit()
    return keys


VT_VOTES = "select count(*) from core.votes where source_key like 'vt-legislature:%%'"
CASTS = (
    "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
    " where v.source_key like 'vt-legislature:%%'"
)


def test_the_first_run_backfills_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    site = Site()
    results = run_votes(conn, site, store)
    assert [r.status for r in results] == ["succeeded", "succeeded"]
    assert count(conn, VT_VOTES) == VOTES
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert count(conn, "select count(*) from core.vote_tallies where casts_match is not true") == 0
    assert events(conn) == []  # rule 5
    # Every page is stored raw before it is parsed (rule 3): the summaries, each journal once,
    # and the two member lists.
    stored = "select count(*) from ingest.raw_objects where source = 'vt-legislature'"
    assert count(conn, stored + " and http_status = 200") == len(ROLL_CALLS) + len(JOURNALS) + 2
    # Each journal is fetched once a run, however many roll calls it prints.
    assert site.calls.count(journal_url(2026, "hj260529")) == 1
    # Every cast links by the site's PersonID, with party from the role.
    assert count(conn, CASTS) == sum(len(snap(n).casts) for n in ROLL_CALLS[1:])
    assert count(conn, CASTS + " and c.person_id is null") == 0
    assert count(conn, CASTS + " and c.party_at_vote = 'Democratic'") == count(conn, CASTS)
    cursor = cursor_of(conn)
    assert cursor["years"]["2026"]["next"] == 193
    assert datetime.fromisoformat(cursor["years"]["2026"]["backfill"])
    assert cursor["retry"] == {} and cursor["skip"] == ["vt-legislature:2026:1"]


def test_a_second_run_writes_nothing_new(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run_votes(conn, Site(), store)
    site = Site()
    [again] = run_votes(conn, site, store)
    assert again.status == "succeeded" and again.counts["votes_written"] == 0
    # It reads only the next numbers: no journal and no member list.
    assert site.calls == [roll_call_url(2026, n) for n in range(193, 193 + live.LOOKAHEAD)]
    assert events(conn) == []


def test_a_live_run_records_each_new_roll_call(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and run.counts["events"] == VOTES
    assert len(events(conn)) == VOTES


def test_history_is_silent_and_a_newer_vote_alerts(conn: Any, store: LocalRawStore) -> None:
    # The backfill started on May 29, 2026, at 2 PM Eastern: roll call 188 (1:36 PM) is
    # history, and the later ones that day alert.
    seed(conn)
    live_cursor(conn, datetime(2026, 5, 29, 18, tzinfo=UTC).isoformat())
    [run] = run_votes(conn, Site(), store)
    assert run.counts["votes_written"] == VOTES
    keys = events(conn)
    cutoff = datetime(2026, 5, 29, 18, tzinfo=UTC)
    later = [n for n in ROLL_CALLS[1:] if summary(n).voted_at > cutoff]
    assert 0 < len(later) < VOTES and len(keys) == len(later)
    assert not any(k.endswith(":188") for k in keys)


def test_a_missing_bill_is_retried_then_stored_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn, bills=[b for b in BILLS if b != ("JRS", 56)])
    results = run_votes(conn, Site(), store)
    assert [r.status for r in results] == ["partial", "succeeded"]
    assert cursor_of(conn)["retry"] == {"2026/192": {"attempts": 1}}
    assert count(conn, VT_VOTES) == VOTES - 1

    # The Open States load adds JRS 56. The roll call predates the backfill: no alert.
    session_id = one(conn, "select id from core.sessions where jurisdiction_id = %s", VT)
    run_id = one(conn, "select id from ingest.runs where adapter = 'openstates'")
    add_bill(conn, session_id, run_id, "JRS", 56)
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and run.counts["votes_written"] == 1
    assert count(conn, VT_VOTES) == VOTES and events(conn) == []
    assert cursor_of(conn)["retry"] == {}


def test_a_roll_call_that_keeps_failing_is_dropped(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn, None, retry={"2026/190": {"attempts": live.MAX_ATTEMPTS - 1}})
    site = Site()
    site.get = _failing(site, {roll_call_url(2026, 190)})  # type: ignore[method-assign]
    [run] = run_votes(conn, site, store)
    assert run.status == "partial"
    assert any("gave up" in e["error"] for e in run.errors)
    cursor = cursor_of(conn)
    assert "2026/190" not in cursor["retry"] and "vt-legislature:2026:190" in cursor["skip"]
    # A skipped roll call is not fetched again.
    site = Site()
    run_votes(conn, site, store)
    assert roll_call_url(2026, 190) not in site.calls


def _failing(site: Site, urls: set[str]) -> Any:
    real = site.get

    def get(url: str) -> Response:
        if url in urls:
            site.calls.append(url)
            return Response(url, 503, "text/html", b"unavailable")
        return real(url)

    return get


def test_an_outage_ends_the_scan_and_counts_as_misses(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "LOOKAHEAD", 3)
    seed(conn)
    live_cursor(conn)
    site = Site()
    down = {roll_call_url(2026, n) for n in range(1, 400)}
    site.get = _failing(site, down)  # type: ignore[method-assign]
    [run] = run_votes(conn, site, store)
    assert run.status == "partial"
    # Three failures end the scan, which resumes from the first of them next run.
    assert len([u for u in site.calls if u in down]) == live.LOOKAHEAD
    cursor = cursor_of(conn)
    assert cursor["years"]["2026"]["next"] == 1
    assert sorted(cursor["retry"]) == ["2026/1", "2026/2", "2026/3"]

    # The site is back: the retried numbers and the rest are read.
    monkeypatch.setattr(live, "LOOKAHEAD", 100)
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and count(conn, VT_VOTES) == VOTES
    assert cursor_of(conn)["retry"] == {}


def test_a_journal_not_posted_yet_fills_the_names_later(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live_cursor(conn)
    site = Site()
    site.routes.pop(journal_url(2026, "sj260526"))
    [run] = run_votes(conn, site, store)
    assert run.status == "succeeded" and run.counts["journal_not_posted"] == 1
    # Roll call 175 is stored with its totals alone, and announced once.
    assert count(conn, VT_VOTES) == VOTES and len(events(conn)) == VOTES
    totals_only = CASTS + " and v.source_key = 'vt-legislature:2026:175'"
    assert count(conn, totals_only) == 0
    assert cursor_of(conn)["retry"] == {"2026/175": {"attempts": 1, "casts": True}}

    # The journal is posted: the names replace the totals-only row, with no second event.
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and run.counts["votes_written"] == 1
    assert count(conn, totals_only) == 30 and len(events(conn)) == VOTES
    assert cursor_of(conn)["retry"] == {}


def test_a_journal_that_does_not_add_up_is_reported_once(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    live_cursor(conn)
    site = Site()
    real = live.find_casts
    monkeypatch.setattr(live, "find_casts", lambda b, s: None if s.number == 150 else real(b, s))
    [run] = run_votes(conn, site, store)
    assert run.status == "partial" and run.counts["journal_mismatch"] == 1
    assert [e["ref"] for e in run.errors] == ["2026/150"]
    assert count(conn, VT_VOTES) == VOTES
    assert count(conn, CASTS + " and v.source_key = 'vt-legislature:2026:150'") == 0
    # The next run reports nothing. The journal has the bytes that did not add up, so the
    # summary is not read again (K-290): the run asks for the journal alone.
    site = Site()
    [run] = run_votes(conn, site, store)
    assert run.status == "succeeded" and run.counts["journal_unchanged"] == 1
    assert roll_call_url(2026, 150) not in site.calls
    assert cursor_of(conn)["retry"] == {"2026/150": {"attempts": 2, "casts": True}}
    # A journal posted again with new bytes is matched again, and still reported only once.
    site = Site()
    name = cursor_of(conn)["waits"]["2026/150"][0]
    site.routes[journal_url(2026, name)] += b"\n"
    [run] = run_votes(conn, site, store)
    assert run.status == "succeeded" and run.counts["journal_mismatch"] == 1
    assert roll_call_url(2026, 150) in site.calls
    assert cursor_of(conn)["retry"] == {"2026/150": {"attempts": 3, "casts": True}}


def test_members_added_later_are_linked_to_stored_casts(conn: Any, store: LocalRawStore) -> None:
    seed(conn, people=False)
    run_votes(conn, Site(), store)
    linked = CASTS + " and c.person_id is not null"
    assert count(conn, linked) == 0
    # The people import adds them: the next pass links their casts by PersonID, fetching no
    # roll call again.
    add_people(conn)
    site = Site()
    [run] = run_votes(conn, site, store)
    total = count(conn, CASTS)
    assert run.counts["casts_relinked"] >= total
    assert count(conn, linked + " and c.party_at_vote = 'Democratic'") == total
    assert not set(site.calls) & {roll_call_url(2026, n) for n in ROLL_CALLS}
    assert events(conn) == []


def test_the_adapter_takes_over_the_open_states_copy(conn: Any, store: LocalRawStore) -> None:
    # Open States stored roll call 188 first and announced it.
    seed(conn)
    run_id = start_run(conn, "openstates", VT, "live")
    raw = RawObject(
        RawRef("openstates", "vt-188"),
        (
            RawPart(
                "body",
                "test://openstates/vt/188",
                datetime.now(UTC),
                200,
                "application/json",
                b"open states copy",
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    copy = VoteSnap(
        source_key="ocd-vote/00000000-0000-0000-0000-000000000188",
        chamber_id="vt-lower",
        voted_on=date(2026, 5, 29),
        motion="Shall the bill pass, notwithstanding the Governor's refusal to approve the bill?",
        motion_kind="override",
        threshold="two_thirds_present",
        result="fail",
        reported_counts={"yes": 83, "no": 52, "not voting": 15},
    )
    done = commit_bill_votes(
        conn,
        [copy],
        source="openstates",
        jurisdiction_id=VT,
        session_identifier="2025-2026",
        bill_type="H",
        base_number=727,
        run_id=run_id,
        run_kind="live",
        raw_object_id=raw_id,
    )
    assert done is not None and done.recorded == 1
    announced = events(conn)

    live_cursor(conn)
    [run] = run_votes(conn, Site(), store)
    # Roll call 188 replaces the Open States copy without a second vote.recorded; the other
    # roll calls are new.
    assert run.counts["events"] == VOTES - 1
    assert len(events(conn)) == len(announced) + VOTES - 1
    live_188 = (
        "select v.source_key from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.bill_type = 'H' and b.base_number = 727 and v.removed_at is null"
    )
    cur = conn.cursor()
    cur.execute(live_188)
    assert [r[0] for r in cur.fetchall()] == ["vt-legislature:2026:188"]
    conn.commit()


def test_a_failed_relink_keeps_the_runs_votes(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0139: a relink that fails (here a statement error, as a timeout would be) is an
    # error on the run, not the end of it, and the next run tries it again.
    seed(conn, people=False)
    run_votes(conn, Site(), store)
    stored = count(conn, CASTS)
    add_people(conn)

    def failing(conn: Any, members: Any) -> int:
        conn.cursor().execute("select 1 / 0")
        return 0

    monkeypatch.setattr(live, "relink", failing)
    [run] = run_votes(conn, Site(), store)
    assert run.status == "partial" and [e["ref"] for e in run.errors] == ["relink"]
    assert count(conn, CASTS) == stored
    assert count(conn, CASTS + " and c.person_id is not null") == 0
    monkeypatch.undo()
    [run] = run_votes(conn, Site(), store)
    assert run.status == "succeeded" and run.counts["casts_relinked"] >= stored


def test_a_database_error_records_the_run_as_failed(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The error aborts the transaction; the handler rolls back so finish_run can record it.
    seed(conn)
    run_votes(conn, Site(), store)

    def broken(conn: Any, *args: Any) -> None:
        conn.cursor().execute("select 1 / 0")

    monkeypatch.setattr(live, "relink_if_changed", broken)
    with pytest.raises(pg8000.dbapi.DatabaseError):
        run_votes(conn, Site(), store)
    status = "select status from ingest.runs where adapter = %s order by id desc limit 1"
    assert one(conn, status, ADAPTER) == "failed"


def test_a_roll_call_waiting_on_its_journal_asks_only_for_the_journal(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K-232 (decision 0310): while the journal is still not posted, a run asks for the journal
    alone, not the summary again (30 seconds each at the site's Crawl-delay)."""
    seed(conn)
    live_cursor(conn)
    summary_175 = roll_call_url(2026, 175)
    journal = journal_url(2026, "sj260526")

    def unposted() -> Site:
        site = Site()
        site.routes.pop(journal)
        return site

    run_votes(conn, unposted(), store)
    assert cursor_of(conn)["waits"] == {"2026/175": ["sj260526", "Senate"]}

    # As before K-232, when every run read the summary again: RECHECK 1.
    monkeypatch.setattr(live, "RECHECK", 1)
    before = unposted()
    [run] = run_votes(conn, before, store)
    assert before.calls.count(summary_175) == 1 and before.calls.count(journal) == 1
    assert run.counts["journal_still_not_posted"] == 0

    monkeypatch.setattr(live, "RECHECK", 8)
    after = unposted()
    [run] = run_votes(conn, after, store)
    assert after.calls.count(summary_175) == 0 and after.calls.count(journal) == 1
    assert len(after.calls) == len(before.calls) - 1
    assert run.counts["journal_still_not_posted"] == 1
    assert cursor_of(conn)["retry"] == {"2026/175": {"attempts": 3, "casts": True}}

    # The journal is posted: the next run reads the summary and stores the names.
    [run] = run_votes(conn, Site(), store)
    assert run.counts["votes_written"] == 1
    assert cursor_of(conn)["retry"] == {} and "waits" not in cursor_of(conn)


RAW = "select count(*) from ingest.raw_objects where source = 'vt-legislature'"


def test_k290_a_quiet_run_stores_nothing_and_an_ended_biennium_is_read_once_a_day(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two roll calls whose journals do not add up wait for MAX_CASTS runs, as seven did in
    production in November 2026."""
    seed(conn)
    live_cursor(conn)
    real = live.find_casts
    monkeypatch.setattr(
        live, "find_casts", lambda b, s: None if s.number in (150, 188) else real(b, s)
    )
    start = datetime(2026, 11, 30, 15, tzinfo=UTC)
    run_votes(conn, Site(), store, now=start)
    monkeypatch.setattr(live, "LOOKAHEAD", 3)

    def measure(now: datetime) -> tuple[int, int]:
        site, before = Site(), count(conn, RAW)
        run_votes(conn, site, store, now=now)
        return len(site.calls), count(conn, RAW) - before

    # Three hours later: the two journals and the next three numbers (404s). The summaries
    # are not read again, and nothing is stored.
    assert measure(start + timedelta(hours=3)) == (5, 0)
    assert cursor_of(conn)["retry"] == {
        "2026/150": {"attempts": 2, "casts": True},
        "2026/188": {"attempts": 2, "casts": True},
    }
    # The biennium's session ended: the day's later passes read nothing.
    cur = conn.cursor()
    cur.execute("update core.sessions set end_date = '2026-05-30' where identifier = '2025-2026'")
    conn.commit()
    assert measure(start + timedelta(hours=6)) == (0, 0)
    assert measure(start + timedelta(days=1)) == (5, 0)
