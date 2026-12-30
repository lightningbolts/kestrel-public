"""The citation checker for cited summaries (K-72, spec section 18 B11, decision 0251).

A sentence is kept only when its cited lines exist and hold what it says: every number in the
sentence is in those lines, and most of its content words are too. A Spanish sentence keeps its
English sentence's citation only when it carries the same numbers.
"""

from __future__ import annotations

from kestrel_ingest.text.cite import (
    Line,
    check_summary,
    check_translation,
    numbered,
    text_lines,
    tie,
)

TEXT = (
    "AN ACT Relating to eviction notices; amending RCW 59.12.030.\n"
    "Sec. 1. RCW 59.12.030 is amended to read as follows:\n"
    "A landlord must serve a written notice to pay rent or vacate\n"
    "by certified mail at least fourteen days before filing.\n"
    "The notice must state the amount of rent owed, up to $2,500.\n"
    "NEW SECTION. Sec. 2. This act takes effect July 1, 2027.\n"
)


def _lines() -> list[Line]:
    return text_lines(TEXT, None)


def test_text_lines_without_a_printed_map_are_the_texts_own_lines() -> None:
    lines = _lines()
    assert len(lines) == 6
    assert all(ln.page is None and ln.line is None for ln in lines)
    assert TEXT[lines[2].char_start : lines[2].char_end].startswith("A landlord must serve")


def test_text_lines_from_a_printed_map_keep_page_and_line() -> None:
    lines = text_lines(TEXT, ([1, 1], [1, 2], [0, 62], [61, 115]))
    assert lines == [Line(1, 1, 0, 61), Line(1, 2, 62, 115)]


def test_numbered_labels_each_line_and_stops_at_the_limit() -> None:
    out = numbered(TEXT, _lines(), limit=130)
    assert out.splitlines()[0] == "[1] AN ACT Relating to eviction notices; amending RCW 59.12.030."
    assert out.splitlines()[1].startswith("[2] Sec. 1.")
    assert "[3]" not in out


def test_a_sentence_drawn_from_its_lines_is_kept_with_its_range() -> None:
    lines = _lines()
    s = "Landlords must serve the notice to pay rent by certified mail fourteen days before filing."
    got = tie(s, 3, 4, TEXT, lines)
    assert got is not None
    assert (got.first_line, got.last_line) == (3, 4)
    assert TEXT[got.char_start : got.char_end] == TEXT.splitlines()[2] + "\n" + TEXT.splitlines()[3]


def test_a_sentence_with_a_number_not_in_its_lines_is_dropped() -> None:
    lines = _lines()
    assert tie("The notice must state rent owed, up to $5,000.", 5, 5, TEXT, lines) is None
    assert tie("The notice must state rent owed, up to $2,500.", 5, 5, TEXT, lines) is not None


def test_a_sentence_cited_to_the_wrong_lines_is_dropped() -> None:
    lines = _lines()
    # True of the bill, but not of line 1.
    assert tie("A landlord must serve notice by certified mail.", 1, 1, TEXT, lines) is None


def test_a_cite_outside_the_text_or_backwards_is_dropped() -> None:
    lines = _lines()
    s = "The act takes effect July 1, 2027."
    assert tie(s, 6, 6, TEXT, lines) is not None
    assert tie(s, 0, 6, TEXT, lines) is None
    assert tie(s, 6, 7, TEXT, lines) is None
    assert tie(s, 6, 5, TEXT, lines) is None
    assert tie(s, "6", 6, TEXT, lines) is None
    assert tie(s, True, 6, TEXT, lines) is None


def test_check_summary_keeps_tied_sentences_in_order_and_drops_the_rest() -> None:
    answer = {
        "sentences": [
            {"text": "The act takes effect July 1, 2027.", "first_line": 6, "last_line": 6},
            {"text": "The bill repeals the state income tax.", "first_line": 1, "last_line": 2},
            {"text": "The notice must state the rent owed.", "first_line": 5, "last_line": 5},
            {"text": "", "first_line": 5, "last_line": 5},
            "not an object",
        ]
    }
    kept = check_summary(answer, TEXT, _lines())
    assert [k.body for k in kept] == [
        "The act takes effect July 1, 2027.",
        "The notice must state the rent owed.",
    ]
    assert check_summary({"no": "sentences"}, TEXT, _lines()) == []


def test_a_translation_keeps_the_english_citation_when_its_numbers_match() -> None:
    en = check_summary(
        {
            "sentences": [
                {"text": "The act takes effect July 1, 2027.", "first_line": 6, "last_line": 6}
            ]
        },
        TEXT,
        _lines(),
    )
    es = check_translation(en, {"sentences": ["La ley entra en vigor el 1 de julio de 2027."]})
    assert [(s.body, s.first_line, s.char_start) for s in es] == [
        ("La ley entra en vigor el 1 de julio de 2027.", 6, en[0].char_start)
    ]
    # A changed year, a missing sentence, or a wrong count drops the translation.
    assert (
        check_translation(en, {"sentences": ["La ley entra en vigor el 1 de julio de 2028."]}) == []
    )
    assert check_translation(en, {"sentences": [""]}) == []
    assert check_translation(en, {"sentences": ["Una.", "Dos."]}) == []
