"""K-338 Michigan's unlinked roll-call names, and several members in one cast (decision 0410).

Fixtures, real and recorded once (rule 14; tests/fixtures/k338/README.md):

* `openstates/mi_k338_votes.json`: four Michigan bills from the 2026-11 Open States dump, with
  their seven roll calls. The House roll call of 2023-06-21 prints Lori Stone and Kevin Coleman
  as "Stone" and "Coleman". The Senate roll calls of 2025-05-20 and 2026-06-23 print several
  senators in one cast ("Brinks Camilleri Cavanagh Chang", "Santana Shink"). The Senate roll
  call of 2024-12-20 has a cast named "7:56 a.m.". Production stores the same roll calls under
  other Open States ids (its own scrape): the 2024-12-20 one is
  ocd-vote/771d9ccc-2b7a-4c53-bed4-cdb17a043814 there, 463f0493 in the dump.
* `k338/mi_people.tar.gz`: openstates/people `data/mi/legislature` and `data/mi/retired` as of
  2026-12-01. Stone's and Coleman's files list each role with an end date and no start date.

No test calls a live source.
"""

from __future__ import annotations

import io
import json
import os
import tarfile
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state, ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.people import retired
from kestrel_ingest.people.openstates import importer_for
from kestrel_ingest.pipeline.cast_names import link_cast_names, relink_stored
from kestrel_ingest.pipeline.legislators import Member, not_a_name, split_members

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k338_test"
FIXTURES = Path(__file__).parent / "fixtures"
MI = JURISDICTIONS["mi"]
TODAY = date(2026, 12, 1)
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)
HOUSE_2023 = "ocd-vote/a3b8d6c3-73a9-46f0-b3e3-6b631e87f8ea"
SENATE_2025 = "ocd-vote/97ea4ef3-7213-4eba-852a-d1774586ff02"
SENATE_2026 = "ocd-vote/ac51ce31-5d68-453e-9498-091836e090a7"
CLOCK_VOTE = "ocd-vote/463f0493-9398-4478-b733-668dd215db76"
STONE = "ocd-person/9b708d84-ceeb-4611-863c-9220dcc92b76"
COLEMAN = "ocd-person/ddc4204e-8b9d-4a61-9294-e9f35ad54a68"
# The 2025-05-20 casts printed for several senators, as the dump has them.
COMBINED_2025 = {
    "Albert Bellino Bumstead": "no",
    "Anthony Bayer": "yes",
    "Brinks Camilleri Cavanagh Chang": "yes",
    "Cherry Damoose": "yes",
    "Daley Hauck Hoitenga": "no",
    "Geiss Hertel Huizenga Irwin": "yes",
    "Klinefelt McBroom": "yes",
    "Lauwers Nesbitt Runestad": "no",
    "McCann McMorrow Moss Polehanki": "yes",
    "Santana Shink": "yes",
    "Singh Victory Wojno": "yes",
    "Theis Webber": "no",
}


def os_rows() -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = json.loads(
        (FIXTURES / "openstates" / "mi_k338_votes.json").read_text()
    )
    return rows


def people_files() -> list[tuple[str, bytes]]:
    with tarfile.open(FIXTURES / "k338" / "mi_people.tar.gz", "r:gz") as tar:
        out = []
        for info in tar:
            f = tar.extractfile(info) if info.isfile() else None
            if f is not None:
                out.append((info.name, f.read()))
    return sorted(out)


# --- the rules, no database ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("7:56 a.m.", True),
        ("5:47", True),
        ("8:30 PM", True),
        ("12.15 p.m.", True),
        ("---", True),
        ("", True),
        ("Stone", False),
        ("Brinks Camilleri", False),
        ("O'Neill", False),
        ("Mr. President", False),
        ("Crane(12)", False),
    ],
)
def test_a_clock_time_or_no_letter_is_not_a_name(raw: str, expected: bool) -> None:
    assert not_a_name(raw) is expected


def senate() -> list[Member]:
    def m(pid: str, full: str) -> Member:
        given, family = full.split(" ", 1)
        return Member(pid, full, given, family)

    return [
        m("anthony", "Sarah Anthony"),
        m("bayer", "Rosemary Bayer"),
        m("santana", "Sylvia Santana"),
        m("shink", "Sue Shink"),
        m("hollen", "Chris Van Hollen"),
        m("johnson1", "Ruth Johnson"),
        m("johnson2", "Mark Johnson"),
        m("lewis", "Jazz Lewis"),
        Member("young", "Karen Lewis Young", "Karen", "Young"),
        m("brownlee", "Paige Brownlee"),
        m("paige", "Tom Paige"),
    ]


def test_a_name_of_several_family_names_names_each_member() -> None:
    pool = senate()
    assert split_members("Anthony Bayer", pool) == [("Anthony", "anthony"), ("Bayer", "bayer")]
    # The initial fits Sue Shink, but "Santana" is a senator's family name, not a first name.
    assert split_members("Santana Shink", pool) == [("Santana", "santana"), ("Shink", "shink")]


@pytest.mark.parametrize(
    "raw",
    [
        "Sue Shink",  # one member's full name
        "Sylvia Santana",
        "Van Hollen",  # one member's family name of two words
        "Shink",  # one word
        "Johnson Shink",  # two members are named Johnson
        "Shink Smith",  # nobody is named Smith
        "Shink Shink",  # one member twice
        "Shink, Sue",
        "Sen. Shink Bayer",
        "Bayer Jr",
        "Lewis Young",  # Karen Lewis Young, stored with the family name Young
        "Brownlee Paige",  # "Last First"
    ],
)
def test_other_names_are_not_split(raw: str) -> None:
    assert split_members(raw, senate()) is None


# --- Michigan, end to end -----------------------------------------------------------------------


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def connect(user: str) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=SCRATCH, user=user, password=user)


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


def import_people(conn: Any, store: DirStore) -> None:
    """Michigan's current members, then its former members, as production loads them."""
    files = people_files()
    run = Run(conn, "openstates-people", "backfill", commit_every=None)
    raws = [
        record_raw(conn, store, run.id, "openstates-people", f"https://example.test/{n}", body)
        for n, body in files
        if "/legislature/" in n
    ]
    importer_for("mi", today=TODAY)(conn, run, raws)
    run.finish()
    assert run.errors == []
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for n, body in files:
            if "/retired/" in n:
                info = tarfile.TarInfo(n)
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
    run = Run(conn, "openstates-people-retired", "backfill", commit_every=None)
    raw = record_raw(
        conn, store, run.id, "openstates-people-retired", retired.ARCHIVE, buf.getvalue()
    )
    retired.importer(today=TODAY, states={"mi"})(conn, run, [raw])
    run.finish()
    assert run.errors == []
    conn.commit()


@pytest.fixture(scope="module")
def conn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute((FIXTURES / "openstates" / "os_tables.sql").read_text())
        for table, records in os_rows().items():
            cur.execute(
                f"insert into os.{table} select * from"
                f" json_populate_recordset(null::os.{table}, %s::json)",
                (json.dumps(records),),
            )
        owner.commit()
    finally:
        owner.close()
    c = connect("kestrel_normalizer")
    try:
        ensure_jurisdiction(c, MI, {})
        c.commit()
        import_people(c, DirStore(tmp_path_factory.mktemp("raw")))
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def load() -> dict[str, Any]:
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        return backfill_state(source, target, MI, MANIFEST, "test")
    finally:
        source.close()
        target.close()


def casts(conn: Any, vote_key: str) -> list[tuple[str, str, str | None, str | None]]:
    """(printed name, position, OCD id of the linked person, cast id) of a vote's casts."""
    return [
        (str(r[0]), str(r[1]), r[2], str(r[3]))
        for r in query(
            conn,
            "select c.name_raw, c.position, p.ocd_person_id, c.id::text"
            " from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " left join core.people p on p.id = c.person_id"
            " where v.source_key = %s order by c.name_raw, c.id",
            vote_key,
        )
    ]


def vote(conn: Any, vote_key: str) -> tuple[str, Any, Any]:
    ((vote_id, counts, matched),) = query(
        conn,
        "select id::text, reported_counts, counts_match from core.votes where source_key = %s",
        vote_key,
    )
    counts = json.loads(counts) if isinstance(counts, str) else counts
    return str(vote_id), counts, matched


def by_position(rows: list[tuple[str, str, str | None, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for _, position, _, _ in rows:
        out[position] = out.get(position, 0) + 1
    return out


def events_and_deliveries(conn: Any) -> tuple[int, int]:
    ((events,),) = query(conn, "select count(*) from core.bill_events")
    owner = connect("kestrel")  # the normalizer role cannot read app tables (rule 2)
    try:
        ((deliveries,),) = query(
            owner,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        owner.close()
    return int(events), int(deliveries)


@pytest.fixture(scope="module")
def loaded(conn: Any) -> dict[str, Any]:
    before = events_and_deliveries(conn)
    result = load()
    assert result["status"] == "succeeded", result
    # A backfill announces nothing and delivers nothing (AGENTS.md rule 5).
    assert result["events"] == 0
    assert events_and_deliveries(conn) == before
    return result


def surnames_of_two_members(name: str) -> bool:
    words = name.split()
    return len(words) > 1 and all(w[:1].isupper() and w.isalpha() for w in words)


def test_stone_and_coleman_link_to_one_person_each(conn: Any, loaded: dict[str, Any]) -> None:
    """Their only roles in the source end with no start date. Since decision 0334 the import
    stores them (from the day before the end, start_known false), and the matcher seats each
    member back to the end of the member's earlier role, so both are seated on 2023-06-21."""
    rows = casts(conn, HOUSE_2023)
    assert len(rows) == 109
    assert [r for r in rows if r[2] is None] == []
    assert [r[2] for r in rows if r[0] == "Stone"] == [STONE]
    assert [r[2] for r in rows if r[0] == "Coleman"] == [COLEMAN]
    # One member each of the 2023 House by that family name.
    assert query(
        conn,
        "select p.family_name, count(distinct p.id) from core.people p"
        " join core.person_roles r on r.person_id = p.id and r.chamber_id = 'mi-lower'"
        " where p.family_name in ('Stone', 'Coleman') group by 1 order by 1",
    ) == [("Coleman", 1), ("Stone", 1)]


def test_stone_and_coleman_link_by_name_when_the_scrape_gives_no_voter_id(
    conn: Any, loaded: dict[str, Any]
) -> None:
    """Production's Michigan 2023-2024 roll calls came from its own scrape, whose casts may
    carry no voter id: then the name decides."""
    vote_id, _, _ = vote(conn, HOUSE_2023)
    query(
        conn,
        "update core.vote_casts set person_id = null, party_at_vote = null"
        " where vote_id = %s and name_raw in ('Stone', 'Coleman')",
        vote_id,
    )
    cur = conn.cursor()
    assert link_cast_names(cur, [vote_id]) == 2
    conn.commit()
    rows = casts(conn, HOUSE_2023)
    assert [r[2] for r in rows if r[0] in ("Coleman", "Stone")] == [COLEMAN, STONE]


def test_several_senators_in_one_cast_are_one_cast_each(conn: Any, loaded: dict[str, Any]) -> None:
    rows = casts(conn, SENATE_2025)
    names = {r[0] for r in rows}
    assert not names & set(COMBINED_2025)
    assert [r for r in rows if surnames_of_two_members(r[0])] == []
    # Every printed family name is one cast, linked, with the position its group had.
    for combined, option in COMBINED_2025.items():
        position = {"yes": "aye", "no": "nay"}[option]
        for word in combined.split():
            ((name, pos, ocd, _),) = [r for r in rows if r[0] == word]
            assert (pos, ocd is not None) == (position, True), name
    assert [r for r in rows if r[2] is None] == []
    assert len({r[2] for r in rows}) == len(rows)  # nobody twice
    # Sylvia Santana and Sue Shink, not Sue Shink alone by her initial.
    assert {r[0] for r in rows if r[0] in ("Santana", "Shink")} == {"Santana", "Shink"}
    # Open States counted the printed lines (8 yes, 7 no), not the journal's 23 yeas, 11 nays
    # and 3 excused, and it printed the three excused senators as "no". The split casts are
    # the journal's members, so the count check says they disagree with those counts.
    _, counts, matched = vote(conn, SENATE_2025)
    assert counts == {"no": 7, "other": 0, "yes": 8}
    assert by_position(rows) == {"aye": 23, "nay": 14}
    assert matched is False


def test_the_2026_senate_roll_call_is_split_too(conn: Any, loaded: dict[str, Any]) -> None:
    rows = casts(conn, SENATE_2026)
    names = {r[0] for r in rows}
    assert not names & {"Geiss Greene Hertel", "McCann McMorrow Moss"}
    assert {"Geiss", "Greene", "Hertel", "McCann", "McMorrow", "Moss"} <= names
    assert [r for r in rows if surnames_of_two_members(r[0])] == []
    assert [r for r in rows if r[2] is None] == []
    assert len({r[2] for r in rows}) == len(rows)
    # The journal's 20 yeas, 15 nays, 3 excused; Open States counted 16 printed yes lines.
    _, counts, matched = vote(conn, SENATE_2026)
    assert counts == {"no": 15, "other": 3, "yes": 16}
    assert by_position(rows) == {"aye": 20, "nay": 15, "not_voting": 3}
    assert matched is False


def test_a_clock_time_is_not_stored_as_a_cast(conn: Any, loaded: dict[str, Any]) -> None:
    rows = casts(conn, CLOCK_VOTE)
    assert [r for r in rows if not_a_name(r[0])] == []
    assert "7:56 a.m." not in {r[0] for r in rows}
    assert loaded["os_casts_not_names"] == 1
    # The count check compares the members' casts alone with the reported counts. Open States
    # counted the time as a 21st yes; the journal says 20 yeas, as the members' casts do.
    _, counts, matched = vote(conn, CLOCK_VOTE)
    assert counts == {"no": 18, "other": 0, "yes": 21}
    assert by_position(rows) == {"aye": 20, "nay": 18}
    assert matched is False


def test_the_same_payload_twice_writes_nothing_new(conn: Any, loaded: dict[str, Any]) -> None:
    keys = [HOUSE_2023, SENATE_2025, SENATE_2026, CLOCK_VOTE]
    before = {k: casts(conn, k) for k in keys}
    votes_before = {k: vote(conn, k) for k in keys}
    events = events_and_deliveries(conn)
    again = load()
    assert again["status"] == "succeeded"
    assert again.get("inserted", 0) == 0 and again.get("updated", 0) == 0
    assert again["unchanged"] == 4
    assert again["events"] == 0
    assert {k: casts(conn, k) for k in keys} == before
    assert {k: vote(conn, k) for k in keys} == votes_before
    assert events_and_deliveries(conn) == events


JOURNAL_2026 = {"no": 15, "other": 3, "yes": 20}  # the 2026 roll call's own totals


def restore_as_stored(
    conn: Any, vote_key: str, *, announced: bool, counts: dict[str, int] | None = None
) -> str:
    """Put a roll call back as production stores it before this task: the source's casts
    unsplit and unlinked, "Santana Shink" given to Sue Shink by her initial, and the vote held
    (counts_match false), announced or not. `counts` replaces the reported counts."""
    vote_id, _, _ = vote(conn, vote_key)
    rows = os_rows()
    query(conn, "delete from core.vote_casts where vote_id = %s", vote_id)
    query(conn, "delete from core.event_keys where dedupe_key = %s", vote_key)
    for p in rows["opencivicdata_personvote"]:
        if p["vote_event_id"] != vote_key:
            continue
        position = {"yes": "aye", "no": "nay", "other": "not_voting"}[p["option"]]
        query(
            conn,
            "insert into core.vote_casts (vote_id, name_raw, position, person_id)"
            " values (%s, %s, %s, (select id from core.people where ocd_person_id = %s))",
            vote_id,
            p["voter_name"],
            position,
            p["voter_id"],
        )
    query(
        conn,
        "update core.vote_casts set person_id = (select p.id from core.people p"
        " where p.full_name = 'Sue Shink') where vote_id = %s and name_raw = 'Santana Shink'",
        vote_id,
    )
    query(conn, "update core.votes set counts_match = false where id = %s", vote_id)
    if counts is not None:
        query(
            conn,
            "update core.votes set reported_counts = %s::jsonb where id = %s",
            json.dumps(counts),
            vote_id,
        )
    if announced:
        query(
            conn,
            "insert into core.event_keys (bill_id, type, dedupe_key)"
            " select bill_id, 'vote.recorded', source_key from core.votes where source_key = %s",
            vote_key,
        )
    return vote_id


def split_and_linked(conn: Any, vote_key: str) -> None:
    rows = casts(conn, vote_key)
    assert [r for r in rows if surnames_of_two_members(r[0])] == [], vote_key
    assert [r for r in rows if r[2] is None] == [], vote_key
    assert len({r[2] for r in rows}) == len(rows), vote_key


def test_the_stored_relink_fixes_rows_written_before(conn: Any, loaded: dict[str, Any]) -> None:
    """What production runs: `python -m kestrel_ingest.pipeline.cast_names mi`. No events."""
    restore_as_stored(conn, SENATE_2025, announced=False)
    assert ("Santana Shink", "aye") in {(r[0], r[1]) for r in casts(conn, SENATE_2025)}
    events = events_and_deliveries(conn)
    assert relink_stored(conn, MI.id) == 34  # 12 casts name 34 senators
    split_and_linked(conn, SENATE_2025)
    assert {r[0] for r in casts(conn, SENATE_2025) if r[0] in ("Santana", "Shink")} == {
        "Santana",
        "Shink",
    }
    assert vote(conn, SENATE_2025)[2] is False  # still 23 and 14 against 8 and 7
    assert events_and_deliveries(conn) == events
    # Run again: nothing left to do.
    assert relink_stored(conn, MI.id) == 0


def test_a_held_vote_the_split_makes_add_up(conn: Any, loaded: dict[str, Any]) -> None:
    """With the journal's own totals, the 2026 roll call adds up once split. Not announced, it
    is released; announced, its held alert stays for a person (as decision 0333 does)."""
    restore_as_stored(conn, SENATE_2026, announced=False, counts=JOURNAL_2026)
    relink_stored(conn, MI.id)
    split_and_linked(conn, SENATE_2026)
    assert vote(conn, SENATE_2026)[2] is True
    restore_as_stored(conn, SENATE_2026, announced=True, counts=JOURNAL_2026)
    events = events_and_deliveries(conn)
    relink_stored(conn, MI.id)
    split_and_linked(conn, SENATE_2026)
    assert vote(conn, SENATE_2026)[2] is False
    assert events_and_deliveries(conn) == events


def test_a_stored_clock_cast_is_deleted_by_the_relink(conn: Any, loaded: dict[str, Any]) -> None:
    vote_id, _, _ = vote(conn, CLOCK_VOTE)
    query(
        conn,
        "insert into core.vote_casts (vote_id, name_raw, position) values (%s, '7:56 a.m.', 'aye')",
        vote_id,
    )
    assert relink_stored(conn, MI.id) == 1
    assert "7:56 a.m." not in {r[0] for r in casts(conn, CLOCK_VOTE)}


def test_a_source_copy_that_adds_up_once_split_is_not_held(
    conn: Any, loaded: dict[str, Any]
) -> None:
    """The vote writer's own check counts the split casts: a copy whose totals are the
    journal's is written with counts_match true, so it holds no alert."""
    owner = connect("kestrel")
    try:
        query(
            owner,
            "update os.opencivicdata_votecount set value = 20"
            " where vote_event_id = %s and option = 'yes'",
            SENATE_2026,
        )
    finally:
        owner.close()
    again = load()
    assert again["status"] == "succeeded" and again["updated"] == 1 and again["events"] == 0
    split_and_linked(conn, SENATE_2026)
    assert vote(conn, SENATE_2026)[1] == JOURNAL_2026
    assert vote(conn, SENATE_2026)[2] is True
