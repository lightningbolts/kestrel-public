"""K-656: the Montana, Nevada, New Mexico, Connecticut, and Massachusetts code adapters.

The parser tests replay recorded files from the live sites (fixtures/k656_*); no test calls a
source (rule 14). The database test runs as kestrel_normalizer inside a transaction that is
rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import FetchUnit, ct, get_state, ma, mt, nm, nv, registry

FIXTURES = Path(__file__).parent / "fixtures"

MT = "ocd-jurisdiction/country:us/state:mt/government"
NV = "ocd-jurisdiction/country:us/state:nv/government"
NM = "ocd-jurisdiction/country:us/state:nm/government"
CT = "ocd-jurisdiction/country:us/state:ct/government"
MA = "ocd-jurisdiction/country:us/state:ma/government"


class _Client:
    """A fetcher that answers the recorded fixtures by exact URL."""

    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages

    def get(self, url: str) -> RawObject:
        return RawObject(1, url, b"", self.pages[url])


def fixture(state: str, name: str) -> bytes:
    return (FIXTURES / f"k656_{state}" / name).read_bytes()


def _client(state: str, pages: dict[str, str]) -> _Client:
    return _Client({url: fixture(state, name) for url, name in pages.items()})


def _mt_plan() -> list[FetchUnit]:
    return mt.CODE.plan(
        _client(
            "mt",
            {
                mt.ROOT: "index.html",
                "https://mca.legmt.gov/bills/mca/title_0390/chapters_index.html": (
                    "title_0390.html"
                ),
                "https://mca.legmt.gov/bills/mca/title_0390/chapter_0510/parts_index.html": (
                    "chapter_0510.html"
                ),
                "https://mca.legmt.gov/bills/mca/title_0390/chapter_0510/part_0010/"
                "sections_index.html": "part_0010.html",
            },
        )
    )


def _nv_plan() -> list[FetchUnit]:
    return nv.CODE.plan(_client("nv", {nv.HOME: "index.html"}))


def _ct_plan() -> list[FetchUnit]:
    return ct.CODE.plan(
        _client(
            "ct",
            {
                ct.ROOT: "titles.html",
                "https://www.cga.ct.gov/current/pub/title_31.htm": "title31.html",
            },
        )
    )


_MA_CHAPTERS = (
    "https://malegislature.gov/Laws/GeneralLaws/GetChaptersForTitle?partId=1&titleId=21&code=XXI"
)


def _ma_plan() -> list[FetchUnit]:
    return ma.CODE.plan(
        _client(
            "ma",
            {
                ma.ROOT: "index.html",
                f"{ma.ROOT}/PartI": "partI.html",
                _MA_CHAPTERS: "chapters_titleXXI.html",
                f"{ma.ROOT}/PartI/TitleXXI/Chapter151B": "chapter151B.html",
            },
        )
    )


def _nm_plan() -> list[FetchUnit]:
    return nm.CODE.plan(
        _client(
            "nm",
            {
                nm.NAV: "nav1.html",
                f"{nm.BASE}/nav_date.do?iframe=true&page=2": "nav2.html",
            },
        )
    )


# --- the registry -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("abbr", "code", "jurisdiction"),
    [
        ("mt", mt.CODE, MT),
        ("nv", nv.CODE, NV),
        ("nm", nm.CODE, NM),
        ("ct", ct.CODE, CT),
        ("ma", ma.CODE, MA),
    ],
)
def test_the_registry_finds_each_state_module(abbr: str, code: Any, jurisdiction: str) -> None:
    assert get_state(abbr) is code
    assert registry()[abbr].jurisdiction_id == jurisdiction


# --- the plans --------------------------------------------------------------------------------


def test_montana_plans_each_section_page_from_the_indexes() -> None:
    units = _mt_plan()
    assert len(units) == 2
    assert {unit.kind for unit in units} == {"section"}
    assert units[0].url.endswith("/0390-0510-0010-0010.html")
    assert units[1].url.endswith("/0390-0510-0010-0020.html")
    assert all(unit.stamp is None for unit in units)


def test_nevada_plans_the_index_and_one_page_per_chapter() -> None:
    units = _nv_plan()
    assert [unit.kind for unit in units] == ["index", "chapter"]
    chapter = units[1]
    assert chapter.url == "https://www.leg.state.nv.us/NRS/NRS-613.html"
    assert chapter.group == "Nev. Rev. Stat. tit. 53"


def test_connecticut_plans_titles_title_pages_and_chapters() -> None:
    units = _ct_plan()
    assert [unit.kind for unit in units] == ["titles", "title", "chapter"]
    assert units[2].url == "https://www.cga.ct.gov/current/pub/chap_557.htm"


def test_massachusetts_plans_parts_titles_chapter_lists_and_sections() -> None:
    units = _ma_plan()
    kinds = [unit.kind for unit in units]
    assert kinds.count("index") == 1
    assert kinds.count("part") == 1
    assert kinds.count("chapters") == 1
    assert kinds.count("section") == 12
    section = next(unit for unit in units if unit.kind == "section")
    assert section.url.endswith("/Chapter151B/Section1")
    assert section.group == "Mass. Gen. Laws ch. 151B"


def test_new_mexico_plans_one_pdf_per_chapter() -> None:
    units = _nm_plan()
    assert len(units) == 1
    assert units[0].kind == "chapter"
    assert units[0].url == "https://nmonesource.com/nmos/nmsa-unanno/en/18528/1/document.do"
    assert units[0].group == "N.M. Stat. Ann. ch. 28"


# --- the parsers ------------------------------------------------------------------------------


def test_montana_section_page_parses_the_whole_path() -> None:
    unit = _mt_plan()[0]
    parsed = mt.CODE.parse(unit, fixture("mt", "section.html"))
    assert [node.level for node in parsed.nodes] == ["title", "chapter", "part", "section"]
    section = parsed.nodes[-1]
    assert section.cite == "Mont. Code Ann. § 39-51-101"
    assert section.parent_cite == "Mont. Code Ann. ch. 39-51, part 1"
    assert section.heading == "Short Title"
    assert section.official_url == unit.url
    assert len(parsed.sections) == 1
    assert parsed.sections[0].cite == section.cite
    assert parsed.sections[0].body.startswith("This chapter shall be known and may be cited as the")


def test_nevada_index_and_chapter_pages_parse_titles_and_sections() -> None:
    index, chapter = _nv_plan()
    titles = nv.CODE.parse(index, fixture("nv", "index.html"))
    assert [(node.level, node.cite, node.heading) for node in titles.nodes] == [
        ("title", "Nev. Rev. Stat. tit. 53", "LABOR AND INDUSTRIAL RELATIONS")
    ]
    parsed = nv.CODE.parse(chapter, fixture("nv", "chapter613.html"))
    assert [node.level for node in parsed.nodes] == ["chapter", "section", "section"]
    assert parsed.nodes[0].cite == "Nev. Rev. Stat. ch. 613"
    assert parsed.nodes[0].heading == "EMPLOYMENT PRACTICES"
    first = parsed.sections[0]
    assert first.cite == "Nev. Rev. Stat. § 613.330"
    assert first.title.startswith("Unlawful employment practices: Discrimination")
    assert first.body.startswith("1. Except as otherwise provided in NRS 613.350")


def test_connecticut_titles_title_and_chapter_pages_parse_the_tree() -> None:
    titles_unit, title_unit, chapter_unit = _ct_plan()
    titles = ct.CODE.parse(titles_unit, fixture("ct", "titles.html"))
    assert [(node.level, node.cite, node.heading) for node in titles.nodes] == [
        ("title", "Conn. Gen. Stat. tit. 31", "Labor")
    ]
    title = ct.CODE.parse(title_unit, fixture("ct", "title31.html"))
    assert [(node.level, node.cite, node.parent_cite) for node in title.nodes] == [
        ("chapter", "Conn. Gen. Stat. ch. 557", "Conn. Gen. Stat. tit. 31")
    ]
    parsed = ct.CODE.parse(chapter_unit, fixture("ct", "chapter557.html"))
    assert len(parsed.sections) == 4
    first = parsed.sections[0]
    assert first.cite == "Conn. Gen. Stat. § 31-12"
    assert first.title == (
        "Hours of labor of minors in manufacturing or mechanical establishments."
    )
    assert first.body.startswith("(a) No person under the age of eighteen years")


def test_massachusetts_index_part_chapter_and_section_pages_parse_the_tree() -> None:
    plan = _ma_plan()
    index = next(unit for unit in plan if unit.kind == "index")
    part = next(unit for unit in plan if unit.kind == "part")
    chapters = next(unit for unit in plan if unit.kind == "chapters")
    section_unit = next(unit for unit in plan if unit.kind == "section")
    parts = ma.CODE.parse(index, fixture("ma", "index.html"))
    assert [(node.level, node.cite, node.heading) for node in parts.nodes] == [
        ("part", "Mass. Gen. Laws pt. I", "ADMINISTRATION OF THE GOVERNMENT")
    ]
    titles = ma.CODE.parse(part, fixture("ma", "partI.html"))
    assert [(node.level, node.cite, node.parent_cite) for node in titles.nodes] == [
        ("title", "Mass. Gen. Laws tit. XXI", "Mass. Gen. Laws pt. I")
    ]
    chapters_parsed = ma.CODE.parse(chapters, fixture("ma", "chapters_titleXXI.html"))
    assert [(node.level, node.cite) for node in chapters_parsed.nodes] == [
        ("chapter", "Mass. Gen. Laws ch. 151B")
    ]
    parsed = ma.CODE.parse(section_unit, fixture("ma", "section4.html"))
    assert [(node.level, node.cite) for node in parsed.nodes] == [
        ("section", "Mass. Gen. Laws ch. 151B, § 4")
    ]
    section = parsed.sections[0]
    assert section.title == "Unlawful practices"
    assert section.body.startswith("Section 4. It shall be an unlawful practice:")


def test_new_mexico_chapter_pdf_parses_articles_and_sections() -> None:
    unit = _nm_plan()[0]
    parsed = nm.CODE.parse(unit, fixture("nm", "chapter28.pdf"))
    assert [node.level for node in parsed.nodes] == [
        "chapter",
        "article",
        "section",
        "section",
    ]
    assert parsed.nodes[0].cite == "N.M. Stat. Ann. ch. 28"
    assert parsed.nodes[0].heading == "Human Rights"
    assert len(parsed.sections) == 2
    first = parsed.sections[0]
    assert first.cite == "N.M. Stat. Ann. § 28-1-1"
    assert first.title == "Short title."
    assert first.body.startswith(
        'Chapter 28, Article 1 NMSA 1978 may be cited as the "Human Rights Act"'
    )


# --- bill-text cites --------------------------------------------------------------------------


def test_montana_cites_in_bill_text_are_canonical() -> None:
    found = mt.CODE.cites_in_text(
        "Section 49-2-303, MCA, is amended; see Mont. Code Ann. § 49-2-304; 49-2-305, MCA."
    )
    assert found == {
        "Mont. Code Ann. § 49-2-303",
        "Mont. Code Ann. § 49-2-304",
        "Mont. Code Ann. § 49-2-305",
    }
    assert mt.CODE.cites_in_text("section 440.09, Florida Statutes") == set()


def test_nevada_cites_in_bill_text_are_canonical() -> None:
    found = nv.CODE.cites_in_text(
        "NRS 613.330 and section 613.333 of NRS; Nev. Rev. Stat. § 613.350; NRS ch. 613."
    )
    assert found == {
        "Nev. Rev. Stat. § 613.330",
        "Nev. Rev. Stat. § 613.333",
        "Nev. Rev. Stat. § 613.350",
        "Nev. Rev. Stat. ch. 613",
    }
    assert nv.CODE.cites_in_text("section 440.09, Florida Statutes") == set()


def test_new_mexico_cites_in_bill_text_are_canonical() -> None:
    found = nm.CODE.cites_in_text(
        "Section 28-1-7 NMSA 1978 is amended; N.M. Stat. Ann. § 28-1-7.1; "
        "section 28-1-8 of the NMSA."
    )
    assert found == {
        "N.M. Stat. Ann. § 28-1-7",
        "N.M. Stat. Ann. § 28-1-7.1",
        "N.M. Stat. Ann. § 28-1-8",
    }
    assert nm.CODE.cites_in_text("NRS 613.330") == set()


def test_connecticut_cites_in_bill_text_are_canonical() -> None:
    found = ct.CODE.cites_in_text(
        "Conn. Gen. Stat. § 31-12 and section 31-13; section 31-14 and section 31-15; chapter 557."
    )
    assert found == {
        "Conn. Gen. Stat. § 31-12",
        "Conn. Gen. Stat. § 31-13",
        "Conn. Gen. Stat. § 31-14",
        "Conn. Gen. Stat. § 31-15",
        "Conn. Gen. Stat. ch. 557",
    }
    assert ct.CODE.cites_in_text("section 440.09, Florida Statutes") == set()


def test_massachusetts_cites_in_bill_text_are_canonical() -> None:
    found = ma.CODE.cites_in_text(
        "section 4 of chapter 151B of the General Laws; chapter 149 of the General Laws; "
        "MGL c. 151B, § 4; Mass. Gen. Laws ch. 149, § 148."
    )
    assert found == {
        "Mass. Gen. Laws ch. 151B",
        "Mass. Gen. Laws ch. 151B, § 4",
        "Mass. Gen. Laws ch. 149",
        "Mass. Gen. Laws ch. 149, § 148",
    }
    assert ma.CODE.cites_in_text("section 440.09, Florida Statutes") == set()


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


def _case(abbr: str, unit: FetchUnit, file: str) -> tuple[Any, FetchUnit, bytes]:
    code = registry()[abbr]
    return code, unit, fixture(abbr, file)


@pytest.mark.parametrize(
    "abbr",
    ["mt", "nv", "nm", "ct", "ma"],
)
def test_the_same_fixture_twice_writes_no_new_statutes(conn: Any, abbr: str) -> None:
    cases = {
        "mt": lambda: _case("mt", _mt_plan()[0], "section.html"),
        "nv": lambda: _case(
            "nv", next(unit for unit in _nv_plan() if unit.kind == "chapter"), "chapter613.html"
        ),
        "nm": lambda: _case("nm", _nm_plan()[0], "chapter28.pdf"),
        "ct": lambda: _case(
            "ct", next(unit for unit in _ct_plan() if unit.kind == "chapter"), "chapter557.html"
        ),
        "ma": lambda: _case(
            "ma", next(unit for unit in _ma_plan() if unit.kind == "section"), "section4.html"
        ),
    }
    code, unit, payload = cases[abbr]()
    ensure_state(conn, abbr)
    run = Run(conn, code.source, "live", code.jurisdiction_id)
    parsed = code.parse(unit, payload)
    assert parsed.sections
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    first_nodes = store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id)
    assert first_nodes["added"] == len(parsed.nodes)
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
