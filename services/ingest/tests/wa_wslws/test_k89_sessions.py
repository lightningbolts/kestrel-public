"""K-89: Washington session dates (finding D-02, decision 0107).

The Legislature's "History of session dates" table, recorded once, gives each biennium's start
and end and its dated child sessions; a biennium already stored gets them; a biennium with
dated sessions is in session only through them; the Open States path fills empty dates from
the dump.
"""

from __future__ import annotations

import gzip
from datetime import date
from typing import Any

from kestrel_ingest.adapters.wa_wslws.live import in_session
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient
from kestrel_ingest.adapters.wa_wslws.sessions import (
    bienniums,
    parse_session_dates,
    run_session_dates,
)
from kestrel_ingest.identity import WA
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.live import fill_session_dates
from kestrel_ingest.openstates.numbering import NumberingSession, OsSession
from kestrel_ingest.openstates.source import Group
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa

from .conftest import FIXTURES

PDF = FIXTURES / "sessions" / "history-of-session-dates.pdf.gz"


def _rows(conn: Any, sql: str, args: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


# --- Session dates ----------------------------------------------------------------------------


def test_biennium_dates_parse_from_the_recorded_table() -> None:
    table = bienniums(parse_session_dates(gzip.decompress(PDF.read_bytes())))
    got = {k: (table[k].start, table[k].end) for k in ("2019-2020", "2021-2022", "2023-2024")}
    assert got == {
        "2019-2020": (date(2019, 1, 14), date(2020, 3, 12)),
        "2021-2022": (date(2021, 1, 11), date(2022, 3, 13)),
        "2023-2024": (date(2023, 1, 9), date(2024, 3, 7)),
    }
    current = table["2025-2026"]
    assert (current.start, current.end) == (date(2025, 1, 13), date(2026, 3, 12))
    assert [(s.identifier, s.convened, s.adjourned) for s in current.sessions] == [
        ("2025", date(2025, 1, 13), date(2025, 4, 27)),
        ("2026", date(2026, 1, 12), date(2026, 3, 12)),
    ]
    special = [s for s in table["2023-2024"].sessions if s.kind == "special"]
    assert [(s.identifier, s.name, s.convened) for s in special] == [
        ("2023-1st-special", "2023 1st Special Session", date(2023, 5, 16))
    ]
    # The next biennium's dates are planned, marked "not yet official" in the table.
    assert table["2027-2028"].start == date(2027, 1, 11)
    assert not any(s.official for s in table["2027-2028"].sessions)
    assert all(s.official for s in current.sessions)


def _biennium(conn: Any, identifier: str) -> None:
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true)",
        (WA, identifier, f"{identifier} Biennium"),
    )
    conn.commit()


def test_stored_bienniums_get_their_dates(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")  # the fast adapter's undated row
    for ident in ("2019-2020", "2021-2022", "2023-2024"):  # Open States rows with no dates
        _biennium(conn, ident)
    counts = run_session_dates(conn, FixtureClient(FIXTURES), store, "2025-26")
    assert counts["bienniums"] == 4
    assert counts["bienniums_dated"] == 4
    dates = _rows(
        conn,
        "select identifier, start_date, end_date from core.sessions where jurisdiction_id = %s"
        " and parent_id is null order by identifier",
        (WA,),
    )
    assert dates == [
        ("2019-2020", date(2019, 1, 14), date(2020, 3, 12)),
        ("2021-2022", date(2021, 1, 11), date(2022, 3, 13)),
        ("2023-2024", date(2023, 1, 9), date(2024, 3, 7)),
        ("2025-2026", date(2025, 1, 13), date(2026, 3, 12)),
    ]  # no row is made for a biennium that is not stored
    children = _rows(
        conn,
        "select c.identifier, c.kind, c.start_date, c.end_date, c.bill_numbering"
        " from core.sessions c join core.sessions p on p.id = c.parent_id"
        " where p.identifier = '2023-2024' order by c.start_date",
    )
    assert children == [
        ("2023", "regular", date(2023, 1, 9), date(2023, 4, 23), False),
        ("2023-1st-special", "special", date(2023, 5, 16), date(2023, 5, 16), False),
        ("2024", "regular", date(2024, 1, 8), date(2024, 3, 7), False),
    ]
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]
    # The raw PDF is stored first (rule 3), and the run is logged.
    assert _rows(
        conn,
        "select count(*) from ingest.raw_objects where url like '%%history-of-session-dates%%'",
    ) == [(1,)]

    again = run_session_dates(conn, FixtureClient(FIXTURES), store, "2025-26")
    assert again == {"bienniums": 4, "bienniums_dated": 0, "sessions_dated": 0}


def test_a_biennium_with_dated_sessions_is_in_session_only_through_them(
    conn: Any, store: LocalRawStore
) -> None:
    ensure_wa(conn, "2025-2026")
    run_session_dates(conn, FixtureClient(FIXTURES), store, "2025-26")
    assert in_session(conn, date(2026, 2, 1))
    assert in_session(conn, date(2025, 4, 27))
    assert not in_session(conn, date(2025, 9, 1))  # the interim, inside the biennium's dates
    assert not in_session(conn, date(2026, 11, 25))


def test_open_states_fills_empty_session_dates(conn: Any) -> None:
    ensure_wa(conn, "2025-2026")  # undated, made by the fast adapter before Open States ran
    group = Group(
        NumberingSession("2025-2026", "2025-2026 Biennium", "biennium"),
        [
            (
                "os-1",
                OsSession(
                    "2025-2026", "2025-2026 Regular Session", "primary", "2025-01-13", "2026-03-12"
                ),
            ),
        ],
    )
    j = JURISDICTIONS["wa"]
    assert fill_session_dates(conn, j, group) == 1
    conn.commit()
    assert _rows(
        conn, "select start_date, end_date from core.sessions where identifier = '2025-2026'"
    ) == [(date(2025, 1, 13), date(2026, 3, 12))]
    # A date already stored is kept: the dump only fills empty ones.
    later = Group(
        group.numbering,
        [("os-1", OsSession("2025-2026", "x", "primary", "2025-01-01", "2026-12-31"))],
    )
    assert fill_session_dates(conn, j, later) == 0
    conn.commit()
    assert _rows(
        conn, "select start_date, end_date from core.sessions where identifier = '2025-2026'"
    ) == [(date(2025, 1, 13), date(2026, 3, 12))]
