"""K-709: the loader stores each statute node's number of live children (decision 0690).

The law pages read core.statute_nodes.child_count instead of counting every node's children on
each page open (rule 25). The finish step sets it for the whole code in one statement, in the
load's own transaction, counting only children that are not removed; `child-counts` fills codes
already loaded, one jurisdiction and one commit at a time.

The database tests run as kestrel_normalizer inside a transaction that is rolled back. The query
plan test uses its own copy of the database, because it must choose the statistics (K-1036).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import parallel, store
from kestrel_ingest.statutes.__main__ import _finish_state
from kestrel_ingest.statutes.states import StateNode, wv
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixture)

WV = "ocd-jurisdiction/country:us/state:wv/government"
CHAPTER = "W. Va. Code § 1"
ARTICLE = "W. Va. Code § 1-1"
EMPTY = "W. Va. Code § 1-2"
SECTIONS = [f"W. Va. Code § 1-1-{n}" for n in range(1, 7)]


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    # `_finish_state` and the command commit. Commits are counted, not made, so the test's rows
    # roll back at the end and leave no West Virginia code behind for later tests.
    c.commits = 0  # type: ignore[attr-defined]

    def commit() -> None:
        c.commits += 1  # type: ignore[attr-defined]

    c.commit = commit  # type: ignore[method-assign]
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def _node(level: str, cite: str, parent: str | None, depth: int) -> StateNode:
    tail = cite.rsplit(" ", 1)[-1]
    return StateNode(
        level=level,
        cite=cite,
        parent_cite=parent,
        sort_key=tail,
        heading=None,
        official_url=f"https://code.wvlegislature.gov/{tail}/",
        depth=depth,
    )


NODES = [
    _node("chapter", CHAPTER, None, 0),
    _node("article", ARTICLE, CHAPTER, 1),
    _node("article", EMPTY, CHAPTER, 1),
    *(_node("section", cite, ARTICLE, 2) for cite in SECTIONS),
]


def _start(conn: Any) -> parallel.CodeLoad:
    """An empty West Virginia slice, then one chapter, two articles, and six sections stored."""
    ensure_state(conn, "wv")
    cur = conn.cursor()
    for table in (
        "core.statute_codes",
        "core.statute_references",
        "core.statute_activity",
        "core.statute_code_bills",
        "core.statute_bill_links",
        "core.statutes",
        "core.statute_nodes",
    ):
        column = "abbr" if table == "core.statute_codes" else "jurisdiction_id"
        value = "wv" if table == "core.statute_codes" else WV
        cur.execute(f"delete from {table} where {column} = %s", (value,))
    run = Run(conn, wv.CODE.source, "live", WV, commit_every=None)
    counts = store.upsert_nodes_batch(
        conn, WV, [(n, n.heading, n.official_url, "stamp", n.depth) for n in NODES], run.id
    )
    assert counts["added"] == len(NODES)
    run.counts["nodes_added"] = counts["added"]
    load = parallel.CodeLoad(code=wv.CODE, conn=conn, run=run, stamps={})
    load.seen.update(n.cite for n in NODES)
    load.complete = True
    return load


def _counts(conn: Any) -> dict[str, int]:
    cur = conn.cursor()
    cur.execute(
        "select cite, child_count from core.statute_nodes where jurisdiction_id = %s", (WV,)
    )
    return {r[0]: r[1] for r in cur.fetchall()}


def _live_counts(conn: Any) -> dict[str, int]:
    """The count the web used to make on every page open, for comparison."""
    cur = conn.cursor()
    cur.execute(
        "select n.cite, (select count(*) from core.statute_nodes c"
        "  where c.jurisdiction_id = n.jurisdiction_id and c.parent_cite = n.cite"
        "    and c.removed_at is null)::int"
        "  from core.statute_nodes n where n.jurisdiction_id = %s",
        (WV,),
    )
    return {r[0]: r[1] for r in cur.fetchall()}


def test_a_finished_load_stores_each_nodes_child_count(conn: Any) -> None:
    load = _start(conn)
    assert set(_counts(conn).values()) == {0}  # nothing counted before the finish
    _finish_state(load)
    counts = _counts(conn)
    assert counts[CHAPTER] == 2
    assert counts[ARTICLE] == 6
    assert counts[EMPTY] == 0
    assert all(counts[cite] == 0 for cite in SECTIONS)
    assert counts == _live_counts(conn)


def test_a_removed_child_is_no_longer_counted(conn: Any) -> None:
    load = _start(conn)
    _finish_state(load)
    # The next complete load no longer lists the last section: it is marked removed, and its
    # article's count drops in the same finish.
    load.seen.discard(SECTIONS[-1])
    load.run.counts["nodes_added"] = 0
    _finish_state(load)
    counts = _counts(conn)
    assert counts[ARTICLE] == 5
    assert counts[CHAPTER] == 2
    assert counts == _live_counts(conn)


def test_a_relisted_child_is_counted_again(conn: Any) -> None:
    load = _start(conn)
    load.seen.discard(SECTIONS[-1])
    _finish_state(load)
    assert _counts(conn)[ARTICLE] == 5
    # The source lists the section again: the upsert clears removed_at, and the finish counts it.
    store.upsert_nodes_batch(
        conn, WV, [(NODES[-1], None, NODES[-1].official_url, "stamp", 2)], load.run.id
    )
    load.seen.add(SECTIONS[-1])
    _finish_state(load)
    assert _counts(conn)[ARTICLE] == 6


def test_the_count_is_one_set_based_statement(conn: Any) -> None:
    _start(conn)
    statements: list[str] = []
    real = conn.cursor

    class Counting:
        def __init__(self) -> None:
            self.cur = real()

        def execute(self, sql: str, params: Any = None) -> Any:
            statements.append(sql)
            return self.cur.execute(sql, params)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.cur, name)

    conn.cursor = Counting
    try:
        changed = store.refresh_child_counts(conn, WV)
    finally:
        conn.cursor = real
    assert len(statements) == 1
    assert statements[0].lstrip().lower().startswith("with")
    assert changed == 2  # the chapter and the article; every other node stays 0
    # A second pass with nothing changed writes nothing.
    assert store.refresh_child_counts(conn, WV) == 0


def test_the_fill_command_counts_codes_already_loaded(conn: Any, monkeypatch: Any) -> None:
    """Codes loaded before K-709 have every count at 0 until `child-counts` runs."""
    import kestrel_ingest.backfill.db as db
    from kestrel_ingest.statutes import __main__ as cli

    _start(conn)  # nodes stored, no finish: every count is still 0
    assert set(_counts(conn).values()) == {0}

    class _Kept:
        """The test's connection, kept open (and its writes uncommitted) after the command."""

        def __getattr__(self, name: str) -> Any:
            return getattr(conn, name)

        def close(self) -> None:
            pass

    monkeypatch.setattr(db, "connect", lambda *a, **k: _Kept())
    before = conn.commits
    assert cli.main(["child-counts", "--only", "wv"]) == 0
    assert _counts(conn) == _live_counts(conn)
    assert _counts(conn)[ARTICLE] == 6
    assert conn.commits == before + 1  # one commit for the one jurisdiction


def test_the_fill_command_refuses_an_unknown_code(conn: Any, monkeypatch: Any) -> None:
    import kestrel_ingest.backfill.db as db
    from kestrel_ingest.statutes import __main__ as cli

    monkeypatch.setattr(db, "connect", lambda *a, **k: conn)
    assert cli.main(["child-counts", "--only", "zz"]) == 2


def _connect(database: str, user: str) -> Any:
    host = os.environ.get("KESTREL_DB_HOST", "localhost")
    return pg8000.dbapi.connect(host=host, database=database, user=user, password=user)


@pytest.fixture
def stale(scratch_db: str) -> Iterator[Any]:  # noqa: F811
    """The normalizer on a database whose statistics are those of Illinois's first load: another
    code is large, and this one was analyzed when it had one node. The statistics are taken here,
    so other test files' rows and autovacuum cannot change the plan (K-1036). On a table with no
    other code analyzed, the planner reads another index that leads with the jurisdiction and
    filters on the parent, which reads the whole code once per node."""
    admin = _connect(scratch_db, "kestrel")
    admin.autocommit = True
    normalizer = _connect(scratch_db, "kestrel_normalizer")
    try:
        ensure_state(normalizer, "or")
        ensure_state(normalizer, "wv")
        normalizer.commit()
        cur = admin.cursor()
        cur.execute("alter table core.statute_nodes set (autovacuum_enabled = false)")
        cur.execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
            " source_url, official_url)"
            " select %s, 'F ' || g, 'section', 'FP ' || (g %% 200), 'F ' || g,"
            " 'https://x.test', 'https://x.test' from generate_series(1, 20000) g",
            ("ocd-jurisdiction/country:us/state:or/government",),
        )
        cur.execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, source_url,"
            " official_url) values (%s, %s, 'chapter', '1', 'https://x.test', 'https://x.test')",
            (WV, CHAPTER),
        )
        cur.execute("analyze core.statute_nodes")
        yield normalizer
    finally:
        normalizer.close()
        admin.close()


def test_the_count_stays_linear_when_the_planner_thinks_the_code_is_empty(stale: Any) -> None:
    """K-721: Illinois's first load ran its count with statistics from before the load, which put
    the code at one node. The planner then re-ran the per-parent aggregate for every node: 36,718
    nodes, about 1.3 billion row reads, past the 15-minute finish timeout twice. The count is
    written as one indexed child count per node (a SubPlan), so its
    work is linear in the code's size under those statistics: no aggregate to repeat."""
    _start(stale)
    statements: list[str] = []
    real = stale.cursor

    class Capturing:
        def __init__(self) -> None:
            self.cur = real()

        def execute(self, sql: str, params: Any = None) -> Any:
            statements.append(sql)
            return self.cur.execute(sql, params)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.cur, name)

    stale.cursor = Capturing
    try:
        store.refresh_child_counts(stale, WV)
    finally:
        stale.cursor = real
    cur = stale.cursor()
    cur.execute(f"explain (costs off) {statements[0].replace('%s', repr(WV))}")
    plan = "\n".join(r[0] for r in cur.fetchall())
    assert "SubPlan" in plan, plan
    # The subplans start at the first line that is a SubPlan node, not at the join filter's
    # "(SubPlan 2)" reference; the outer scan of the table above them is not part of the count.
    lines = plan.splitlines()
    first = next(i for i, line in enumerate(lines) if line.strip().startswith("SubPlan"))
    subplans = lines[first:]
    # Each node's count looks its children up by parent (statute_nodes_children): the parent is in
    # the index condition. A scan that finds only the jurisdiction by index and filters on the
    # parent reads the whole code once per node.
    counts = sum(line.strip().startswith("SubPlan") for line in subplans)
    conditions = [line for line in subplans if "Index Cond:" in line]
    assert len(conditions) == counts, plan
    assert all("parent_cite = m.cite" in line for line in conditions), plan
    assert "Seq Scan" not in "\n".join(subplans), plan
    assert "GroupAggregate" not in plan and "HashAggregate" not in plan, plan
