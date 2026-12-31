"""K-364 floor sponsors as their own sponsor kind (decision 0434).

Idaho prints the member who carried a measure on a chamber's floor as a "Floor Sponsor – <name>"
line under the row of that chamber's vote. Utah gives one `floorSponsor` per bill. Both are stored
as `core.bill_sponsors` rows of kind 'floor': not a prime sponsor, not a cosponsor.

The parser tests read the stored fixtures (rule 14). The database tests commit those snapshots to
a scratch copy of the migrated database, where the bill_sponsors check already allows 'floor'.
"""

from __future__ import annotations

import gzip
import re
from datetime import date
from itertools import count as counter
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.id_legislature.parse import HOUSE, ID, SENATE, TZ, parse_bill
from kestrel_ingest.adapters.ut_legislature import parse as ut

try:
    from kestrel_ingest.alerts.match import event_people, introduced_with
except ModuleNotFoundError:
    event_people = introduced_with = None  # type: ignore[assignment]
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.snapshot import BillSnapshot
from wa_wslws.conftest import conn, scratch_db  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MIGRATION = (
    Path(__file__).parents[3]
    / "packages"
    / "schema"
    / "alembic"
    / "versions"
    / "k364_floor_sponsor_kind.sql"
)


def idaho_page(number: str) -> bytes:
    return gzip.decompress((FIXTURES / "id_legislature" / f"bill-{number}.html.gz").read_bytes())


def idaho(number: str, body: bytes | None = None) -> BillSnapshot:
    return parse_bill(body if body is not None else idaho_page(number), 2026, number)


def utah(number: str) -> BillSnapshot:
    body = gzip.decompress((FIXTURES / "ut_legislature" / f"{number}.json.gz").read_bytes())
    return ut.parse_bill(body, today=date(2026, 11, 26))


def sponsors(snap: BillSnapshot) -> list[tuple[str, str, str | None]]:
    return [(s.name_raw, s.kind, s.chamber_id) for s in snap.sponsors]


# --- Idaho -------------------------------------------------------------------------------------


def test_idaho_floor_sponsors_in_both_chambers() -> None:
    """HCR 20 was carried by Monks in the House and by Den Hartog in the Senate."""
    snap = idaho("HCR020")
    assert sponsors(snap) == [
        ("MONKS", "primary", None),
        ("RUBEL", "primary", None),
        ("Monks", "floor", HOUSE),
        ("Den Hartog", "floor", SENATE),
    ]
    assert [s.ordinal for s in snap.sponsors] == [1, 2, 3, 4]


def test_idaho_floor_sponsor_takes_the_chamber_of_its_row() -> None:
    """H J M 9 was carried by Boyle on the House's roll call row and by Harris on the Senate's
    voice vote row."""
    snap = idaho("HJM009")
    assert sponsors(snap) == [
        ("RESOURCES AND CONSERVATION COMMITTEE", "primary", None),
        ("Boyle", "floor", HOUSE),
        ("Harris", "floor", SENATE),
    ]
    # The House's roll call is still read whole.
    assert [v.chamber_id for v in snap.votes] == [HOUSE]
    assert snap.votes[0].count_failed is False


def test_idaho_action_descriptions_are_unchanged() -> None:
    """The floor sponsor line stays out of the action's description, as before K-364."""
    floor_rows = [
        (a.chamber_id, a.description)
        for n in ("HCR020", "HJM009")
        for a in idaho(n).actions
        if "voice vote" in a.description
    ]
    assert floor_rows == [
        (
            HOUSE,
            "Rules Suspended: Ayes 69 Nays 0 Abs/Excd 1, read in full as required – ADOPTED"
            " – voice vote Title apvd – to Senate",
        ),
        (
            SENATE,
            "Rules Suspended (2/3 Vote - Read in full as required) – ADOPTED – voice vote"
            " Title apvd – to House",
        ),
        (SENATE, "Read in full – ADOPTED – voice vote Title apvd – to House"),
    ]
    assert not any("Floor Sponsor" in a.description for a in idaho("HCR020").actions)


def _with_lines(body: bytes, old: str, new: str) -> bytes:
    """The page with one floor sponsor line replaced."""
    line = f"Floor Sponsor &#8211; {old}".encode()
    assert body.count(line) == 1, old
    return body.replace(line, new.encode())


def test_idaho_floor_sponsors_plural_and_listed_twice() -> None:
    """'Floor Sponsors – A, B' is two sponsors, and the same member on two rows of one chamber
    (a measure passed again after an amendment) is stored once."""
    body = _with_lines(idaho_page("HCR020"), "Monks", "Floor Sponsors &#8211; Monks, Rubel")
    body = _with_lines(body, "Den Hartog", "Floor Sponsors &#8211; Den Hartog &amp; Harris")
    snap = idaho("HCR020", body)
    assert sponsors(snap)[2:] == [
        ("Monks", "floor", HOUSE),
        ("Rubel", "floor", HOUSE),
        ("Den Hartog", "floor", SENATE),
        ("Harris", "floor", SENATE),
    ]

    # The House's floor sponsor printed again on an earlier House row: stored once.
    held = b"Reported&#160;Printed&#160;and&#160;Held&#160;at&#160;Desk"
    again = idaho_page("HCR020")
    assert again.count(held) == 1
    again = again.replace(held, held + b"<br />Floor Sponsor &#8211; Monks")
    assert sponsors(idaho("HCR020", again))[2:] == [
        ("Monks", "floor", HOUSE),
        ("Den Hartog", "floor", SENATE),
    ]


# --- Utah --------------------------------------------------------------------------------------


def test_utah_floor_sponsor_is_floor_not_cosponsor() -> None:
    snap = utah("HB0001")
    assert sponsors(snap) == [
        ("Whyte, Stephen L.", "primary", "ut-lower"),
        ("Balderree, Heidi", "floor", "ut-upper"),
    ]
    assert [s.source_member_id for s in snap.sponsors] == ["WHYTESL", "BALDEH"]


# --- the database ------------------------------------------------------------------------------

_codes = counter()


def q(db: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    db.commit()
    return rows


def member(db: Any, given: str, family: str, chamber: str) -> str:
    ((pid,),) = q(
        db,
        "insert into core.people (full_name, given_name, family_name, sort_name)"
        " values (%s, %s, %s, %s) returning id::text",
        f"{given} {family}",
        given,
        family,
        f"{family}, {given}",
    )
    n = next(_codes)
    ((did,),) = q(
        db,
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)"
        " values (%s, 2022, '2023-01-01', %s, %s,"
        " st_multi(st_buffer(st_makepoint(%s, 0), 0.001))::geography,"
        " st_makepoint(%s, 0)::geography) returning id::text",
        chamber,
        str(n + 1),
        f"District {n + 1}",
        n * 0.01,
        n * 0.01,
    )
    q(
        db,
        "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
        " values (%s, %s, %s, 'Republican', '2023-01-01')",
        pid,
        chamber,
        did,
    )
    return pid


def commit(db: Any, snap: BillSnapshot, kind: str, timezone: str) -> int:
    run_id = start_run(db, snap.source, snap.jurisdiction_id, kind)  # type: ignore[arg-type]
    commit_snapshot(
        db,
        snap,
        run_id=run_id,
        run_kind=kind,  # type: ignore[arg-type]
        raw_object_id=None,
        timezone=timezone,
    )
    finish_run(db, run_id, "succeeded", {}, [])
    return run_id


def events(db: Any, run_id: int) -> list[tuple[str, Any]]:
    return q(
        db,
        "select e.type, e.payload->>'kind' from core.bill_events e"
        " where e.run_id = %s order by e.event_id",
        run_id,
    )


def stored(db: Any, identifier: str) -> list[tuple[Any, ...]]:
    return q(
        db,
        "select s.name_raw, s.kind, s.person_id::text from core.bill_sponsors s"
        " join core.bills b on b.id = s.bill_id"
        " where b.identifier = %s and s.removed_on is null order by s.ordinal",
        identifier,
    )


def test_idaho_floor_sponsor_links_to_its_chambers_member(conn: Any) -> None:  # noqa: F811
    ensure_state(conn, "id")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-12', '2026-04-03')",
        (ID,),
    )
    conn.commit()
    monks = member(conn, "Jason", "Monks", HOUSE)
    member(conn, "Pat", "Monks", SENATE)  # a namesake in the other chamber
    rubel = member(conn, "Ilana", "Rubel", HOUSE)
    den_hartog = member(conn, "Lori", "Den Hartog", SENATE)

    snap = idaho("HCR020")
    first = commit(conn, snap, "live", TZ)
    # The bill's own "MONKS" fits both Monkses, and with two primaries the origin chamber does
    # not decide (decision 0379), so it stays unlinked. The floor line's row names the chamber.
    assert stored(conn, "HCR 20") == [
        ("MONKS", "primary", None),
        ("RUBEL", "primary", rubel),
        ("Monks", "floor", monks),
        ("Den Hartog", "floor", den_hartog),
    ]
    assert ("bill.introduced", None) in events(conn, first)

    # An alert on the introduction names the bill's sponsors, not the members who carried it
    # later; each floor sponsor's own 'add' event is news of its own.
    rows = q(
        conn,
        "select event_id, type, payload->>'kind' from core.bill_events where run_id = %s",
        first,
    )
    cur = conn.cursor()
    ((introduced, _, _),) = [r for r in rows if r[1] == "bill.introduced"]
    if event_people is not None:
        assert event_people(cur, introduced, "bill.introduced") == {rubel}
    floor_adds = [r[0] for r in rows if r[1] == "sponsor.changed" and r[2] == "floor"]
    assert len(floor_adds) == 2
    if introduced_with is not None:
        for event_id in floor_adds:
            assert introduced_with(cur, event_id) == frozenset()
    conn.commit()

    # The same payload again writes no event (section 6, idempotency).
    again = commit(conn, snap, "live", TZ)
    assert events(conn, again) == []
    assert len(stored(conn, "HCR 20")) == 4


def _utah_data_statements() -> list[str]:
    sql = MIGRATION.read_text()
    data = sql[sql.index("-- Utah's floor sponsors") :]
    return [s for s in re.split(r";\s*\n", data) if s.strip()]


def test_utah_rows_stored_as_cosponsor_become_floor_without_events(conn: Any) -> None:  # noqa: F811
    """A Utah bill stored before K-364 holds its floor sponsor as a cosponsor. The migration
    re-kinds that row in place, so the next read of the bill finds its floor sponsor already
    stored: no 'removed' cosponsor, no 'added' floor sponsor, no alert."""
    from kestrel_ingest.adapters.ut_legislature.live import ensure_ut

    ensure_ut(conn, "2026GS")
    whyte = member(conn, "Stephen", "Whyte", "ut-lower")
    balderree = member(conn, "Heidi", "Balderree", "ut-upper")
    new = utah("HB0001")
    old = new.model_copy(
        update={
            "sponsors": tuple(
                s.model_copy(update={"kind": "cosponsor"}) if s.kind == "floor" else s
                for s in new.sponsors
            )
        }
    )
    commit(conn, old, "backfill", ut.TZ)
    assert stored(conn, "HB 1") == [
        ("Whyte, Stephen L.", "primary", whyte),
        ("Balderree, Heidi", "cosponsor", balderree),
    ]
    # Another state's cosponsor is left alone.
    ensure_state(conn, "id")
    ((other,),) = q(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025', '2025', 'regular', true) returning id::text",
        ID,
    )
    ((bill,),) = q(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values (%s, %s, 'H', 1, 'H 1', 'x',"
        " 'introduced', '\\x00', now()) returning id::text",
        ID,
        other,
    )
    q(
        conn,
        "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
        " values (%s, 'Somebody', 'cosponsor', 1)",
        bill,
    )
    before = q(conn, "select count(*) from core.bill_events")[0][0]

    for statement in _utah_data_statements():
        q(conn, statement)
    assert stored(conn, "HB 1") == [
        ("Whyte, Stephen L.", "primary", whyte),
        ("Balderree, Heidi", "floor", balderree),
    ]
    assert stored(conn, "H 1") == [("Somebody", "cosponsor", None)]
    assert q(conn, "select count(*) from core.bill_events")[0][0] == before

    # The adapter's next read of the bill, now with kind 'floor', changes no sponsor.
    live = commit(conn, new, "live", ut.TZ)
    assert [e for e in events(conn, live) if e[0] == "sponsor.changed"] == []
    assert stored(conn, "HB 1")[1] == ("Balderree, Heidi", "floor", balderree)
