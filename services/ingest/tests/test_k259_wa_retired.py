"""K-259 Washington's former members from openstates/people `retired/` (decision 0338).

The retired-people import (K-220) skipped Washington, so the members who left before the WSLWS
roster's biennium had no stored role, and their 2023-24 casts (Open States votes, printed by
family name) had no person: about 37,700 on production on 2026-11-29. The five files in
fixtures/k259 are real, recorded once:

* Frank Chopp (House, LD 43, 1995 to January 2025): no other profile;
* Tana Senn (House, LD 41) and Bill Ramos (House, then Senate, LD 5): the WSLWS roster made a
  profile for each, with no OCD id, from the 2025-26 member lists; Ramos's has 2025 votes;
* Chris Kilduff and Christine Kilduff: two files upstream for one House seat that ended in
  2021, both with no start date; neither meets a stored profile.

Runs as kestrel_normalizer inside one transaction that is rolled back.
"""

from __future__ import annotations

import io
import os
import tarfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people import retired

FIXTURES = Path(__file__).parent / "fixtures" / "k259"
WA = "ocd-jurisdiction/country:us/state:wa/government"
TODAY = date(2026, 11, 29)
CHOPP = "ocd-person/9496ea2e-3fb2-4562-850d-4b3d064e8af6"
SENN = "ocd-person/8fe4e10b-713a-4ffa-8347-97c1c17d7ae1"
RAMOS = "ocd-person/b6f7474d-cf29-42de-9190-08ea9d000779"


def archive() -> bytes:
    """The fixture files packed the way the repository archive lays them out, with a `us` file
    that must be skipped."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        files = [
            (p.relative_to(FIXTURES).as_posix(), p.read_bytes())
            for p in sorted((FIXTURES / "data").rglob("*.yml"))
        ]
        files.append(("data/us/retired/Someone-0.yml", b"id: ocd-person/0\nname: Someone\n"))
        for name, body in files:
            info = tarfile.TarInfo(f"people-main/{name}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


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


def one(conn: Any, sql: str, *params: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur.fetchone()[0]


def rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()]


def district(conn: Any, chamber_id: str, code: str) -> Any:
    found = rows(
        conn, "select id from core.districts where chamber_id = %s and code = %s", chamber_id, code
    )
    if found:
        return found[0][0]
    return one(
        conn,
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom,"
        " centroid) values (%s, 2022, '2022-01-01', %s, %s,"
        " ST_Multi(ST_Buffer(ST_MakePoint(-122.9, 47.0)::geography, 500)::geometry)::geography,"
        " ST_MakePoint(-122.9, 47.0)::geography) returning id",
        chamber_id,
        code,
        f"Legislative District {code}",
    )


def wslws_member(
    conn: Any, member_id: str, full: str, chamber_id: str, code: str, start: str, end: str
) -> str:
    """A profile the WSLWS roster made from the 2025-26 lists (no OCD id), as on production."""
    given, family = full.split(" ", 1)
    pid = one(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name)"
        " values (%s, %s, %s, %s) returning id::text",
        full,
        given,
        family,
        f"{family}, {given}",
    )
    conn.cursor().execute(
        "insert into core.person_source_ids (source, source_id, person_id)"
        " values ('wa-wslws', %s, %s)",
        (member_id, pid),
    )
    conn.cursor().execute(
        "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date,"
        " end_date, end_reason) values (%s, %s, %s, 'Democratic', %s, %s, 'other')",
        (pid, chamber_id, district(conn, chamber_id, code), start, end),
    )
    return str(pid)


def wa_vote(conn: Any, key: str, chamber_id: str, on: str, names: list[str]) -> Any:
    ensure_state(conn, "wa")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2023-2024', '2023-2024', 'biennium', true,"
        " '2023-01-09', '2024-03-07') on conflict (jurisdiction_id, identifier) do nothing",
        (WA,),
    )
    session_id = one(
        conn,
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2023-2024'",
        WA,
    )
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, kind, code_version) values ('k259-test', 'live',"
        " 'test') returning id",
    )
    vote_id = one(
        conn,
        "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, source_key, last_run_id) values (%s, %s, %s, 'Final Passage',"
        " 'passage', 'majority_voting', 'roll_call', %s, %s) returning id",
        session_id,
        chamber_id,
        on,
        key,
        run_id,
    )
    for n in names:
        cur.execute(
            "insert into core.vote_casts (vote_id, name_raw, position) values (%s, %s, 'aye')",
            (vote_id, n),
        )
    return vote_id


def run_import(conn: Any, store: DirStore) -> Run:
    run = Run(conn, "openstates-people-retired", "backfill", commit_every=None)
    raws = [
        record_raw(conn, store, run.id, "openstates-people-retired", retired.ARCHIVE, archive())
    ]
    retired.importer(today=TODAY)(conn, run, raws)
    run.finish()
    assert run.errors == []
    return run


def casts(conn: Any, vote_id: Any) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select c.name_raw, c.person_id::text, c.party_at_vote from core.vote_casts c"
        " where c.vote_id = %s order by 1",
        vote_id,
    )


def test_washington_is_read_and_us_is_skipped() -> None:
    files = retired.retired_files(archive())
    assert sorted(files) == ["us", "wa"]
    assert len(files["wa"]) == 5
    assert "wa" not in retired.SKIP and "us" in retired.SKIP


def test_former_members_link_their_casts_onto_the_rosters_profiles(
    conn: Any, tmp_path: Path
) -> None:
    ensure_state(conn, "wa")
    senn = wslws_member(conn, "8213", "Tana Senn", "wa-lower", "41", "2025-01-01", "2026-03-12")
    ramos = wslws_member(conn, "27183", "Bill Ramos", "wa-upper", "5", "2025-01-01", "2025-04-20")
    house = wa_vote(
        conn, "ocd-vote/k259-house", "wa-lower", "2024-02-13", ["Chopp", "Ramos", "Senn", "Kilduff"]
    )
    # A 2025 Senate vote the roster linked by member id.
    senate = wa_vote(conn, "wa-wslws:k259-senate", "wa-upper", "2025-03-10", [])
    conn.cursor().execute(
        "insert into core.vote_casts (vote_id, person_id, name_raw, position, source_member_id)"
        " values (%s, %s, 'Ramos', 'aye', '27183')",
        (senate, ramos),
    )
    run = run_import(conn, DirStore(tmp_path))
    assert run.counts["people_adopted"] == 2
    # One profile each: the roster's, now with the OCD id and the member id kept.
    assert rows(
        conn,
        "select p.ocd_person_id, s.source_id from core.people p"
        " join core.person_source_ids s on s.person_id = p.id and s.source = 'wa-wslws'"
        " where p.id = any(%s::uuid[]) order by 2",
        [senn, ramos],
    ) == [(RAMOS, "27183"), (SENN, "8213")]
    assert one(conn, "select count(*) from core.people where family_name in ('Senn', 'Ramos')") == 2
    chopp = one(conn, "select id::text from core.people where ocd_person_id = %s", CHOPP)
    # The Kilduff files name one seat ended in 2021, so neither is seated in 2024.
    assert casts(conn, house) == [
        ("Chopp", chopp, "Democratic"),
        ("Kilduff", None, None),
        ("Ramos", ramos, "Democratic"),
        ("Senn", senn, "Democratic"),
    ]
    assert casts(conn, senate) == [("Ramos", ramos, "Democratic")]
    # The source's roles replace the roster's guesses: Senn left the House on 2025-01-22.
    assert rows(
        conn,
        "select chamber_id, start_date, end_date from core.person_roles where person_id = %s",
        senn,
    ) == [("wa-lower", date(2013, 9, 9), date(2025, 1, 22))]
    assert one(conn, "select count(*) from core.bill_events") == 0
    # A second run changes nothing.
    again = run_import(conn, DirStore(tmp_path))
    assert again.counts["people_adopted"] == 0
    assert again.counts["roles_replaced"] == 0
    assert again.counts["casts_linked"] == 0


def test_two_profiles_in_one_seat_are_not_joined(conn: Any, tmp_path: Path) -> None:
    ensure_state(conn, "wa")
    a = wslws_member(conn, "1", "Tana Senn", "wa-lower", "41", "2025-01-01", "2026-03-12")
    b = wslws_member(conn, "2", "T. Senn", "wa-lower", "41", "2024-01-01", "2025-01-10")
    run_import(conn, DirStore(tmp_path))
    assert rows(
        conn,
        "select ocd_person_id from core.people where id = any(%s::uuid[])",
        [a, b],
    ) == [(None,), (None,)]
