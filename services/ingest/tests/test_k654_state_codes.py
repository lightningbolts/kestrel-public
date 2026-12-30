"""K-654: the Oregon, Alaska, Vermont, Wyoming, and New Hampshire state code adapters.

The parser tests replay recorded files from each official source (fixtures/k654_<xx>); no test
calls a source (rule 14). The database test runs as kestrel_normalizer inside a transaction that
is rolled back, like the West Virginia test.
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
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import FetchUnit, get_state, registry

FIXTURES = Path(__file__).parent / "fixtures"

STATES = {
    "or": (
        "https://www.oregonlegislature.gov",
        "ocd-jurisdiction/country:us/state:or/government",
    ),
    "ak": (
        "https://www.akleg.gov",
        "ocd-jurisdiction/country:us/state:ak/government",
    ),
    "vt": (
        "https://legislature.vermont.gov",
        "ocd-jurisdiction/country:us/state:vt/government",
    ),
    "wy": (
        "https://wyoleg.gov",
        "ocd-jurisdiction/country:us/state:wy/government",
    ),
    "nh": (
        "https://gc.nh.gov",
        "ocd-jurisdiction/country:us/state:nh/government",
    ),
}


def fixture(abbr: str, name: str) -> bytes:
    return (FIXTURES / f"k654_{abbr}" / name).read_bytes()


def parsed(abbr: str) -> tuple[Any, FetchUnit, Any]:
    code = get_state(abbr)
    assert code is not None
    url, kind, name = UNITS[abbr]
    unit = FetchUnit(url=url, kind=kind)
    return code, unit, code.parse(unit, fixture(abbr, name))


UNITS: dict[str, tuple[str, str, str]] = {
    "or": (
        "https://www.oregonlegislature.gov/bills_laws/ors/ors659A.html",
        "chapter",
        "chapter659a.html",
    ),
    "ak": (
        "https://www.akleg.gov/basis/statutes.asp?media=print&secStart=18.80.000&secEnd=18.80.999",
        "chapter",
        "chapter18-80.html",
    ),
    "vt": (
        "https://legislature.vermont.gov/statutes/fullchapter/21/005",
        "chapter",
        "fullchapter21-005.html",
    ),
    "wy": (
        "https://wyoleg.gov/statutes/compress/Title27.pdf",
        "title",
        "Title27.pdf",
    ),
    "nh": (
        "https://gc.nh.gov/rsa/html/XXXI/354-A/354-A-7.htm",
        "section",
        "section354a7.html",
    ),
}


def test_the_registry_finds_every_state_module() -> None:
    for abbr, (_host, jurisdiction) in STATES.items():
        code = get_state(abbr)
        assert code is not None, abbr
        assert registry()[abbr] is code
        assert code.jurisdiction_id == jurisdiction


def test_oregon_chapter_parses_into_the_expected_tree() -> None:
    _code, _unit, got = parsed("or")
    assert len(got.nodes) == 12
    assert len(got.sections) == 11
    chapter = got.nodes[0]
    assert chapter.level == "chapter"
    assert chapter.cite == "ORS 659A"
    assert chapter.heading.startswith("Unlawful Discrimination in Employment")
    assert chapter.parent_cite is None
    first = got.sections[0]
    assert first.cite == "ORS 659A.001"
    assert first.title == "Definitions."
    assert first.body.startswith("As used in this chapter:")
    node = got.nodes[1]
    assert node.parent_cite == "ORS 659A"
    assert node.official_url.endswith("ors659A.html#659A.001")
    assert not any("Note:" in section.body for section in got.sections)


def test_alaska_title_and_chapter_parse() -> None:
    code = get_state("ak")
    assert code is not None
    title_unit = FetchUnit(
        url="https://www.akleg.gov/basis/statutes.asp?media=js&type=TOC&title=18",
        kind="chapters",
    )
    title = code.parse(title_unit, fixture("ak", "title18.html"))
    assert len(title.nodes) == 44
    assert title.sections == []
    assert title.nodes[0].cite == "Alaska Stat. tit. 18"
    assert title.nodes[0].heading == "Health, Safety, Housing, Human Rights, and Public Defender."
    first_chapter = title.nodes[1]
    assert first_chapter.cite == "Alaska Stat. ch. 18.05"
    assert first_chapter.parent_cite == "Alaska Stat. tit. 18"
    assert first_chapter.heading == "Administration of Public Health and Related Laws."

    _code, _unit, chapter = parsed("ak")
    assert len(chapter.nodes) == len(chapter.sections) == 27
    first = chapter.sections[0]
    assert first.cite == "Alaska Stat. § 18.80.010"
    assert first.title == "Creation."
    assert first.body.startswith("There is created in the office of the governor")
    assert any(s.cite == "Alaska Stat. § 18.80.220" for s in chapter.sections)


def test_vermont_full_chapter_parses_into_the_expected_tree() -> None:
    _code, _unit, got = parsed("vt")
    assert len(got.nodes) == 7
    assert len(got.sections) == 5
    assert got.nodes[0].cite == "Vt. Stat. Ann. tit. 21"
    assert got.nodes[0].heading == "Labor"
    assert got.nodes[1].cite == "Vt. Stat. Ann. tit. 21, ch. 005"
    assert got.nodes[1].heading == "Employment Practices"
    first = got.sections[0]
    assert first.cite == "Vt. Stat. Ann. tit. 21, § 495"
    assert first.title == "Unlawful employment practice"
    assert first.body.startswith("(a) It shall be unlawful employment practice")
    assert "Added 1985" not in first.body


def test_wyoming_title_pdf_parses_into_the_expected_tree() -> None:
    _code, _unit, got = parsed("wy")
    assert len(got.nodes) == 8
    assert len(got.sections) == 6
    assert got.nodes[0].cite == "Wyo. Stat. tit. 27"
    assert got.nodes[0].heading == "LABOR AND EMPLOYMENT"
    assert got.nodes[1].cite == "Wyo. Stat. ch. 27-1"
    assert got.nodes[1].heading == "GENERAL PROVISIONS"
    first = got.sections[0]
    assert first.cite == "Wyo. Stat. § 27-1-101"
    assert first.title == '"Manufacturing establishment" defined; "person" defined.'
    assert first.body.startswith("Manufacturing establishments, as those words are used")


def test_new_hampshire_section_parses_into_the_expected_tree() -> None:
    _code, _unit, got = parsed("nh")
    assert len(got.nodes) == 3
    assert len(got.sections) == 1
    assert got.nodes[0].cite == "N.H. Rev. Stat. Ann. tit. XXXI"
    assert got.nodes[0].heading == "TRADE AND COMMERCE"
    assert got.nodes[1].cite == "N.H. Rev. Stat. Ann. ch. 354-A"
    assert got.nodes[1].heading == "STATE COMMISSION FOR HUMAN RIGHTS"
    section = got.sections[0]
    assert section.cite == "N.H. Rev. Stat. Ann. § 354-A:7"
    assert section.title == "Unlawful Discriminatory Practices."
    assert section.body.startswith("It shall be an unlawful discriminatory practice:")
    assert "Source." not in section.body


CITES: dict[str, tuple[str, set[str]]] = {
    "or": (
        "ORS 659A.030 is amended; ORS 659A.030(1) and section 1.001 of the Oregon Revised "
        "Statutes. RCW 49.60.180 is another state's code.",
        {"ORS 659A.030", "ORS 1.001"},
    ),
    "ak": (
        "AS 18.80.220 is amended; Alaska Stat. § 18.80.220 and section 18.80.100 of the Alaska "
        "Statutes. ORS 659A.030 is another state's code.",
        {"Alaska Stat. § 18.80.220", "Alaska Stat. § 18.80.100"},
    ),
    "vt": (
        "21 V.S.A. § 495 is amended; Vt. Stat. Ann. tit. 21, § 496 and section 497 of title 21. "
        "RSA 354-A:7 is another state's code.",
        {
            "Vt. Stat. Ann. tit. 21, § 495",
            "Vt. Stat. Ann. tit. 21, § 496",
            "Vt. Stat. Ann. tit. 21, § 497",
        },
    ),
    "wy": (
        "W.S. 27-9-105 is amended; Wyo. Stat. Ann. § 27-9-106 and section 27-9-101 of the "
        "Wyoming Statutes. ORS 659A.030 is another state's code.",
        {
            "Wyo. Stat. § 27-9-105",
            "Wyo. Stat. § 27-9-106",
            "Wyo. Stat. § 27-9-101",
        },
    ),
    "nh": (
        "RSA 354-A:7 is amended; N.H. Rev. Stat. Ann. § 354-A:8 and section 354-A:9. "
        "Vt. Stat. Ann. tit. 21, § 495 is another state's code.",
        {
            "N.H. Rev. Stat. Ann. § 354-A:7",
            "N.H. Rev. Stat. Ann. § 354-A:8",
            "N.H. Rev. Stat. Ann. § 354-A:9",
        },
    ),
}


@pytest.mark.parametrize("abbr", sorted(CITES))
def test_cites_in_bill_text_are_canonical(abbr: str) -> None:
    code = get_state(abbr)
    assert code is not None
    text, expected = CITES[abbr]
    assert code.cites_in_text(text) == expected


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


@pytest.mark.parametrize("abbr", sorted(UNITS))
def test_the_same_fixture_twice_writes_no_new_statutes(conn: Any, abbr: str) -> None:
    code = get_state(abbr)
    assert code is not None
    ensure_state(conn, abbr)
    run = Run(conn, code.source, "live", code.jurisdiction_id, commit_every=None)
    _code, unit, parsed_result = parsed(abbr)
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed_result.nodes]
    assert store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id) == {
        "added": len(nodes),
        "changed": 0,
        "unchanged": 0,
    }
    sections = [(section, unit.url, None) for section in parsed_result.sections]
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
