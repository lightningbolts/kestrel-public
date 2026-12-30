"""How many filings change each part of a rule code (K-1233, decision 1001)."""

from __future__ import annotations

from typing import Any

from kestrel_ingest.rules import __main__ as cli
from kestrel_ingest.rules import store
from test_k942_federal_rules import US, rows
from test_k942_federal_rules import conn as conn  # noqa: F401

CODE = "k1233"
ACTIVITY = "select cite, filings, last_filed_on::text from core.rule_activity order by cite"


def seed(conn: Any) -> dict[str, Any]:  # noqa: F811
    """Title 1 holds chapter 1-1 (two sections) and chapter 1-2 (one). Filing A changes both
    sections of 1-1; B changes one of them and all of chapter 1-2; C only mentions a section."""
    store.ensure_code(conn, CODE, US, "Test code", "TC", "k1233", "America/New_York", "https://x")
    cur = conn.cursor()
    for cite, level, parent, depth in (
        ("T 1", "title", None, 0),
        ("T 1-1", "chapter", "T 1", 1),
        ("T 1-2", "chapter", "T 1", 1),
        ("T 1-1-1", "section", "T 1-1", 2),
        ("T 1-1-2", "section", "T 1-1", 2),
        ("T 1-2-1", "section", "T 1-2", 2),
    ):
        cur.execute(
            "insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, source_url,"
            " official_url, depth) values (%s, %s, %s, %s, %s, 'x', 'y', %s)",
            (CODE, cite, level, parent, cite, depth),
        )
    ids: dict[str, Any] = {}
    for name, filed, changes in (
        ("A", "2026-01-05", [("T 1-1-1", "amends"), ("T 1-1-2", "adds")]),
        ("B", "2026-02-05", [("T 1-1-1", "amends"), ("T 1-1-1", "repeals"), ("T 1-2", "amends")]),
        ("C", "2026-03-05", [("T 1-2-1", "mentions"), ("T 9-9", "amends")]),
    ):
        ids[name] = filing(cur, name, filed)
        for cite, action in changes:
            cur.execute(
                "insert into core.rule_filing_sections (filing_id, code, cite, action)"
                " values (%s, %s, %s, %s)",
                (ids[name], CODE, cite, action),
            )
    conn.commit()
    return ids


def filing(cur: Any, number: str, filed: str) -> Any:
    cur.execute(
        "insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind,"
        " filed_on, source_url, source_key, content_hash)"
        " values (%s, %s, 'final', 'Rule', %s::date, 'x', %s, %s)"
        " returning id",
        (US, number, filed, f"k1233:{number}", number.encode()),
    )
    return cur.fetchone()[0]


def test_each_part_counts_a_filing_once_and_mentions_never(conn: Any) -> None:  # noqa: F811
    seed(conn)
    assert store.refresh_activity(conn, CODE) == {"activity_written": 6, "activity_deleted": 0}
    assert rows(conn, ACTIVITY) == [
        ("", 2, "2026-02-05"),
        ("T 1", 2, "2026-02-05"),
        ("T 1-1", 2, "2026-02-05"),
        ("T 1-1-1", 2, "2026-02-05"),
        ("T 1-1-2", 1, "2026-01-05"),
        ("T 1-2", 1, "2026-02-05"),
    ]


def test_a_second_count_writes_nothing_and_a_dropped_filing_is_taken_out(conn: Any) -> None:  # noqa: F811
    ids = seed(conn)
    store.refresh_activity(conn, CODE)
    assert store.refresh_activity(conn, CODE) == {"activity_written": 0, "activity_deleted": 0}
    conn.cursor().execute("delete from core.rule_filings where id = %s", (ids["B"],))
    # The code, title, chapter, and section now count A alone; chapter 1-2 has nothing left.
    assert store.refresh_activity(conn, CODE) == {"activity_written": 4, "activity_deleted": 1}
    assert [r[:2] for r in rows(conn, ACTIVITY)] == [
        ("", 1),
        ("T 1", 1),
        ("T 1-1", 1),
        ("T 1-1-1", 1),
        ("T 1-1-2", 1),
    ]


def test_the_counts_command_fills_every_code_and_logs_its_run(conn: Any, monkeypatch: Any) -> None:  # noqa: F811
    seed(conn)

    class Kept:
        """The test's connection, which the command must not close."""

        def __getattr__(self, name: str) -> Any:
            return getattr(conn, name)

        def close(self) -> None:
            pass

    monkeypatch.setattr("kestrel_ingest.backfill.db.connect", lambda: Kept())
    monkeypatch.setattr("kestrel_ingest.backfill.rawstore.default_store", lambda: None)
    monkeypatch.setattr("kestrel_ingest.http.live_user_agent", lambda: "Kestrel/test")
    assert cli.main(["counts"]) == 0
    assert len(rows(conn, ACTIVITY)) == 6
    assert rows(conn, "select status, kind from ingest.runs where adapter = 'rule-counts'") == [
        ("succeeded", "backfill")
    ]
    assert rows(conn, "select count(*) from core.rule_events") == [(0,)]
