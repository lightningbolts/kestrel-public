"""Decision files have unique numbers (decision 0156)."""

from __future__ import annotations

from scripts.checks.decisions import check, next_number


def test_unique_numbers_pass() -> None:
    assert check(["0001-a.md", "0002-b.md"], known=frozenset()) == []


def test_a_repeated_number_fails_and_names_the_next_free_one() -> None:
    errors = check(["0001-a.md", "0002-b.md", "0002-c.md"], known=frozenset())
    assert errors == [
        "docs/decisions: 0002 is used by 0002-b.md, 0002-c.md."
        " Renumber the newer one to 0003 and update its references."
    ]


def test_a_known_pair_passes_but_a_third_file_fails() -> None:
    known = frozenset({"0002-b.md", "0002-c.md"})
    assert check(["0002-b.md", "0002-c.md"], known=known) == []
    assert len(check(["0002-b.md", "0002-c.md", "0002-d.md"], known=known)) == 1


def test_a_misnamed_file_fails() -> None:
    assert check(["notes.md", "12-short.md", "0001-Upper.md"], known=frozenset()) == [
        "docs/decisions/notes.md: name it NNNN-short-title.md (four digits, lower case)",
        "docs/decisions/12-short.md: name it NNNN-short-title.md (four digits, lower case)",
        "docs/decisions/0001-Upper.md: name it NNNN-short-title.md (four digits, lower case)",
    ]


def test_next_number_follows_the_highest() -> None:
    assert next_number(["0001-a.md", "0153-b.md", "0007-c.md"]) == "0154"
    assert next_number([]) == "0001"
