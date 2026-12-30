"""K-710: a people import relinks only the casts it can newly match (decision 0691).

`legislators.relink_chambers` used to relink every live vote with an unlinked cast in the
import's chambers from the earliest changed role on, on every import that changed anyone, so a
name that never matches was read again each time. A cast's match depends only on the members
seated in its vote's chamber on its date (their names and roles) and on the vote's own casts,
so an import can change it only on the dates its changed people's roles cover, before or after
the write. These tests hold the narrow relink to the old full one on a seeded database, count
the statements and rows each sends, and check that an import with no changes relinks nothing.

The database tests run as kestrel_normalizer inside one transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.roles import Role, replace_roles
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people import openstates
from kestrel_ingest.people.openstates import importer_for, replace_other_names
from kestrel_ingest.pipeline import cast_names, legislators
from kestrel_ingest.pipeline.legislators import Span, earliest, relink_chambers, role_spans

MS = "ocd-jurisdiction/country:us/state:ms/government"
CHAMBERS = ["ms-lower", "ms-upper"]
TODAY = date(2026, 11, 30)
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/ms/legislature/"
# Vote dates in each chamber; the last is after TODAY, for a member who left today.
VOTE_DAYS = [
    date(2023, 3, 1),
    date(2023, 9, 1),
    date(2024, 3, 1),
    date(2024, 9, 1),
    date(2025, 3, 1),
    date(2025, 9, 1),
    date(2026, 12, 1),
]
REMOVED_DAY = date(2025, 4, 1)  # one removed vote per chamber: never relinked
# The printed names on every vote. "Smith" fits Ann and Bob while both sit, "Ward" Hal and Ivy;
# "Park" fits Eve Park only after her earlier role ends; the rest fit no one until a change.
CAST_NAMES = ["Smith", "Jones", "Lee", "Park", "Moore", "Ray", "Gus Kim", "Ward", "Nobody"]


# --- a connection that counts what it sends -----------------------------------------------------


class Counted:
    """A connection whose cursors record each statement they send and count the rows they
    return, for `relink_chambers`, which takes a connection."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.statements: list[tuple[str, Any]] = []
        self.rows = 0

    def cursor(self) -> _Cursor:
        return _Cursor(self)

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def vote_ids_read(self) -> set[str]:
        """The vote ids whose casts were read: the ids sent to the open-vote scan and to the
        name matcher's cast read."""
        return {
            str(v)
            for sql, params in self.statements
            if sql in (legislators._OPEN_VOTES, cast_names._CASTS)
            for v in params[0]
        }


class _Cursor:
    def __init__(self, owner: Counted) -> None:
        self.owner = owner
        self.cur = owner.conn.cursor()

    def execute(self, sql: str, params: Any = None) -> None:
        self.owner.statements.append((sql, params))
        if params is None:
            self.cur.execute(sql)
        else:
            self.cur.execute(sql, params)

    def executemany(self, sql: str, seq: Any) -> None:
        seq = list(seq)
        self.owner.statements.extend((sql, p) for p in seq)
        self.cur.executemany(sql, seq)

    def fetchall(self) -> Any:
        rows = self.cur.fetchall()
        self.owner.rows += len(rows)
        return rows

    def fetchone(self) -> Any:
        row = self.cur.fetchone()
        self.owner.rows += row is not None
        return row

    def __iter__(self) -> Iterator[Any]:
        return iter(self.fetchall())

    def __getattr__(self, name: str) -> Any:
        return getattr(self.cur, name)


# --- the seeded database ------------------------------------------------------------------------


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


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()] if cur.description else []


def person(conn: Any, full: str, given: str, family: str) -> str:
    return str(
        query(
            conn,
            "insert into core.people (full_name, given_name, family_name, sort_name)"
            " values (%s, %s, %s, %s) returning id::text",
            full,
            given,
            family,
            f"{family}, {given}",
        )[0][0]
    )


def role(chamber: str, start: date, end: date | None, known: bool = True) -> Role:
    reason = "other" if end else None
    return Role(chamber, None, None, "Republican", None, start, end, reason, known)


Seat = tuple[str, date, date | None, bool]


def seat(conn: Any, pid: str, roles: list[Role]) -> list[Seat]:
    """Write a person's roles as a people import does; returns the roles it saw, before and
    after."""
    seen: list[Seat] = []
    replace_roles(conn, pid, CHAMBERS, roles, TODAY, seats=seen)
    return seen


def seed(conn: Any) -> dict[str, str]:
    """Two sessions, seven members, and in each chamber a vote on each of VOTE_DAYS (and one
    removed) carrying every name in CAST_NAMES with no person; then one full relink, so the
    database is as the writers leave it (every cast tried against the roster it was stored
    under)."""
    ensure_state(conn, "ms")
    sessions = [
        query(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
            " returning id::text",
            MS,
            identifier,
            f"{identifier} Regular Session",
            start,
            end,
        )[0][0]
        for identifier, start, end in (
            ("k710-2023", date(2023, 1, 3), date(2024, 12, 31)),
            ("k710-2025", date(2025, 1, 7), None),
        )
    ]
    people = {
        "ann": person(conn, "Ann Smith", "Ann", "Smith"),
        "bob": person(conn, "Bob Smith", "Bob", "Smith"),
        "carl": person(conn, "Carl Jones", "Carl", "Jones"),
        "hal": person(conn, "Hal Ward", "Hal", "Ward"),
        "ivy": person(conn, "Ivy Ward", "Ivy", "Ward"),
        "dana": person(conn, "Dana Lee", "Dana", "Lee"),
        "eve": person(conn, "Eve Park", "Eve", "Park"),
    }
    seat(conn, people["ann"], [role("ms-lower", date(2023, 1, 1), None)])
    seat(conn, people["bob"], [role("ms-lower", date(2023, 1, 1), date(2025, 1, 1))])
    seat(conn, people["carl"], [role("ms-lower", date(2025, 1, 1), None)])
    seat(conn, people["hal"], [role("ms-lower", date(2023, 1, 1), None)])
    seat(conn, people["ivy"], [role("ms-lower", date(2023, 1, 1), None)])
    seat(conn, people["dana"], [role("ms-upper", date(2023, 1, 1), None)])
    # Eve's Senate start is not known: it reaches back to the end of her House role.
    seat(
        conn,
        people["eve"],
        [
            role("ms-lower", date(2023, 1, 1), date(2024, 6, 1)),
            role("ms-upper", date(2025, 1, 15), None, known=False),
        ],
    )
    n = 0
    for chamber in CHAMBERS:
        for day in [*VOTE_DAYS, REMOVED_DAY]:
            n += 1
            vote = query(
                conn,
                "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
                " threshold, record_kind, source_key, removed_at) values (%s, %s, %s,"
                " 'Final passage', 'passage', 'majority_elected', 'roll_call', %s, %s)"
                " returning id::text",
                sessions[0] if day.year < 2025 else sessions[1],
                chamber,
                day,
                f"k710:{chamber}:{day}",
                "2025-06-01T00:00:00Z" if day == REMOVED_DAY else None,
            )[0][0]
            for name in CAST_NAMES:
                query(
                    conn,
                    "insert into core.vote_casts (vote_id, name_raw, position)"
                    " values (%s, %s, 'aye')",
                    vote,
                    name,
                )
    for s_i, session_id in enumerate(sessions):
        for b, name in enumerate(["Rep. Moore", "Sen. Ray", "Smith"]):
            bill = query(
                conn,
                "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
                " identifier, title, stage, content_hash, changed_at, origin_chamber_id)"
                " values (%s, %s, 'HB', %s, %s, 'A bill', 'introduced', '\\x00'::bytea, now(),"
                " 'ms-lower') returning id::text",
                MS,
                session_id,
                7100 + 10 * s_i + b,
                f"HB {7100 + 10 * s_i + b}",
            )[0][0]
            query(
                conn,
                "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal, entity)"
                " values (%s, %s, 'primary', 0, 'person')",
                bill,
                name,
            )
    relink_chambers(conn, CHAMBERS, None)
    return people


def links(conn: Any) -> dict[str, Any]:
    """Every cast and sponsor of the seed, by printed name and vote or bill, with its person."""
    casts = query(
        conn,
        "select v.chamber_id, v.voted_on, c.name_raw, c.person_id::text from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id where v.source_key like 'k710:%%'",
    )
    sponsors = query(
        conn,
        "select b.identifier, s.name_raw, s.person_id::text, s.committee_id::text, s.entity"
        " from core.bill_sponsors s join core.bills b on b.id = s.bill_id"
        " where b.jurisdiction_id = %s and b.base_number between 7100 and 7199",
        MS,
    )
    return {"casts": sorted(casts, key=str), "sponsors": sorted(sponsors, key=str)}


def linked(conn: Any, chamber: str, name: str) -> dict[date, str | None]:
    return {
        day: pid
        for ch, day, raw, pid in links(conn)["casts"]
        if ch == chamber and raw == name and day != REMOVED_DAY
    }


# --- the changes a people import makes ----------------------------------------------------------

Change = Callable[[Any, dict[str, str]], tuple[date | None, list[Span]]]


def new_member(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """A new representative seated from 2024: "Moore" in the House from then on."""
    roles = [role("ms-lower", date(2024, 1, 1), None)]
    seen = seat(conn, person(conn, "Tom Moore", "Tom", "Moore"), roles)
    return earliest(None, roles), role_spans(seen)


def shortened(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """Bob Smith's role now ends in 2024, not 2025: "Smith" in the House in 2024 is Ann, which
    only the role as it was before the write shows."""
    roles = [role("ms-lower", date(2023, 1, 1), date(2024, 1, 1))]
    return earliest(None, roles), role_spans(seat(conn, people["bob"], roles))


def renamed(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """Hal Ward is now Hal Ray, with the same role: "Ray" in the House is Hal, and "Ward" is
    Ivy alone."""
    query(
        conn,
        "update core.people set full_name = 'Hal Ray', family_name = 'Ray' where id = %s",
        people["hal"],
    )
    roles = [role("ms-lower", date(2023, 1, 1), None)]
    return earliest(None, roles), role_spans(seat(conn, people["hal"], roles))


def other_name(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """Ivy Ward is also listed as Gus Kim (decision 0377): "Gus Kim" in the House."""
    replace_other_names(conn, people["ivy"], (("Gus Kim", "other_names"),))
    roles = [role("ms-lower", date(2023, 1, 1), None)]
    return earliest(None, roles), role_spans(seat(conn, people["ivy"], roles))


def start_unknown(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """A new senator whose start the source did not give: the role reaches back with no
    bound (decision 0334), so "Moore" in the Senate on every date."""
    roles = [role("ms-upper", date(2025, 1, 1), None, known=False)]
    seen = seat(conn, person(conn, "Ida Moore", "Ida", "Moore"), roles)
    return earliest(None, roles), role_spans(seen)


def earlier_role(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """Eve Park's House role is dropped: her Senate role, whose start is not known, now reaches
    back with no bound, so "Park" in the Senate before mid-2024 is her too."""
    roles = [role("ms-upper", date(2025, 1, 15), None, known=False)]
    return earliest(None, roles), role_spans(seat(conn, people["eve"], roles))


def departed(conn: Any, people: dict[str, str]) -> tuple[date | None, list[Span]]:
    """A new member, and Ivy Ward left today (`close_departed`): "Ward" after today is Hal."""
    since, spans = new_member(conn, people)
    query(
        conn,
        "update core.person_roles set end_date = %s, end_reason = 'other'"
        " where person_id = %s and end_date is null",
        TODAY,
        people["ivy"],
    )
    return since, spans + openstates.departed_spans(CHAMBERS, TODAY)


CHANGES: dict[str, Change] = {
    "new_member": new_member,
    "shortened": shortened,
    "renamed": renamed,
    "other_name": other_name,
    "start_unknown": start_unknown,
    "earlier_role": earlier_role,
    "departed": departed,
}


# --- the tests ----------------------------------------------------------------------------------


def test_the_seed_links_what_its_roster_fits(conn: Any) -> None:
    people = seed(conn)
    assert linked(conn, "ms-lower", "Jones") == {
        d: (people["carl"] if d >= date(2025, 1, 1) else None) for d in VOTE_DAYS
    }
    assert linked(conn, "ms-lower", "Smith") == {
        d: (people["ann"] if d >= date(2025, 1, 1) else None) for d in VOTE_DAYS
    }
    assert linked(conn, "ms-upper", "Park") == {
        d: (people["eve"] if d >= date(2024, 6, 1) else None) for d in VOTE_DAYS
    }
    assert set(linked(conn, "ms-lower", "Ward").values()) == {None}


def test_role_spans_reach_back_with_no_bound_when_the_start_is_not_known() -> None:
    assert role_spans(
        [
            ("ms-lower", date(2023, 1, 1), date(2024, 1, 1), True),
            ("ms-upper", date(2025, 1, 1), None, False),
        ]
    ) == [
        Span("ms-lower", date(2023, 1, 1), date(2024, 1, 1)),
        Span("ms-upper", date.min, date.max),
    ]


def test_replace_roles_reports_the_roles_before_and_after_the_write(conn: Any) -> None:
    people = seed(conn)
    seen = seat(conn, people["bob"], [role("ms-lower", date(2023, 1, 1), date(2024, 1, 1))])
    assert sorted(seen) == [
        ("ms-lower", date(2023, 1, 1), date(2024, 1, 1), True),
        ("ms-lower", date(2023, 1, 1), date(2025, 1, 1), True),
    ]
    # Nothing to write: the roles are still reported, for a change of name.
    again = seat(conn, people["bob"], [role("ms-lower", date(2023, 1, 1), date(2024, 1, 1))])
    assert again == [("ms-lower", date(2023, 1, 1), date(2024, 1, 1), True)] * 2


def test_no_spans_relink_nothing_and_send_no_statement(conn: Any) -> None:
    seed(conn)
    counted = Counted(conn)
    assert relink_chambers(counted, CHAMBERS, date(2023, 1, 1), spans=[]) == {}
    assert counted.statements == []


@pytest.mark.parametrize("name", sorted(CHANGES))
def test_the_narrow_relink_links_exactly_what_the_full_one_does(conn: Any, name: str) -> None:
    people = seed(conn)
    before = links(conn)
    cur = conn.cursor()
    cur.execute("savepoint changed")
    since, spans = CHANGES[name](conn, people)
    cur.execute("savepoint relink")
    full = Counted(conn)
    full_counts = relink_chambers(full, CHAMBERS, since)
    want = links(conn)
    cur.execute("rollback to savepoint relink")
    narrow = Counted(conn)
    narrow_counts = relink_chambers(narrow, CHAMBERS, since, spans=spans)
    got = links(conn)
    cur.execute("rollback to savepoint changed")
    assert got == want
    assert narrow_counts == full_counts
    assert want["casts"] != before["casts"]  # each change links some cast
    assert narrow.vote_ids_read() <= full.vote_ids_read()
    assert narrow.rows <= full.rows


def test_one_new_member_reads_only_that_chambers_affected_votes(conn: Any) -> None:
    people = seed(conn)
    since, spans = new_member(conn, people)
    assert spans == [Span("ms-lower", date(2024, 1, 1), date.max)]
    affected = {
        r[0]
        for r in query(
            conn,
            "select id::text from core.votes where chamber_id = 'ms-lower'"
            " and voted_on >= '2024-01-01' and removed_at is null and source_key like 'k710:%%'",
        )
    }
    full = Counted(conn)
    cur = conn.cursor()
    cur.execute("savepoint relink")
    relink_chambers(full, CHAMBERS, since)
    cur.execute("rollback to savepoint relink")
    narrow = Counted(conn)
    counts = relink_chambers(narrow, CHAMBERS, since, spans=spans)
    # "Moore" on the five live House votes from 2024, and "Rep. Moore" in both sessions.
    assert len(affected) == 5
    assert counts == {"casts_linked": 5, "sponsors_linked": 2}
    assert narrow.vote_ids_read() == affected
    senate = {
        r[0]
        for r in query(
            conn,
            "select id::text from core.votes where chamber_id = 'ms-upper'"
            " and voted_on >= '2024-01-01' and removed_at is null and source_key like 'k710:%%'",
        )
    }
    assert full.vote_ids_read() == affected | senate  # the old relink read both chambers
    # Fewer rows. The statements are per batch of `BATCH` votes, not per vote, and both relinks
    # fit one batch here, so they send as many; the batched test below counts them.
    assert narrow.rows < full.rows


def test_one_new_member_sends_a_batch_only_for_each_affected_vote(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With one vote a batch and a scan (as a chamber of many votes has many batches), the
    statements follow the votes read: the five House votes, not the ten of both chambers."""
    monkeypatch.setattr(legislators, "BATCH", 1)
    monkeypatch.setattr(legislators, "SCAN", 1)
    people = seed(conn)
    since, spans = new_member(conn, people)
    full = Counted(conn)
    cur = conn.cursor()
    cur.execute("savepoint relink")
    full_counts = relink_chambers(full, CHAMBERS, since)
    cur.execute("rollback to savepoint relink")
    narrow = Counted(conn)
    assert relink_chambers(narrow, CHAMBERS, since, spans=spans) == full_counts

    def cast_reads(c: Counted) -> int:
        return sum(1 for sql, _ in c.statements if sql == cast_names._CASTS)

    assert (cast_reads(narrow), cast_reads(full)) == (5, 10)
    assert len(narrow.statements) < len(full.statements)
    assert narrow.rows < full.rows


# --- the people import --------------------------------------------------------------------------


def member_yaml(uid: str, name: str, family: str, start: str) -> bytes:
    return yaml.safe_dump(
        {
            "id": f"ocd-person/00000000-0000-4000-8000-{uid}",
            "name": name,
            "given_name": name.split()[0],
            "family_name": family,
            "party": [{"name": "Republican"}],
            "roles": [{"start_date": start, "type": "lower", "jurisdiction": MS, "district": "7"}],
        }
    ).encode()


def import_people(
    conn: Any, tmp: Path, files: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """Run the Open States people import for Mississippi; returns each relink it asked for."""
    calls: list[dict[str, Any]] = []
    real = openstates.relink_chambers

    def spy(c: Any, chambers: Any, since: Any = None, **kw: Any) -> dict[str, int]:
        calls.append({"chambers": list(chambers), "since": since, **kw})
        return real(c, chambers, since, **kw)

    monkeypatch.setattr(openstates, "relink_chambers", spy)
    run = Run(conn, "openstates-people", "backfill", MS, commit_every=None)
    raws = [
        record_raw(conn, DirStore(tmp), run.id, "openstates-people", PEOPLE + n, body)
        for n, body in files.items()
    ]
    importer_for("ms", today=TODAY)(conn, run, raws)
    run.finish()
    assert run.errors == []
    return calls


def test_the_people_import_relinks_only_the_new_members_chamber_and_dates(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    files = {"Tom-Moore.yml": member_yaml("000000000710", "Tom Moore", "Moore", "2024-01-01")}
    (call,) = import_people(conn, tmp_path, files, monkeypatch)
    assert call["since"] == date(2024, 1, 1)
    assert call["spans"] == [Span("ms-lower", date(2024, 1, 1), date.max)]
    assert linked(conn, "ms-lower", "Moore")[date(2024, 3, 1)] is not None
    assert set(linked(conn, "ms-upper", "Moore").values()) == {None}
    # The same files again change no one: no relink at all.
    assert import_people(conn, tmp_path, files, monkeypatch) == []
