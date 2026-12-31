"""Illinois Senate roll calls the dump files under the House (K-257, decision 0335).

The fixture is House Bill 3402 of the 103rd General Assembly, recorded from the 2026-11 Open
States dump (tests/fixtures/openstates/il_103rd_hb3402.json). All five of its roll calls carry
the House organization. Two of them are Senate roll calls: the Senate floor vote of May 4, 2023
(59 casts) and the Senate Education committee vote of April 25, 2023. Their files are under
".../votehistory/103/senate/...". Open States matched the Senate floor vote's "Johnson" to Rep.
Gregg Johnson, a House member. No test calls a live source.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates import source as os_source
from kestrel_ingest.openstates.backfill import (
    DumpManifest,
    backfill_state,
    ensure_jurisdiction,
    misfiled_vote_states,
)
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import vote_file_chamber

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k257_test"
FIXTURES = Path(__file__).parent / "fixtures"
IL, CA = JURISDICTIONS["il"], JURISDICTIONS["ca"]
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)
SENATE_FLOOR = "ocd-vote/0000ae67-cbe1-4577-9d8f-05610b10588d"
SENATE_COMMITTEE = "ocd-vote/f2a3b7dc-eecb-4ab3-944e-8d5ee2084222"
HOUSE_VOTES = {
    "ocd-vote/8d87ba56-fb62-478c-a3c5-6e3a7dd60851",
    "ocd-vote/a965587e-b749-491c-b417-56d6c6e019c8",
    "ocd-vote/a983ea96-8e9b-445a-9e48-3ff297ddd176",
}
GREGG_JOHNSON_OCD = "ocd-person/26a0642d-d0b6-450f-9438-018a36b04cbf"


def os_rows() -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = json.loads(
        (FIXTURES / "openstates" / "il_103rd_hb3402.json").read_text()
    )
    return rows


# --- the reader, no database -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "chamber"),
    [
        # The fixture's own files (the beta site the scraper read in December 2024).
        (
            "https://beta.ilga.gov/Documents/legislation/votehistory/103/senate/"
            "10300HB3402_05042023_061000T.pdf",
            "il-upper",
        ),
        (
            "https://beta.ilga.gov/Documents/legislation/votehistory/103/senate/committeevotes/"
            "10300HB3402_37024.pdf",
            "il-upper",
        ),
        (
            "https://beta.ilga.gov/Documents/legislation/votehistory/103/house/"
            "10300HB3402_03242023_085000T.pdf",
            "il-lower",
        ),
        # The old site (the dump's 102nd General Assembly) and today's site.
        (
            "https://ilga.gov/legislation/votehistory/102/senate/10200HB1726_05262021_008000T.pdf",
            "il-upper",
        ),
        (
            "https://ilga.gov/Documents/legislation/votehistory/104/house/committeevotes/"
            "10400HB4950_45932.pdf",
            "il-lower",
        ),
        ("https://ilga.gov/legislation/votehistory/102/joint/1.pdf", None),
        (None, None),
        ("", None),
    ],
)
def test_the_file_url_names_the_chamber(url: str | None, chamber: str | None) -> None:
    assert vote_file_chamber("il", url) == chamber


def test_no_rule_for_other_states() -> None:
    url = "https://ilga.gov/legislation/votehistory/102/senate/10200HB1726_05262021_008000T.pdf"
    assert vote_file_chamber("ca", url) is None


def test_the_recorded_dump_files_every_roll_call_under_the_house() -> None:
    """The fixture is the bug as the dump holds it: one organization, the House."""
    rows = os_rows()
    house = next(
        o["id"] for o in rows["opencivicdata_organization"] if o["classification"] == "lower"
    )
    votes = rows["opencivicdata_voteevent"]
    assert {v["organization_id"] for v in votes} == {house}
    senate = {v["id"] for v in votes if "/senate/" in v["dedupe_key"]}
    assert senate == {SENATE_FLOOR, SENATE_COMMITTEE}
    floor = [p for p in rows["opencivicdata_personvote"] if p["vote_event_id"] == SENATE_FLOOR]
    assert len(floor) == 59
    assert [p["voter_id"] for p in floor if p["voter_id"]] == [GREGG_JOHNSON_OCD]


# --- the backfill and its catch-up ------------------------------------------------------------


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
        ensure_jurisdiction(c, IL, {})
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def person(conn: Any, full_name: str, chamber_id: str, ocd_id: str | None = None) -> str:
    given, _, family = full_name.rpartition(" ")
    ((person_id,),) = query(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name, ocd_person_id)"
        " values (%s, %s, %s, %s, %s) returning id::text",
        full_name,
        given,
        family,
        f"{family}, {given}",
        ocd_id,
    )
    query(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)"
        " values (%s, %s, 'Democratic', '2023-01-11', '2025-01-08')",
        person_id,
        chamber_id,
    )
    return str(person_id)


def load(conn: Any) -> dict[str, Any]:
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        return backfill_state(source, target, IL, MANIFEST, "test")
    finally:
        source.close()
        target.close()


def misfiled() -> list[str]:
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        return [j.abbr for j in misfiled_vote_states(source, target, [IL, CA])]
    finally:
        source.close()
        target.close()


def stored_votes(conn: Any) -> dict[str, tuple[str, str]]:
    rows = query(
        conn,
        "select v.source_key, v.id::text, v.chamber_id from core.votes v"
        " join core.sessions s on s.id = v.session_id where s.jurisdiction_id = %s",
        IL.id,
    )
    return {key: (vote_id, chamber) for key, vote_id, chamber in rows}


def cast_person(conn: Any, vote_key: str, name: str) -> str | None:
    ((person_id,),) = query(
        conn,
        "select c.person_id::text from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key = %s and c.name_raw = %s",
        vote_key,
        name,
    )
    return str(person_id) if person_id else None


def counts(conn: Any) -> tuple[int, int]:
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


def test_the_catch_up_moves_senate_roll_calls_in_place_with_no_events(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    gregg = person(conn, "Gregg Johnson", "il-lower", GREGG_JOHNSON_OCD)
    adriane = person(conn, "Adriane Johnson", "il-upper")
    castro = person(conn, "Cristina Castro", "il-upper")
    before = counts(conn)

    # The first load, as the reader read it before decision 0335: every roll call in the House,
    # and the Senate's "Johnson" given to the House member Open States matched.
    with monkeypatch.context() as m:
        m.setattr(os_source, "vote_file_chamber", lambda abbr, url: None)
        first = load(conn)
    assert first["status"] == "succeeded" and first["events"] == 0
    old = stored_votes(conn)
    assert set(old) == {SENATE_FLOOR, SENATE_COMMITTEE} | HOUSE_VOTES
    assert {chamber for _, chamber in old.values()} == {"il-lower"}
    assert cast_person(conn, SENATE_FLOOR, "Johnson") == gregg
    assert misfiled() == ["il"]

    # The catch-up: the same dump read again with the file's chamber.
    again = load(conn)
    assert again["status"] == "succeeded"
    assert again["events"] == 0 and again["updated"] == 1
    new = stored_votes(conn)
    # The same rows under the same source keys: no second copy of any roll call.
    assert {k: vote_id for k, (vote_id, _) in new.items()} == {
        k: vote_id for k, (vote_id, _) in old.items()
    }
    assert {k: chamber for k, (_, chamber) in new.items()} == {
        SENATE_FLOOR: "il-upper",
        SENATE_COMMITTEE: "il-upper",
        **{k: "il-lower" for k in HOUSE_VOTES},
    }
    # The casts are matched among the Senate's members, not by the House member's OCD id.
    assert cast_person(conn, SENATE_FLOOR, "Johnson") == adriane
    assert cast_person(conn, SENATE_FLOOR, "Castro") == castro
    assert cast_person(conn, SENATE_COMMITTEE, "Johnson, Adriane") == adriane
    ((house_links,),) = query(
        conn,
        "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " join core.person_roles r on r.person_id = c.person_id and r.chamber_id = 'il-lower'"
        " where v.chamber_id = 'il-upper'",
    )
    assert house_links == 0
    ((casts,),) = query(
        conn,
        "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key = %s",
        SENATE_FLOOR,
    )
    assert casts == 59
    # A backfill announces nothing and delivers nothing (AGENTS.md rule 5).
    assert counts(conn) == before
    # Moved: the state is not picked again, and a third read writes nothing.
    assert misfiled() == []
    third = load(conn)
    assert third.get("updated", 0) == 0 and third.get("events", 0) == 0
    assert third["unchanged"] == 1
    assert stored_votes(conn) == new
    assert counts(conn) == before
