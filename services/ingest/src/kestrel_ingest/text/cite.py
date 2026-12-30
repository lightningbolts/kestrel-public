"""Cited summaries (K-72, spec section 18 B11, decision 0251): the line list a summary cites, and
the checker that keeps a sentence only when it can be tied to the lines it cites.

The model sees the version's text one line per row, each labelled `[n]`, and answers each
sentence with the first and last line it comes from. The checker never asks the model again and
never guesses: a sentence is kept only when

* its first and last line are whole numbers inside the text, first before last, and at most
  MAX_SPAN_LINES apart;
* every number in it (amounts, dates, section and RCW cites) appears in those lines; and
* at least MIN_SHARE of its content words, and at least MIN_MATCHED of them, appear in those
  lines (compared by their first STEM letters, so "landlords" matches "landlord").

Any other sentence is dropped before the summary is stored. A Spanish sentence is a translation
of one kept English sentence and keeps that sentence's citation only when it carries the same
numbers; the English words cannot be checked against Spanish, so the numbers are the check.

A version with a printed line map (`core.bill_version_line_maps`) is cited by page and line. One
with none (an HTML text with no margin numbers) is cited by the clean text's own lines, with no
page or line number. Either way each kept sentence stores the character range of its lines in the
clean text, so the text page can open the text at those lines.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

CITE_VERSION = "k72-v1"
MAX_SPAN_LINES = 30
MIN_SHARE = 0.5
MIN_MATCHED = 2
STEM = 5
MAX_SENTENCE_CHARS = 600

# Words that say nothing about what a bill does, so matching them proves nothing.
STOP = frozenset(
    """
    about above after also among another because been before being between both bill bills
    could does doing during each either every from have having here into itself just like made
    make makes many more most much must only other over same shall should since some such than
    that their them then there these they this those through under until upon very were what
    when where which while will with within without would your section sections act acts
    version state washington
    """.split()
)

_WORD = re.compile(r"[^\W\d_]+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_THOUSANDS = re.compile(r"[.,](?=\d{3}(?!\d))")


@dataclass(frozen=True)
class Line:
    """One line of the clean text: its printed page and line (None without a printed map) and
    its character range, end exclusive."""

    page: int | None
    line: int | None
    char_start: int
    char_end: int


@dataclass(frozen=True)
class Cited:
    """A kept sentence and the lines it comes from. first_line and last_line count from 1 in the
    line list the model saw."""

    body: str
    first_line: int
    last_line: int
    page_start: int | None
    line_start: int | None
    page_end: int | None
    line_end: int | None
    char_start: int
    char_end: int


def text_lines(
    text: str,
    line_map: tuple[Sequence[int], Sequence[int], Sequence[int], Sequence[int]] | None,
) -> list[Line]:
    """The lines a summary of `text` cites: the printed lines when the version has a line map
    (pages, lines, char_starts, char_ends), else each non-blank line of the clean text."""
    if line_map is not None and len(line_map[0]) > 0:
        pages, lines, starts, ends = line_map
        return [Line(p, n, s, e) for p, n, s, e in zip(pages, lines, starts, ends, strict=True)]
    out: list[Line] = []
    at = 0
    for raw in text.split("\n"):
        end = at + len(raw)
        if raw.strip():
            out.append(Line(None, None, at, end))
        at = end + 1
    return out


def numbered(text: str, lines: Sequence[Line], limit: int) -> str:
    """The text one line per row, each labelled [n], up to `limit` characters in all."""
    rows: list[str] = []
    used = 0
    for i, ln in enumerate(lines, start=1):
        row = f"[{i}] " + " ".join(text[ln.char_start : ln.char_end].split())
        if used + len(row) + 1 > limit:
            break
        rows.append(row)
        used += len(row) + 1
    return "\n".join(rows)


def _numbers(s: str) -> set[str]:
    """The numbers in `s`, written one way: thousands separators dropped, decimal marks as '.',
    so "$2,500" and "2.500 $" are one number."""
    return {_THOUSANDS.sub("", n).replace(",", ".") for n in _NUMBER.findall(s)}


def _stems(s: str) -> set[str]:
    return {
        w[:STEM] for w in (m.lower() for m in _WORD.findall(s)) if len(w) >= 4 and w not in STOP
    }


def tie(
    sentence: str, first: object, last: object, text: str, lines: Sequence[Line]
) -> Cited | None:
    """`sentence` with its citation when lines first to last (from 1) hold what it says, else
    None."""
    body = " ".join(str(sentence).split())
    if not body or len(body) > MAX_SENTENCE_CHARS:
        return None
    # The model's answer is JSON: a line must be a whole number, never a string or true.
    if not isinstance(first, int) or not isinstance(last, int):
        return None
    if isinstance(first, bool) or isinstance(last, bool):
        return None
    if not 1 <= first <= last <= len(lines) or last - first + 1 > MAX_SPAN_LINES:
        return None
    a, b = lines[first - 1], lines[last - 1]
    span = text[a.char_start : b.char_end]
    if not _numbers(body) <= _numbers(span):
        return None
    words = _stems(body)
    if not words:
        return None
    matched = words & _stems(span)
    if len(matched) < min(MIN_MATCHED, len(words)) or len(matched) < MIN_SHARE * len(words):
        return None
    return Cited(body, first, last, a.page, a.line, b.page, b.line, a.char_start, b.char_end)


def check_summary(answer: Any, text: str, lines: Sequence[Line]) -> list[Cited]:
    """The sentences of the model's answer that tie to their lines, in the model's order."""
    items = answer.get("sentences") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return []
    kept: list[Cited] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        got = tie(item.get("text", ""), item.get("first_line"), item.get("last_line"), text, lines)
        if got is not None:
            kept.append(got)
    return kept


def check_translation(english: Sequence[Cited], answer: Any) -> list[Cited]:
    """The Spanish sentences, each with its English sentence's citation. The model must answer
    one sentence per English sentence, in order; with any other count nothing is kept, since no
    sentence can be matched to its citation. A sentence whose numbers differ from its English
    sentence's is dropped."""
    items = answer.get("sentences") if isinstance(answer, dict) else None
    if not isinstance(items, list) or len(items) != len(english):
        return []
    out: list[Cited] = []
    for en, es in zip(english, items, strict=True):
        body = " ".join(str(es).split()) if isinstance(es, str) else ""
        if not body or len(body) > MAX_SENTENCE_CHARS or _numbers(body) != _numbers(en.body):
            continue
        out.append(replace(en, body=body))
    return out
