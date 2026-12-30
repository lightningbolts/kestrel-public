"""K-659: the Minnesota, North Carolina, Pennsylvania, Virginia, and Louisiana code adapters.

Each parser replays a small recorded slice of the real source (fixtures/k659_<abbr>); no test
calls a live host (rule 14). The database test processes the same payload twice through the store
and expects no new rows the second time.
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
from kestrel_ingest.statutes.states import FetchUnit, get_state, la, mn, nc, pa, va

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(directory: str, name: str) -> bytes:
    return (FIXTURES / directory / name).read_bytes()


class _Files:
    """A client that answers each planned URL from a recorded fixture."""

    def __init__(self, routes: dict[str, bytes]) -> None:
        self.routes = routes
        self.seen: list[str] = []

    def get(self, url: str) -> RawObject:
        self.seen.append(url)
        if url in self.routes:
            return RawObject(1, url, b"", self.routes[url])
        matches = [(len(key), payload) for key, payload in self.routes.items() if key in url]
        if matches:
            return RawObject(1, url, b"", max(matches)[1])
        raise AssertionError(f"no fixture for {url}")


# --- plans -------------------------------------------------------------------------------------


def test_minnesota_plans_one_chapter_page_per_chapter() -> None:
    client = _Files(
        {
            mn.INDEX: fixture("k659_mn", "toc.html"),
            "https://www.revisor.mn.gov/statutes/part/HUMAN+RIGHTS": fixture(
                "k659_mn", "part.html"
            ),
        }
    )
    units = mn.CODE.plan(client)
    assert len(units) == 1
    unit = units[0]
    assert unit.url == "https://www.revisor.mn.gov/statutes/cite/363A/full"
    assert unit.stamp == "2026"
    assert unit.group == "Minn. Stat. ch. 363A"


def test_north_carolina_plans_one_page_per_chapter() -> None:
    units = nc.CODE.plan(_Files({nc.INDEX: fixture("k659_nc", "toc.html")}))
    assert len(units) == 1
    unit = units[0]
    assert (
        unit.url
        == "https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_143.html"
    )
    assert unit.stamp == "2026-40"
    assert unit.group == "N.C. Gen. Stat. ch. 143"


def test_pennsylvania_plans_one_page_per_consolidated_title() -> None:
    units = pa.CODE.plan(_Files({pa.INDEX: fixture("k659_pa", "consolidated.html")}))
    assert [u.group for u in units] == ["18 Pa.C.S.", "42 Pa.C.S."]
    assert units[1].url.endswith("ttl=42")


def test_virginia_plans_one_page_per_title() -> None:
    units = va.CODE.plan(_Files({va.INDEX: fixture("k659_va", "vacode.html")}))
    assert len(units) == 1
    assert units[0].url == "https://law.lis.virginia.gov/vacodefull/title40.1/"
    assert units[0].stamp == "2026"
    assert units[0].group == "Va. Code tit. 40.1"


def test_louisiana_plans_title_lists_and_section_pages() -> None:
    units = la.CODE.plan(
        _Files(
            {
                la.INDEX: fixture("k659_la", "laws_toc.html"),
                "folder=77&level=Parent": fixture("k659_la", "title1.html"),
            }
        )
    )
    assert [u.kind for u in units] == ["title", "section", "section", "section"]
    assert units[0].group == "La. R.S. tit. 1"
    assert units[1].url == "https://legis.la.gov/legis/LawPrint.aspx?d=74079"
    assert units[1].group == "La. R.S. 1:1"


# --- parsing -----------------------------------------------------------------------------------


def test_minnesota_chapter_parses_its_heading_and_sections() -> None:
    unit = FetchUnit(url="https://www.revisor.mn.gov/statutes/cite/363A/full", kind="chapter")
    parsed = mn.CODE.parse(unit, fixture("k659_mn", "chapter_363a.html"))
    assert len(parsed.nodes) == 3
    assert parsed.nodes[0].cite == "Minn. Stat. ch. 363A"
    assert parsed.nodes[0].heading == "HUMAN RIGHTS"
    assert len(parsed.sections) == 2
    first = parsed.sections[0]
    assert first.cite == "Minn. Stat. § 363A.01"
    assert first.title == "CITATION."
    assert first.body.startswith('This chapter shall be known as the "Minnesota Human Rights Act."')
    assert first.history is not None and first.history.startswith("1955 c 516 s 2")


def test_north_carolina_chapter_parses_article_and_sections() -> None:
    unit = FetchUnit(
        url="https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_143.html",
        kind="chapter",
    )
    parsed = nc.CODE.parse(unit, fixture("k659_nc", "chapter_143.html"))
    assert [n.level for n in parsed.nodes].count("article") == 1
    assert len(parsed.sections) == 3
    article = next(n for n in parsed.nodes if n.level == "article")
    assert article.cite == "N.C. Gen. Stat. ch. 143, art. 49A"
    first = parsed.sections[0]
    assert first.cite == "N.C. Gen. Stat. § 143-422.1"
    assert first.title == "Short title"
    assert first.body.startswith("This Article shall be known")


def test_pennsylvania_title_parses_sections_and_drops_notes() -> None:
    unit = FetchUnit(
        url="https://www.palegis.us/statutes/consolidated/view-statute?75&iFrame=true"
        "&txtType=HTM&ttl=42",
        kind="title",
    )
    parsed = pa.CODE.parse(unit, fixture("k659_pa", "title42.html"))
    assert parsed.nodes[0].cite == "42 Pa.C.S."
    assert parsed.nodes[0].heading == "JUDICIARY AND JUDICIAL PROCEDURE"
    assert len(parsed.sections) == 3
    first = parsed.sections[0]
    assert first.cite == "42 Pa.C.S. § 101"
    assert first.title == "Short title of title"
    assert first.body.startswith(
        'This title shall be known and may be cited as the "Judicial Code."'
    )


def test_virginia_title_parses_chapter_and_sections() -> None:
    unit = FetchUnit(url="https://law.lis.virginia.gov/vacodefull/title40.1/", kind="title")
    parsed = va.CODE.parse(unit, fixture("k659_va", "title40_1.html"))
    assert parsed.nodes[0].cite == "Va. Code tit. 40.1"
    assert parsed.nodes[0].heading == "Labor and Employment"
    chapter = next(n for n in parsed.nodes if n.level == "chapter")
    assert chapter.cite == "Va. Code tit. 40.1 ch. 1"
    assert len(parsed.sections) == 3
    first = parsed.sections[0]
    assert first.cite == "Va. Code § 40.1-1"
    assert first.title.startswith("Department continued")
    assert first.body.startswith("The Department of Labor and Industry")


def test_louisiana_title_and_section_parse_their_text() -> None:
    title = la.CODE.parse(
        FetchUnit(
            url="https://legis.la.gov/legis/Laws_Toc.aspx?folder=77&level=Parent",
            kind="title",
        ),
        fixture("k659_la", "title1.html"),
    )
    assert title.nodes[0].cite == "La. R.S. tit. 1"
    assert title.nodes[0].heading == "GENERAL PROVISIONS"

    section = la.CODE.parse(
        FetchUnit(url="https://legis.la.gov/legis/LawPrint.aspx?d=206056", kind="section"),
        fixture("k659_la", "section_206056.html"),
    )
    assert len(section.nodes) == 1
    first = section.sections[0]
    assert first.cite == "La. R.S. 1:58.2"
    assert first.title == "Juneteenth Day"
    assert first.body.startswith("A. Juneteenth Day has long been recognized")
    assert first.history == "Acts 2003, No. 433, §1."


# --- cites in bill text ------------------------------------------------------------------------


def test_minnesota_bill_text_cites_are_canonical() -> None:
    found = mn.CODE.cites_in_text(
        "Minnesota Statutes, section 363A.08, subdivision 1; Minn. Stat. § 363A.08; "
        "section 363A.08 of the Minnesota Statutes."
    )
    assert found == {"Minn. Stat. § 363A.08"}
    assert mn.CODE.cites_in_text("Fla. Stat. § 440.09; RCW 49.46.005") == set()


def test_north_carolina_bill_text_cites_are_canonical() -> None:
    found = nc.CODE.cites_in_text(
        "G.S. 143-422.2; N.C. Gen. Stat. § 143-422.2; section 143-422.2 of the General Statutes."
    )
    assert found == {"N.C. Gen. Stat. § 143-422.2"}
    assert nc.CODE.cites_in_text("Fla. Stat. § 440.09; Va. Code § 40.1-1") == set()


def test_pennsylvania_bill_text_cites_are_canonical() -> None:
    found = pa.CODE.cites_in_text("42 Pa.C.S. § 2701; 43 P.S. § 955; section 2701 of Title 42.")
    assert found == {"42 Pa.C.S. § 2701", "43 Pa. Stat. § 955"}
    assert pa.CODE.cites_in_text("Fla. Stat. § 440.09; Va. Code § 40.1-1") == set()


def test_virginia_bill_text_cites_are_canonical() -> None:
    found = va.CODE.cites_in_text(
        "Va. Code § 40.1-1; § 40.1-1; section 40.1-1 of the Code of Virginia; "
        "Code of Virginia, § 40.1-1."
    )
    assert found == {"Va. Code § 40.1-1"}
    assert va.CODE.cites_in_text("Fla. Stat. § 440.09; N.C. Gen. Stat. § 143-422.2") == set()


def test_louisiana_bill_text_cites_are_canonical() -> None:
    found = la.CODE.cites_in_text(
        "La. R.S. 23:332; R.S. 23:332; section 332 of Title 23 of the Louisiana Revised Statutes."
    )
    assert found == {"La. R.S. 23:332"}
    assert la.CODE.cites_in_text("Fla. Stat. § 440.09; Va. Code § 40.1-1") == set()


def test_the_registry_finds_every_new_state_module() -> None:
    assert get_state("mn") is mn.CODE
    assert get_state("nc") is nc.CODE
    assert get_state("pa") is pa.CODE
    assert get_state("va") is va.CODE
    assert get_state("la") is la.CODE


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


CONTENT = [
    (
        "mn",
        mn.CODE,
        FetchUnit(url="https://www.revisor.mn.gov/statutes/cite/363A/full", kind="chapter"),
        fixture("k659_mn", "chapter_363a.html"),
    ),
    (
        "nc",
        nc.CODE,
        FetchUnit(
            url="https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_143.html",
            kind="chapter",
        ),
        fixture("k659_nc", "chapter_143.html"),
    ),
    (
        "pa",
        pa.CODE,
        FetchUnit(
            url="https://www.palegis.us/statutes/consolidated/view-statute?75&iFrame=true"
            "&txtType=HTM&ttl=42",
            kind="title",
        ),
        fixture("k659_pa", "title42.html"),
    ),
    (
        "va",
        va.CODE,
        FetchUnit(url="https://law.lis.virginia.gov/vacodefull/title40.1/", kind="title"),
        fixture("k659_va", "title40_1.html"),
    ),
    (
        "la",
        la.CODE,
        FetchUnit(url="https://legis.la.gov/legis/LawPrint.aspx?d=206056", kind="section"),
        fixture("k659_la", "section_206056.html"),
    ),
]


def test_the_same_payload_twice_writes_no_new_statutes(conn: Any) -> None:
    for abbr, code, unit, payload in CONTENT:
        parsed = code.parse(unit, payload)
        ensure_state(conn, abbr)
        run = Run(conn, code.source, "live", code.jurisdiction_id, commit_every=None)
        nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
        sections = [(section, unit.url, None) for section in parsed.sections]
        store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id)
        first, _ = store.record_statutes_batch(conn, code.jurisdiction_id, sections, run.id)
        assert first["added"] == len(sections)
        second, touched = store.record_statutes_batch(conn, code.jurisdiction_id, sections, run.id)
        assert second == {"added": 0, "changed": 0, "unchanged": len(sections)}
        assert touched == set()
        cur = conn.cursor()
        cur.execute(
            "select count(*) from core.statutes where jurisdiction_id = %s",
            (code.jurisdiction_id,),
        )
        assert cur.fetchone()[0] == len(sections)
