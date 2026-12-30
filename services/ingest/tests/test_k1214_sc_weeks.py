"""K-1214: South Carolina's week numbers do not always count from this week (decision 0982).

`monday/` holds the pages of `archiveweek` -2 to 2 as the site served them on Monday, 2026-12-28:
the count was one week ahead. Checked here: a Monday run reads all four weeks without an error; a
hearing of the current week that changes on a Monday is seen that day, and one that leaves the
schedule is cancelled; a week read from only one chamber cancels nothing; an ordinary day asks for
the same pages as before; a heading more than a week off is still an error; and the backfill, which
keeps its place by the number, waits.
"""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.sc_statehouse import hearings
from kestrel_ingest.adapters.sc_statehouse.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.sc_statehouse.parse import SC
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from test_k512_sc_hearings import FIXTURES, agenda, hearing, page, run, seed, without
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

_USED = (_conn, _scratch_db, _store)
MONDAY = datetime(2026, 12, 28, 16, 44, tzinfo=UTC)
JOINT = "126j16697"  # the joint meeting of Monday, December 14, 1 PM
KEY = f"{PREFIX}2026-12-14:{JOINT}"
MORNING = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)  # 9 AM that Monday
HEADING = "Week of December 14, 2026"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


@pytest.fixture
def scratch_db(request: pytest.FixtureRequest) -> str:
    return request.getfixturevalue("_scratch_db")  # type: ignore[no-any-return]


def monday_page(seq: int, chamber: str) -> bytes:
    return gzip.decompress((FIXTURES / "monday" / f"week-{seq}-{chamber}.html.gz").read_bytes())


def site(bodies: dict[tuple[str, int], bytes]) -> ReplayHttp:
    out = {hearings.page_url(c, n): Recorded(b, "text/html") for (c, n), b in bodies.items()}
    out[hearings.agenda_url(JOINT)] = Recorded(agenda(JOINT), "application/pdf")
    return ReplayHttp(out)


def december(ahead: int, this_week: dict[str, bytes] | None = None) -> dict[tuple[str, int], bytes]:
    """The site in the week of December 14, counting `ahead` weeks ahead: the recorded page of that
    week, and the same page without its hearing under the headings of the other weeks."""
    out: dict[tuple[str, int], bytes] = {}
    for chamber in ("H", "S"):
        real = page("-2", chamber)
        for seq in range(-2, 3):
            week = date(2026, 12, 14) + timedelta(weeks=ahead - seq)
            if week == date(2026, 12, 14):
                out[chamber, seq] = (this_week or {}).get(chamber, real)
            else:
                heading = f"Week of {week:%B} {week.day}, {week.year}".encode()
                out[chamber, seq] = without(real, JOINT).replace(HEADING.encode(), heading)
    return out


def moved(body: bytes) -> bytes:
    assert body.count(b"Blatt Room 433") >= 1
    return body.replace(b"Blatt Room 433", b"Blatt Room 110")


def place(db: Any) -> str:
    cur = db.cursor()
    cur.execute("select location from core.hearings where source_key = %s", (KEY,))
    found = str(cur.fetchone()[0])
    db.commit()
    return found


def test_a_monday_run_reads_all_four_weeks(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    bodies = {(c, n): monday_page(n, c) for c in ("H", "S") for n in range(-2, 3)}
    result = run(db, raw, site(bodies), MONDAY)
    assert result.status == "succeeded", result.errors
    weeks = set(load_cursor(db, HEARINGS_SOURCE, SC).value["weeks"])
    want = ("2026-12-21", "2026-12-28", "2027-01-04", "2027-01-11")
    # The site gave its last posted week, January 11, for both -1 and -2.
    assert weeks == {f"{c}/{w}" for c in ("H", "S") for w in (*want, "2027-01-11/again")}
    stored = count(db, "select count(*) from ingest.raw_objects")
    again = run(db, raw, site(bodies), MONDAY + timedelta(minutes=5))
    assert again.status == "succeeded", again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored


def test_this_weeks_hearing_is_followed_on_a_monday(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    first = run(db, raw, site(december(1)), MORNING)
    assert first.status == "succeeded", first.errors
    assert hearing(db, KEY)[0] == "scheduled" and place(db) == "Blatt Room 433"
    changed = {c: moved(page("-2", c)) for c in ("H", "S")}
    run(db, raw, site(december(1, changed)), MORNING + timedelta(minutes=5))
    assert place(db) == "Blatt Room 110"
    # Gone from one chamber's page only: still listed, so not cancelled.
    half = {**changed, "H": without(changed["H"], JOINT)}
    run(db, raw, site(december(1, half)), MORNING + timedelta(minutes=10))
    assert hearing(db, KEY)[0] == "scheduled"
    gone = {c: without(b, JOINT) for c, b in changed.items()}
    run(db, raw, site(december(1, gone)), MORNING + timedelta(minutes=15))
    assert hearing(db, KEY)[0] == "cancelled"
    assert count(db, "select count(*) from core.hearings") == 1


def test_a_week_one_chamber_did_not_give_cancels_nothing(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, site(december(1)), MORNING)
    gone = december(1, {c: without(page("-2", c), JOINT) for c in ("H", "S")})
    gone["S", 1] = gone["S", 2]  # the Senate count moved back in the run: no page of this week
    result = run(db, raw, site(gone), MORNING + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(db, KEY)[0] == "scheduled"


def test_an_ordinary_day_asks_for_the_same_pages(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    http = site(december(0))
    result = run(db, raw, http, MORNING + timedelta(days=1))
    assert result.status == "succeeded", result.errors
    assert result.counts["requests"] == 9  # four weeks of two chambers, and one agenda
    assert run(db, raw, site(december(1)), MORNING).counts["requests"] == 11


def test_a_heading_far_from_the_week_asked_for_is_an_error(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, site(december(1)), MORNING)
    result = run(db, raw, site(december(3)), MORNING + timedelta(minutes=5))
    assert result.status == "partial"
    assert all("asked for the week of" in e["error"] for e in result.errors)
    assert hearing(db, KEY)[0] == "scheduled"


def test_the_backfill_waits_while_the_count_is_ahead(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(db, HEARINGS_SOURCE, SC, Cursor({"next_week": 1}))
    result = run(db, raw, site(december(1)), MORNING, kind="backfill")
    assert result.status == "partial"
    assert load_cursor(db, HEARINGS_SOURCE, SC).value["next_week"] == 1
    assert count(db, "select count(*) from core.hearings") == 0
