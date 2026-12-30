"""K-756: the loader stores each link's ancestor cites with the links (decision 0720).

A structural part whose sections share no text prefix with its own cite made the law page walk
every node under it. The rebuild now fills core.statute_bill_links.ancestors from
core.statute_nodes in one set-based statement per jurisdiction, and a second rebuild with no
change writes nothing (rule 4). Uses K-168's RCW fixtures and local database.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.__main__ import WA
from test_k168_rcw import _amend, _bill, conn, rows, run_rcw  # noqa: F401 - conn is a fixture


def _tree(c: Any) -> dict[str, str | None]:
    return {
        r[0]: r[1]
        for r in rows(
            c,
            "select cite, parent_cite from core.statute_nodes where jurisdiction_id = %s",
            WA,
        )
    }


def _chain(tree: dict[str, str | None], cite: str) -> list[str]:
    """The node's ancestors from its parent up to its root, or [] for an unstored cite."""
    out: list[str] = []
    seen = {cite}
    parent = tree.get(cite)
    while parent is not None and parent not in seen:
        seen.add(parent)
        out.append(parent)
        parent = tree.get(parent)
    return out


def test_each_link_stores_its_nodes_ancestor_chain(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    bill, version = _bill(conn, "2025-2026", 9169)
    _amend(conn, version, 1, "RCW 49.46.020")
    _amend(conn, version, 2, "RCW 49.99.999")
    store.refresh_links(conn, WA)
    # A link to a root has no ancestor; add it by hand, since an amending section names a section.
    cur = conn.cursor()
    cur.execute(
        "insert into core.statute_bill_links"
        " (jurisdiction_id, cite, kind, bill_id, version_id, section_id)"
        " values (%s, 'RCW 49', 'adds', %s, %s,"
        "         (select id from core.bill_version_sections"
        "           where version_id = %s order by ordinal limit 1))",
        (WA, bill, version, version),
    )
    store.refresh_link_ancestors(conn, WA)

    tree = _tree(conn)
    got = {
        r[0]: list(r[1])
        for r in rows(
            conn,
            "select cite, ancestors from core.statute_bill_links where jurisdiction_id = %s",
            WA,
        )
    }
    # Parent first up to the root; a root has none, and an unstored cite has no node to name one.
    assert got["RCW 49.46.020"] == ["RCW 49.46", "RCW 49"]
    assert got["RCW 49"] == []
    assert got["RCW 49.99.999"] == []
    # Every link, not just these three, carries exactly its node's chain.
    for cite, ancestors in got.items():
        assert ancestors == _chain(tree, cite)


def test_a_rebuild_with_no_change_writes_no_row(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    _, version = _bill(conn, "2025-2026", 9169)
    _amend(conn, version, 1, "RCW 49.46.010")
    _amend(conn, version, 2, "RCW 49.46.020")
    first = store.refresh_links(conn, WA)
    assert first["links_added"] >= 2
    again = store.refresh_links(conn, WA)
    assert again == {"links_added": 0, "links_deleted": 0}
    assert store.refresh_link_ancestors(conn, WA) == {"link_ancestors_changed": 0}


def _all_node_ancestors(c: Any) -> list[tuple[Any, ...]]:
    """The original all-node walk, reading the arrays it would write for each link."""
    return rows(
        c,
        "with recursive chain as ("
        "  select n.cite, p.parent_cite as next, array[p.cite] as ancestors"
        "    from core.statute_nodes n"
        "    join core.statute_nodes p"
        "      on p.jurisdiction_id = n.jurisdiction_id and p.cite = n.parent_cite"
        "   where n.jurisdiction_id = %s and n.removed_at is null and p.removed_at is null"
        "  union all"
        "  select c.cite, p.parent_cite, c.ancestors || p.cite"
        "    from chain c"
        "    join core.statute_nodes p"
        "      on p.jurisdiction_id = %s and p.cite = c.next"
        "   where c.next is not null and p.removed_at is null"
        "     and not (p.cite = any(c.ancestors))"
        "), chains as ("
        "  select distinct on (cite) cite, ancestors"
        "    from chain order by cite, cardinality(ancestors) desc"
        "), wanted as ("
        "  select l.id, coalesce(c.ancestors, '{}'::text[]) as ancestors"
        "    from core.statute_bill_links l"
        "    left join chains c on c.cite = l.cite"
        "   where l.jurisdiction_id = %s"
        ") select id, ancestors from wanted order by id",
        WA,
        WA,
        WA,
    )


def test_linked_walk_matches_all_nodes(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    run_rcw(conn, tmp_path)
    _, version = _bill(conn, "2025-2026", 9169)
    _amend(conn, version, 1, "RCW 49.46.020")
    _amend(conn, version, 2, "RCW 49.99.999")
    # Leave sibling 49.46.010 unlinked. The second cite has no node.
    store.refresh_links(conn, WA)
    cur = conn.cursor()
    cur.execute(
        "update core.statute_bill_links set ancestors = array['stale'] where jurisdiction_id = %s",
        (WA,),
    )
    for removed in (False, True):
        if removed:
            cur.execute(
                "update core.statute_nodes set removed_at = now()"
                " where jurisdiction_id = %s and cite = 'RCW 49.46'",
                (WA,),
            )
        expected = _all_node_ancestors(conn)
        assert store.refresh_link_ancestors(conn, WA)["link_ancestors_changed"] > 0
        assert (
            rows(
                conn,
                "select id, ancestors from core.statute_bill_links"
                " where jurisdiction_id = %s order by id",
                WA,
            )
            == expected
        )
        assert store.refresh_link_ancestors(conn, WA) == {"link_ancestors_changed": 0}
