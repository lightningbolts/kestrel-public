"""K-653: the Florida, North Dakota, Colorado, Michigan, and District of Columbia code adapters.

Every parser test replays a recorded fixture (fixtures/k653_*); no test calls the source (rule
14). The database tests run as kestrel_normalizer inside a transaction that is rolled back.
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
from kestrel_ingest.statutes.states import (
    FetchUnit,
    co,
    dc,
    fl,
    get_state,
    mi,
    nd,
    registry,
)

FIXTURES = Path(__file__).parent / "fixtures"

ND_UNIT = FetchUnit(url=nd.JSON, kind="code")
CO_UNIT = FetchUnit(url=co.ZIP, kind="code")
MI_UNIT = FetchUnit(url="https://legislature.mi.gov/documents/mcl/Chapter%2037.xml", kind="chapter")


def fixture(directory: str, name: str) -> bytes:
    return (FIXTURES / directory / name).read_bytes()


class _Answer:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload


class _Head:
    status = 200
    last_modified = "Tue, 01 Dec 2026 20:12:43 GMT"
    etag = '"index-etag"'

    def head(self, url: str) -> _Head:
        return self


class _Plan:
    """A loader's plan-time client: pages by URL and an optional HEAD."""

    def __init__(self, pages: dict[str, bytes], *, head: bool = False) -> None:
        self.pages = pages
        self.client = _Head() if head else None

    def get(self, url: str) -> RawObject:
        if "Title_Request" in url:
            payload = self.pages["title"]
        else:
            payload = self.pages["index"]
        return RawObject(1, url, b"", payload)


def _fl_unit() -> FetchUnit:
    return fl.CODE.plan(
        _Plan(
            {
                "index": fixture("k653_fl", "index.html"),
                "title": fixture("k653_fl", "title31.html"),
            }
        )
    )[0]


def _dc_unit() -> FetchUnit:
    return dc.CODE.plan(_Plan({"index": fixture("k1190_dc", "branches.json")}))[0]


def test_the_registry_finds_every_new_state_module() -> None:
    found = registry()
    for module in (fl, nd, co, mi, dc):
        assert get_state(module.CODE.abbr) is module.CODE
        assert found[module.CODE.abbr].jurisdiction_id == module.CODE.jurisdiction_id


def test_each_plan_names_its_units_and_change_marker() -> None:
    fl_units = fl.CODE.plan(
        _Plan(
            {
                "index": fixture("k653_fl", "index.html"),
                "title": fixture("k653_fl", "title31.html"),
            }
        )
    )
    assert [u.group for u in fl_units] == [
        "Fla. Stat. ch. 440",
        "Fla. Stat. ch. 443",
        "Fla. Stat. ch. 447",
    ]
    assert {u.stamp for u in fl_units} == {"2026"}
    assert fl_units[0].url.endswith("/0440/0440.html")

    nd_unit = nd.CODE.plan(_Plan({}, head=True))[0]
    assert nd_unit.url == nd.JSON
    assert nd_unit.stamp == _Head.last_modified

    co_unit = co.CODE.plan(_Plan({}, head=True))[0]
    assert co_unit.url == co.ZIP
    assert co_unit.stamp == _Head.last_modified

    mi_units = mi.CODE.plan(_Plan({"index": fixture("k653_mi", "listing.html")}))
    assert [u.group for u in mi_units] == ["Mich. Comp. Laws ch. 37", "Mich. Comp. Laws ch. 38"]
    assert mi_units[0].stamp == "2026-02-06T19:12"

    dc_units = dc.CODE.plan(_Plan({"index": fixture("k1190_dc", "branches.json")}))
    assert len(dc_units) == 1
    assert dc_units[0].stamp == "c7cc2f89d05667ca0e806ee95d742c9e509e10f5"
    assert dc_units[0].url == dc.archive_url(dc_units[0].stamp)


def test_florida_chapter_page_parses_its_sections() -> None:
    parsed = fl.CODE.parse(_fl_unit(), fixture("k653_fl", "chapter440.html"))
    assert len(parsed.nodes) == 5
    assert len(parsed.sections) == 3
    title, chapter, first = parsed.nodes[0], parsed.nodes[1], parsed.nodes[2]
    assert title.cite == "Fla. Stat. tit. XXXI"
    assert title.heading == "LABOR"
    assert chapter.cite == "Fla. Stat. ch. 440"
    assert chapter.heading == "WORKERS’ COMPENSATION"
    assert chapter.parent_cite == title.cite
    assert first.cite == "Fla. Stat. § 440.09"
    assert first.heading == "Coverage."
    assert first.parent_cite == chapter.cite
    assert parsed.sections[0].body.startswith(
        "(1) The employer must pay compensation or furnish benefits"
    )


def test_north_dakota_export_parses_titles_chapters_and_sections() -> None:
    parsed = nd.CODE.parse(ND_UNIT, fixture("k653_nd", "century_code.json"))
    assert len(parsed.nodes) == 10
    assert len(parsed.sections) == 6
    assert parsed.nodes[0].cite == "N.D. Cent. Code tit. 1"
    assert parsed.nodes[0].parent_cite is None
    assert parsed.nodes[1].cite == "N.D. Cent. Code ch. 1-01"
    assert parsed.nodes[1].parent_cite == "N.D. Cent. Code tit. 1"
    section = next(s for s in parsed.sections if s.cite == "N.D. Cent. Code § 14-02.4-03")
    assert section.title == "Employer's discriminatory practices"
    assert section.body.startswith("1.It is a discriminatory practice for an employer")
    node = next(n for n in parsed.nodes if n.cite == section.cite)
    assert node.parent_cite == "N.D. Cent. Code ch. 14-02.4"


def test_colorado_title_zip_parses_its_sections() -> None:
    parsed = co.CODE.parse(CO_UNIT, fixture("k653_co", "crs2026-title-08.zip"))
    assert len(parsed.nodes) == 6
    assert len(parsed.sections) == 3
    assert parsed.nodes[0].cite == "C.R.S. tit. 8"
    assert parsed.nodes[0].parent_cite is None
    assert parsed.nodes[1].cite == "C.R.S. art. 8-1"
    assert parsed.nodes[1].parent_cite == "C.R.S. tit. 8"
    section = next(s for s in parsed.sections if s.cite == "C.R.S. § 8-5-101")
    assert section.title == "Definitions."
    assert section.body.startswith("As used in this article 5")
    node = next(n for n in parsed.nodes if n.cite == section.cite)
    assert node.parent_cite == "C.R.S. art. 8-5"


def test_michigan_chapter_xml_parses_its_sections() -> None:
    parsed = mi.CODE.parse(MI_UNIT, fixture("k653_mi", "Chapter 37.xml"))
    assert len(parsed.nodes) == 4
    assert len(parsed.sections) == 3
    assert parsed.nodes[0].cite == "Mich. Comp. Laws ch. 37"
    assert parsed.nodes[0].heading == "CIVIL RIGHTS"
    section = next(s for s in parsed.sections if s.cite == "Mich. Comp. Laws § 37.2202")
    assert section.title == "Employer; prohibited practices; exceptions."
    assert section.body.startswith("(1) An employer shall not do any of the following")
    assert section.body.count("Sec. 202.") == 0


def test_district_of_columbia_archive_parses_its_sections() -> None:
    parsed = dc.CODE.parse(_dc_unit(), fixture("k1190_dc", "code.zip"))
    nodes = {node.cite: node for node in parsed.nodes}
    title = nodes["D.C. Code tit. 2"]
    assert title.heading == "Government Administration."
    assert title.parent_cite is None
    assert nodes["D.C. Code tit. 2, ch. 14"].parent_cite == "D.C. Code tit. 2"
    section = next(s for s in parsed.sections if s.cite == "D.C. Code § 2-1402.11")
    assert section.title == "Prohibitions."
    assert section.body.startswith("(a) General.")
    assert nodes[section.cite].parent_cite == "D.C. Code tit. 2, ch. 14"


def test_each_state_reads_its_own_bill_text_phrasings() -> None:
    assert fl.CODE.cites_in_text(
        "Section 440.09, Florida Statutes, is amended; s. 440.10, Florida Statutes;"
        " Fla. Stat. § 440.50(1). RCW 49.46.005 is not a Florida cite."
    ) == {"Fla. Stat. § 440.09", "Fla. Stat. § 440.10", "Fla. Stat. § 440.50"}
    assert nd.CODE.cites_in_text(
        "Section 14-02.4-03 of the North Dakota Century Code is amended; N.D.C.C. § 14-02.4-04;"
        " North Dakota Century Code section 14-02.4-05. Fla. Stat. § 440.09 is foreign."
    ) == {
        "N.D. Cent. Code § 14-02.4-03",
        "N.D. Cent. Code § 14-02.4-04",
        "N.D. Cent. Code § 14-02.4-05",
    }
    assert co.CODE.cites_in_text(
        "Section 8-5-101, C.R.S., is amended; sections 8-5-102 and 8-5-103,"
        " Colorado Revised Statutes; C.R.S. § 8-5-104. RCW 49.46.005 is foreign."
    ) == {
        "C.R.S. § 8-5-101",
        "C.R.S. § 8-5-102",
        "C.R.S. § 8-5-103",
        "C.R.S. § 8-5-104",
    }
    assert mi.CODE.cites_in_text(
        "Section 37.2202 of the Michigan Compiled Laws is amended; MCL 37.2203;"
        " Mich. Comp. Laws § 37.2204. RCW 49.46.005 is foreign."
    ) == {
        "Mich. Comp. Laws § 37.2202",
        "Mich. Comp. Laws § 37.2203",
        "Mich. Comp. Laws § 37.2204",
    }
    assert dc.CODE.cites_in_text(
        "Section 2-1402.11 of the District of Columbia Official Code is amended;"
        " D.C. Official Code § 2-1401.02; D.C. Code § 2-1402.12."
        " N.D. Cent. Code § 14-02.4-03 is foreign."
    ) == {
        "D.C. Code § 2-1402.11",
        "D.C. Code § 2-1401.02",
        "D.C. Code § 2-1402.12",
    }


def test_each_path_slug_is_the_bare_number() -> None:
    assert fl.CODE.path_slug("Fla. Stat. § 440.09") == "440.09"
    assert nd.CODE.path_slug("N.D. Cent. Code § 14-02.4-03") == "14-02.4-03"
    assert co.CODE.path_slug("C.R.S. § 8-5-101") == "8-5-101"
    assert mi.CODE.path_slug("Mich. Comp. Laws § 37.2202") == "37.2202"
    assert dc.CODE.path_slug("D.C. Code § 2-1402.11") == "2-1402.11"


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


CASES = [
    pytest.param(fl, _fl_unit(), "k653_fl", "chapter440.html", id="fl"),
    pytest.param(nd, ND_UNIT, "k653_nd", "century_code.json", id="nd"),
    pytest.param(co, CO_UNIT, "k653_co", "crs2026-title-08.zip", id="co"),
    pytest.param(mi, MI_UNIT, "k653_mi", "Chapter 37.xml", id="mi"),
    pytest.param(dc, _dc_unit(), "k1190_dc", "code.zip", id="dc"),
]


@pytest.mark.parametrize(("module", "unit", "directory", "name"), CASES)
def test_the_same_fixture_twice_writes_no_new_statutes(
    conn: Any, module: Any, unit: FetchUnit, directory: str, name: str
) -> None:
    code = module.CODE
    ensure_state(conn, code.abbr)
    run = Run(conn, code.source, "live", code.jurisdiction_id, commit_every=None)
    parsed = code.parse(unit, fixture(directory, name))
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    sections = [(section, unit.url, None) for section in parsed.sections]
    assert store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id)["added"] == len(
        parsed.nodes
    )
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
