"""K-350: the Missouri journal runner attaches members' casts to the votes Open States stored
with counts only (decision 0421), against a scratch database.

Open States' copies of HB 1740's House third reading (April 2, 2026) and HCS HB 2002's Senate
third reading (April 22, 2026) are seeded with counts and no casts, as production holds them,
with the members the journals name. The journals come from tests/fixtures/mo_legislature
(README.md, "Journals"); no test calls the live source (rule 14)."""

from __future__ import annotations

import gzip
import re
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature.endpoints import JOURNAL_SOURCE, LOWER, MO, UPPER
from kestrel_ingest.adapters.mo_legislature.journal import State, run_backfill, run_live
from kestrel_ingest.adapters.mo_legislature.journals import parse_journal, parse_senate_list
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.sessions import ensure_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import (
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, CastSnap, VoteSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mo_legislature"
SENATE_54 = "/26info/Journals/RDay5404221064-1119.pdf"
APR2 = date(2026, 4, 2)
APR22 = date(2026, 4, 22)
LATER = datetime(2026, 12, 1, 15, tzinfo=UTC)
SQUARE = "SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,0 0)))"


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def routes() -> dict[str, Recorded]:
    """The House journal of day 46, then the House's error page for day 47; the Senate list,
    the day 54 journal, and a 404 for every other Senate journal (not recorded)."""
    out = {
        ep.house_journal_url(2026, 46): Recorded(fixture("house-journal-046"), "application/pdf"),
        ep.house_journal_url(2026, 47): Recorded(fixture("house-journal-074"), "text/html"),
        ep.senate_journal_list_url(2026): Recorded(fixture("senate-journal-list"), "text/html"),
    }
    for path in parse_senate_list(fixture("senate-journal-list")):
        url = f"{ep.SENATE_SITE}{path}"
        if path == SENATE_54:
            out[url] = Recorded(fixture("senate-journal-RDay5404221064-1119"), "application/pdf")
        else:
            out[url] = Recorded(b"", "text/html", status=404)
    return out


# --- seeding ------------------------------------------------------------------------------------


def seed_members(db: Any, chamber_id: str, names: set[str], extra: tuple[str, ...]) -> None:
    """One seated member per printed name ('Jones (12)' sits for district 12), and `extra`
    members no roll call names (the Speaker, printed as "Mr. Speaker")."""
    cur = db.cursor()
    for raw in sorted({*names, *extra}):
        if raw.startswith("Mr. "):
            continue
        m = re.fullmatch(r"(.+?) \((\d+)\)", raw)
        family, code = (m[1], m[2]) if m else (raw, None)
        district = None
        if code is not None:
            cur.execute(
                "insert into core.districts"
                " (chamber_id, plan_year, valid_from, code, name, geom, centroid)"
                " values (%s, 2022, '2023-01-01', %s, %s, %s::geography,"
                " 'SRID=4326;POINT(0.3 0.6)'::geography) returning id",
                (chamber_id, code, f"District {code}", SQUARE),
            )
            district = cur.fetchone()[0]
        cur.execute(
            "insert into core.people (full_name, given_name, family_name, sort_name)"
            " values (%s, 'Pat', %s, %s) returning id",
            (f"Pat {family}", family, f"{family}, Pat"),
        )
        person = cur.fetchone()[0]
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
            " values (%s, %s, %s, 'Republican', '2025-01-08')",
            (person, chamber_id, district),
        )
    db.commit()


def os_bill(
    db: Any, bill_type: str, number: int, votes: tuple[VoteSnap, ...], at: datetime
) -> None:
    """The bill as the Open States reader stores it: its roll calls with counts only."""
    ident = f"{bill_type} {number}"
    snap = BillSnapshot(
        source="openstates",
        source_key=f"ocd-bill/mo-{bill_type.lower()}{number}",
        jurisdiction_id=MO,
        session_identifier="2026",
        bill_type=bill_type,
        base_number=number,
        identifier=ident,
        origin_chamber_id=LOWER,
        title=f"{ident} as Open States names it",
        classification=("bill",),
        introduced_on=date(2026, 1, 7),
        actions=(
            ActionSnap(
                acted_on=date(2026, 1, 7),
                chamber_id=LOWER,
                description="Introduced and Read First Time (H)",
            ),
        ),
        votes=votes,
    )
    run_id = start_run(db, "openstates", MO, "live")
    raw = RawObject(
        RawRef("openstates", f"mo/{bill_type}{number}", {}),
        (RawPart("legislation", "os://mo", at, 200, "application/json", ident.encode()),),
    )
    ids = store_raw(db, LocalRawStore(Path("/tmp")), run_id, raw)
    commit_snapshot(
        db,
        snap,
        run_id=run_id,
        run_kind="live",
        raw_object_id=ids["legislation"],
        timezone="America/Chicago",
    )
    finish_run(db, run_id, "succeeded", {}, [])


def os_vote(
    key: str, chamber_id: str, day: date, motion: str, counts: dict[str, int], **kw: Any
) -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id=chamber_id,
        voted_on=day,
        motion=motion,
        motion_kind="passage",
        direction=1,
        threshold="majority_elected",
        result="pass",
        reported_counts=counts,
        **kw,
    )


HB1740_FLOOR = os_vote(
    "ocd-vote/mo-hb1740-h-third",
    LOWER,
    APR2,
    "Third Read and Passed (H) - AYES: 141 NOES: 5 PRESENT: 1",
    {"yes": 141, "no": 5, "other": 1},
)
HB1740_COMMITTEE = os_vote(
    "ocd-vote/mo-hb1740-h-fiscal",
    LOWER,
    APR2,
    "Reported Do Pass (H) - AYES: 8 NOES: 0 PRESENT: 0",
    {"yes": 8, "no": 0, "other": 0},
)
HB2002_SENATE = os_vote(
    "ocd-vote/mo-hb2002-s-third",
    UPPER,
    APR22,
    "Third Read and Passed (S)",
    {"yes": 21, "no": 11, "other": 0},
)
# A roll call that already has a cast is not Open States' count-only copy: it is left alone.
HB2003_SENATE = os_vote(
    "ocd-vote/mo-hb2003-s-third",
    UPPER,
    APR22,
    "Third Read and Passed (S)",
    {"yes": 22, "no": 9, "other": 0},
    casts=(CastSnap(name_raw="Bean", position="aye"),),
)


def prepare(db: Any) -> None:
    ensure_state(db, "mo")
    ensure_session(
        db, MO, "2026", "2026 Regular Session", "regular", date(2026, 1, 7), date(2026, 5, 30)
    )
    db.commit()
    for name, chamber_id, extra in (
        ("house-journal-046", LOWER, ("Patterson",)),
        ("senate-journal-RDay5404221064-1119", UPPER, ()),
    ):
        _, roll_calls = parse_journal(fixture(name), chamber_id)
        names = {c.name_raw for rc in roll_calls for c in rc.casts}
        seed_members(db, chamber_id, names, extra)
    at = datetime(2026, 5, 1, tzinfo=UTC)
    os_bill(db, "HB", 1740, (HB1740_FLOOR, HB1740_COMMITTEE), at)
    os_bill(db, "HB", 2002, (HB2002_SENATE,), at)
    os_bill(db, "HB", 2003, (HB2003_SENATE,), at)


def vote_row(db: Any, key: str) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select v.id::text, v.removed_at is not null, v.replaced_by::text, v.motion,"
        " v.counts_match, v.reported_counts, r.source, v.last_run_id"
        " from core.votes v left join ingest.raw_objects r on r.id = v.raw_object_id"
        " where v.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    assert row is not None, key
    return tuple(row)


def casts(db: Any, vote_id: str) -> tuple[Counter[str], int]:
    """The vote's casts by position, and how many are linked to no member."""
    cur = db.cursor()
    cur.execute(
        "select position, count(*), count(*) filter (where person_id is null)"
        " from core.vote_casts where vote_id = %s group by position",
        (vote_id,),
    )
    rows = cur.fetchall()
    db.commit()
    return Counter({r[0]: int(r[1]) for r in rows}), sum(int(r[2]) for r in rows)


def snapshot(db: Any) -> dict[str, int]:
    """Row counts a run may write."""
    return {
        t: count(db, f"select count(*) from {t}")  # noqa: S608 - fixed table names
        for t in (
            "core.bill_events",
            "core.votes",
            "core.vote_casts",
            "ingest.raw_objects",
        )
    }


# --- tests --------------------------------------------------------------------------------------


def test_the_backfill_attaches_the_casts_to_the_open_states_vote(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    before = snapshot(conn)
    http = ReplayHttp(routes())
    result = run_backfill(conn, http, store, 2026, first_day=46, now=LATER)

    assert result.status == "succeeded", result.errors
    assert result.counts["journals_read"] == 2
    assert result.counts["votes_written"] == 2  # HB 1740 in the House, HB 2002 in the Senate
    after = snapshot(conn)
    # No events, so no deliveries (rule 5: every delivery comes from one event); one raw row
    # per journal, stored before parsing.
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    assert after["core.bill_events"] == before["core.bill_events"]
    assert after["ingest.raw_objects"] == before["ingest.raw_objects"] + 2
    assert (
        count(conn, "select count(*) from ingest.raw_objects where source = %s", JOURNAL_SOURCE)
        == 2
    )

    # HB 1740: Open States' copy is retired and points at the journal's row, which keeps its
    # motion and adds 158 casts, each linked to a member, adding up to the printed counts.
    os_id, os_removed, os_replaced, *_ = vote_row(conn, HB1740_FLOOR.source_key)
    journal = vote_row(conn, "mo-journal/H/20260402/HB1740/1")
    assert os_removed and os_replaced == journal[0]
    assert journal[1] is False and journal[3] == HB1740_FLOOR.motion
    assert journal[4] is True  # counts_match
    assert journal[6] == JOURNAL_SOURCE
    by_position, unlinked = casts(conn, journal[0])
    assert by_position == Counter({"aye": 141, "nay": 5, "present": 1, "excused": 11})
    assert unlinked == 0
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.base_number = 1740 and v.chamber_id = %s and v.removed_at is null"
            " and v.motion like 'Third Read%%'",
            LOWER,
        )
        == 1
    )
    # The district a shared name carries picks the member: 'Jones (12)' sits for district 12.
    cur = conn.cursor()
    cur.execute(
        "select d.code from core.vote_casts c join core.person_roles r on r.person_id = c.person_id"
        " join core.districts d on d.id = r.district_id where c.vote_id = %s and c.name_raw = %s",
        (journal[0], "Jones (12)"),
    )
    assert [r[0] for r in cur.fetchall()] == ["12"]
    conn.commit()

    # The committee's count on the same day has no floor roll call: it stays as it was.
    committee = vote_row(conn, HB1740_COMMITTEE.source_key)
    assert committee[1] is False and committee[2] is None

    # HB 2002 in the Senate: the same, with 34 linked casts.
    os_row = vote_row(conn, HB2002_SENATE.source_key)
    senate = vote_row(conn, "mo-journal/S/20260422/HB2002/2")
    assert os_row[1] and os_row[2] == senate[0]
    by_position, unlinked = casts(conn, senate[0])
    assert by_position == Counter({"aye": 21, "nay": 11, "excused": 2})
    assert unlinked == 0 and senate[4] is True

    # HB 2003's stored copy already had a cast: the journal does not take it.
    hb2003 = vote_row(conn, HB2003_SENATE.source_key)
    assert hb2003[1] is False and hb2003[2] is None
    assert count(conn, "select count(*) from core.votes where source_key like %s", "%HB2003%") == 0

    # The amendment's roll call (SA 2) had no stored vote: the journal adds no roll call.
    assert result.counts["roll_calls_unmatched"] > 0
    assert count(conn, "select count(*) from core.votes where source_key like 'mo-journal/%%'") == 2


def test_a_second_backfill_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    run_backfill(conn, ReplayHttp(routes()), store, 2026, first_day=46, now=LATER)
    first = snapshot(conn)
    runs = vote_row(conn, "mo-journal/H/20260402/HB1740/1")[7]

    again = run_backfill(conn, ReplayHttp(routes()), store, 2026, first_day=46, now=LATER)
    assert again.status == "succeeded", again.errors
    assert again.counts["votes_written"] == 0
    assert again.counts["journals_unchanged"] == 2
    assert snapshot(conn) == first
    assert vote_row(conn, "mo-journal/H/20260402/HB1740/1")[7] == runs
    # The backfill never touches the live cursor.
    assert load_cursor(conn, JOURNAL_SOURCE, MO).value == {}
    conn.commit()


def test_the_daily_run_reads_only_journals_newer_than_its_cursor(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    others = [p for p in parse_senate_list(fixture("senate-journal-list")) if p != SENATE_54]
    save_cursor(
        conn,
        JOURNAL_SOURCE,
        MO,
        Cursor({"year": 2026, "house_next": 46, "senate_read": others, "pending": {}}),
    )
    conn.commit()
    before = snapshot(conn)
    http = ReplayHttp(routes())
    result = run_live(conn, http, store, 2026, now=LATER)
    assert result.status == "succeeded", result.errors
    assert result.counts["votes_written"] == 2
    assert run_kind(conn, result.run_id) == "live"
    assert run_events(conn, result.run_id) == []
    # The journal's roll calls were announced by Open States: no event, even on a live run.
    assert snapshot(conn)["core.bill_events"] == before["core.bill_events"]
    # Day 46, day 47 (not posted), the Senate list, and the one new Senate journal.
    assert http.urls == [
        ep.house_journal_url(2026, 46),
        ep.house_journal_url(2026, 47),
        ep.senate_journal_list_url(2026),
        f"{ep.SENATE_SITE}{SENATE_54}",
    ]
    state = State.load(load_cursor(conn, JOURNAL_SOURCE, MO).value)
    conn.commit()
    assert state.house_next == 47
    assert SENATE_54 in state.senate_read and state.pending == {}

    # The next day: day 47 is still not posted, the list has nothing new. Nothing is written.
    first = snapshot(conn)
    http = ReplayHttp(routes())
    later = run_live(conn, http, store, 2026, now=LATER)
    assert later.status == "succeeded", later.errors
    assert http.urls == [ep.house_journal_url(2026, 47), ep.senate_journal_list_url(2026)]
    assert snapshot(conn) == first


def test_a_journal_waiting_for_a_vote_is_read_again(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    """The day after the Senate's April 22 session, its amendment roll call (SA 2) has no
    stored vote, so the journal stays pending; a week on it is read for the last time."""
    prepare(conn)
    others = [p for p in parse_senate_list(fixture("senate-journal-list")) if p != SENATE_54]
    save_cursor(
        conn,
        JOURNAL_SOURCE,
        MO,
        Cursor({"year": 2026, "house_next": 47, "senate_read": others, "pending": {}}),
    )
    conn.commit()
    url = f"{ep.SENATE_SITE}{SENATE_54}"
    run_live(conn, ReplayHttp(routes()), store, 2026, now=datetime(2026, 4, 23, 15, tzinfo=UTC))
    state = State.load(load_cursor(conn, JOURNAL_SOURCE, MO).value)
    conn.commit()
    assert SENATE_54 not in state.senate_read and url in state.pending
    # The casts it could attach are attached already.
    assert vote_row(conn, HB2002_SENATE.source_key)[1] is True

    http = ReplayHttp(routes())
    run_live(conn, http, store, 2026, now=datetime(2026, 5, 1, 15, tzinfo=UTC))
    assert url in http.urls
    state = State.load(load_cursor(conn, JOURNAL_SOURCE, MO).value)
    conn.commit()
    assert SENATE_54 in state.senate_read and state.pending == {}


def test_a_failed_house_fetch_stops_the_house_and_keeps_its_place(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    others = parse_senate_list(fixture("senate-journal-list"))
    save_cursor(
        conn,
        JOURNAL_SOURCE,
        MO,
        Cursor({"year": 2026, "house_next": 46, "senate_read": others, "pending": {}}),
    )
    conn.commit()
    failing = routes()
    failing[ep.house_journal_url(2026, 46)] = Recorded(b"", "text/html", status=503)
    http = ReplayHttp(failing)
    result = run_live(conn, http, store, 2026, now=LATER)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == [ep.house_journal_url(2026, 46)]
    # One House request, not a walk through the day numbers.
    assert http.urls == [ep.house_journal_url(2026, 46), ep.senate_journal_list_url(2026)]
    state = State.load(load_cursor(conn, JOURNAL_SOURCE, MO).value)
    conn.commit()
    assert state.house_next == 46 and state.pending == {}
