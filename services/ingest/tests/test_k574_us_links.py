"""The U.S. Code cites a Congress bill section changes (K-574).

The parser tests use the amending language Congress prints, with the printer's line-break
hyphens, curly quotes, and em dashes the text extractor leaves. The database test runs as
kestrel_normalizer inside one transaction that is rolled back: two stored U.S. bill sections
give their links, a second run writes nothing, and an edited body drops the stale link.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_us
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.us_links import links_in

US = store.US
SESSION = "K574-test-119"


# --- the parser -------------------------------------------------------------------------------


def test_a_section_of_a_title_is_amended() -> None:
    body = (
        "Sec-\n"
        "tion 551(4) of ti-\n"
        "tle 5, United States Code, is amend-\n"
        "ed by inserting after paragraph (3) the following:\n"
        '"(4) The term ...".'
    )
    assert links_in(body) == [("5 U.S.C. 551", "amends")]


def test_a_subsection_parentheses_are_dropped() -> None:
    body = "Section 1077(a)(16)(B)(ii) of title 10, United States Code, is amended ..."
    assert links_in(body) == [("10 U.S.C. 1077", "amends")]


def test_a_chapter_and_each_section_named_inside_it_are_amended() -> None:
    body = (
        "Chapter 6 of title 5, United States Code, is amended— (1) in section 603(b)— "
        "by striking “(b)” and inserting “(c)”; and (2) in section 604— by adding at the end "
        "the following: “(c) ... ”."
    )
    assert links_in(body) == [
        ("5 U.S.C. 603", "amends"),
        ("5 U.S.C. 604", "amends"),
        ("5 U.S.C. ch. 6", "amends"),
    ]


def test_an_act_named_by_its_parenthetical_cite_is_amended() -> None:
    body = (
        "The Snow Water Supply Forecasting Program Authorization Act "
        "(43 U.S.C. 1477) is amended— (1) by striking “$20,000,000” ... ."
    )
    assert links_in(body) == [("43 U.S.C. 1477", "amends")]


def test_both_repeal_forms_are_read() -> None:
    assert links_in("Section 1395 of title 42, United States Code, is repealed.") == [
        ("42 U.S.C. 1395", "repeals")
    ]
    assert links_in("(42 U.S.C. 1395) is repealed.") == [("42 U.S.C. 1395", "repeals")]


def test_a_quoted_section_added_to_a_chapter_is_an_addition() -> None:
    body = (
        "Chapter 6 of title 5, United States Code, is amended by adding at the end the "
        "following: “§ 613. Review of agency action. ... ”."
    )
    assert links_in(body) == [
        ("5 U.S.C. 613", "adds"),
        ("5 U.S.C. ch. 6", "amends"),
    ]


def test_a_section_inserted_after_another_is_the_new_section_not_the_reference() -> None:
    body = (
        "Chapter 6 of title 5, United States Code, is amended by inserting after "
        "section 612 the following: “§ 612a. ... ”."
    )
    assert links_in(body) == [
        ("5 U.S.C. 612a", "adds"),
        ("5 U.S.C. ch. 6", "amends"),
    ]


def test_a_passing_reference_is_not_a_change() -> None:
    body = (
        "As defined in section 2 of title 5, United States Code, the term is amended to "
        "mean the head of an agency."
    )
    assert links_in(body) == []


def test_cites_joined_by_and_are_each_amended() -> None:
    body = (
        "Section 2 of title 5, United States Code, and section 3 of title 5, United States "
        "Code, are each amended ..."
    )
    assert links_in(body) == [("5 U.S.C. 2", "amends"), ("5 U.S.C. 3", "amends")]


def test_a_section_list_is_each_amended() -> None:
    body = "Sections 601, 602, and 603 of title 5, United States Code, are each amended ..."
    assert links_in(body) == [
        ("5 U.S.C. 601", "amends"),
        ("5 U.S.C. 602", "amends"),
        ("5 U.S.C. 603", "amends"),
    ]


def test_a_whole_title_cite_is_written_without_a_section() -> None:
    body = "Title 5 of the United States Code is amended by striking section 603."
    assert links_in(body) == [("5 U.S.C.", "amends")]


# --- the database -----------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    return [tuple(r) for r in cur.fetchall()]


def _bill(conn: Any) -> tuple[str, str, list[str]]:
    """One Congress bill, one live version, and two sections with U.S. Code cites."""
    ensure_us(conn)
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, 'Test Congress', 'congress', true, '2025-01-03')"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (US, SESSION),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (US, SESSION),
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values (%s, %s, 'HR', 99001, 'HR 99001',"
        " 'A test bill', 'introduced', '\\x00', now()) returning id",
        (US, session_id),
    )
    bill_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, 'v1', 'Introduced', 1, 'https://example.test/hr99001.pdf') returning id",
        (bill_id,),
    )
    version_id = cur.fetchone()[0]
    section_ids: list[str] = []
    bodies = [
        "SECTION 1. Section 551(4) of title 5, United States Code, is amended by inserting ...",
        "SEC. 2. Chapter 6 of title 5, United States Code, is amended— (1) in section 603(b)— ...",
    ]
    for ordinal, body in enumerate(bodies, start=1):
        cur.execute(
            "insert into core.bill_version_sections (version_id, ordinal, heading,"
            " change_kind, body, char_start, char_end)"
            " values (%s, %s, %s, 'none', %s, 0, %s) returning id",
            (version_id, ordinal, f"Sec. {ordinal}.", body, len(body)),
        )
        section_ids.append(str(cur.fetchone()[0]))
    return str(bill_id), str(version_id), section_ids


def links(conn: Any, bill_id: str) -> list[tuple[str, str]]:
    return rows(
        conn,
        "select cite, kind from core.statute_bill_links where bill_id = %s order by cite, kind",
        bill_id,
    )


def test_us_links_are_written_idempotently_and_drop_a_stale_cite(conn: Any) -> None:
    bill_id, version_id, section_ids = _bill(conn)
    assert store.refresh_links(conn, US) == {"links_added": 3, "links_deleted": 0}
    assert links(conn, bill_id) == [
        ("5 U.S.C. 551", "amends"),
        ("5 U.S.C. 603", "amends"),
        ("5 U.S.C. ch. 6", "amends"),
    ]
    # A second run with no changed body writes nothing.
    assert store.refresh_links(conn, US) == {"links_added": 0, "links_deleted": 0}
    # The first section now amends 552 instead of 551: the stale row goes and the new one comes.
    body = "SECTION 1. Section 552(4) of title 5, United States Code, is amended ..."
    conn.cursor().execute(
        "update core.bill_version_sections set body = %s where id = %s",
        (body, section_ids[0]),
    )
    assert store.refresh_links(conn, US) == {"links_added": 1, "links_deleted": 1}
    assert links(conn, bill_id) == [
        ("5 U.S.C. 552", "amends"),
        ("5 U.S.C. 603", "amends"),
        ("5 U.S.C. ch. 6", "amends"),
    ]


def test_activity_counts_a_chapter_and_title_once_for_a_bill(conn: Any) -> None:
    bill_id, version_id, _ = _bill(conn)
    cur = conn.cursor()
    for cite, level, parent, sort_key in (
        ("5 U.S.C.", "title", None, "0000000005"),
        ("5 U.S.C. ch. 5", "chapter", "5 U.S.C.", "0000000005.5"),
        ("5 U.S.C. 551", "section", "5 U.S.C. ch. 5", "0000000005.5.551"),
        ("5 U.S.C. ch. 6", "chapter", "5 U.S.C.", "0000000005.6"),
        ("5 U.S.C. 603", "section", "5 U.S.C. ch. 6", "0000000005.6.603"),
    ):
        cur.execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite,"
            " sort_key, source_url, official_url) values (%s, %s, %s, %s, %s,"
            " 'https://uscode.house.gov/', 'https://uscode.house.gov/')",
            (US, cite, level, parent, sort_key),
        )
    store.refresh_links(conn, US)
    store.refresh_activity(conn, US)
    got = {
        r[0]: (r[1], r[2])
        for r in rows(
            conn,
            "select a.cite, a.bills, a.sections from core.statute_activity a"
            " where a.jurisdiction_id = %s and a.session_id ="
            "   (select id from core.sessions where jurisdiction_id = %s and identifier = %s)",
            US,
            US,
            SESSION,
        )
    }
    # Chapter 6 has the chapter link and section 603's link from one bill section: one bill,
    # one section. The title counts the same bill once.
    assert got["5 U.S.C. 551"] == (1, 1)
    assert got["5 U.S.C. ch. 6"] == (1, 1)
    assert got["5 U.S.C."] == (1, 2)
    # The bill id is used only to show this is the bill the sections belong to.
    assert rows(conn, "select count(*) from core.bills where id = %s", bill_id) == [(1,)]


def test_a_part_of_a_section_is_still_that_section() -> None:
    assert links_in(
        "Subsection (b) of section 603 of title 5, United States Code, is amended to read"
    ) == [("5 U.S.C. 603", "amends")]
    assert links_in(
        "Paragraph (2) of section 1077(a) of title 10, United States Code, is amended by striking"
    ) == [("10 U.S.C. 1077", "amends")]
    assert links_in(
        "Subparagraphs (A) and (B) of section 1395 of title 42, United States Code, are amended"
    ) == [("42 U.S.C. 1395", "amends")]
