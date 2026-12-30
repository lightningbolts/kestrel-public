"""Washington's rule totals, and dropped chapters that still hold headings (K-1039).

The files in fixtures/k1039_wac are chapter 110-305's folder and everything in it, recorded from
lawfilesext.leg.wa.gov on 2026-12-23.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.identity import WA
from kestrel_ingest.rules import load, store, wa_wac
from test_k938_rules_db import DAY, FakeClient, conn, rows

__all__ = ["conn"]

FOLDER = f"{wa_wac.ROOT}WAC%20110%20%20TITLE/WAC%20110%20-305%20%20CHAPTER/"
FIXTURES = Path(__file__).parent / "fixtures" / "k1039_wac"


def add(conn: Any, cite: str, level: str, parent: str | None, status: str = "current") -> None:
    conn.cursor().execute(
        "insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, status,"
        " source_url, official_url)"
        " values ('wac', %s, %s, %s, %s, %s, 'https://example.test/', 'https://example.test/')",
        (cite, level, parent, cite, status),
    )


def test_totals_count_each_title_and_chapter_once(conn: Any) -> None:
    load.ensure_wac(conn)
    for title in ("WAC 1", "WAC 16", "WAC 16A"):
        add(conn, title, "title", None)
    for chapter in ("WAC 1-04", "WAC 16-104", "WAC 16-104A", "WAC 16-20", "WAC 16A-02"):
        add(conn, chapter, "chapter", chapter.partition("-")[0])
    for section in ("1-04-010", "16-104-010", "16-104-020", "16-104A-010", "16A-02-010"):
        add(conn, f"WAC {section}", "section", f"WAC {section.rpartition('-')[0]}")
    add(conn, "WAC 16-104-030", "section", "WAC 16-104", "repealed")
    add(conn, "WAC 16-104-040", "section", "WAC 16-104")
    conn.cursor().execute(
        "update core.rule_nodes set removed_at = now() where cite = 'WAC 16-104-040'"
    )
    store.refresh_counts(conn, wa_wac.CODE)
    conn.commit()
    got = rows(
        conn,
        "select cite, child_count, section_count from core.rule_nodes"
        " where level <> 'section' order by cite collate \"C\"",
    )
    assert got == [
        ("WAC 1", 1, 1),
        ("WAC 1-04", 1, 1),
        ("WAC 16", 3, 3),
        ("WAC 16-104", 3, 2),
        ("WAC 16-104A", 1, 1),
        ("WAC 16-20", 0, 0),
        ("WAC 16A", 1, 1),
        ("WAC 16A-02", 1, 1),
    ]
    assert rows(conn, "select section_count from core.rule_codes where code = 'wac'") == [(5,)]

    # A chapter that lost its last section goes back to zero.
    conn.cursor().execute(
        "update core.rule_nodes set removed_at = now() where cite = 'WAC 1-04-010'"
    )
    store.refresh_counts(conn, wa_wac.CODE)
    conn.commit()
    assert rows(
        conn, "select child_count, section_count from core.rule_nodes where cite = 'WAC 1-04'"
    ) == [(0, 0)]


def folder() -> dict[str, bytes]:
    files = {FOLDER: (FIXTURES / "listing.html").read_bytes()}
    for entry in wa_wac.parse_listing(files[FOLDER], FOLDER):
        name = unquote(urlsplit(entry.url).path.rsplit("/", 1)[1])
        files[entry.url] = (FIXTURES / name.replace(" ", "_")).read_bytes()
    return files


def read(conn: Any, tmp: Path, files: dict[str, bytes], known: load.Known) -> tuple[bool, Run]:
    load.ensure_wac(conn)
    run = Run(conn, wa_wac.ADAPTER, "backfill", WA)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, wa_wac.ADAPTER, FakeClient(files))
    chapter = wa_wac.node_for("WAC 110 -305 CHAPTER")
    assert chapter is not None
    entry = wa_wac.Entry(name="WAC 110 -305 CHAPTER", url=FOLDER, stamp="", is_dir=True)
    ok = load._load_chapter(conn, run, get, chapter, entry, known, False, False, False, DAY)
    return ok, run


def test_a_dropped_chapter_with_only_headings_is_empty(conn: Any, tmp_path: Path) -> None:
    ok, run = read(conn, tmp_path, folder(), {})
    assert ok
    assert run.errors == []
    assert run.counts["chapters_empty"] == 1
    assert rows(conn, "select count(*) from core.rule_nodes") == [(0,)]


def test_a_folder_of_files_named_as_headings_is_empty(conn: Any, tmp_path: Path) -> None:
    files = folder()
    files[FOLDER] = b"<br>".join(
        line for line in files[FOLDER].split(b"<br>") if b".htm" not in line or b"999.htm" in line
    )
    ok, run = read(conn, tmp_path, files, {})
    assert ok
    assert run.errors == []
    assert run.counts["chapters_empty"] == 1


@pytest.mark.parametrize("case", ["stored", "a section", "unread", "a strange file"])
def test_a_missing_chapter_file_is_still_an_error(conn: Any, tmp_path: Path, case: str) -> None:
    files = folder()
    last = [u for u in files if u.endswith("257499.htm")][0]
    if case == "a section":
        files[last] = b"<html><body><!-- field: Text -->A rule.<!-- field: --></body></html>"
    elif case == "unread":
        del files[last]
    elif case == "a strange file":
        files[FOLDER] = files[FOLDER].replace(b"-319999.htm", b"-319999 COPY.htm")
    known: load.Known = {"WAC 110-305": ("x", "current", False)} if case == "stored" else {}
    ok, run = read(conn, tmp_path, files, known)
    assert not ok
    assert len(run.errors) == 1
    assert run.counts["chapters_empty"] == 0
