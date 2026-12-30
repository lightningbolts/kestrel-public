"""K-652: the loader writes and updates one core.statute_codes row when a state's load finishes.

The parser test replays the recorded West Virginia files (fixtures/k651_wv); no test calls the
source. The database tests run as kestrel_normalizer inside a transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import parallel, store
from kestrel_ingest.statutes.__main__ import _finish_state
from kestrel_ingest.statutes.states import FetchUnit, wv

FIXTURES = Path(__file__).parent / "fixtures" / "k651_wv"
WV = "ocd-jurisdiction/country:us/state:wv/government"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    # `_finish_state` commits (the writer's own path). In this file a commit would leave a West
    # Virginia jurisdiction and run behind for later tests (the dashboards count every
    # jurisdiction), so commits are no-ops here and the test's rows roll back at the end.
    c.commit = lambda: None  # type: ignore[method-assign]
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def _article_unit() -> FetchUnit:
    sitemap = (FIXTURES / "sitemap.xml").read_bytes()

    class _Sitemap:
        def get(self, url: str) -> Any:
            from kestrel_ingest.backfill.rawstore import RawObject

            return RawObject(1, url, b"", sitemap)

    units = wv.CODE.plan(_Sitemap())
    return next(unit for unit in units if unit.kind == "article")


def _start(conn: Any) -> parallel.CodeLoad:
    ensure_state(conn, "wv")
    # `_finish_state` commits (the writer's own path), so a file run leaves rows behind; start
    # every test from an empty West Virginia slice.
    cur = conn.cursor()
    for table in (
        "core.statute_codes",
        "core.statute_references",
        "core.statute_activity",
        "core.statute_bill_links",
        "core.statutes",
        "core.statute_nodes",
    ):
        column = "abbr" if table == "core.statute_codes" else "jurisdiction_id"
        value = "wv" if table == "core.statute_codes" else WV
        cur.execute(f"delete from {table} where {column} = %s", (value,))
    conn.commit()
    unit = _article_unit()
    run = Run(conn, wv.CODE.source, "live", WV, commit_every=None)
    parsed = wv.CODE.parse(unit, fixture("sections1-1.json"))
    counts = store.upsert_nodes_batch(
        conn,
        WV,
        [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes],
        run.id,
    )
    assert counts["added"] == 6
    counts, touched = store.record_statutes_batch(
        conn, WV, [(section, unit.url, None) for section in parsed.sections], run.id
    )
    assert counts["added"] == 6
    load = parallel.CodeLoad(code=wv.CODE, conn=conn, run=run, stamps={})
    load.seen.update(node.cite for node in parsed.nodes)
    load.touched.update(touched)
    load.complete = True
    return load


def _row(conn: Any) -> tuple[Any, ...] | None:
    cur = conn.cursor()
    cur.execute(
        "select abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url,"
        " slug_prefix, section_count from core.statute_codes where abbr = 'wv'"
    )
    return cur.fetchone()


def test_a_finished_load_writes_the_code_row(conn: Any) -> None:
    load = _start(conn)
    _finish_state(load)
    assert _row(conn) == [
        "wv",
        WV,
        "West Virginia Code",
        "W. Va. Code",
        "W. Va. Code",
        "wv-code",
        "America/New_York",
        "https://code.wvlegislature.gov/",
        "WV",
        6,
    ]


def test_a_later_load_updates_the_section_count(conn: Any) -> None:
    load = _start(conn)
    _finish_state(load)
    cur = conn.cursor()
    cur.execute(
        "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
        " heading, source_url, official_url, depth)"
        " values (%s, 'W. Va. Code § 1-1-7', 'section', 'W. Va. Code § 1-1', '0001.0001.0007',"
        " 'A seventh section.', 'https://code.wvlegislature.gov/1-1-7/',"
        " 'https://code.wvlegislature.gov/1-1-7/', 2)",
        (WV,),
    )
    load.seen.add("W. Va. Code § 1-1-7")
    _finish_state(load)
    row = _row(conn)
    assert row is not None
    assert row[9] == 7


def test_the_daily_links_pass_writes_a_missing_code_row(conn: Any, monkeypatch: Any) -> None:
    """K-664: a state stored before core.statute_codes existed gets its row from `links`."""
    import kestrel_ingest.backfill.db as db
    from kestrel_ingest.statutes import __main__ as cli

    _start(conn)  # sections stored, no finish: no code row yet
    assert _row(conn) is None

    class _Kept:
        """The test's connection, kept open (and its writes uncommitted) after the command."""

        def __getattr__(self, name: str) -> Any:
            return getattr(conn, name)

        def close(self) -> None:
            pass

    monkeypatch.setattr(db, "connect", lambda *a, **k: _Kept())
    monkeypatch.setattr(store, "statute_jurisdictions", lambda _conn: [WV])
    monkeypatch.setattr(store, "refresh_links", lambda *a, **k: {})
    monkeypatch.setattr(store, "refresh_activity", lambda *a, **k: {})
    assert cli.cmd_links(None) == 0  # type: ignore[arg-type]
    row = _row(conn)
    assert row is not None
    assert row[0] == "wv"
    assert row[9] == 6


def test_the_finish_steps_run_with_a_long_statement_timeout(conn: Any) -> None:
    """K-665: a large state's finish ran past the default timeout; each step sets a longer one."""
    from kestrel_ingest.statutes import __main__ as cli

    load = _start(conn)
    _finish_state(load)
    cur = conn.cursor()
    cur.execute("show statement_timeout")
    assert cur.fetchone()[0] == cli.FINISH_TIMEOUT
