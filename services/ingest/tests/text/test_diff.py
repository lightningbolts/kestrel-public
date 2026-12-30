"""The word diff (spec section 16, "Diff")."""

from __future__ import annotations

from kestrel_ingest.text.diff import Segment, diff, hunks, tokens, word_counts
from kestrel_ingest.text.pdf_lines import extract

from .conftest import pdf


def test_tokens_are_words_punctuation_and_whitespace_runs() -> None:
    assert tokens("Sec. 1.  (1) fewer") == [
        "Sec",
        ".",
        " ",
        "1",
        ".",
        "  ",
        "(",
        "1",
        ")",
        " ",
        "fewer",
    ]


def test_changes_merge_across_whitespace() -> None:
    segs = diff(
        "fewer than 10 employees until 2030 must", "fewer than 25 employees until 2032 must"
    )
    assert segs[0] == Segment("=", "fewer than ", "fewer than ")
    assert [s for s in segs if s.op != "="] == [
        Segment("-", "10", ""),
        Segment("+", "", "25"),
        Segment("-", "2030", ""),
        Segment("+", "", "2032"),
    ]
    # Two changed words with only a space between them become one strike and one insert.
    segs = diff("fewer than 10 employees must", "fewer than 25 workers must")
    assert [s for s in segs if s.op != "="] == [
        Segment("-", "10 employees", ""),
        Segment("+", "", "25 workers"),
    ]


def test_reflowed_spacing_is_not_a_change() -> None:
    segs = diff("the board\nmust adopt  rules", "the board must adopt rules")
    assert all(s.op == "=" for s in segs)
    assert word_counts(segs) == (0, 0)
    assert hunks(segs) == []


def test_segments_rebuild_both_texts() -> None:
    old, new = extract(pdf("1128")).text, extract(pdf("1128-S")).text
    segs = diff(old, new)
    assert "".join(s.old for s in segs) == old
    assert "".join(s.new for s in segs) == new


def test_hunks_carry_offsets_and_context() -> None:
    old = "The affirmative vote of five board members is required for the board to act."
    new = "The affirmative vote of six board members is required for the board to act."
    [h] = hunks(diff(old, new), context=3)
    assert h["segments"] == [
        ["=", " affirmative vote of "],
        ["-", "five"],
        ["+", "six"],
        ["=", " board members is "],
    ]
    assert old[h["change_old_offset"] :].startswith("five")
    assert new[h["change_new_offset"] :].startswith("six")
    assert old[h["old_offset"] :].startswith(" affirmative vote of five")


def test_context_keeps_the_first_and_last_words_of_the_document() -> None:
    # The change is two words from each end, so the context fits and must keep "The" and "act."
    old, new = "The board shall act.", "The board shall not act."
    [h] = hunks(diff(old, new), context=3)
    assert h["segments"] == [["=", "The board shall "], ["+", "not "], ["=", "act."]]
    assert h["old_offset"] == 0 and h["new_offset"] == 0

    [h] = hunks(diff("A fee applies.", "A fee never applies."), context=12)
    old_side = "".join(t for op, t in h["segments"] if op != "+")
    new_side = "".join(t for op, t in h["segments"] if op != "-")
    assert old_side == "A fee applies."
    assert new_side == "A fee never applies."


def test_context_still_stops_at_the_word_limit() -> None:
    old = "one two three four five six seven"
    new = "one two three four FIVE six seven"
    [h] = hunks(diff(old, new), context=2)
    assert h["segments"] == [
        ["=", " three four "],
        ["-", "five"],
        ["+", "FIVE"],
        ["=", " six seven"],
    ]
    assert old[h["old_offset"] :].startswith(" three four five")
