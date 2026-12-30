"""K-780: the loader stores a large structural part's bills with the links (decision 0736).

A part's page counted every link under it on each request (`/law/ca/CA-+Cal._Gov._Code`, 108,696
links, 1.24 s). The rebuild now writes core.statute_part_bills for every part whose ancestors
name at least `min_links` links: each bill with a link under the part by its stored ancestors or by
the part cite's text prefix, the same links the page reads. A second rebuild with no change writes
nothing (rule 4). Uses K-168's RCW fixtures and local database.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.__main__ import WA
from test_k168_rcw import _amend, _bill, conn, rows, run_rcw  # noqa: F401 - conn is a fixture


def _stored(c: Any) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for cite, bill_id in rows(
        c,
        "select cite, bill_id from core.statute_part_bills where jurisdiction_id = %s",
        WA,
    ):
        out.setdefault(cite, set()).add(str(bill_id))
    return out


def _only_root(c: Any) -> str | None:
    roots = rows(
        c,
        "select cite from core.statute_nodes"
        " where jurisdiction_id = %s and parent_cite is null and removed_at is null",
        WA,
    )
    return roots[0][0] if len(roots) == 1 else None


def test_a_part_stores_the_bills_under_it(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    first, first_version = _bill(conn, "2025-2026", 9169)
    second, second_version = _bill(conn, "2025-2026", 9170)
    _amend(conn, first_version, 1, "RCW 49.46.020")
    _amend(conn, first_version, 2, "RCW 49.46.010")
    # An unstored cite: no node names its ancestors; only the title's text prefix
    # "RCW 49." finds it.
    _amend(conn, second_version, 1, "RCW 49.99.999")
    store.refresh_links(conn, WA)
    # The links rebuild's own threshold stores none of these small parts.
    assert _stored(conn) == {}

    got = store.refresh_part_bills(conn, WA, min_links=1)
    stored = _stored(conn)
    # The chapter: both sections' links name it among their ancestors; one bill, one row.
    assert stored["RCW 49.46"] == {first}
    # The title holds the chapter's bill and, by its text prefix, the unstored cite's. A code's only
    # root reads the whole code's list (decision 0721) and is not stored.
    if _only_root(conn) == "RCW 49":
        assert "RCW 49" not in stored
    else:
        assert stored["RCW 49"] == {first, second}
    # Sections are never stored: no link names a section as its ancestor.
    assert "RCW 49.46.020" not in stored
    assert got["part_bills_added"] == sum(len(v) for v in stored.values())
    assert got["part_bills_deleted"] == 0


def test_a_part_under_the_threshold_is_not_stored(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    _, version = _bill(conn, "2025-2026", 9169)
    _amend(conn, version, 1, "RCW 49.46.020")
    _amend(conn, version, 2, "RCW 49.46.010")
    store.refresh_links(conn, WA)
    # Two links name the chapter: at a threshold of three it reads its links live.
    store.refresh_part_bills(conn, WA, min_links=3)
    assert "RCW 49.46" not in _stored(conn)
    store.refresh_part_bills(conn, WA, min_links=2)
    assert "RCW 49.46" in _stored(conn)
    # The threshold raised again: the part's rows go, and the page reads its links live again.
    got = store.refresh_part_bills(conn, WA, min_links=3)
    assert "RCW 49.46" not in _stored(conn)
    assert got["part_bills_deleted"] >= 1


def test_a_rebuild_with_no_change_writes_no_row(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    _, version = _bill(conn, "2025-2026", 9169)
    _amend(conn, version, 1, "RCW 49.46.010")
    _amend(conn, version, 2, "RCW 49.46.020")
    store.refresh_links(conn, WA)
    first = store.refresh_part_bills(conn, WA, min_links=1)
    assert first["part_bills_added"] >= 1
    assert store.refresh_part_bills(conn, WA, min_links=1) == {
        "part_bills_added": 0,
        "part_bills_deleted": 0,
    }
    # The links rebuild, which ends with the default threshold, also leaves nothing to write.
    again = store.refresh_links(conn, WA)
    assert again == {"links_added": 0, "links_deleted": 0}


def test_a_bill_whose_link_goes_leaves_the_part(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    first, first_version = _bill(conn, "2025-2026", 9169)
    second, second_version = _bill(conn, "2025-2026", 9170)
    _amend(conn, first_version, 1, "RCW 49.46.020")
    _amend(conn, second_version, 1, "RCW 49.46.010")
    store.refresh_links(conn, WA)
    store.refresh_part_bills(conn, WA, min_links=1)
    assert _stored(conn)["RCW 49.46"] == {first, second}

    conn.cursor().execute(
        "update core.bill_versions set removed_at = now() where id = %s", (second_version,)
    )
    # The links rebuild ends with the default threshold, under which this two-link chapter is not
    # stored, so it clears the chapter's rows; the call at a threshold of one then stores only the
    # bill whose link remains.
    store.refresh_links(conn, WA)
    assert "RCW 49.46" not in _stored(conn)
    got = store.refresh_part_bills(conn, WA, min_links=1)
    assert _stored(conn)["RCW 49.46"] == {first}
    assert got == {"part_bills_added": 1, "part_bills_deleted": 0}
