"""K-694: a code's bills are stored once per bill for its page, and follow the links.

The page for a large code (Minnesota, 362,000 links) counted its bills from every link at request
time and passed the 2 s statement timeout. `refresh_activity` now also rebuilds
core.statute_code_bills from the links. Uses K-168's RCW fixtures and local database.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.__main__ import WA
from test_k168_rcw import _amend, _bill, conn, rows, run_rcw  # noqa: F401 - conn is a fixture


def test_each_linked_bill_is_one_row_and_unlinked_bills_leave(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    first_bill, first_version = _bill(conn, "2025-2026", 9169)
    second_bill, second_version = _bill(conn, "2025-2026", 9170)
    _amend(conn, first_version, 1, "RCW 49.46.020")
    _amend(conn, first_version, 2, "RCW 49.46.010")
    _amend(conn, second_version, 1, "RCW 49.46.010")
    store.refresh_links(conn, WA)
    counts = store.refresh_activity(conn, WA)
    assert counts["code_bills_added"] == 2
    stored = {
        str(r[0])
        for r in rows(
            conn, "select bill_id from core.statute_code_bills where jurisdiction_id = %s", WA
        )
    }
    assert stored == {str(first_bill), str(second_bill)}
    again = store.refresh_activity(conn, WA)
    assert (again["code_bills_added"], again["code_bills_deleted"]) == (0, 0)

    conn.cursor().execute(
        "delete from core.bill_version_sections where version_id = %s", (second_version,)
    )
    store.refresh_links(conn, WA)
    gone = store.refresh_activity(conn, WA)
    assert gone["code_bills_deleted"] == 1
    assert rows(
        conn, "select count(*) from core.statute_code_bills where jurisdiction_id = %s", WA
    ) == [(1,)]
