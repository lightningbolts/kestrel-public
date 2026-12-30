"""K-658: the Kentucky, Maryland, Wisconsin, Illinois, and Indiana code adapters.

Every parser test replays a recorded (or, for Indiana's keyed API, a hand-written) file from its
source directory. No test calls a live host (rule 14). The database tests run as
kestrel_normalizer inside a transaction that is rolled back.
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
from kestrel_ingest.statutes.states import FetchUnit, get_state, il, ky, md, registry, wi

FIXTURES = Path(__file__).parent / "fixtures"
STATES = {
    "ky": "ocd-jurisdiction/country:us/state:ky/government",
    "md": "ocd-jurisdiction/country:us/state:md/government",
    "wi": "ocd-jurisdiction/country:us/state:wi/government",
    "il": "ocd-jurisdiction/country:us/state:il/government",
}


def fixture(state: str, name: str) -> bytes:
    return (FIXTURES / f"k658_{state}" / name).read_bytes()


class _Files:
    """A client whose answers are the fixture chosen by URL (the plan's fetch surface)."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def get(self, url: str) -> RawObject:
        return RawObject(1, url, b"", self.answer(url))


# --- Kentucky ----------------------------------------------------------------------------------


def _ky_plan() -> list[FetchUnit]:
    return ky.CODE.plan(
        _Files(
            lambda url: (
                fixture("ky", "index.html")
                if url.endswith("/statutes/")
                else fixture("ky", "chapter344.html")
            )
        )
    )


def _ky_unit() -> FetchUnit:
    return next(unit for unit in _ky_plan() if unit.url.endswith("id=49405"))


def test_kentucky_plan_reads_the_chapter_and_its_section_links() -> None:
    units = _ky_plan()
    assert len(units) == 79
    first = units[0]
    assert first.url == "https://apps.legislature.ky.gov/law/statutes/statute.aspx?id=32600"
    assert first.group == "KRS ch. 344"
    assert first.stamp == "2026-12-07"
    assert first.kind == "section::Definitions for chapter"


def test_kentucky_section_pdf_parses_its_text_and_history() -> None:
    parsed = ky.CODE.parse(_ky_unit(), fixture("ky", "section344-040.pdf"))
    assert len(parsed.nodes) == 2
    assert len(parsed.sections) == 1
    chapter, node = parsed.nodes
    assert chapter.cite == "KRS ch. 344"
    assert node.cite == "KRS 344.040"
    assert node.parent_cite == "KRS ch. 344"
    assert node.heading == (
        "Unlawful discrimination by employers -- Difference in health plan contribution rates "
        "for smokers and nonsmokers and benefits for smoking cessation program participants "
        "excepted"
    )
    section = parsed.sections[0]
    assert section.cite == "KRS 344.040"
    assert section.body.startswith("(1) It is an unlawful practice")
    assert section.history is not None and "2019 Ky. Acts" in section.history


# --- Maryland ----------------------------------------------------------------------------------


def _md_plan() -> list[FetchUnit]:
    def answer(url: str) -> bytes:
        if "GetArticles" in url:
            return fixture("md", "articles.json")
        code = url.split("articleCode=")[1].split("&")[0]
        return fixture("md", f"sections-{code}.json")

    return md.CODE.plan(_Files(answer))


def test_maryland_plan_lists_each_articles_sections() -> None:
    units = _md_plan()
    assert len(units) == 1702
    first = units[0]
    assert first.group == "Md. Code Ann., Agric."
    assert first.kind == "article"
    assert "article=gag&section=1-101" in first.url


def test_maryland_section_page_parses_the_article_and_section() -> None:
    unit = FetchUnit(
        url=(
            "https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText"
            "?article=gle&section=3-702&enactments=false"
        ),
        kind="article",
    )
    parsed = md.CODE.parse(unit, fixture("md", "section-3-702.html"))
    assert len(parsed.nodes) == 2
    assert len(parsed.sections) == 1
    article, node = parsed.nodes
    assert article.cite == "Md. Code Ann., Lab. & Empl."
    assert article.heading == "Labor and Employment"
    assert node.cite == "Md. Code Ann., Lab. & Empl. § 3-702"
    assert node.parent_cite == article.cite
    section = parsed.sections[0]
    assert section.cite == node.cite
    assert section.body.startswith("(a) In this section")


def test_maryland_section_only_unit_does_not_repeat_the_article() -> None:
    unit = FetchUnit(
        url=(
            "https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText"
            "?article=gle&section=3-702&enactments=false"
        ),
        kind="section",
    )
    parsed = md.CODE.parse(unit, fixture("md", "section-3-702.html"))
    assert [node.level for node in parsed.nodes] == ["section"]


# --- Wisconsin ---------------------------------------------------------------------------------


def _wi_plan() -> list[FetchUnit]:
    return wi.CODE.plan(_Files(lambda url: fixture("wi", "toc.html")))


def _wi_unit() -> FetchUnit:
    return next(unit for unit in _wi_plan() if unit.group == "Wis. Stat. ch. 35")


def test_wisconsin_plan_is_one_pdf_per_chapter_with_the_edition_stamp() -> None:
    units = _wi_plan()
    assert len(units) > 400
    unit = _wi_unit()
    assert unit.url.endswith("ch.%2035.pdf")
    assert unit.stamp == "2026-12-04"


def test_wisconsin_chapter_pdf_parses_every_section() -> None:
    parsed = wi.CODE.parse(_wi_unit(), fixture("wi", "chapter35.pdf"))
    assert len(parsed.nodes) == 58
    assert len(parsed.sections) == 57
    chapter, first = parsed.nodes[0], parsed.nodes[1]
    assert chapter.cite == "Wis. Stat. ch. 35"
    assert chapter.heading == "PUBLICATION AND DISTRIBUTION OF LAWS AND PUBLIC DOCUMENTS"
    assert first.cite == "Wis. Stat. § 35.001"
    assert first.heading == "Definitions"
    section = parsed.sections[0]
    assert section.cite == "Wis. Stat. § 35.001"
    assert section.body.startswith("As used in this chapter")


# --- Illinois ----------------------------------------------------------------------------------


def _il_plan() -> list[FetchUnit]:
    def answer(url: str) -> bytes:
        if url.endswith("Chapters"):
            return fixture("il", "chapters.html")
        return fixture("il", "acts-775.html")

    return il.CODE.plan(_Files(answer))


def _il_unit() -> FetchUnit:
    return next(unit for unit in _il_plan() if unit.group == "775 ILCS 35")


def test_illinois_plan_is_one_whole_act_page_per_act() -> None:
    units = _il_plan()
    assert units
    unit = _il_unit()
    assert "ChapAct=FullText" in unit.url
    assert unit.kind.startswith("act::775 ILCS 35/")


def test_illinois_act_page_parses_sections_and_drops_source_notes() -> None:
    parsed = il.CODE.parse(_il_unit(), fixture("il", "act-35.html"))
    assert len(parsed.nodes) == 10
    assert len(parsed.sections) == 8
    chapter, act, first = parsed.nodes[0], parsed.nodes[1], parsed.nodes[2]
    assert chapter.cite == "775 ILCS"
    assert act.cite == "775 ILCS 35"
    assert act.heading == "Religious Freedom Restoration Act."
    assert first.cite == "775 ILCS 35/1"
    assert first.heading == "Short title"
    section = parsed.sections[0]
    assert section.cite == "775 ILCS 35/1"
    assert section.body == "This Act may be cited as the Religious Freedom Restoration Act."
    assert "Source:" not in section.body


# --- cites, registry, and the store -----------------------------------------------------------


def test_cites_in_bill_text_are_canonical_for_every_state() -> None:
    assert ky.CODE.cites_in_text(
        "KRS 344.040; section 344.050 of the Kentucky Revised Statutes; KRS ch. 344."
    ) == {"KRS 344.040", "KRS 344.050", "KRS ch. 344"}
    assert md.CODE.cites_in_text(
        "Md. Code Ann., Lab. & Empl. § 3-702; § 3-703 of the Labor and Employment Article; "
        "Labor and Employment Article, § 3-704."
    ) == {
        "Md. Code Ann., Lab. & Empl. § 3-702",
        "Md. Code Ann., Lab. & Empl. § 3-703",
        "Md. Code Ann., Lab. & Empl. § 3-704",
    }
    assert wi.CODE.cites_in_text(
        "Wis. Stat. § 35.18; s. 35.19; section 35.20 of the Wisconsin Statutes."
    ) == {"Wis. Stat. § 35.18", "Wis. Stat. § 35.19", "Wis. Stat. § 35.20"}
    assert il.CODE.cites_in_text(
        "775 ILCS 5/2-101; 775 ILCS 35/5 et seq.; Section 2-101 of the Illinois Human Rights Act."
    ) == {"775 ILCS 5/2-101", "775 ILCS 35/5"}


def test_every_cites_reader_ignores_another_states_cites() -> None:
    other = "KRS 344.040, Wis. Stat. § 35.18, 775 ILCS 5/2-101, Ind. Code § 22-9-1-2."
    assert ky.CODE.cites_in_text("Fla. Stat. § 440.09; " + other) == {"KRS 344.040"}
    assert md.CODE.cites_in_text("Fla. Stat. § 440.09; " + other) == set()
    assert wi.CODE.cites_in_text("Fla. Stat. § 440.09; " + other) == {"Wis. Stat. § 35.18"}
    assert il.CODE.cites_in_text("Fla. Stat. § 440.09; " + other) == {"775 ILCS 5/2-101"}


def test_the_registry_finds_every_state_module() -> None:
    assert get_state("ky") is ky.CODE
    assert get_state("md") is md.CODE
    assert get_state("wi") is wi.CODE
    assert get_state("il") is il.CODE
    for abbr in STATES:
        assert registry()[abbr].jurisdiction_id == STATES[abbr]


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


def _sample(state: str) -> tuple[Any, FetchUnit, bytes]:
    if state == "ky":
        return ky.CODE, _ky_unit(), fixture("ky", "section344-040.pdf")
    if state == "md":
        return (
            md.CODE,
            FetchUnit(
                url=(
                    "https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText"
                    "?article=gle&section=3-702&enactments=false"
                ),
                kind="section",
            ),
            fixture("md", "section-3-702.html"),
        )
    if state == "wi":
        return wi.CODE, _wi_unit(), fixture("wi", "chapter35.pdf")
    return il.CODE, _il_unit(), fixture("il", "act-35.html")


@pytest.mark.parametrize("state", sorted(STATES))
def test_the_same_payload_twice_writes_no_new_statutes(conn: Any, state: str) -> None:
    code, unit, payload = _sample(state)
    parsed = code.parse(unit, payload)
    ensure_state(conn, state)
    run = Run(conn, code.source, "live", code.jurisdiction_id, commit_every=None)
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    sections = [(section, unit.url, None) for section in parsed.sections]
    store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id)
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
