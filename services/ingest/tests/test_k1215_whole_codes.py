"""K-1215: sections the state code readers skipped without a word.

Known laws were looked for by cite in production on 2026-12-28 and were not there: Illinois's
minimum wage, Connecticut's law on phones at the wheel, North Carolina's on home schools. Each page
was recorded from the legislature that day and cut to the sections named here. No network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.statutes.states import FetchUnit, Parsed, get_state, ri
from kestrel_ingest.statutes.states import id as idaho

FIX = Path(__file__).parent / "fixtures" / "k1215_whole_codes"
CT = "https://www.cga.ct.gov/current/pub/chap_248.htm"
NC = "https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_115C.html"
AK = "https://www.akleg.gov/basis/statutes.asp?media=print&secStart=11.41.000&secEnd=11.41.999"
MO = "https://revisor.mo.gov/main/ViewChapter.aspx?chapter=571"


def _parse(abbr: str, name: str, url: str, kind: str = "chapter") -> Parsed:
    return get_state(abbr).parse(FetchUnit(url=url, kind=kind), (FIX / name).read_bytes())


def _bodies(parsed: Any) -> dict[str, str]:
    return {s.cite: s.body for s in parsed.sections}


def test_illinois_reads_a_section_whose_old_cite_comes_before_its_number() -> None:
    kind = "act::820 ILCS 105/ Minimum Wage Law."
    got = _bodies(_parse("il", "il-820-105.html", "https://www.ilga.gov/x", kind))
    assert list(got) == [f"820 ILCS 105/{n}" for n in ("1", "2", "4", "4a", "5")]
    assert got["820 ILCS 105/4"].startswith("(a)(1) Every employer shall pay to each of his")
    assert "$15 per hour" in got["820 ILCS 105/4"]


def test_illinois_reads_a_section_to_its_end_past_the_sections_it_cites() -> None:
    kind = "act::720 ILCS 5/ Criminal Code of 2012."
    got = _bodies(_parse("il", "il-720-5-cites.html", "https://www.ilga.gov/x", kind))
    assert list(got) == ["720 ILCS 5/29D-25", "720 ILCS 5/29D-29.9"]
    assert "Section 29D-15.1 (720 ILCS 5/29D-15.1)" in got["720 ILCS 5/29D-25"]
    assert len(got["720 ILCS 5/29D-25"]) > 1_200


def test_illinois_keeps_the_text_in_force_while_an_amendment_waits() -> None:
    kind = "act::720 ILCS 5/ Criminal Code of 2012."
    parsed = _parse("il", "il-720-5-two.html", "https://www.ilga.gov/x", kind)
    first = parsed.sections[0]
    assert first.cite == "720 ILCS 5/12-3.8"
    assert first.title == "Violation of a civil no contact order"
    assert "after amendment" not in first.body
    assert [s.cite for s in parsed.sections].count(first.cite) == 1


def test_connecticut_reads_two_letters_and_three_parts() -> None:
    parsed = _parse("ct", "ct-chap-248.html", CT)
    assert [s.cite for s in parsed.sections] == ["Conn. Gen. Stat. § 14-296aa"]
    code = get_state("ct")
    assert code.cites_in_text("sections 42a-9-101 and section 14-296aa; section 14-1.") >= {
        "Conn. Gen. Stat. § 42a-9-101",
        "Conn. Gen. Stat. § 14-296aa",
        "Conn. Gen. Stat. § 14-1",
    }


def test_north_carolina_reads_the_first_section_after_an_article_name() -> None:
    got = _bodies(_parse("nc", "nc-chapter-115c.html", NC))
    assert "N.C. Gen. Stat. § 115C-564" in got
    assert "high school diploma" in got["N.C. Gen. Stat. § 115C-564"]


def test_alaska_reads_a_heading_with_no_period_after_its_number() -> None:
    parsed = _parse("ak", "ak-11-41.html", AK)
    titles = {s.cite: s.title for s in parsed.sections}
    assert "Alaska Stat. § 11.41.438" in titles
    assert all("11.41." not in title for title in titles.values())


def test_missouri_reads_a_section_marked_with_an_asterisk() -> None:
    assert "Mo. Rev. Stat. § 571.111" in _bodies(_parse("mo", "mo-chapter-571.html", MO))


def test_rhode_island_follows_a_link_that_holds_two_versions() -> None:
    page = (FIX / "ri-44-3-index.html").read_text()
    assert "44-3-3_44-3-3.htm" in ri._SECTION_LINK.findall(page)


@pytest.mark.parametrize(
    ("pages", "cite"),
    [
        # Page 9 of T59CH5.pdf breaks after "59", which was taken for the page's own number.
        ([["x.]"], ["59", "- 509. HONORARIUMS FOR MEMBERS. The members receive"]], "59-509"),
        ([["12", '34-1006. CLERKS PROVIDE A "VOTING PLACE." (1) Each county clerk']], "34-1006"),
    ],
)  # fmt: skip
def test_idaho_reads_a_number_broken_over_lines_and_a_quoted_heading(
    pages: list[list[str]], cite: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Page:
        def __init__(self, lines: list[str]) -> None:
            self.lines = lines

        def extract_text(self) -> str:
            return "\n".join(self.lines)

    class Reader:
        def __init__(self, _: Any) -> None:
            self.pages = [Page(lines) for lines in pages]

    monkeypatch.setattr(idaho, "PdfReader", Reader)
    text = idaho._pdf_text(b"")
    assert [m.group(1) for m in idaho._SECTION.finditer(text)] == [cite]
