"""K-669: the Hawaii Revised Statutes and the Kansas Statutes Annotated.

The parser tests replay recorded files from each source (fixtures/k669_hi and fixtures/k669_ks);
no test calls a live host (rule 14). The listing and index fixtures are slices of the recorded
pages holding a few chapters, as decision 0660 allows for the West Virginia sitemap. The database
test runs as kestrel_normalizer inside a transaction that is rolled back, and proves that the same
payload twice writes no new `core.statutes` row.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import FetchUnit, Parsed, get_state, hi, ks, registry

FIXTURES = Path(__file__).parent / "fixtures"

HI_ROOT = "https://data.capitol.hawaii.gov/hrscurrent/"
HI_VOLUME1 = HI_ROOT + "Vol01_Ch0001-0042F/"
HI_VOLUME9 = HI_ROOT + "Vol09_Ch0431-0435H/"
HI_CHAPTER1 = HI_VOLUME1 + "HRS0001/HRS_0001-.htm"
HI_CHAPTER431 = HI_VOLUME9 + "HRS0431/HRS_0431-.htm"
HI_SECTION1 = HI_VOLUME1 + "HRS0001/HRS_0001-0001.htm"
HI_SECTION431 = HI_VOLUME9 + "HRS0431/HRS_0431-0010C-0301.htm"
HI = "ocd-jurisdiction/country:us/state:hi/government"

KS_ROOT = "https://www.ksrevisor.gov"
KS_INDEX = KS_ROOT + "/ksa.html"
KS_CHAPTER21 = KS_ROOT + "/statutes/ksa_ch21.html"
KS_CHAPTER35 = KS_ROOT + "/statutes/ksa_ch35.html"
KS_SECTION21 = KS_ROOT + "/statutes/chapters/ch21/021_054_0002.html"
KS_SECTION35 = KS_ROOT + "/statutes/chapters/ch35/035_001_0007.html"
KS = "ocd-jurisdiction/country:us/state:ks/government"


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


def _hi_units() -> list[FetchUnit]:
    return hi.CODE.plan(
        _Source(
            {
                HI_ROOT: fixture("k669_hi/root.html"),
                HI_VOLUME1: fixture("k669_hi/volume1.html"),
                HI_VOLUME9: fixture("k669_hi/volume9.html"),
                HI_VOLUME1 + "HRS0001/": fixture("k669_hi/chapter1_listing.html"),
                HI_VOLUME1 + "HRS0001B/": fixture("k669_hi/chapter1B_listing.html"),
                HI_VOLUME9 + "HRS0431/": fixture("k669_hi/chapter431_listing.html"),
            }
        )
    )


def _ks_units() -> list[FetchUnit]:
    return ks.CODE.plan(
        _Source(
            {
                KS_INDEX: fixture("k669_ks/index.html"),
                KS_CHAPTER21: fixture("k669_ks/chapter21.html"),
                KS_CHAPTER35: fixture("k669_ks/chapter35.html"),
            }
        )
    )


# --- the registry ------------------------------------------------------------------------------


def test_the_registry_finds_the_hawaii_and_kansas_modules() -> None:
    assert get_state("hi") is hi.CODE
    assert get_state("ks") is ks.CODE
    assert registry()["hi"].jurisdiction_id == HI
    assert registry()["ks"].jurisdiction_id == KS


# --- Hawaii ------------------------------------------------------------------------------------


def test_hi_plan_names_each_chapter_page_and_its_sections() -> None:
    units = _hi_units()
    assert len(units) == 44
    assert Counter(unit.group for unit in units) == {
        "Haw. Rev. Stat. ch. 1": 37,
        "Haw. Rev. Stat. ch. 1B": 2,
        "Haw. Rev. Stat. ch. 431": 5,
    }
    chapter = units[0]
    assert chapter.url == HI_CHAPTER1
    assert chapter.kind == "chapter"
    assert chapter.stamp == "2026-01-05 19:14"
    assert units[1].kind == "section"
    assert units[1].group == chapter.group
    # The chapter 431 folder lists a newer file, so its own stamp is newer than chapter 1's.
    last = units[-1]
    assert last.kind == "section"
    assert last.url == HI_VOLUME9 + "HRS0431/HRS_0431-0010C-0301.htm"
    assert last.stamp == "2026-04-20 12:41"


def test_hi_chapter_page_gives_the_chapter_and_its_articles() -> None:
    unit = FetchUnit(url=HI_CHAPTER1, kind="chapter")
    parsed = hi.CODE.parse(unit, fixture("k669_hi/chapter1.html"))
    assert len(parsed.nodes) == 1
    chapter = parsed.nodes[0]
    assert chapter.cite == "Haw. Rev. Stat. ch. 1"
    assert chapter.heading == "COMMON LAW; CONSTRUCTION OF LAWS"
    assert chapter.parent_cite is None
    assert chapter.level == "chapter"
    assert chapter.depth == 0

    big = hi.CODE.parse(
        FetchUnit(url=HI_CHAPTER431, kind="chapter"), fixture("k669_hi/chapter431.html")
    )
    assert len(big.nodes) == 51
    root = big.nodes[0]
    assert root.cite == "Haw. Rev. Stat. ch. 431"
    assert root.heading == "INSURANCE CODE"
    article = next(node for node in big.nodes if node.cite == "Haw. Rev. Stat. ch. 431:10C")
    assert article.heading == "MOTOR VEHICLE INSURANCE"
    assert article.parent_cite == root.cite
    assert article.depth == 1
    # The page also prints the repealed 1987 chapter ("CHAPTER 431 [OLD]") and one section line
    # with a lower-case article letter; neither becomes a node of its own.
    assert not any("[OLD]" in (node.heading or "") for node in big.nodes)
    assert [node.cite for node in big.nodes].count("Haw. Rev. Stat. ch. 431:9A") == 1


def test_hi_section_page_gives_its_text_without_notes_or_history() -> None:
    unit = FetchUnit(url=HI_SECTION1, kind="section")
    parsed = hi.CODE.parse(unit, fixture("k669_hi/section1-1.html"))
    assert len(parsed.nodes) == len(parsed.sections) == 1
    node = parsed.nodes[0]
    assert node.cite == "Haw. Rev. Stat. § 1-1"
    assert node.parent_cite == "Haw. Rev. Stat. ch. 1"
    assert node.heading == "Common law of the State; exceptions"
    assert node.official_url == HI_SECTION1
    assert node.depth == 1
    body = parsed.sections[0].body
    assert body.startswith("The common law of England, as ascertained by English and American")
    assert "Attorney General Opinions" not in body
    assert "Law Journals and Reviews" not in body
    assert "[L 1892" not in body


def test_hi_a_colon_section_sits_under_its_article() -> None:
    unit = FetchUnit(url=HI_SECTION431, kind="section")
    parsed = hi.CODE.parse(unit, fixture("k669_hi/section431-10C-301.html"))
    node, section = parsed.nodes[0], parsed.sections[0]
    assert node.cite == "Haw. Rev. Stat. § 431:10C-301"
    assert node.parent_cite == "Haw. Rev. Stat. ch. 431:10C"
    assert node.heading == "Required motor vehicle policy coverage"
    assert node.depth == 2
    assert section.cite == node.cite
    assert section.body.startswith(
        "(a) An insurance policy covering a motor vehicle shall provide:"
    )
    assert "Cross References" not in section.body
    assert "[L 1987" not in section.body


def test_hi_cites_in_bill_text_are_canonical() -> None:
    """Real 2026 bill sentences, from https://www.capitol.hawaii.gov/sessions/session2026/bills/.

    HB1931 (agriculture; HRS chapter 152) and HB2036 (motor vehicle insurance; article 10C of
    chapter 431) and HB328 (farm to school; chapter 302A) are read as the Legislature printed
    them.
    """
    cases = [
        (
            "SECTION 3.  Section 141-3, Hawaii Revised Statutes, is amended by amending"
            " subsection (a) to read as follows:",
            {"Haw. Rev. Stat. § 141-3"},
        ),
        (
            "SECTION 2.  Chapter 152, Hawaii Revised Statutes, is amended by adding five new"
            " sections to be appropriately designated and to read as follows:",
            {"Haw. Rev. Stat. ch. 152"},
        ),
        (
            "Chapter 431:10C, Hawaii Revised Statutes, is amended by adding a new section to be"
            " appropriately designated and to read as follows:",
            {"Haw. Rev. Stat. ch. 431:10C"},
        ),
        (
            "Chapter 302A, Hawaii Revised Statutes, is amended by adding a new section to part"
            " II, subpart C, to be appropriately designated and to read as follows:",
            {"Haw. Rev. Stat. ch. 302A"},
        ),
        (
            "SECTION 10.  (a)  Notwithstanding section 152-2, Hawaii Revised Statutes, rules"
            " adopted to implement the amendments made by this Act to chapter 152, Hawaii Revised"
            " Statutes, shall be exempt from the public notice and public hearing requirements of"
            " chapter 91, Hawaii Revised Statutes.",
            {"Haw. Rev. Stat. § 152-2", "Haw. Rev. Stat. ch. 152", "Haw. Rev. Stat. ch. 91"},
        ),
    ]
    for sentence, expected in cases:
        assert hi.CODE.cites_in_text(sentence) == expected, sentence
    # A bill's own "SECTION 2" has no hyphen, another state's cite names another code, and the
    # administrative rules are not the statutes.
    assert (
        hi.CODE.cites_in_text(
            "SECTION 2. Neb. Rev. Stat. § 48-1104 is amended; sections 4-68-3 through 4-68-9,"
            " Hawaii Administrative Rules, are repealed."
        )
        == set()
    )
    # The code's own cross-references are bare, and the reference finder reads those.
    assert hi.CODE.reference_cites(
        "An insurance policy shall provide coverage specified in section 431:10C-304."
    ) == {"Haw. Rev. Stat. § 431:10C-304"}
    assert hi.CODE.reference_cites("The department shall adopt rules under chapter 91.") == {
        "Haw. Rev. Stat. ch. 91"
    }


# --- Kansas ------------------------------------------------------------------------------------


def test_ks_plan_names_each_chapter_and_section_page() -> None:
    units = _ks_units()
    assert len(units) == 1200
    assert Counter(unit.group for unit in units) == {
        "Kan. Stat. Ann. ch. 21": 1182,
        "Kan. Stat. Ann. ch. 35": 18,
    }
    chapter = units[0]
    assert chapter.url == KS_CHAPTER21
    assert chapter.kind == "chapter"
    assert chapter.stamp is None  # the Revisor publishes no date to skip on
    assert units[1].url == KS_ROOT + "/statutes/chapters/ch21/021_001_0001.html"
    assert units[1].kind == "section"
    # A "21-5213 through 21-5219" line is a repealed range with no page of its own.
    assert not any("021_052_0013" in unit.url for unit in units)


def test_ks_chapter_tree_gives_chapter_article_and_sections() -> None:
    parsed = ks.CODE.parse(
        FetchUnit(url=KS_CHAPTER21, kind="chapter"), fixture("k669_ks/chapter21.html")
    )
    assert len(parsed.nodes) == 1248
    assert Counter(node.level for node in parsed.nodes) == {
        "chapter": 1,
        "article": 66,
        "section": 1181,
    }
    chapter = parsed.nodes[0]
    assert chapter.cite == "Kan. Stat. Ann. ch. 21"
    assert chapter.heading == "CRIMES AND PUNISHMENTS"
    article = next(node for node in parsed.nodes if node.cite == "Kan. Stat. Ann. art. 54")
    assert article.heading == "CRIMES AGAINST PERSONS"
    assert article.parent_cite == chapter.cite
    section = next(node for node in parsed.nodes if node.cite == "Kan. Stat. Ann. § 21-5402")
    assert section.heading == "Murder in the first degree"
    assert section.parent_cite == article.cite
    assert section.official_url == KS_SECTION21
    assert section.depth == 2


def test_ks_section_page_drops_history_and_annotations() -> None:
    parsed = ks.CODE.parse(
        FetchUnit(url=KS_SECTION21, kind="section"), fixture("k669_ks/section21-5402.html")
    )
    assert len(parsed.nodes) == 0
    assert len(parsed.sections) == 1
    section = parsed.sections[0]
    assert section.cite == "Kan. Stat. Ann. § 21-5402"
    assert section.title == "Murder in the first degree"
    assert section.body.startswith(
        "(a) Murder in the first degree is the killing of a human being committed:"
    )
    assert section.body.endswith("retroactively to all cases currently pending.")
    assert "History:" not in section.body
    assert "CASE ANNOTATIONS" not in section.body
    assert "State v. Stanley" not in section.body
    # A repealed section's page carries only its history, so it adds no text.
    repealed = ks.CODE.parse(
        FetchUnit(url=KS_ROOT + "/statutes/chapters/ch21/021_001_0001.html", kind="section"),
        fixture("k669_ks/section21-101.html"),
    )
    assert repealed.sections == []


def test_ks_cites_in_bill_text_are_canonical() -> None:
    """Real 2026 session-law sentences, from the Secretary of State's own session laws.

    Chapter 103 (HB 2192) and chapter 114 (HB 2479) of the 2026 Session Laws:
    https://www.sos.ks.gov/publications/sessionlaws/2026/Chapter-103-HB-2192.html and
    Chapter-114-HB-2479.html. The Revisor's site refuses its bill PDFs to this address
    (decision 0675); the session laws print the same bill text.
    """
    cases = [
        (
            "Sec. 1. K.S.A. 21-5414 is hereby amended to read as follows: 21-5414.",
            {"Kan. Stat. Ann. § 21-5414"},
        ),
        (
            "Sec. 3. K.S.A. 2025 Supp. 75-52,144 is hereby amended to read as follows: 75-52,144.",
            {"Kan. Stat. Ann. § 75-52,144"},
        ),
        (
            "a radio common carrier, as defined in K.S.A. 66-1,143, and amendments thereto;",
            {"Kan. Stat. Ann. § 66-1,143"},
        ),
        (
            "K.S.A. 21-5426(b), and amendments thereto, if the offender is 18 years of age or"
            " older",
            {"Kan. Stat. Ann. § 21-5426"},
        ),
        (
            "of K.S.A. 65-4142, 65-4159, 65-4161, 65-4163 or 65-4164, prior to their repeal,"
            " K.S.A. 2010 Supp. 21-36a03, 21-36a05 or 21-36a16, prior to their transfer",
            {
                "Kan. Stat. Ann. § 65-4142",
                "Kan. Stat. Ann. § 65-4159",
                "Kan. Stat. Ann. § 65-4161",
                "Kan. Stat. Ann. § 65-4163",
                "Kan. Stat. Ann. § 65-4164",
                "Kan. Stat. Ann. § 21-36a03",
                "Kan. Stat. Ann. § 21-36a05",
                "Kan. Stat. Ann. § 21-36a16",
            },
        ),
        (
            "amending K.S.A. 21-5301, 21-5302, 21-5303, 21-5428 and 21-5512 and K.S.A. 2025"
            " Supp. 21-5601, 21-6101 and 22-2802 and repealing the existing sections.",
            {
                "Kan. Stat. Ann. § 21-5301",
                "Kan. Stat. Ann. § 21-5302",
                "Kan. Stat. Ann. § 21-5303",
                "Kan. Stat. Ann. § 21-5428",
                "Kan. Stat. Ann. § 21-5512",
                "Kan. Stat. Ann. § 21-5601",
                "Kan. Stat. Ann. § 21-6101",
                "Kan. Stat. Ann. § 22-2802",
            },
        ),
    ]
    for sentence, expected in cases:
        assert ks.CODE.cites_in_text(sentence) == expected, sentence
    # Another state's code and a bill's own section number are not Kansas cites.
    assert (
        ks.CODE.cites_in_text(
            "Section 2. Neb. Rev. Stat. § 48-1104 is amended; 42 U.S.C. § 1983 applies."
        )
        == set()
    )
    # The code's own text writes the prefix too, so references need no bare form.
    assert ks.CODE.reference_cites("as defined in K.S.A. 21-5408(a), and amendments thereto") == {
        "Kan. Stat. Ann. § 21-5408"
    }


def test_each_path_slug_is_the_bare_number() -> None:
    assert hi.CODE.path_slug("Haw. Rev. Stat. § 431:10C-301") == "431:10C-301"
    assert hi.CODE.path_slug("Haw. Rev. Stat. ch. 431:10C") == "431:10C"
    assert hi.CODE.path_slug("Haw. Rev. Stat. ch. 46") == "46"
    assert ks.CODE.path_slug("Kan. Stat. Ann. § 21-5402") == "21-5402"
    assert ks.CODE.path_slug("Kan. Stat. Ann. ch. 21") == "21"
    assert ks.CODE.path_slug("Kan. Stat. Ann. art. 54") == "54"


def test_a_long_cite_list_stays_linear() -> None:
    """A 400-number list is matched once, not by retrying every split (decision 0618)."""
    kansas = ", ".join(f"21-{number}" for number in range(1000, 1400))
    started = time.monotonic()
    found = ks.CODE.cites_in_text(f"amending K.S.A. {kansas} and repealing the existing sections.")
    assert len(found) == 400
    assert time.monotonic() - started < 1.0
    hawaii = ", ".join(f"141-{number}" for number in range(1, 401))
    started = time.monotonic()
    found = hi.CODE.cites_in_text(f"sections {hawaii}, Hawaii Revised Statutes")
    assert len(found) == 400
    assert time.monotonic() - started < 1.0


# --- the database ------------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel_k669"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def _hi_parsed() -> Parsed:
    chapter = hi.CODE.parse(
        FetchUnit(url=HI_CHAPTER1, kind="chapter"), fixture("k669_hi/chapter1.html")
    )
    section = hi.CODE.parse(
        FetchUnit(url=HI_SECTION1, kind="section"), fixture("k669_hi/section1-1.html")
    )
    return Parsed(nodes=chapter.nodes + section.nodes, sections=section.sections)


def _ks_parsed() -> Parsed:
    chapter = ks.CODE.parse(
        FetchUnit(url=KS_CHAPTER35, kind="chapter"), fixture("k669_ks/chapter35.html")
    )
    section = ks.CODE.parse(
        FetchUnit(url=KS_SECTION35, kind="section"), fixture("k669_ks/section35-107.html")
    )
    return Parsed(nodes=chapter.nodes, sections=section.sections)


PARSED = {
    "hi": (hi.CODE, HI, _hi_parsed),
    "ks": (ks.CODE, KS, _ks_parsed),
}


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
