"""K-93: chamber seat counts, Maine's tribal seats, and party on linked casts (decision 0110).

Database tests run as kestrel_normalizer in one transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.roles import votes
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import BY_ABBR, SEATS, ensure_state, state_chambers
from kestrel_ingest.people import cast_parties
from kestrel_ingest.people.openstates import importer_for, parse_person
from kestrel_ingest.people.seat_audit import Line, audit, render
from kestrel_ingest.people.seats import over_seats

FIXTURES = Path(__file__).parent / "fixtures" / "k93"
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/me/legislature/"
TODAY = date(2026, 11, 25)
ME = "ocd-jurisdiction/country:us/state:me/government"
DANA = "ocd-person/906cd606-c6ff-41e5-87a6-e038b711fa61"
REYNOLDS = "ocd-person/81ab0331-83cd-4551-bf74-b732623c86b8"
SIMMONS = "ocd-person/b6cdaab7-6aec-4c65-a239-e18c6e839fbc"


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    return row[0] if row else None


def fixture(name: str) -> dict[str, Any]:
    path = next(FIXTURES.glob(f"{name}-*.yml"))
    return yaml.safe_load(path.read_text())  # type: ignore[no-any-return]


def import_maine(conn: Any, tmp: Path, clean: bool = True) -> Run:
    files = sorted(FIXTURES.glob("*.yml"))
    run = Run(conn, "openstates-people", "backfill", ME, commit_every=None)
    store = DirStore(tmp)
    urls = [PEOPLE + p.name for p in files]
    raws = [
        record_raw(conn, store, run.id, "openstates-people", u, p.read_bytes())
        for u, p in zip(urls, files, strict=True)
    ]
    importer_for("me", today=TODAY, listing=urls)(conn, run, raws)
    run.finish()
    assert run.errors == [] or not clean
    return run


def test_every_state_chamber_has_its_seat_count() -> None:
    upper = sum(v[0] for v in SEATS.values() if isinstance(v, tuple)) + 49  # with Nebraska
    lower = sum(v[1] for v in SEATS.values() if isinstance(v, tuple))
    assert (upper, lower) == (1973, 5413)  # 7,386 state legislators
    me = {c.id: c.seats for c in state_chambers(BY_ABBR["me"])}
    assert me == {"me-upper": 35, "me-lower": 151}
    assert [c.seats for c in state_chambers(BY_ABBR["ne"])] == [49]
    assert [c.seats for c in state_chambers(BY_ABBR["dc"])] == [13]
    # Puerto Rico's constitution adds minority seats after an election: no fixed count.
    assert {c.seats for c in state_chambers(BY_ABBR["pr"])} == {None}


def test_a_chamber_with_no_seat_count_takes_it_and_a_stored_one_stays(conn: Any) -> None:
    ensure_state(conn, "me")
    conn.cursor().execute("update core.chambers set seats = null where id like 'me-%%'")
    ensure_state(conn, "me")
    assert one(conn, "select seats from core.chambers where id = 'me-lower'") == 151
    assert one(conn, "select seats from core.chambers where id = 'me-upper'") == 35
    # A count a state adapter read from the legislature's own site is left alone.
    conn.cursor().execute("update core.chambers set seats = 150 where id = 'me-lower'")
    ensure_state(conn, "me")
    assert one(conn, "select seats from core.chambers where id = 'me-lower'") == 150


def test_a_tribal_representative_keeps_a_current_role_with_no_seat() -> None:
    dana = parse_person(fixture("Aaron-Dana"), "me", TODAY)
    roles = [(r.chamber_id, r.district_code, r.party, r.start_date, r.end_date) for r in dana.roles]
    assert roles == [("me-lower", "Passamaquoddy Tribe", "Independent", date(2022, 10, 1), None)]
    simmons = parse_person(fixture("Abden-S-Simmons"), "me", TODAY)
    assert [(r.district_code, r.end_date) for r in simmons.roles] == [
        ("91", date(2018, 12, 4)),
        ("45", None),
    ]


def test_tribal_members_show_as_members_over_the_voting_seats(conn: Any, tmp_path: Path) -> None:
    import_maine(conn, tmp_path)
    # Pretend the chamber has one voting seat: the report then lists it, with the tribal
    # members counted among the members that hold no district.
    conn.cursor().execute("update core.chambers set seats = 1 where id = 'me-lower'")
    current = (
        "select count(*) from core.person_roles r"
        " where r.chamber_id = 'me-lower' and r.end_date is null"
    )
    me = {o.chamber_id: o for o in over_seats(conn)}["me-lower"]
    assert (me.seats, me.members) == (1, one(conn, current))
    assert me.no_district == one(conn, current + " and r.district_id is null") >= 2
    # Both tribal roles stay open: the source ends neither.
    for ocd in (DANA, REYNOLDS):
        held = (
            "select count(*) from core.person_roles r join core.people p on p.id = r.person_id"
            " where p.ocd_person_id = %s and r.end_date is null and r.district_id is null"
        )
        assert one(conn, held, ocd) == 1


def seed_vote(conn: Any, person_ocd: str) -> Any:
    """One Maine House roll call with one cast linked to the person and no party."""
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, 'k93-test', 'K-93 test', 'biennium', true) returning id",
        (ME,),
    )
    session_id = cur.fetchone()[0]
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, kind, code_version) values ('k93-test', 'backfill',"
        " 'test') returning id",
    )
    cur.execute(
        "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, source_key, last_run_id) values (%s, 'me-lower', '2025-04-01',"
        " 'Passage', 'passage', 'majority_voting', 'roll_call', 'ocd-vote/k93-test', %s)"
        " returning id",
        (session_id, run_id),
    )
    vote_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.vote_casts (vote_id, person_id, name_raw, position)"
        " select %s, id, 'Simmons', 'aye' from core.people where ocd_person_id = %s",
        (vote_id, person_ocd),
    )
    # Clear the copies the K-225 trigger filled: these casts stand for rows stored before it
    # (decision 0306). The trigger fires on person_id only, so this sticks.
    cur.execute(
        "update core.vote_casts set party_at_vote = null, district_at_vote = null"
        " where vote_id = %s",
        (vote_id,),
    )
    return vote_id


def cast_party(conn: Any, vote_id: Any) -> tuple[Any, Any]:
    cur = conn.cursor()
    cur.execute(
        "select party_at_vote, district_at_vote from core.vote_casts where vote_id = %s",
        (vote_id,),
    )
    row = cur.fetchone()
    return row[0], row[1]


def test_the_people_import_fills_party_on_linked_casts_with_none(conn: Any, tmp_path: Path) -> None:
    import_maine(conn, tmp_path)
    vote_id = seed_vote(conn, SIMMONS)
    events = one(conn, "select count(*) from core.bill_events")
    assert cast_party(conn, vote_id) == (None, None)
    run = import_maine(conn, tmp_path / "again")
    assert cast_party(conn, vote_id)[0] == "Republican"
    assert run.counts["casts_filled"] >= 1
    assert one(conn, "select count(*) from core.bill_events") == events  # no event (rule 5)
    # A third import finds nothing to fill.
    assert "casts_filled" not in import_maine(conn, tmp_path / "third").counts


def seed_votes(conn: Any, person_ocds: list[str], n: int) -> list[Any]:
    """`n` Maine House roll calls, each with one cast with no party per person."""
    first = seed_vote(conn, person_ocds[0])
    cur = conn.cursor()
    cur.execute("select session_id, last_run_id from core.votes where id = %s", (first,))
    session_id, run_id = cur.fetchone()
    ids = [first]
    for i in range(1, n):
        cur.execute(
            "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
            " threshold, record_kind, source_key, last_run_id) values (%s, 'me-lower',"
            " '2025-04-01', 'Passage', 'passage', 'majority_voting', 'roll_call', %s, %s)"
            " returning id",
            (session_id, f"ocd-vote/k93-test-{i}", run_id),
        )
        ids.append(cur.fetchone()[0])
    cur.execute(
        "insert into core.vote_casts (vote_id, person_id, name_raw, position)"
        " select v, p.id, p.family_name, 'aye' from unnest(%s::uuid[]) v, core.people p"
        " where p.ocd_person_id = any(%s) and not (v = %s::uuid and p.ocd_person_id = %s)",
        ([str(v) for v in ids], person_ocds, str(first), person_ocds[0]),
    )
    # Clear the copies the K-225 trigger filled: these casts stand for rows stored before it
    # (decision 0306). The trigger fires on person_id only, so this sticks.
    cur.execute(
        "update core.vote_casts set party_at_vote = null, district_at_vote = null"
        " where vote_id = any(%s::uuid[])",
        ([str(v) for v in ids],),
    )
    return ids


def test_the_fill_goes_in_bounded_batches_and_fills_every_cast(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K-185 (decision 0273): one update touches at most MAX_CASTS casts, so a state with a
    million casts to fill never runs one statement past the timeout. Every cast across the
    batch boundaries is filled, and a second import fills none."""
    import_maine(conn, tmp_path)
    people = [SIMMONS, DANA, REYNOLDS]
    votes = seed_votes(conn, people, 5)
    linked = "select count(*) from core.vote_casts where vote_id = any(%s::uuid[])"
    unfilled = linked + " and party_at_vote is null"
    ids = [str(v) for v in votes]
    assert one(conn, unfilled, ids) == one(conn, linked, ids) == 15
    chambers = [c.id for c in state_chambers(BY_ABBR["me"])]
    found = cast_parties.missing_votes(conn.cursor(), chambers)
    assert {v: n for v, n in found if v in votes} == {v: 3 for v in votes}
    assert [len(b) for b in cast_parties.batches([(v, 3) for v in votes], 7)] == [2, 2, 1]
    assert [len(b) for b in cast_parties.batches([(votes[0], 9)], 7)] == [1]  # one vote alone

    updates: list[int] = []
    fill = cast_parties.fill_missing_cast_roles

    def counted(cur: Any, vote_ids: list[Any], changed: Any = ()) -> int:
        updates.append(len(vote_ids))
        return fill(cur, vote_ids, changed)

    monkeypatch.setattr(cast_parties, "MAX_CASTS", 4)
    monkeypatch.setattr(cast_parties, "fill_missing_cast_roles", counted)
    run = import_maine(conn, tmp_path / "again")
    assert run.counts["casts_filled"] == 15
    assert updates == [1, 1, 1, 1, 1]  # 3 casts a vote, at most 4 casts an update
    assert one(conn, unfilled, ids) == 0
    updates.clear()
    assert "casts_filled" not in import_maine(conn, tmp_path / "third").counts
    assert updates == []  # nothing left to fill, so no update runs


def test_the_counts_take_in_other_members_casts_on_the_same_votes(
    conn: Any, tmp_path: Path
) -> None:
    """K-185 review: the update fills every linked cast with no party on a vote it visits, a
    former member's too, so the batch counts must include them, or a batch passes MAX_CASTS."""
    import_maine(conn, tmp_path)
    votes = seed_votes(conn, [SIMMONS, DANA, REYNOLDS], 4)
    simmons = str(one(conn, "select id from core.people where ocd_person_id = %s", SIMMONS))
    chambers = [c.id for c in state_chambers(BY_ABBR["me"])]
    found = dict(cast_parties.votes_of(conn.cursor(), [simmons], chambers))
    assert {v: found[v] for v in votes} == {v: 3 for v in votes}


def test_a_role_change_and_its_cast_refresh_commit_together(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K-185 review: when the cast refresh of a person whose roles changed fails, the role
    change rolls back with it, so the next import sees the change again and refreshes the
    casts, instead of finding matching roles and leaving the casts stale."""
    import_maine(conn, tmp_path)
    vote_id = seed_vote(conn, SIMMONS)
    person = one(conn, "select id from core.people where ocd_person_id = %s", SIMMONS)
    cur = conn.cursor()
    cur.execute("update core.person_roles set party = 'Democratic' where person_id = %s", (person,))
    cur.execute(
        "update core.vote_casts set party_at_vote = 'Democratic' where vote_id = %s", (vote_id,)
    )
    fill = cast_parties.fill

    def failing(conn: Any, votes: Any, changed: Any = (), commit: bool = False) -> int:
        if changed:
            raise RuntimeError("canceling statement due to statement timeout")
        return fill(conn, votes, changed, commit)

    monkeypatch.setattr(cast_parties, "fill", failing)
    run = import_maine(conn, tmp_path / "again", clean=False)
    assert any("statement timeout" in e["message"] for e in run.errors)
    party = "select party from core.person_roles where person_id = %s and end_date is null"
    assert one(conn, party, person) == "Democratic"  # rolled back with the failed refresh
    monkeypatch.setattr(cast_parties, "fill", fill)
    run = import_maine(conn, tmp_path / "third")
    assert one(conn, party, person) == "Republican"
    assert cast_party(conn, vote_id)[0] == "Republican"


def test_the_repair_fills_stored_casts_with_no_party(conn: Any, tmp_path: Path) -> None:
    import_maine(conn, tmp_path)
    vote_id = seed_vote(conn, SIMMONS)
    chambers = [c.id for c in state_chambers(BY_ABBR["me"])]
    assert (vote_id, 1) in cast_parties.missing_votes(conn.cursor(), chambers)
    assert cast_parties.repair(conn, chambers, commit=False) >= 1
    assert cast_party(conn, vote_id)[0] == "Republican"
    assert vote_id not in [v for v, _ in cast_parties.missing_votes(conn.cursor(), chambers)]


def test_a_party_switch_keeps_the_district_an_earlier_vote_recorded(
    conn: Any, tmp_path: Path
) -> None:
    import_maine(conn, tmp_path)
    vote_id = seed_vote(conn, SIMMONS)
    person = one(conn, "select id from core.people where ocd_person_id = %s", SIMMONS)
    # An earlier stretch under another party, ended, with no district (as `replace_roles`
    # writes an ended stretch), and the vote inside it with District 45 recorded.
    cur = conn.cursor()
    cur.execute(
        "insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)"
        " values (%s, 'me-lower', 'Democratic', '2000-01-01', '2001-01-01')",
        (person,),
    )
    cur.execute("update core.votes set voted_on = '2000-06-01' where id = %s", (vote_id,))
    cur.execute(
        "update core.vote_casts set party_at_vote = 'Republican', district_at_vote = '45'"
        " where vote_id = %s",
        (vote_id,),
    )
    assert cast_parties.fill(conn, [vote_id], changed=[str(person)]) == 1
    assert cast_party(conn, vote_id) == ("Democratic", "45")
    # A cast with a party, of a person whose roles did not change, is left as it is.
    cur.execute(
        "update core.vote_casts set party_at_vote = 'Republican' where vote_id = %s", (vote_id,)
    )
    assert cast_parties.fill(conn, [vote_id]) == 0
    assert cast_party(conn, vote_id) == ("Republican", "45")


def test_which_seats_vote_on_the_floor() -> None:
    """K-174 (decision 0263): the U.S. House's delegates and resident commissioner and the Maine
    House's tribal representatives have no floor vote; every other seat does."""
    for code in ("DC-AL", "PR-AL", "GU-AL", "VI-AL", "AS-AL", "MP-AL"):
        assert votes("us-lower", code) is False
    for code in ("WA-7", "AK-AL", "VT-AL"):
        assert votes("us-lower", code) is True
    assert votes("me-lower", "Passamaquoddy Tribe") is False
    assert votes("me-lower", "Penobscot Nation") is False
    assert votes("me-lower", "Houlton Band of Maliseet Indians") is False
    assert votes("me-lower", "52") is True
    assert votes("us-upper", None) is True
    assert votes("pr-lower", None) is True


def test_the_people_import_stores_tribal_seats_as_non_voting(conn: Any, tmp_path: Path) -> None:
    import_maine(conn, tmp_path)
    voting = (
        "select r.voting from core.person_roles r join core.people p on p.id = r.person_id"
        " where p.ocd_person_id = %s and r.end_date is null"
    )
    assert one(conn, voting, DANA) is False
    assert one(conn, voting, REYNOLDS) is False
    assert one(conn, voting, SIMMONS) is True
    # A second import of the same files changes nothing (the stored flag matches).
    run = import_maine(conn, tmp_path)
    assert (
        one(
            conn,
            "select count(*) from core.person_roles r where r.chamber_id = 'me-lower'"
            " and not r.voting and r.end_date is null",
        )
        == 2
    )
    assert run.errors == []


def test_the_seat_audit_reads_only_and_flags_what_is_wrong(conn: Any) -> None:
    house = Line("us-lower", 435, 433, 6, 441, 6)
    assert house.vacant == 2
    assert house.flags() == []
    assert Line("az-lower", 60, 60, 0, 30).flags() == ["district map has 30 seats"]
    assert Line("pr-lower", None, 53, 0, 40).flags() == ["no stated total: shown as seats filled"]
    assert Line("me-lower", 151, 152, 2, 151).flags() == ["1 more voting members than seats"]
    assert "us-lower           435     433       2       6   441" in render([house])
    audit(conn)  # runs in a read-only transaction
    with pytest.raises(pg8000.dbapi.DatabaseError):
        conn.cursor().execute("update core.chambers set seats = seats")
