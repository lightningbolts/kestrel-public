"""K-225: every sponsor and cast is tied to a person at ingest time (decision 0306).

- One matcher (pipeline.legislators) reads the name forms production stores unlinked, for
  casts and sponsors alike, and classes committee and office sponsors as bodies.
- Each writer links in the transaction that writes the rows: the Open States commit, a fast
  adapter's commit, the Congress vote store, and the people imports, which relink the rows a
  new or changed member may be.
- A linked cast takes party and district from the role at write time (the vote_casts_role
  trigger), and core.cast_roles falls back to the role for a cast stored before it.

The names are the forms recorded from the production database in 2026-11. No test calls a live
source.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state, ensure_us
from kestrel_ingest.people.openstates import importer_for
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_bill_votes, commit_snapshot
from kestrel_ingest.pipeline.legislators import (
    Committee,
    Member,
    body_kind,
    candidates,
    parse,
    pick_committee,
    relink_chambers,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, CastSnap, SponsorSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k225_test"
MS = "ocd-jurisdiction/country:us/state:ms/government"
WA = "ocd-jurisdiction/country:us/state:wa/government"
ME = "ocd-jurisdiction/country:us/state:me/government"
US = "ocd-jurisdiction/country:us/government"
K93 = Path(__file__).parent / "fixtures" / "k93"
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/me/legislature/"

# --- the matcher, no database ----------------------------------------------------------------

ROSTER = [
    Member("amprey", "Frank M. Conaway Jr.", "Frank", "Conaway"),
    Member("amprey-d", "Marlon Amprey", "Marlon", "Amprey"),
    Member("longmuir", "Donald W. Longmuir", "Donald", "Longmuir"),
    Member("sampson", "William B. Sampson IV", "William", "Sampson"),
    Member("kump", "Clark Kump", "Clark", "Kump"),
    Member("jackson-11", "Lataisha Jackson", "Lataisha", "Jackson", district="11"),
    Member("jackson-32", "Sollie Jackson", "Sollie", "Jackson", district="32"),
    Member("levy-b", "Bill Levy", "Bill", "Levy"),
    Member("levy-d", "Deborah Levy", "Deborah", "Levy"),
    Member("burton", "Jefferson S. Burton", "Jefferson", "Burton"),
    Member("butler-m", "Mack Butler", "Mack", "Butler"),
    Member("butler-t", "Tim Butler", "Tim", "Butler"),
    Member("fitz-pa", "Brian K. Fitzpatrick", "Brian", "Fitzpatrick", "Republican", "PA", "PA-1"),
    Member("fitz-tx", "Brian Fitzpatrick", "Brian", "Fitzpatrick", "Republican", "TX", "TX-9"),
    Member("norton", "Eleanor Holmes Norton", "Eleanor", "Norton", "Democratic", "DC", "DC-AL"),
]


@pytest.mark.parametrize(
    ("raw", "person"),
    [
        ("Delegate Amprey", "amprey-d"),  # Maryland: a title, then the family name
        ("Rep. Longmuir, Donald W.", "longmuir"),  # a title before "Last, First Middle"
        ("Sampson, William B., IV", "sampson"),  # "Last, First Middle, Suffix"
        ("Kump", "kump"),  # family name alone
        ("Jackson (11th)", "jackson-11"),  # Mississippi: the district as an ordinal
        ("Levy B", "levy-b"),  # Pennsylvania: family name, then the first initial
        ("Burton, Jefferson S.", "burton"),
        ("Butler (M)", "butler-m"),  # Alabama: the first initial in parentheses
        ("Rep. Fitzpatrick, Brian K. [R-PA-1]", "fitz-pa"),  # Congress.gov: party, state, seat
        ("Del. Norton, Eleanor Holmes [D-DC-At Large]", "norton"),  # an at-large seat
    ],
)
def test_each_sponsor_and_cast_name_form_matches(raw: str, person: str) -> None:
    name = parse(raw)
    assert name is not None
    assert candidates(name, ROSTER) == [person]
    assert body_kind(raw) is None


@pytest.mark.parametrize(
    ("raw", "kind"),
    [
        ("COMMITTEE ON JUDICIARY", "committee"),
        ("Judiciary Committee", "committee"),
        ("Executive Office of the Governor", "office"),
        ("GOVERNOR", "office"),
        ("Department of Revenue", "office"),
        ("By Request", "office"),
    ],
)
def test_bodies_are_classed_and_never_matched_to_a_person(raw: str, kind: str) -> None:
    assert body_kind(raw) == kind


def test_a_committee_sponsor_finds_its_committee_by_name() -> None:
    committees = [
        Committee("house-jud", "ms-lower", "Judiciary A", True),
        Committee("senate-jud", "ms-upper", "Judiciary", True),
        Committee("house-jud-b", "ms-lower", "Judiciary", True),
        Committee("old", "ms-lower", "Ways and Means", False),
        Committee("new", "ms-lower", "Ways and Means", True),
    ]
    assert pick_committee("COMMITTEE ON JUDICIARY", committees, "ms-lower") == "house-jud-b"
    assert pick_committee("Senate Judiciary Committee", committees, "ms-upper") == "senate-jud"
    assert pick_committee("Ways and Means Committee", committees, "ms-lower") == "new"
    assert pick_committee("Committee on Nothing", committees, "ms-lower") is None


# --- the writers ----------------------------------------------------------------------------


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


def session(conn: Any, jurisdiction: str, identifier: str, start: str) -> str:
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'regular', true, %s) returning id::text",
        jurisdiction,
        identifier,
        f"{identifier} Regular Session",
        start,
    )
    return str(sid)


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for abbr in ("ms", "wa", "me"):
            ensure_state(c, abbr)
        ensure_us(c)
        c.commit()
        session(c, MS, "2025", "2025-01-07")
        session(c, WA, "2025-2026", "2025-01-13")
        session(c, US, "119", "2025-01-03")
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


_codes = iter(range(1_000_000))


def member(conn: Any, full: str, chamber: str, district: str, party: str = "Republican") -> str:
    given, family = full.split()[0], full.split()[-1]
    ((pid,),) = query(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name)"
        " values (%s, %s, %s, %s) returning id::text",
        full,
        given,
        family,
        f"{family}, {given}",
    )
    n = next(_codes)
    ((did,),) = query(
        conn,
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)"
        " values (%s, 2022, '2023-01-01', %s, %s,"
        " st_multi(st_buffer(st_makepoint(%s, 0), 0.001))::geography,"
        " st_makepoint(%s, 0)::geography)"
        " on conflict (chamber_id, plan_year, code) do update set name = excluded.name"
        " returning id::text",
        chamber,
        district,
        f"District {district}",
        n * 0.01,
        n * 0.01,
    )
    query(
        conn,
        "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
        " values (%s, %s, %s, %s, '2023-01-01')",
        pid,
        chamber,
        did,
        party,
    )
    return str(pid)


_bodies = iter(range(1_000_000))


def commit(conn: Any, store: LocalRawStore, snap: BillSnapshot, tz: str) -> CommitResult:
    run_id = start_run(conn, snap.source, snap.jurisdiction_id, "live")
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url=f"test://{snap.source}/{snap.source_key}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=f"{snap.source} {next(_bodies)}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    result = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=tz
    )
    conn.commit()
    return result


def bill(
    source: str,
    jurisdiction: str,
    session_identifier: str,
    chamber: str,
    number: int,
    sponsors: tuple[SponsorSnap, ...],
    votes: tuple[VoteSnap, ...] = (),
    bill_type: str = "HB",
) -> BillSnapshot:
    return BillSnapshot(
        source=source,
        source_key=f"{source}/{session_identifier}/{bill_type} {number}",
        jurisdiction_id=jurisdiction,
        session_identifier=session_identifier,
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=chamber,
        title="Courts; revise",
        introduced_on=date(2025, 1, 14),
        actions=(
            ActionSnap(
                acted_on=date(2025, 1, 14),
                chamber_id=chamber,
                description="Referred To Judiciary A",
                classification=("referral-committee",),
            ),
        ),
        sponsors=sponsors,
        votes=votes,
    )


def roll_call(key: str, chamber: str, casts: tuple[CastSnap, ...]) -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id=chamber,
        voted_on=date(2025, 2, 11),
        motion="Passed",
        motion_kind="passage",
        threshold="majority_voting",
        result="pass",
        reported_counts={"yes": sum(c.position == "aye" for c in casts)},
        casts=casts,
    )


def sponsor_rows(conn: Any, bill_id: str) -> dict[str, tuple[Any, ...]]:
    rows = query(
        conn,
        "select name_raw, person_id::text, committee_id::text, entity from core.bill_sponsors"
        " where bill_id = %s",
        bill_id,
    )
    return {r[0]: r[1:] for r in rows}


def cast_rows(conn: Any, source_key: str) -> dict[str, tuple[Any, ...]]:
    rows = query(
        conn,
        "select c.name_raw, c.person_id::text, c.party_at_vote, c.district_at_vote"
        " from core.vote_casts c join core.votes v on v.id = c.vote_id where v.source_key = %s",
        source_key,
    )
    return {r[0]: r[1:] for r in rows}


def events(conn: Any) -> int:
    return int(query(conn, "select count(*) from core.bill_events")[0][0])


def test_the_open_states_commit_links_sponsors_and_casts_as_it_writes(
    conn: Any, store: LocalRawStore
) -> None:
    jackson = member(conn, "Lataisha Jackson", "ms-lower", "11", "Democratic")
    member(conn, "Sollie Jackson", "ms-lower", "32")
    longmuir = member(conn, "Donald Longmuir", "ms-lower", "47")
    kump = member(conn, "Clark Kump", "ms-lower", "15")
    ((judiciary,),) = query(
        conn,
        "insert into core.committees (jurisdiction_id, chamber_id, name, kind)"
        " values (%s, 'ms-lower', 'Judiciary A', 'policy') returning id::text",
        MS,
    )
    snap = bill(
        "openstates",
        MS,
        "2025",
        "ms-lower",
        1001,
        (
            SponsorSnap(name_raw="Jackson (11th)", kind="primary", ordinal=0),
            SponsorSnap(name_raw="Rep. Longmuir, Donald W.", kind="cosponsor", ordinal=1),
            SponsorSnap(name_raw="Committee on Judiciary A", kind="cosponsor", ordinal=2),
            SponsorSnap(name_raw="GOVERNOR", kind="cosponsor", ordinal=3),
        ),
        (
            roll_call(
                "ocd-vote/k225-ms",
                "ms-lower",
                (
                    CastSnap(name_raw="Jackson (11th)", position="aye"),
                    CastSnap(name_raw="Longmuir", position="aye"),
                    CastSnap(name_raw="Kump", position="nay"),
                    CastSnap(name_raw="Jackson", position="nay"),  # two Jacksons: nobody
                ),
            ),
        ),
    )
    result = commit(conn, store, snap, "America/Chicago")
    assert sponsor_rows(conn, result.bill_id) == {
        "Jackson (11th)": (jackson, None, "person"),
        "Rep. Longmuir, Donald W.": (longmuir, None, "person"),
        "Committee on Judiciary A": (None, judiciary, "committee"),
        "GOVERNOR": (None, None, "office"),
    }
    assert cast_rows(conn, "ocd-vote/k225-ms") == {
        "Jackson (11th)": (jackson, "Democratic", "11"),
        "Longmuir": (longmuir, "Republican", "47"),
        "Kump": (kump, "Republican", "15"),
        "Jackson": (None, None, None),
    }
    # The same payload again writes nothing new and records nothing.
    before = events(conn)
    commit(conn, store, snap, "America/Chicago")
    assert events(conn) == before
    assert cast_rows(conn, "ocd-vote/k225-ms")["Kump"] == (kump, "Republican", "15")


def test_a_fast_adapter_commit_links_names_without_member_ids(
    conn: Any, store: LocalRawStore
) -> None:
    burton = member(conn, "Jefferson Burton", "wa-lower", "3")
    levy = member(conn, "Bill Levy", "wa-lower", "4", "Democratic")
    member(conn, "Deborah Levy", "wa-lower", "5")
    snap = bill(
        "wa-wslws",
        WA,
        "2025-2026",
        "wa-lower",
        1002,
        (
            SponsorSnap(
                name_raw="Burton, Jefferson S.", kind="primary", ordinal=0, chamber_id="wa-lower"
            ),
            SponsorSnap(name_raw="Levy B", kind="cosponsor", ordinal=1, chamber_id="wa-lower"),
        ),
        (
            roll_call(
                "wa-wslws/k225-vote",
                "wa-lower",
                (
                    CastSnap(name_raw="Burton", position="aye"),
                    CastSnap(name_raw="Levy B", position="aye"),
                ),
            ),
        ),
    )
    result = commit(conn, store, snap, "America/Los_Angeles")
    assert sponsor_rows(conn, result.bill_id) == {
        "Burton, Jefferson S.": (burton, None, "person"),
        "Levy B": (levy, None, "person"),
    }
    assert cast_rows(conn, "wa-wslws/k225-vote") == {
        "Burton": (burton, "Republican", "3"),
        "Levy B": (levy, "Democratic", "4"),
    }


def test_the_congress_vote_store_links_casts_with_party_and_district(
    conn: Any, store: LocalRawStore
) -> None:
    sampson = member(conn, "William Sampson", "us-lower", "VA-2")
    amprey = member(conn, "Marlon Amprey", "us-lower", "MD-7", "Democratic")
    snap = bill(
        "congress-billstatus",
        US,
        "119",
        "us-lower",
        1003,
        (SponsorSnap(name_raw="Rep. Sampson, William B., IV", kind="primary", ordinal=0),),
        bill_type="HR",
    )
    result = commit(conn, store, snap, "America/New_York")
    assert sponsor_rows(conn, result.bill_id) == {
        "Rep. Sampson, William B., IV": (sampson, None, "person")
    }
    run_id = start_run(conn, "house-clerk", US, "live")
    conn.commit()
    vote = roll_call(
        "house-clerk/k225-roll",
        "us-lower",
        (
            CastSnap(name_raw="Sampson, William B., IV", position="aye"),
            CastSnap(name_raw="Delegate Amprey", position="nay"),
        ),
    )
    commit_bill_votes(
        conn,
        [vote],
        source="house-clerk",
        jurisdiction_id=US,
        session_identifier="119",
        bill_type="HR",
        base_number=1003,
        run_id=run_id,
        run_kind="live",
        raw_object_id=None,
    )
    assert cast_rows(conn, "house-clerk/k225-roll") == {
        "Sampson, William B., IV": (sampson, "Republican", "VA-2"),
        "Delegate Amprey": (amprey, "Democratic", "MD-7"),
    }


def test_a_new_member_relinks_the_rows_stored_before_and_the_view_falls_back(
    conn: Any, store: LocalRawStore
) -> None:
    snap = bill(
        "openstates",
        MS,
        "2025",
        "ms-lower",
        1004,
        (SponsorSnap(name_raw="Rep. Butler", kind="primary", ordinal=0),),
        (
            roll_call(
                "ocd-vote/k225-late", "ms-lower", (CastSnap(name_raw="Butler", position="aye"),)
            ),
        ),
    )
    result = commit(conn, store, snap, "America/Chicago")
    assert sponsor_rows(conn, result.bill_id) == {"Rep. Butler": (None, None, "person")}
    assert cast_rows(conn, "ocd-vote/k225-late") == {"Butler": (None, None, None)}
    butler = member(conn, "Mack Butler", "ms-lower", "21")
    before = events(conn)
    assert relink_chambers(conn, ["ms-lower", "ms-upper"], date(2025, 1, 1), dry_run=True) == {
        "casts_linked": 1,
        "sponsors_linked": 1,
    }
    assert cast_rows(conn, "ocd-vote/k225-late") == {"Butler": (None, None, None)}
    counts = relink_chambers(conn, ["ms-lower", "ms-upper"], date(2025, 1, 1))
    conn.commit()
    assert counts == {"casts_linked": 1, "sponsors_linked": 1}
    assert sponsor_rows(conn, result.bill_id) == {"Rep. Butler": (butler, None, "person")}
    assert cast_rows(conn, "ocd-vote/k225-late") == {"Butler": (butler, "Republican", "21")}
    assert relink_chambers(conn, ["ms-lower", "ms-upper"], date(2025, 1, 1)) == {}
    assert events(conn) == before  # a relink records nothing (rule 5)
    # A cast stored with no copy, as writers did before the trigger: the view reads the role.
    query(
        conn,
        "update core.vote_casts set party_at_vote = null, district_at_vote = null"
        " where person_id = %s",
        butler,
    )
    assert query(
        conn,
        "select r.party, r.district from core.cast_roles r join core.votes v on v.id = r.vote_id"
        " where v.source_key = 'ocd-vote/k225-late'",
    ) == [("Republican", "21")]
    assert query(
        conn,
        "select f.party_at_vote, f.district_at_vote, f.party_majority from core.vote_cast_flags f"
        " join core.votes v on v.id = f.vote_id where v.source_key = 'ocd-vote/k225-late'",
    ) == [("Republican", "21", "aye")]
    assert query(
        conn,
        "select m.party, m.aye from core.vote_party_majorities m"
        " join core.votes v on v.id = m.vote_id where v.source_key = 'ocd-vote/k225-late'",
    ) == [("Republican", 1)]


def test_the_people_import_relinks_a_chamber_after_a_member_changes(
    conn: Any, tmp_path: Path
) -> None:
    def import_maine(tmp: Path) -> Run:
        files = sorted(K93.glob("*.yml"))
        run = Run(conn, "openstates-people", "backfill", ME, commit_every=None)
        raws = [
            record_raw(
                conn, DirStore(tmp), run.id, "openstates-people", PEOPLE + p.name, p.read_bytes()
            )
            for p in files
        ]
        importer_for("me", today=date(2026, 11, 25), listing=[PEOPLE + p.name for p in files])(
            conn, run, raws
        )
        run.finish()
        assert run.errors == []
        conn.commit()
        return run

    session(conn, ME, "132", "2024-12-04")
    query(  # Simmons's seat, so his role carries a district
        conn,
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)"
        " values ('me-lower', 2022, '2022-12-07', '45', 'District 45',"
        " st_multi(st_buffer(st_makepoint(-69, 44), 0.001))::geography,"
        " st_makepoint(-69, 44)::geography)",
    )
    import_maine(tmp_path / "first")
    ((sid,),) = query(conn, "select id from core.sessions where jurisdiction_id = %s", ME)
    run_id = start_run(conn, "openstates", ME, "live")
    ((vote_id,),) = query(
        conn,
        "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, source_key, last_run_id) values (%s, 'me-lower', '2025-04-01',"
        " 'Passage', 'passage', 'majority_voting', 'roll_call', 'ocd-vote/k225-me', %s)"
        " returning id",
        sid,
        run_id,
    )
    # Stored while Simmons's record carried another family name, so the name found nobody.
    query(
        conn,
        "insert into core.vote_casts (vote_id, name_raw, position) values (%s, 'Simmons', 'aye')",
        vote_id,
    )
    query(
        conn,
        "update core.people set family_name = 'Simmonds', full_name = 'Abden Simmonds'"
        " where full_name like '%%Simmons%%'",
    )
    before = events(conn)
    run = import_maine(tmp_path / "again")  # restores the name: a changed person
    assert run.counts["people_updated"] >= 1
    assert run.counts["casts_linked"] == 1
    ((pid, party, district),) = query(
        conn,
        "select c.person_id::text, c.party_at_vote, c.district_at_vote from core.vote_casts c"
        " where c.vote_id = %s",
        vote_id,
    )
    assert pid is not None and party == "Republican" and district == "45"
    assert events(conn) == before
    # Nothing changed: no relink runs.
    assert "casts_linked" not in import_maine(tmp_path / "third").counts
