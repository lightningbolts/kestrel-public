"""K-655: the Maine, Rhode Island, Arizona, Delaware, and Idaho code adapters.

The parser tests replay recorded files from each live source (fixtures/k655_*); no test calls a
source (rule 14). The database tests run as kestrel_normalizer inside a transaction that is
rolled back.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import (
    FetchUnit,
    StateCode,
    az,
    de,
    get_state,
    id,
    me,
    registry,
    ri,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(directory: str, name: str) -> bytes:
    return (FIXTURES / directory / name).read_bytes()


class _Client:
    """A recorded source: an exact URL's payload, or an empty page for anything else."""

    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages

    def get(self, url: str) -> RawObject:
        return RawObject(1, url, b"", self.pages.get(url, b"<html></html>"))


def _me_units() -> list[FetchUnit]:
    return me.CODE.plan(_Client({me.LIST: fixture("k655_me", "landing.html")}))


def _ri_units() -> list[FetchUnit]:
    return ri.CODE.plan(
        _Client(
            {
                ri.LIST: fixture("k655_ri", "landing.html"),
                f"{ri.ROOT}/Statutes/TITLE1/INDEX.HTM": fixture("k655_ri", "title1.html"),
                f"{ri.ROOT}/Statutes/TITLE1/1-2/INDEX.htm": fixture("k655_ri", "chapter1-2.html"),
            }
        )
    )


def _az_units() -> list[FetchUnit]:
    return az.CODE.plan(
        _Client(
            {
                az.LIST: fixture("k655_az", "arstitle.html"),
                f"{az.ROOT}/arsDetail?title=1": fixture("k655_az", "title1.html"),
            }
        )
    )


def _de_units() -> list[FetchUnit]:
    return de.CODE.plan(
        _Client(
            {
                de.LIST: fixture("k655_de", "landing.html"),
                f"{de.ROOT}/title1/index.html": fixture("k655_de", "title1.html"),
            }
        )
    )


def _id_units() -> list[FetchUnit]:
    return id.CODE.plan(
        _Client(
            {
                id.LIST: fixture("k655_id", "landing.html"),
                id.CURRENT: fixture("k655_id", "currency.html"),
                f"{id.ROOT}/statutesrules/idstat/Title1": fixture("k655_id", "title1.html"),
            }
        )
    )


# --- the registry ------------------------------------------------------------------------------


def test_the_registry_finds_every_state_module() -> None:
    for code in (me.CODE, ri.CODE, az.CODE, de.CODE, id.CODE):
        assert get_state(code.abbr) is code
        assert registry()[code.abbr].jurisdiction_id == code.jurisdiction_id


# --- plans -------------------------------------------------------------------------------------


def test_maine_plans_one_pdf_per_title_with_the_extraction_date() -> None:
    units = _me_units()
    assert len(units) == 64
    first = units[0]
    assert first.kind == "title"
    assert first.url == "https://legislature.maine.gov/statutes/1/title1.pdf"
    assert first.group == "Me. Rev. Stat. tit. 1"
    assert first.stamp == "10/05/2026"


def test_rhode_island_plans_section_pages_from_the_chapter_index() -> None:
    units = _ri_units()
    assert len(units) == 29
    first = units[0]
    assert first.kind == "section"
    assert first.url == "https://webserver.rilegislature.gov/Statutes/TITLE1/1-2/1-2-1.htm"
    assert first.group == "R.I. Gen. Laws tit. 1, ch. 2"
    assert first.stamp is None


def test_arizona_plans_the_title_listing_and_its_sections() -> None:
    units = _az_units()
    assert len(units) == 67
    index = units[0]
    assert index.kind == "index"
    assert index.url == "https://www.azleg.gov/arsDetail?title=1"
    assert index.group == "A.R.S. tit. 1"
    assert index.stamp == "57th Legislature, 2nd Regular Session"
    section = units[1]
    assert section.kind == "section"
    assert section.url == "https://www.azleg.gov/ars/1/00101.htm"
    assert section.group == "A.R.S. tit. 1, ch. 1"


def test_delaware_plans_whole_chapters_with_the_as_of_date() -> None:
    units = _de_units()
    assert len(units) == 8
    first = units[0]
    assert first.kind == "chapter"
    assert first.url == "https://delcode.delaware.gov/title1/c001/index.html"
    assert first.group == "Del. Code Ann. tit. 1, ch. 1"
    assert first.stamp == "October 01, 2026"


def test_idaho_plans_one_pdf_per_chapter_with_the_currency_year() -> None:
    units = _id_units()
    assert len(units) == 19
    first = units[0]
    assert first.kind == "chapter"
    assert first.url == (
        "https://legislature.idaho.gov/wp-content/uploads/statutesrules/idstat/Title1/T1CH1.pdf"
    )
    assert first.group == "Idaho Code tit. 1, ch. 1"
    assert first.stamp == "2026"


# --- parsers -----------------------------------------------------------------------------------


def test_maine_parses_a_title_pdf_into_chapters_and_sections() -> None:
    unit = _me_units()[0]
    parsed = me.CODE.parse(unit, fixture("k655_me", "title1.pdf"))
    assert len(parsed.nodes) == 29
    assert len(parsed.sections) == 27
    assert parsed.nodes[0].cite == "Me. Rev. Stat. tit. 1"
    assert parsed.nodes[0].heading == "GENERAL PROVISIONS"
    assert parsed.nodes[1].cite == "Me. Rev. Stat. tit. 1, ch. 1"
    assert parsed.nodes[1].heading == "SOVEREIGNTY AND JURISDICTION"
    first = parsed.sections[0]
    assert first.cite == "Me. Rev. Stat. tit. 1, § 1"
    assert first.title == "Extent of sovereignty and jurisdiction"
    assert first.body.startswith("The jurisdiction and sovereignty of the State extend")


def test_rhode_island_parses_a_section_page_into_the_tree_and_text() -> None:
    unit = next(u for u in _ri_units() if u.url.endswith("/Statutes/TITLE1/1-2/1-2-1.htm"))
    parsed = ri.CODE.parse(unit, fixture("k655_ri", "section1-2-1.html"))
    assert len(parsed.nodes) == 3
    assert len(parsed.sections) == 1
    assert parsed.nodes[0].cite == "R.I. Gen. Laws tit. 1"
    assert parsed.nodes[0].heading == "Aeronautics"
    assert parsed.nodes[1].cite == "R.I. Gen. Laws tit. 1, ch. 2"
    assert parsed.nodes[1].heading == "Airports and Landing Fields"
    section = parsed.sections[0]
    assert section.cite == "R.I. Gen. Laws § 1-2-1"
    assert section.title == (
        "Powers of the president and CEO of the Rhode Island airport corporation"
    )
    assert section.body.startswith("(a) The president and CEO has supervision")


def test_arizona_parses_the_title_listing_and_a_section() -> None:
    index = next(u for u in _az_units() if u.kind == "index")
    listing = az.CODE.parse(index, fixture("k655_az", "title1.html"))
    assert len(listing.nodes) == 87
    assert sum(1 for node in listing.nodes if node.level == "section") == 66
    assert listing.nodes[0].cite == "A.R.S. tit. 1"
    assert listing.nodes[0].heading == "General Provision"
    section_node = next(node for node in listing.nodes if node.level == "section")
    assert section_node.cite == "A.R.S. § 1-101"
    assert section_node.heading == "Designation and citation"

    unit = next(u for u in _az_units() if u.url.endswith("/ars/1/00101.htm"))
    parsed = az.CODE.parse(unit, fixture("k655_az", "section1-101.html"))
    assert parsed.nodes == []
    assert len(parsed.sections) == 1
    section = parsed.sections[0]
    assert section.cite == "A.R.S. § 1-101"
    assert section.title == "Designation and citation"
    assert section.body.startswith("The Arizona Revised Statutes adopted and enacted")


def test_delaware_parses_a_whole_chapter_page() -> None:
    unit = _de_units()[0]
    parsed = de.CODE.parse(unit, fixture("k655_de", "chapter1.html"))
    assert len(parsed.nodes) == 13
    assert len(parsed.sections) == 11
    assert parsed.nodes[0].cite == "Del. Code Ann. tit. 1"
    assert parsed.nodes[0].heading == "General Provisions"
    assert parsed.nodes[1].cite == "Del. Code Ann. tit. 1, ch. 1"
    assert parsed.nodes[1].heading == "Delaware Code"
    first = parsed.sections[0]
    assert first.cite == "Del. Code Ann. tit. 1, § 101"
    assert first.title == "Designation and citation of Code"
    assert first.body.startswith("(a) The laws embraced in this title")


def test_idaho_parses_a_chapter_pdf() -> None:
    unit = _id_units()[0]
    parsed = id.CODE.parse(unit, fixture("k655_id", "chapter1.pdf"))
    assert len(parsed.nodes) == 7
    assert len(parsed.sections) == 5
    assert parsed.nodes[0].cite == "Idaho Code tit. 1"
    assert parsed.nodes[0].heading == "COURTS AND COURT OFFICIALS"
    assert parsed.nodes[1].cite == "Idaho Code tit. 1, ch. 1"
    assert parsed.nodes[1].heading == "ENUMERATION OF COURTS"
    first = parsed.sections[0]
    assert first.cite == "Idaho Code § 1-101"
    assert first.title == "COURTS ENUMERATED"
    assert first.body.startswith("The following are the courts of justice")
    assert first.history is not None and first.history.startswith("[(1-101)")


# --- bill-text cites ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "phrase", "expected"),
    [
        (me.CODE, "Title 5, section 4572", "Me. Rev. Stat. tit. 5, § 4572"),
        (me.CODE, "3 MRSA §994", "Me. Rev. Stat. tit. 3, § 994"),
        (me.CODE, "Title 1, chapter 13", "Me. Rev. Stat. tit. 1, ch. 13"),
        (ri.CODE, "R.I. Gen. Laws § 28-5-7", "R.I. Gen. Laws § 28-5-7"),
        (ri.CODE, "§ 28-5-7", "R.I. Gen. Laws § 28-5-7"),
        (ri.CODE, "section 28-5-7 of the general laws", "R.I. Gen. Laws § 28-5-7"),
        (az.CODE, "Section 16-411, Arizona Revised Statutes", "A.R.S. § 16-411"),
        (az.CODE, "A.R.S. § 16-411", "A.R.S. § 16-411"),
        (az.CODE, "section 16-544", "A.R.S. § 16-544"),
        (de.CODE, "Amend § 3314, Title 19 of the Delaware Code", "Del. Code Ann. tit. 19, § 3314"),
        (de.CODE, "§ 711 of Title 19 of the Delaware Code", "Del. Code Ann. tit. 19, § 711"),
        (de.CODE, "19 Del. C. § 711", "Del. Code Ann. tit. 19, § 711"),
        (id.CODE, "Idaho Code § 67-5909", "Idaho Code § 67-5909"),
        (id.CODE, "section 67-5909, Idaho Code", "Idaho Code § 67-5909"),
        (id.CODE, "I.C. § 67-5909", "Idaho Code § 67-5909"),
    ],
)
def test_cites_in_bill_text_are_canonical(code: StateCode, phrase: str, expected: str) -> None:
    assert code.cites_in_text(phrase) == {expected}


@pytest.mark.parametrize(
    ("code", "other"),
    [
        (me.CODE, "ORS 659A.030"),
        (ri.CODE, "Idaho Code § 67-5909"),
        (az.CODE, "ORS 659A.030"),
        (de.CODE, "Idaho Code § 67-5909"),
        (id.CODE, "ORS 659A.030"),
    ],
)
def test_cites_in_text_ignores_another_states_cites(code: StateCode, other: str) -> None:
    assert code.cites_in_text(other) == set()


# --- the database ------------------------------------------------------------------------------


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


_CASES = [
    (
        "me",
        me.CODE,
        "k655_me",
        "title1.pdf",
        "https://legislature.maine.gov/statutes/1/title1.pdf",
        "title",
        "10/05/2026",
    ),
    (
        "ri",
        ri.CODE,
        "k655_ri",
        "section1-2-1.html",
        "https://webserver.rilegislature.gov/Statutes/TITLE1/1-2/1-2-1.htm",
        "section",
        None,
    ),
    (
        "az",
        az.CODE,
        "k655_az",
        "section1-101.html",
        "https://www.azleg.gov/ars/1/00101.htm",
        "section",
        "57th Legislature, 2nd Regular Session",
    ),
    (
        "de",
        de.CODE,
        "k655_de",
        "chapter1.html",
        "https://delcode.delaware.gov/title1/c001/index.html",
        "chapter",
        "October 01, 2026",
    ),
    (
        "id",
        id.CODE,
        "k655_id",
        "chapter1.pdf",
        "https://legislature.idaho.gov/wp-content/uploads/statutesrules/idstat/Title1/T1CH1.pdf",
        "chapter",
        "2026",
    ),
]


@pytest.mark.parametrize(("abbr", "code", "directory", "name", "url", "kind", "stamp"), _CASES)
def test_the_same_fixture_twice_writes_no_new_statutes(
    conn: Any,
    abbr: str,
    code: StateCode,
    directory: str,
    name: str,
    url: str,
    kind: str,
    stamp: str | None,
) -> None:
    ensure_state(conn, abbr)
    run = Run(conn, code.source, "live", code.jurisdiction_id, commit_every=None)
    unit = FetchUnit(url=url, kind=kind, stamp=stamp)
    parsed = code.parse(unit, fixture(directory, name))
    if parsed.nodes:
        nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
        store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id)
    sections = [(section, unit.url, None) for section in parsed.sections]
    first, _ = store.record_statutes_batch(conn, code.jurisdiction_id, sections, run.id)
    assert first == {"added": len(sections), "changed": 0, "unchanged": 0}
    second, touched = store.record_statutes_batch(conn, code.jurisdiction_id, sections, run.id)
    assert second == {"added": 0, "changed": 0, "unchanged": len(sections)}
    assert touched == set()
    cur = conn.cursor()
    cur.execute(
        "select count(*) from core.statutes where jurisdiction_id = %s",
        (code.jurisdiction_id,),
    )
    assert cur.fetchone()[0] == len(sections)


def test_a_maine_bill_section_links_to_the_stored_code(conn: Any) -> None:
    """The adapter's cites feed `refresh_links` through the registry (decision 0660)."""
    ensure_state(conn, "me")
    run = Run(conn, me.CODE.source, "live", me.CODE.jurisdiction_id, commit_every=None)
    unit = _me_units()[0]
    parsed = me.CODE.parse(unit, fixture("k655_me", "title1.pdf"))
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    store.upsert_nodes_batch(conn, me.CODE.jurisdiction_id, nodes, run.id)
    store.record_statutes_batch(
        conn,
        me.CODE.jurisdiction_id,
        [(section, unit.url, None) for section in parsed.sections],
        run.id,
    )
    body = "Sec. 1. Title 1, section 1 is amended to read as follows:\n..."
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-14', '2026-12-31') on conflict do nothing",
        (me.CODE.jurisdiction_id,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026'",
        (me.CODE.jurisdiction_id,),
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values (%s, %s, 'HP', 55, 'HP 55', 'Code"
        " cleanup', 'introduced', '\\x00', now()) returning id",
        (me.CODE.jurisdiction_id, session_id),
    )
    bill = cur.fetchone()[0]
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, 'v1', 'Introduced', 1, 'https://legislature.maine.gov/') returning id",
        (bill,),
    )
    version = cur.fetchone()[0]
    cur.execute(
        "insert into core.bill_version_sections (version_id, ordinal, heading, change_kind,"
        " body, char_start, char_end) values (%s, 1, 'Sec. 1.', 'amend', %s, 0, %s)",
        (version, body, len(body)),
    )
    assert store.refresh_links(conn, me.CODE.jurisdiction_id)["links_added"] == 1
    cur.execute(
        "select cite, kind from core.statute_bill_links where bill_id = %s order by cite",
        (bill,),
    )
    assert [tuple(row) for row in cur.fetchall()] == [("Me. Rev. Stat. tit. 1, § 1", "amends")]


def test_the_slug_is_stable_for_a_section() -> None:
    assert me.CODE.path_slug("Me. Rev. Stat. tit. 1, § 1") == "1-1"
    assert ri.CODE.path_slug("R.I. Gen. Laws § 1-2-1") == "1-2-1"
    assert az.CODE.path_slug("A.R.S. § 1-101") == "1-101"
    assert de.CODE.path_slug("Del. Code Ann. tit. 1, § 101") == "1-101"
    assert id.CODE.path_slug("Idaho Code § 1-101") == "1-101"
    assert re.fullmatch(r"[0-9a-z-]+", de.CODE.path_slug("Del. Code Ann. tit. 1, ch. 1"))
