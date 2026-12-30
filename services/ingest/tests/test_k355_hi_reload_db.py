"""K-355: the Hawaii reload against a scratch database (decision 0426).

The bills are first stored as the adapter stored them before K-355: Senate floor votes with
counts and no casts, House floor lines as actions only. The reload then reparses the stored
pages (rule 3) with the roster, as one backfill run: floor votes get every member, nothing is
fetched, no event is written (rule 5), and a second reload changes nothing.

The pages are the recorded K-145 fixtures (tests/fixtures/hi_capitol); the roster is the 2026
member list in test_k355_hi_floor_parse. No test calls the site (rule 14).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from fast.hi_fixtures import measure_page
from fast.kit import count, run_events, run_kind
from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.adapters.hi_capitol.live import has_session
from kestrel_ingest.adapters.hi_capitol.parse import HI, SOURCE, TZ, parse_measure
from kestrel_ingest.adapters.hi_capitol.reload import reload
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw
from test_k355_hi_floor_parse import HOUSE, SENATE
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

SQUARE = "SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,0 0)))"
MEASURES = [("SB", 99), ("SB", 3262), ("HB", 472)]


def seed(db: Any) -> None:
    """Hawaii, its 2026 session and two-year term, and the 2026 members with their districts."""
    ensure_state(db, "hi")
    db.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-21', '2026-05-08')",
        (HI,),
    )
    db.commit()
    assert has_session(db, 2026)
    cur = db.cursor()
    districts: dict[tuple[str, str], Any] = {}
    for chamber, rows in (("hi-lower", HOUSE), ("hi-upper", SENATE)):
        for given, family, code, start, end in rows:
            if (chamber, code) not in districts:
                cur.execute(
                    "insert into core.districts"
                    " (chamber_id, plan_year, valid_from, code, name, geom, centroid)"
                    " values (%s, 2022, '2023-01-01', %s, %s, %s::geography,"
                    " 'SRID=4326;POINT(0.3 0.6)'::geography) returning id",
                    (chamber, code, f"District {code}", SQUARE),
                )
                districts[(chamber, code)] = cur.fetchone()[0]
            cur.execute(
                "insert into core.people (full_name, given_name, family_name, sort_name)"
                " values (%s, %s, %s, %s) returning id",
                (f"{given} {family}", given, family, f"{family}, {given}"),
            )
            person = cur.fetchone()[0]
            cur.execute(
                "insert into core.person_roles"
                " (person_id, chamber_id, district_id, party, start_date, end_date)"
                " values (%s, %s, %s, 'Democratic', %s, %s)",
                (person, chamber, districts[(chamber, code)], start, end),
            )
    db.commit()


def store_before(db: Any, raw_store: LocalRawStore) -> None:
    """The bills as the adapter stored them before K-355: pages stored raw, parsed with no
    roster, committed as a backfill."""
    run_id = start_run(db, SOURCE, HI, "backfill")
    for kind, number in MEASURES:
        url = endpoints.measure(2026, kind, number)
        part = RawPart(
            "measure",
            url,
            datetime(2026, 11, 27, tzinfo=UTC),
            200,
            "text/html",
            measure_page(f"{kind}{number}"),
        )
        ids = store_raw(
            db, raw_store, run_id, RawObject(RawRef(SOURCE, f"2026/{kind}{number}"), (part,))
        )
        snap = parse_measure(part.body, kind, number, 2026)
        commit_snapshot(
            db, snap, run_id=run_id, run_kind="backfill", raw_object_id=ids["measure"], timezone=TZ
        )
    finish_run(db, run_id, "succeeded", {}, [])


def floor_votes(db: Any) -> dict[tuple[str, str, date], tuple[Any, Any, int]]:
    """(bill, chamber, date) -> (counts, counts_match, casts) of hi-capitol's floor votes."""
    cur = db.cursor()
    cur.execute(
        "select b.identifier, v.chamber_id, v.voted_on, v.reported_counts, v.counts_match,"
        " (select count(*) from core.vote_casts c where c.vote_id = v.id)"
        " from core.votes v join core.bills b on b.id = v.bill_id"
        " where v.source_key like 'hi-capitol:%%:floor:%%' and v.removed_at is null"
    )
    out = {
        (str(b), str(ch), on): (counts, ok, int(n)) for b, ch, on, counts, ok, n in cur.fetchall()
    }
    db.commit()
    return out


def test_the_reload_gives_floor_votes_every_member_silently(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    store_before(conn, store)
    before = floor_votes(conn)
    # Before: Senate floor votes with counts and no casts, no House floor votes.
    sb99_third = before[("SB 99", "hi-upper", date(2026, 2, 24))]
    assert sb99_third == ({"aye": 24, "nay": 0, "excused": 1}, None, 0)
    assert not [k for k in before if k[1] == "hi-lower"]
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)

    result = reload(conn, store, None, year=2026)
    assert result.errors == [] and result.run_id is not None
    assert run_kind(conn, result.run_id) == "backfill"
    # Rule 5: no events, so no deliveries (every delivery comes from one event).
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert result.counts["changed"] == 3 and result.counts["to_fetch"] == 0
    # Nothing fetched, nothing stored again: the stored pages were read back (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == raws

    after = floor_votes(conn)
    # The Senate roll call that had no casts has all 25 (vote sums).
    assert after[("SB 99", "hi-upper", date(2026, 2, 24))] == (
        {"aye": 24, "nay": 0, "excused": 1},
        True,
        25,
    )
    # House floor votes now exist, one cast per member seated that day.
    assert after[("SB 99", "hi-lower", date(2026, 3, 30))] == (
        {"aye": 46, "nay": 0, "excused": 4},
        True,
        50,
    )
    assert after[("SB 3262", "hi-lower", date(2026, 4, 14))] == (
        {"aye": 47, "nay": 4, "excused": 0},
        True,
        51,
    )
    # 2025 lines naming members no longer on the roster are not guessed.
    assert ("HB 472", "hi-lower", date(2025, 3, 4)) not in after
    assert all(ok is True for _, ok, _ in after.values() if _ is not None and ok is not None)
    assert count(conn, "select count(*) from core.votes where counts_match is false") == 0
    # The casts link to the members.
    assert (
        count(
            conn,
            "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.source_key like 'hi-capitol:%%:floor:%%' and c.person_id is null",
        )
        == 0
    )

    # A second reload changes nothing.
    again = reload(conn, store, None, year=2026)
    assert again.errors == []
    assert again.counts["changed"] == 0 and again.counts["unchanged"] == 3
    assert run_events(conn, again.run_id) == []  # type: ignore[arg-type]
    assert floor_votes(conn) == after


def test_a_dry_run_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    store_before(conn, store)
    before = floor_votes(conn)
    runs = count(conn, "select count(*) from ingest.runs")
    result = reload(conn, store, None, year=2026, dry_run=True)
    assert result.run_id is None and result.counts["stored"] == 3
    # HB 472's Senate third reading, 2025-04-08, printed 25 ayes; the roster has no one for
    # District 19 before Rachele Lamosao's appointment, so it is not guessed.
    assert (result.counts["senate_filled"], result.counts["senate_unfilled"]) == (5, 1)
    assert result.counts["house_filled"] > 0
    assert result.counts["house_unfilled"] > 0  # the 2025 lines naming Ward
    assert floor_votes(conn) == before
    assert count(conn, "select count(*) from ingest.runs") == runs
