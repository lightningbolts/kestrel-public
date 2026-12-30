"""K-657: the Nebraska, New Jersey, South Carolina, Utah, and Iowa code adapters.

The parser tests replay recorded files from each source (fixtures/k657_<abbr>); no test calls a
live host (rule 14). The database test runs as kestrel_normalizer inside a transaction that is
rolled back, and proves that the same payload twice writes no new `core.statutes` row.
"""

from __future__ import annotations

import io
import os
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import (
    FetchUnit,
    Parsed,
    get_state,
    ia,
    ne,
    nj,
    registry,
    sc,
    ut,
)

FIXTURES = Path(__file__).parent / "fixtures"

NE_STATUTES = "https://nebraskalegislature.gov/laws/statutes.php"
NE_BROWSE = "https://nebraskalegislature.gov/laws/browse-statutes.php"
NE_CHAPTER = "https://nebraskalegislature.gov/laws/browse-chapters.php?chapter=48"
NE_TEXT = "https://nebraskalegislature.gov/laws/display-chapters.php?chapter=48"

NJ_CATALOG = "https://www.njleg.state.nj.us/api/downloads/statutes/pub.njleg.gov/Statutes"

SC_MASTER = "https://www.scstatehouse.gov/code/statmast.php"
SC_TITLE = "https://www.scstatehouse.gov/code/title1.php"
SC_CHAPTER = "https://www.scstatehouse.gov/code/t01c001.php"

UT_INDEX = "https://le.utah.gov/xcode/code.html"
UT_LIST = "https://le.utah.gov/xcode/C_1800010118000101.html"

IA_INDEX = "https://www.legis.iowa.gov/law/iowaCode"
IA_TITLE_I = "https://www.legis.iowa.gov/law/iowaCode/chapters?title=I&year=2026"
IA_TITLE_VI = "https://www.legis.iowa.gov/law/iowaCode/chapters?title=VI&year=2026"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class _Response:
    def __init__(self, body: bytes) -> None:
        self.payload = body
        self.body = body


class _Source:
    """A client that returns the recorded payload for each exact URL."""

    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages

    def get(self, url: str) -> _Response:
        if url not in self.pages:
            raise KeyError(url)
        return _Response(self.pages[url])


def _ne_units() -> list[FetchUnit]:
    return ne.CODE.plan(
        _Source(
            {
                NE_STATUTES: fixture("k657_ne/statutes.html"),
                NE_BROWSE: fixture("k657_ne/browse.html"),
            }
        )
    )


def _nj_units() -> list[FetchUnit]:
    return nj.CODE.plan(_Source({NJ_CATALOG: fixture("k657_nj/catalog.json")}))


def _sc_units() -> list[FetchUnit]:
    return sc.CODE.plan(
        _Source(
            {
                SC_MASTER: fixture("k657_sc/statmast.html"),
                SC_TITLE: fixture("k657_sc/title1.html"),
            }
        )
    )


def _ut_units() -> list[FetchUnit]:
    return ut.CODE.plan(
        _Source({UT_INDEX: fixture("k657_ut/index.html"), UT_LIST: fixture("k657_ut/list.html")})
    )


def _ia_units() -> list[FetchUnit]:
    return ia.CODE.plan(
        _Source(
            {
                IA_INDEX: fixture("k657_ia/index.html"),
                IA_TITLE_I: fixture("k657_ia/chapters_I.html"),
                IA_TITLE_VI: fixture("k657_ia/chapters_VI.html"),
            }
        )
    )


def _nj_payload() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("STATUTES.TXT", fixture("k657_nj/statutes.txt"))
    return buffer.getvalue()


def _ne_parsed() -> Parsed:
    nodes = ne.CODE.parse(_ne_units()[0], fixture("k657_ne/chapter48.html")).nodes
    sections = ne.CODE.parse(_ne_units()[1], fixture("k657_ne/chapter48_text.html")).sections
    return Parsed(nodes=nodes, sections=sections)


def _nj_parsed() -> Parsed:
    return nj.CODE.parse(_nj_units()[0], _nj_payload())


def _sc_parsed() -> Parsed:
    return sc.CODE.parse(_sc_units()[0], fixture("k657_sc/chapter1.html"))


def _ut_parsed() -> Parsed:
    return ut.CODE.parse(_ut_units()[0], fixture("k657_ut/title34A.xml"))


def _ia_parsed() -> Parsed:
    return ia.CODE.parse(_ia_units()[1], fixture("k657_ia/chapter216.xml"))


PARSED = {
    "ne": (ne.CODE, "ocd-jurisdiction/country:us/state:ne/government", _ne_parsed),
    "nj": (nj.CODE, "ocd-jurisdiction/country:us/state:nj/government", _nj_parsed),
    "sc": (sc.CODE, "ocd-jurisdiction/country:us/state:sc/government", _sc_parsed),
    "ut": (ut.CODE, "ocd-jurisdiction/country:us/state:ut/government", _ut_parsed),
    "ia": (ia.CODE, "ocd-jurisdiction/country:us/state:ia/government", _ia_parsed),
}


# --- the registry ------------------------------------------------------------------------------


def test_the_registry_finds_every_new_state_module() -> None:
    for abbr, module in (("ne", ne), ("nj", nj), ("sc", sc), ("ut", ut), ("ia", ia)):
        assert get_state(abbr) is module.CODE
        assert registry()[abbr].jurisdiction_id == PARSED[abbr][1]


# --- Nebraska ----------------------------------------------------------------------------------


def test_ne_plan_names_a_section_list_and_a_full_text_for_each_chapter() -> None:
    units = _ne_units()
    assert len(units) == 4
    first = units[0]
    assert first.url == NE_CHAPTER
    assert first.kind == "chapter"
    assert first.stamp == "May 27, 2026"
    assert first.group == "Neb. Rev. Stat. ch. 48"
    assert units[1].url == NE_TEXT
    assert units[1].kind == "text"
    assert units[1].group == first.group


def test_ne_chapter_list_gives_chapter_and_section_headings() -> None:
    parsed = ne.CODE.parse(_ne_units()[0], fixture("k657_ne/chapter48.html"))
    assert len(parsed.nodes) == 3
    chapter = parsed.nodes[0]
    assert chapter.level == "chapter"
    assert chapter.cite == "Neb. Rev. Stat. ch. 48"
    assert chapter.heading == "LABOR"
    assert chapter.parent_cite is None
    section = parsed.nodes[1]
    assert section.cite == "Neb. Rev. Stat. § 48-1103"
    assert section.heading == "Exceptions to act."
    assert section.parent_cite == chapter.cite
    assert section.depth == 1


def test_ne_full_text_drops_annotations_and_source_notes() -> None:
    parsed = ne.CODE.parse(_ne_units()[1], fixture("k657_ne/chapter48_text.html"))
    assert len(parsed.sections) == 2
    section = parsed.sections[1]
    assert section.cite == "Neb. Rev. Stat. § 48-1104"
    assert section.title == "Unlawful employment practice for an employer"
    assert section.body.startswith("It shall be an unlawful employment practice for an employer:")
    assert "Source:" not in section.body
    assert "Annotations" not in section.body
    assert "Father Flanagan" not in section.body


def test_ne_cites_in_bill_text_are_canonical() -> None:
    # Nebraska LB150 (2025), Sec. 79: "Section 48-1104, Reissue Revised Statutes of Nebraska,
    # is amended to read"; the same act also says "violation of section 48-1104 or 48-1114".
    found = ne.CODE.cites_in_text(
        "Section 48-1104, Reissue Revised Statutes of Nebraska, is amended to read as follows;"
        " a violation of section 48-1104 or 48-1114; Neb. Rev. Stat. § 48-1104."
        " S.C. Code Ann. § 1-13-80 is another state's cite."
    )
    assert found == {"Neb. Rev. Stat. § 48-1104", "Neb. Rev. Stat. § 48-1114"}


# --- New Jersey --------------------------------------------------------------------------------


def test_nj_plan_is_the_one_text_zip_with_the_catalog_date() -> None:
    units = _nj_units()
    assert len(units) == 1
    unit = units[0]
    assert unit.url == "https://pub.njleg.gov/statutes/STATUTES-TEXT.zip"
    assert unit.kind == "statutes"
    assert unit.stamp == "12/8/2026, 6:00 AM"
    assert unit.group == "N.J. Stat. Ann."


def test_nj_whole_code_text_parses_titles_chapters_and_sections() -> None:
    parsed = _nj_parsed()
    assert len(parsed.sections) == 24
    assert len(parsed.nodes) == 28
    assert parsed.nodes[0].level == "title"
    assert parsed.nodes[0].cite == "N.J. Stat. Ann. tit. 10"
    assert parsed.nodes[0].parent_cite is None
    title = next(node for node in parsed.nodes if node.cite == "N.J. Stat. Ann. tit. 10")
    assert title.level == "title"
    assert title.heading == "CIVIL RIGHTS"
    chapter = next(node for node in parsed.nodes if node.cite == "N.J. Stat. Ann. ch. 10:5")
    assert chapter.level == "chapter"
    assert chapter.parent_cite == title.cite
    section = next(item for item in parsed.sections if item.cite == "N.J. Stat. Ann. § 10:5-12")
    assert section.title == "Unlawful employment practices, discrimination"
    assert section.body.startswith("11. It shall be an unlawful employment practice")


def test_nj_cites_in_bill_text_are_canonical() -> None:
    # New Jersey bill text names the compiled statute after the public law:
    # "section 11 of P.L.1945, c.169 (C.10:5-12)".
    found = nj.CODE.cites_in_text(
        "section 11 of P.L.1945, c.169 (C.10:5-12), N.J.S.A. 10:5-12, and"
        " N.J. Stat. Ann. § 10:5-12; Fla. Stat. § 440.09 is another state's cite."
    )
    assert found == {"N.J. Stat. Ann. § 10:5-12"}


# --- South Carolina -----------------------------------------------------------------------------


def test_sc_plan_walks_every_chapter_of_each_title() -> None:
    units = _sc_units()
    assert len(units) == 21
    first = units[0]
    assert first.url == SC_CHAPTER
    assert first.kind == "chapter"
    assert first.group == "S.C. Code Ann. ch. 1-1"
    assert first.stamp is None


def test_sc_chapter_page_gives_title_chapter_article_and_sections() -> None:
    parsed = _sc_parsed()
    assert len(parsed.nodes) == 5
    assert len(parsed.sections) == 2
    assert [node.level for node in parsed.nodes] == [
        "title",
        "chapter",
        "article",
        "section",
        "section",
    ]
    section = parsed.sections[0]
    assert section.cite == "S.C. Code Ann. § 1-1-10"
    assert section.title == "Jurisdiction and boundaries of the State"
    assert section.body.startswith(
        "The sovereignty and jurisdiction of this State extends to all places within its bounds"
    )
    assert "HISTORY:" not in section.body
    assert "Editor's Note" not in section.body


def test_sc_cites_in_bill_text_are_canonical() -> None:
    # South Carolina H. 3001 (2025-2026): "under 1976 Code, Sec. 1-17-30"; the other form is
    # "Section 1-13-80 of the 1976 Code of Laws".
    found = sc.CODE.cites_in_text(
        "Section 1-13-80 of the 1976 Code of Laws is amended; under 1976 Code, Sec. 1-17-30;"
        " S.C. Code Ann. § 1-13-80. Fla. Stat. § 440.09 is another state's cite."
    )
    assert found == {"S.C. Code Ann. § 1-13-80", "S.C. Code Ann. § 1-17-30"}


# --- Utah --------------------------------------------------------------------------------------


def test_ut_plan_is_one_xml_for_each_title_with_its_version_stamp() -> None:
    units = _ut_units()
    assert len(units) == 2
    first = units[0]
    assert first.url == "https://le.utah.gov/xcode/Title34A/C34A_1800010118000101.xml"
    assert first.kind == "title"
    assert first.stamp == "C34A_1800010118000101"
    assert first.group == "Utah Code tit. 34A"


def test_ut_title_xml_gives_title_chapter_part_and_sections() -> None:
    parsed = _ut_parsed()
    assert len(parsed.nodes) == 7
    assert len(parsed.sections) == 3
    assert [node.cite for node in parsed.nodes[:4]] == [
        "Utah Code tit. 34A",
        "Utah Code ch. 34A-1",
        "Utah Code pt. 34A-1-1",
        "Utah Code § 34A-1-101",
    ]
    section = next(item for item in parsed.sections if item.cite == "Utah Code § 34A-5-106")
    assert section.title == (
        "Discriminatory or prohibited employment practices -- Permitted practices."
    )
    assert section.body.startswith(
        "(1) It is a discriminatory or prohibited employment practice to take an action"
    )


def test_ut_cites_in_bill_text_are_canonical() -> None:
    # Utah bills say "Section 34A-5-106 is amended to read", with the code name in the
    # introductory paragraph rather than beside every cite.
    found = ut.CODE.cites_in_text(
        "Section 34A-5-106 is amended to read; Utah Code Section 34A-5-106;"
        " Utah Code § 34A-5-106; Sections 34A-5-106 and 34A-5-107."
        " S.C. Code Ann. § 1-13-80 is another state's cite."
    )
    assert found == {"Utah Code § 34A-5-106", "Utah Code § 34A-5-107"}


# --- Iowa --------------------------------------------------------------------------------------


def test_ia_plan_is_one_xml_for_each_chapter() -> None:
    units = _ia_units()
    assert len(units) == 2
    first = units[0]
    assert (
        first.url == "https://www.legis.iowa.gov/docs/publications/ICC/2026/attachments/1_slim.xml"
    )
    assert first.kind == "chapter"
    assert first.stamp == "2026"
    assert first.group == "Iowa Code ch. 1"
    assert units[1].url.endswith("attachments/216_slim.xml")


def test_ia_chapter_xml_drops_history_references_and_footnotes() -> None:
    parsed = _ia_parsed()
    assert len(parsed.nodes) == 5
    assert len(parsed.sections) == 3
    title, chapter = parsed.nodes[0], parsed.nodes[1]
    assert title.cite == "Iowa Code tit. VI"
    assert title.heading == "HUMAN SERVICES"
    assert chapter.cite == "Iowa Code ch. 216"
    assert chapter.heading == "OFFICE OF CIVIL RIGHTS"
    assert chapter.parent_cite == title.cite
    section = next(item for item in parsed.sections if item.cite == "Iowa Code § 216.6")
    assert section.title == "Unfair employment practices."
    assert section.body.startswith("1. It shall be an unfair or discriminatory practice for any:")
    assert "2025 Acts" not in section.body
    assert "Referred to in" not in section.body


def test_ia_cites_in_bill_text_are_canonical() -> None:
    # Iowa bills say "Section 216.6, subsection 1, paragraph a, Code 2026, is amended to read";
    # the Code itself also writes "Iowa Code section 216.6".
    found = ia.CODE.cites_in_text(
        "Section 216.6, subsection 1, paragraph a, Code 2026, is amended;"
        " Iowa Code section 216.6; Iowa Code § 216.6."
        " Neb. Rev. Stat. § 48-1104 is another state's cite."
    )
    assert found == {"Iowa Code § 216.6"}


# --- the database ------------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel_k657"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def test_the_same_fixture_twice_writes_no_new_statutes(conn: Any) -> None:
    for abbr, (code, jurisdiction_id, parsed_for) in PARSED.items():
        assert code.jurisdiction_id == jurisdiction_id
        ensure_state(conn, abbr)
        run = Run(conn, code.source, "live", jurisdiction_id, commit_every=None)
        parsed = parsed_for()
        assert parsed.sections, f"{abbr}: no sections in the fixture"
        nodes = [(node, node.heading, "fixture", None, node.depth) for node in parsed.nodes]
        store.upsert_nodes_batch(conn, jurisdiction_id, nodes, run.id)
        sections = [(section, "fixture", None) for section in parsed.sections]
        first, _ = store.record_statutes_batch(conn, jurisdiction_id, sections, run.id)
        assert first == {
            "added": len(parsed.sections),
            "changed": 0,
            "unchanged": 0,
        }, abbr
        second, touched = store.record_statutes_batch(conn, jurisdiction_id, sections, run.id)
        assert second == {
            "added": 0,
            "changed": 0,
            "unchanged": len(parsed.sections),
        }, abbr
        assert touched == set()
        cur = conn.cursor()
        cur.execute(
            "select count(*) from core.statutes where jurisdiction_id = %s",
            (jurisdiction_id,),
        )
        assert cur.fetchone()[0] == len(parsed.sections)
