"""K-660: the Alabama, Missouri, South Dakota, New York, and Texas state code adapters.

Alabama and New York are not built: their sources refuse the read (decision 0670). The three
adapters here replay recorded files from the live source (`fixtures/k660_<xx>`); no test calls a
host (rule 14). The database test runs as kestrel_normalizer inside a transaction that is rolled
back.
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
from kestrel_ingest.statutes.states import FetchUnit, get_state, mo, registry, sd, tx

FIXTURES = Path(__file__).parent / "fixtures"
MO = "ocd-jurisdiction/country:us/state:mo/government"
SD = "ocd-jurisdiction/country:us/state:sd/government"
TX = "ocd-jurisdiction/country:us/state:tx/government"


def fixture(state: str, name: str) -> bytes:
    return (FIXTURES / f"k660_{state}" / name).read_bytes()


class _Raw:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload


class _Head:
    def __init__(self, stamp: str) -> None:
        self.last_modified = stamp
        self.etag = None


class _Client:
    """The two answers a plan reads: payloads by URL and one HEAD stamp."""

    def __init__(self, payloads: dict[str, bytes], stamp: str = "") -> None:
        self.payloads = payloads
        self.stamp = stamp

    def get(self, url: str) -> _Raw:
        return _Raw(self.payloads[url])

    def head(self, url: str) -> _Head:
        return _Head(self.stamp)


# --- the registry ------------------------------------------------------------------------------


def test_the_registry_finds_the_built_state_modules() -> None:
    assert get_state("mo") is mo.CODE
    assert get_state("sd") is sd.CODE
    assert get_state("tx") is tx.CODE
    assert registry()["mo"].jurisdiction_id == MO
    assert registry()["sd"].jurisdiction_id == SD
    assert registry()["tx"].jurisdiction_id == TX


# --- Missouri ----------------------------------------------------------------------------------


def _mo_plan() -> list[FetchUnit]:
    return mo.CODE.plan(_Client({mo.HOME: fixture("mo", "home.html")}))


def test_missouri_the_plan_lists_the_home_page_and_each_chapter() -> None:
    units = _mo_plan()
    kinds = [unit.kind for unit in units]
    assert kinds.count("chapters") == 1
    assert kinds.count("chapter") == 25
    chapter = next(unit for unit in units if unit.url.endswith("chapter=213"))
    assert chapter.group == "Mo. Rev. Stat. ch. 213"
    assert chapter.sort == 213


def test_missouri_the_home_page_gives_titles_and_chapter_headings() -> None:
    unit = next(unit for unit in _mo_plan() if unit.kind == "chapters")
    parsed = mo.CODE.parse(unit, fixture("mo", "home.html"))
    assert len(parsed.nodes) == 26
    title = parsed.nodes[0]
    assert title.level == "title"
    assert title.cite == "Mo. Rev. Stat. tit. XII"
    assert title.heading == "PUBLIC HEALTH AND WELFARE"
    chapter = next(node for node in parsed.nodes if node.cite == "Mo. Rev. Stat. ch. 213")
    assert chapter.level == "chapter"
    assert chapter.parent_cite == "Mo. Rev. Stat. tit. XII"
    assert chapter.heading == "Human Rights"
    assert chapter.depth == 1


def test_missouri_one_chapter_parses_its_sections() -> None:
    unit = next(unit for unit in _mo_plan() if unit.url.endswith("chapter=213"))
    parsed = mo.CODE.parse(unit, fixture("mo", "chapter213.html"))
    assert len(parsed.nodes) == len(parsed.sections) == 2
    first = parsed.nodes[0]
    assert first.level == "section"
    assert first.cite == "Mo. Rev. Stat. § 213.010"
    assert first.parent_cite == "Mo. Rev. Stat. ch. 213"
    assert first.heading == "Definitions"
    assert first.depth == 2
    section = parsed.sections[0]
    assert section.cite == first.cite
    assert section.body.startswith("As used in this chapter, the following terms shall mean")
    assert "(L. 1959" not in section.body


def test_missouri_bill_text_cites_are_canonical() -> None:
    found = mo.CODE.cites_in_text(
        "Section 213.010, RSMo, is amended to read as follows; RSMo § 213.025;"
        " Mo. Rev. Stat. § 213.030; Fla. Stat. § 440.09; ORS 659A.030."
    )
    assert found == {
        "Mo. Rev. Stat. § 213.010",
        "Mo. Rev. Stat. § 213.025",
        "Mo. Rev. Stat. § 213.030",
    }


# --- South Dakota ------------------------------------------------------------------------------


def _sd_plan() -> list[FetchUnit]:
    return sd.CODE.plan(
        _Client(
            {
                sd.TITLES: fixture("sd", "titles.json"),
                sd.LAST: fixture("sd", "last.json"),
            }
        )
    )


def test_south_dakota_the_plan_names_titles_and_stamps_them() -> None:
    units = _sd_plan()
    assert len(units) == 3
    assert [unit.group for unit in units] == [
        "S.D. Codified Laws tit. 1",
        "S.D. Codified Laws tit. 19",
        "S.D. Codified Laws tit. 20",
    ]
    assert units[0].stamp == "2026-12-01T00:00:00-06:00"
    assert units[0].url == "https://sdlegislature.gov/api/Statutes/1.html?all=true"


def test_south_dakota_one_title_parses_its_chapters_and_sections() -> None:
    unit = next(unit for unit in _sd_plan() if unit.url.endswith("20.html?all=true"))
    parsed = sd.CODE.parse(unit, fixture("sd", "title20.html"))
    assert len(parsed.nodes) == 5
    assert len(parsed.sections) == 3
    title = parsed.nodes[0]
    assert title.cite == "S.D. Codified Laws tit. 20"
    assert title.heading == "PERSONAL RIGHTS AND OBLIGATIONS"
    chapter = next(node for node in parsed.nodes if node.level == "chapter")
    assert chapter.cite == "S.D. Codified Laws ch. 20-13"
    assert chapter.parent_cite == "S.D. Codified Laws tit. 20"
    assert chapter.heading == "HUMAN RIGHTS"
    first = parsed.sections[0]
    assert first.cite == "S.D. Codified Laws § 20-13-1"
    assert first.title == "Definitions"
    assert first.body.startswith("Terms used in this chapter mean")
    assert "Source:" not in first.body


def test_south_dakota_bill_text_cites_are_canonical() -> None:
    found = sd.CODE.cites_in_text(
        "SDCL 20-13-10; S.D. Codified Laws § 20-13-1.1;"
        " section 20-13-2 of the South Dakota Codified Laws; Fla. Stat. § 440.09."
    )
    assert found == {
        "S.D. Codified Laws § 20-13-10",
        "S.D. Codified Laws § 20-13-1.1",
        "S.D. Codified Laws § 20-13-2",
    }


# --- Texas -------------------------------------------------------------------------------------


def _tx_plan() -> list[FetchUnit]:
    return tx.CODE.plan(
        _Client(
            {tx.CODES_JSON: fixture("tx", "codes.json")},
            stamp="Fri, 13 Nov 2026 12:00:00 GMT",
        )
    )


def test_texas_the_plan_lists_one_zip_per_code_and_skips_the_constitution() -> None:
    units = _tx_plan()
    assert [unit.group for unit in units] == [
        "Tex. Gov't Code",
        "Tex. Health & Safety Code",
        "Tex. Lab. Code",
    ]
    assert units[-1].url == "https://tcss.legis.texas.gov/resources/Zips/LA.htm.zip"
    assert units[-1].stamp == "Fri, 13 Nov 2026 12:00:00 GMT"


def test_texas_one_code_zip_parses_its_chapters_and_sections() -> None:
    unit = next(unit for unit in _tx_plan() if unit.url.endswith("LA.htm.zip"))
    parsed = tx.CODE.parse(unit, fixture("tx", "la.zip"))
    assert len(parsed.nodes) == 5
    assert len(parsed.sections) == 3
    code = parsed.nodes[0]
    assert code.level == "title"
    assert code.cite == "Tex. Lab. Code"
    assert code.heading == "Labor Code"
    chapter = next(node for node in parsed.nodes if node.level == "chapter")
    assert chapter.cite == "Tex. Lab. Code ch. 21"
    assert chapter.parent_cite == "Tex. Lab. Code"
    assert chapter.heading == "EMPLOYMENT DISCRIMINATION"
    first = parsed.sections[0]
    assert first.cite == "Tex. Lab. Code § 21.001"
    assert first.title == "PURPOSES."
    assert first.body.startswith("The general purposes of this chapter are to:")
    assert "Added by Acts" not in first.body


def test_texas_bill_text_cites_are_canonical() -> None:
    found = tx.CODE.cites_in_text(
        "SECTION 1. Section 21.051, Labor Code, is amended to read as follows;"
        " Section 71.02(a), Penal Code; Chapter 522, Business & Commerce Code;"
        " Tex. Lab. Code § 21.052; Fla. Stat. § 440.09; ORS 659A.030."
    )
    assert found == {
        "Tex. Lab. Code § 21.051",
        "Tex. Penal Code § 71.02",
        "Tex. Bus. & Com. Code ch. 522",
        "Tex. Lab. Code § 21.052",
    }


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


def _twice(
    conn: Any, abbr: str, jurisdiction: str, source: str, unit: FetchUnit, payload: bytes
) -> None:
    ensure_state(conn, abbr)
    run = Run(conn, source, "live", jurisdiction, commit_every=None)
    parsed = registry()[abbr].parse(unit, payload)
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    sections = [(section, unit.url, None) for section in parsed.sections]
    assert store.upsert_nodes_batch(conn, jurisdiction, nodes, run.id)["added"] == len(nodes)
    first, _ = store.record_statutes_batch(conn, jurisdiction, sections, run.id)
    assert first == {"added": len(sections), "changed": 0, "unchanged": 0}
    second, touched = store.record_statutes_batch(conn, jurisdiction, sections, run.id)
    assert second == {"added": 0, "changed": 0, "unchanged": len(sections)}
    assert touched == set()
    cur = conn.cursor()
    cur.execute("select count(*) from core.statutes where jurisdiction_id = %s", (jurisdiction,))
    assert cur.fetchone()[0] == len(sections)


def test_missouri_the_same_chapter_twice_writes_no_new_statutes(conn: Any) -> None:
    unit = next(unit for unit in _mo_plan() if unit.url.endswith("chapter=213"))
    _twice(conn, "mo", MO, mo.CODE.source, unit, fixture("mo", "chapter213.html"))


def test_south_dakota_the_same_title_twice_writes_no_new_statutes(conn: Any) -> None:
    unit = next(unit for unit in _sd_plan() if unit.url.endswith("20.html?all=true"))
    _twice(conn, "sd", SD, sd.CODE.source, unit, fixture("sd", "title20.html"))


def test_texas_the_same_code_twice_writes_no_new_statutes(conn: Any) -> None:
    unit = next(unit for unit in _tx_plan() if unit.url.endswith("LA.htm.zip"))
    _twice(conn, "tx", TX, tx.CODE.source, unit, fixture("tx", "la.zip"))
