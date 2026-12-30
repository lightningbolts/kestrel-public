"""K-989: Iowa and Massachusetts sections keep their numbers and their paragraphs."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from kestrel_ingest.statutes.states import FetchUnit
from kestrel_ingest.statutes.states.ia import CODE as IOWA
from kestrel_ingest.statutes.states.ma import CODE as MASS

FIXTURES = Path(__file__).parent / "fixtures"
_X = 'xmlns="http://www.w3.org/1999/xhtml"'


def _block(kind: str, number: str, inner: str, headline: str = "") -> str:
    note = f'<span class="headnote">{headline}</span>' if headline else ""
    return (
        f'<div class="{kind}"><div class="heading"><span class="identifier">{number}</span>'
        f"{note}</div>{inner}</div>"
    )


def _iowa(inner: str) -> list[str]:
    return IOWA._body(ET.fromstring(f"<div {_X}>{inner}</div>")).split("\n")


def test_iowa_prints_each_number_as_the_code_does() -> None:
    parts = _block("subparaPart", "A", "<p>Deep.</p>")
    subdivision = (
        '<span class="subparaSubdiv"><div class="heading"><span class="identifier">i</span></div>'
        f"<p>Fourth.</p>{parts}</span>"
    )
    division = _block("subparaDiv", "a", f"<p>Third.</p>{subdivision}")
    para = _block("letteredPara", "a", _block("subpara", "1", f"<p>First.</p>{division}"))
    assert _iowa(
        "<p>The court shall:</p>"
        + _block("subsection", "1", para)
        + _block("subsection", "2", "<p>Record it.</p>", "Duties of recorder.")
        + _block("subsection", "3", "", "Reserved.")
        + "<p>Closing words.</p>"
    ) == [
        "The court shall:",
        "1. a. (1) First.",
        "(a) Third.",
        "(i) Fourth.",
        "(A) Deep.",
        "2. Duties of recorder. Record it.",
        "3. Reserved.",
        "Closing words.",
    ]


def test_iowa_spells_out_the_empty_spans() -> None:
    def gap(kind: str) -> str:
        return f'<span class="{kind}"/>'

    tab, line = gap("tabLeader"), gap("new-line")
    table = (
        f'<div class="form"><p>WEIGHT TABLE {gap("em-dash")} ROADS</p>Distance{line}'
        f"{gap('en-space')}in feet{tab}2 Axles{tab}3 Axles{line}{gap('single-solid-line')}{line}"
        f"{tab}{gap('en-space')}4{tab}34,000{line}{tab}5{tab}34,000{tab}40,000</div>"
    )
    headline = f"Application {gap('em-dash')} persons eligible."
    assert _iowa(
        _block("subsection", "1", f"<p>Weights:{table}</p>", headline)
        + f"<p>See <span>§3901{gap('en-dash')}3904</span>, in {gap('dotLeader')} County.</p>"
        + f'<div class="form">Name{line}<span>Date</span> signed</div>'
    ) == [
        "1. Application — persons eligible. Weights:",
        "WEIGHT TABLE — ROADS",
        "Distance",
        "in feet | 2 Axles | 3 Axles",
        "4 | 34,000",
        "5 | 34,000 | 40,000",
        "See §3901–3904, in ____ County.",
        "Name",
        "Date signed",
    ]


def test_iowa_chapter_216() -> None:
    unit = FetchUnit(url="https://www.legis.iowa.gov/216_slim.xml", kind="chapter")
    parsed = IOWA.parse(unit, (FIXTURES / "k657_ia/chapter216.xml").read_bytes())
    body = next(s.body for s in parsed.sections if s.cite == "Iowa Code § 216.2")
    lines = body.split("\n")
    assert lines[0] == "When used in this chapter, unless the context otherwise requires:"
    assert lines[1].startswith("1. “Agency” means the administrative function")
    assert lines[2].startswith("2. ")


def test_massachusetts_starts_a_line_for_each_paragraph() -> None:
    unit = FetchUnit(
        url="https://malegislature.gov/Laws/GeneralLaws/PartI/TitleXXI/Chapter151B/Section4",
        kind="section",
    )
    parsed = MASS.parse(unit, (FIXTURES / "k656_ma/section4.html").read_bytes())
    lines = parsed.sections[0].body.split("\n")
    assert lines[0] == "Section 4. It shall be an unlawful practice:"
    assert lines[1].startswith("1. For an employer, by himself or his agent")
    assert lines[2].startswith("1A. It shall be unlawful discriminatory practice")
    assert all(line == " ".join(line.split()) and line for line in lines)
