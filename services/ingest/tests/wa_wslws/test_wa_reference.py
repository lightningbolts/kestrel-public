"""The dated Washington regular sessions in pipeline/reference.py (decision 0023)."""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest.adapters.wa_wslws.live import in_session
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.reference import ensure_wa


def test_2027_regular_session_is_dated_and_counts_as_in_session(conn: Any) -> None:
    ensure_wa(conn, "2027-2028")
    cur = conn.cursor()
    cur.execute(
        "select s.kind, s.bill_numbering, s.start_date, s.end_date, p.identifier"
        " from core.sessions s join core.sessions p on p.id = s.parent_id"
        " where s.jurisdiction_id = %s and s.identifier = '2027'",
        (WA,),
    )
    assert [list(r) for r in cur.fetchall()] == [
        ["regular", False, date(2027, 1, 11), date(2027, 4, 25), "2027-2028"]
    ]
    assert in_session(conn, date(2027, 1, 11))
    assert in_session(conn, date(2027, 4, 25))
    assert not in_session(conn, date(2027, 1, 10))
    assert not in_session(conn, date(2027, 4, 26))


def test_ensure_wa_is_idempotent_and_leaves_other_bienniums_undated(conn: Any) -> None:
    ensure_wa(conn, "2027-2028")
    ensure_wa(conn, "2027-2028")
    ensure_wa(conn, "2025-2026")
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s order by identifier", (WA,)
    )
    assert [r[0] for r in cur.fetchall()] == ["2025-2026", "2027", "2027-2028"]
    assert not in_session(conn, date(2026, 2, 11))


def test_civic_links_are_https_and_follow_the_code(conn: Any) -> None:
    from kestrel_ingest.pipeline.reference import WA_CIVIC_LINKS

    ensure_wa(conn, "2027-2028")
    cur = conn.cursor()
    cur.execute("update core.civic_links set label = 'stale' where kind = 'testimony_signup'")
    conn.commit()
    ensure_wa(conn, "2027-2028")
    cur.execute(
        "select kind, url_pattern, label from core.civic_links where jurisdiction_id = %s"
        " order by kind",
        (WA,),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    assert rows == sorted(WA_CIVIC_LINKS)
    assert all(url.startswith("https://") for _, url, _ in rows)
    # The civic page fills these with no values, so only the comment form may hold a placeholder.
    assert [k for k, url, _ in rows if "{" in url] == ["comment_form"]
