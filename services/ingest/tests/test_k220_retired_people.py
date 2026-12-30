"""K-220 Former members from openstates/people `retired/` (decision 0300).

West Virginia roll calls from 2024 had casts with no person and no party, because the members
who have since left were never stored, so the name matcher had no one to link them to. These
tests use three real retired files (fixtures/k220) and run as kestrel_normalizer inside one
transaction that is rolled back.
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
import yaml
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people import retired

FIXTURES = Path(__file__).parent / "fixtures" / "k220"
WV = "ocd-jurisdiction/country:us/state:wv/government"
TODAY = date(2026, 11, 28)
ADKINS = "ocd-person/30543e71-ae37-4efa-af20-7d00492c459f"
ROWE = "ocd-person/3e02fba2-4d07-4ec5-a41a-6ad05759db97"
ROMINE = "ocd-person/9e28eb87-0647-4086-9d99-f9cc074210ca"


def archive(edit: Any = None) -> bytes:
    """The fixture files packed the way the repository archive lays them out. `edit` may
    change a parsed file before it is packed (only for the open-role case)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in sorted((FIXTURES / "data").rglob("*.yml")):
            body = p.read_bytes()
            if edit is not None:
                body = yaml.safe_dump(edit(yaml.safe_load(body))).encode()
            info = tarfile.TarInfo(f"people-main/{p.relative_to(FIXTURES).as_posix()}")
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


def run_import(conn: Any, store: DirStore, body: bytes) -> Run:
    run = Run(conn, "openstates-people-retired", "backfill", commit_every=None)
    raws = [record_raw(conn, store, run.id, "openstates-people-retired", retired.ARCHIVE, body)]
    retired.importer(today=TODAY)(conn, run, raws)
    run.finish()
    assert run.errors == []
    return run


def wv_vote(conn: Any) -> Any:
    """A 2024 House roll call whose casts the vote writer could not link: the two delegates
    had left by the time the roster was loaded."""
    ensure_state(conn, "wv")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2024', '2024 Regular Session', 'regular', true,"
        " '2024-01-10', '2024-03-09') on conflict (jurisdiction_id, identifier) do nothing",
        (WV,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2024'", (WV,)
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into ingest.runs (adapter, kind, code_version) values ('k220-test', 'live',"
        " 'test') returning id"
    )
    run_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, source_key, last_run_id) values (%s, 'wv-lower',"
        " '2024-03-01', 'On Passage', 'passage', 'majority_voting', 'roll_call',"
        " 'wv-house-k220-test', %s) returning id",
        (session_id, run_id),
    )
    vote_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.vote_casts (vote_id, name_raw, position) values"
        " (%s, 'Adkins', 'aye'), (%s, 'Rowe', 'nay'), (%s, 'Nobody', 'aye')",
        (vote_id, vote_id, vote_id),
    )
    return vote_id


def casts(conn: Any, vote_id: Any) -> list[tuple[str, str | None, str | None]]:
    cur = conn.cursor()
    cur.execute(
        "select c.name_raw, p.ocd_person_id, c.party_at_vote from core.vote_casts c"
        " left join core.people p on p.id = c.person_id where c.vote_id = %s order by 1",
        (vote_id,),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_archive_lists_retired_files_by_state() -> None:
    files = retired.retired_files(archive())
    assert list(files) == ["wv"]
    assert len(files["wv"]) == 3


def test_former_members_are_stored_and_their_casts_linked_with_party(
    conn: Any, tmp_path: Path
) -> None:
    store = DirStore(tmp_path)
    vote_id = wv_vote(conn)
    assert casts(conn, vote_id) == [
        ("Adkins", None, None),
        ("Nobody", None, None),
        ("Rowe", None, None),
    ]
    run = run_import(conn, store, archive())
    assert run.counts["casts_linked"] == 2
    assert run.counts["people_without_roles"] == 1  # Romine lists no role
    # Rowe's earlier term has no start date: it is kept with start_known false (decision 0334).
    assert run.counts["roles_skipped"] == 0
    cur = conn.cursor()
    cur.execute(
        "select r.start_date, r.end_date, r.start_known from core.person_roles r"
        " join core.people p on p.id = r.person_id where p.ocd_person_id = %s order by 1",
        (ROWE,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        (date(2022, 11, 30), date(2022, 12, 1), False),
        (date(2022, 12, 1), date(2024, 12, 1), True),
    ]
    assert casts(conn, vote_id) == [
        ("Adkins", ADKINS, "Republican"),
        ("Nobody", None, None),
        ("Rowe", ROWE, "Democratic"),
    ]
    cur = conn.cursor()
    cur.execute("select count(*) from core.people where ocd_person_id = %s", (ROMINE,))
    assert cur.fetchone()[0] == 0
    cur.execute(
        "select count(*) from core.person_roles r join core.people p on p.id = r.person_id"
        " where p.ocd_person_id = any(%s) and r.end_date is null",
        ([ADKINS, ROWE],),
    )
    assert cur.fetchone()[0] == 0
    # A second run changes nothing (rule 4 in spirit).
    again = run_import(conn, store, archive())
    assert again.counts["roles_replaced"] == 0
    assert again.counts["casts_linked"] == 0
    assert again.counts["casts_filled"] == 0


def test_a_retired_role_with_no_end_date_opens_no_seat(conn: Any, tmp_path: Path) -> None:
    def open_ended(doc: dict[str, Any]) -> dict[str, Any]:
        for r in doc.get("roles") or []:
            r.pop("end_date", None)
        return doc

    ensure_state(conn, "wv")
    run = run_import(conn, DirStore(tmp_path), archive(open_ended))
    assert run.counts["open_roles_dropped"] >= 1
    cur = conn.cursor()
    cur.execute(
        "select count(*) from core.person_roles r join core.people p on p.id = r.person_id"
        " where p.ocd_person_id = any(%s) and r.end_date is null",
        ([ADKINS, ROWE, ROMINE],),
    )
    assert cur.fetchone()[0] == 0
