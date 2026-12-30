"""K-987: a Utah Code section keeps its subsection marks, sentences, and table cells."""

from pathlib import Path

from kestrel_ingest.statutes.states import FetchUnit
from kestrel_ingest.statutes.states.ut import CODE

TITLE = Path(__file__).parent / "fixtures" / "k657_ut" / "title34A.xml"
URL = "https://le.utah.gov/xcode/Title34A/C34A_1800010118000101.xml"


def _bodies(payload: bytes) -> dict[str, str]:
    return {s.cite: s.body for s in CODE.parse(FetchUnit(url=URL, kind="title"), payload).sections}


def _body(inner: str) -> str:
    payload = (
        '<title number="1"><chapter number="1-1"><section number="1-1-1"><catchline>T.</catchline>'
        f"{inner}</section></chapter></title>"
    )
    return _bodies(payload.encode())["Utah Code § 1-1-1"]


def test_subsections_keep_their_marks_and_references_their_sentence() -> None:
    # As 81-15-121 is published.
    body = _body(
        'An award confirmed under Section <xref refnumber="81-15-115">81-15-115</xref> or judgment'
        ':<subsection number="1-1-1(1)">the parties shall proceed; or</subsection>'
        '<subsection number="1-1-1(2)">the parties may:'
        '<subsection number="1-1-1(2)(a)">agree to arbitrate; or</subsection>'
        '<subsection number="1-1-1(2)(b)">absent an agreement under Subsection '
        '<xref refnumber="1-1-1(2)(a)">(2)(a)</xref>, proceed.</subsection></subsection>'
    )
    assert body.split("\n") == [
        "An award confirmed under Section 81-15-115 or judgment:",
        "(1) the parties shall proceed; or",
        "(2) the parties may:",
        "(a) agree to arbitrate; or",
        "(b) absent an agreement under Subsection (2)(a), proceed.",
    ]


def test_a_subsection_that_opens_with_another_shares_its_line() -> None:
    body = _body(
        '<subsection number="1-1-1(1)"><subsection number="1-1-1(1)(a)">First.</subsection>'
        '<subsection number="1-1-1(1)(b)">Second.</subsection></subsection>'
        '<subsection number="1-1-1(2)"/><subsection number="1-1-1(3)">Third.</subsection>'
    )
    assert body.split("\n") == ["(1)(a) First.", "(b) Second.", "(3) Third."]


def test_table_cells_and_centered_headings_stay_apart() -> None:
    body = _body(
        "<center>ARTICLE I</center><tab/>The rates are:<tbl><row><cell>Over<eol/>one</cell>"
        "<cell>0.56</cell></row><row><cell/><cell/></row></tbl>First<eol/>second"
    )
    assert body.split("\n") == ["ARTICLE I", "The rates are:", "Over one | 0.56", "First", "second"]


def test_marks_inside_tables_and_centered_text_and_a_table_in_a_table() -> None:
    body = _body(
        '<subsection number="1-1-1(1)"><center><subsection number="1-1-1(1)(a)">A</subsection>'
        '</center></subsection><tbl><row><cell><subsection number="1-1-1(2)">Pay.</subsection>'
        "</cell><cell>B<tbl><row><cell>C</cell><cell>D</cell></row></tbl>E</cell></row></tbl>"
    )
    assert body.split("\n") == ["(1)(a) A", "(2) Pay. | B C | D E"]


def test_the_published_title_lays_out_its_lists() -> None:
    lines = _bodies(TITLE.read_bytes())["Utah Code § 34A-1-102"].split("\n")
    assert lines[0] == "Unless otherwise specified, as used in this title:"
    assert lines[1].startswith('(1) "Certified mail" means a method of mailing')
    assert all(line.startswith("(") for line in lines[1:])
