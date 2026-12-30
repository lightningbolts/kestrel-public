"""The U.S. Code cites a Congress bill section changes (K-574).

The U.S. Code store writes a section as ``<title> U.S.C. <number>``, a chapter as
``<title> U.S.C. ch. <number>``, and a whole title as ``<title> U.S.C.`` (``us_code.py``). This
module reads one bill section's body, as the text extractor stored it from a PDF, and names the
code it changes. Only amending language counts: a cite that is the subject of "is amended", "are
each amended", "is further amended", "is repealed", or the like. A passing reference ("as defined
in section 2 of title 5") is not a change.

The text carries the printer's line-break hyphens ("pe- riod", "Au-thorization"), curly quotes,
dashes, runs of spaces, and newlines. Everything is normalised before matching. The amendment
instructions of an amended chapter also change the sections they name ("in section 603(b)"), and
a quoted section a chapter adds ("§ 613") is an addition, not an amendment of the chapter alone.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right, insort

# A subject cite ends at most this many characters before its verb (_subjects).
_MAX_GAP = 300

# A section number as Congress prints it: 551, 612a, 1395w-4. The U.S. Code store keeps the same
# form (us_code._label), so the cite it writes matches. The first digit stands alone ("\d", not
# "\d+") so a run of digits splits only one way (decision 0618).
_SECTION_NUMBER = r"\d[0-9A-Za-z]*(?:-[0-9A-Za-z]+)*"
# A list of section numbers: "601, 602, and 603", "601 and 602", "601 through 603".
_NUMBER_SEPARATOR = r"\s*(?:,\s*(?:and|or)?|and|or|through|to)\s*"
# The list is atomic: once it has taken every number it can, the engine never retries it with
# fewer. A long list that is not followed by "of title" otherwise backtracks through every way to
# split its separators' spaces, which is exponential in its length and held one statutes links run
# at full CPU for over an hour on a single batch (decision 0618).
_NUMBER_LIST = rf"(?>{_SECTION_NUMBER}(?:{_NUMBER_SEPARATOR}{_SECTION_NUMBER})*)"

_QUOTES = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)

# A cite that is only a passing reference ("as defined in section 2 of title 5") is not the
# subject of the amending verb. The check looks at the words just before the cite.
_REFERENCE_LEAD = re.compile(
    r"(?:\b(?:as\s+defined|as\s+provided|as\s+described|referred\s+to|specified|described)\s+in\s+"
    r"|\b(?:in|under|of|from|to|by|pursuant\s+to|in\s+accordance\s+with|see(?:\s+also)?|means)\s+)$",
    re.I,
)
# A part of the cited section is the real subject: "Subsection (b) of section 603 of title 5" or
# "paragraph (2) of section 1077(a)". The "of" before the cite is then not a passing reference.
_PART_LEAD = re.compile(
    r"\b(?:sub)?(?:sections?|paragraphs?|subparagraphs?|clauses?|subclauses?|items?|subitems?)"
    r"\s+(?:\([0-9A-Za-z]+\)\s*)+(?:(?:and|or|through)\s+(?:\([0-9A-Za-z]+\)\s*)+)?of\s+$",
    re.I,
)
# Two cites joined as one subject: "section 2 of title 5, United States Code, and section 3".
_CONJUNCTION = re.compile(
    r"[\s,;]*(?:United\s+States\s+Code[\s,;]*)?(?:and|or)\b[\s,;]*",
    re.I,
)

# The forms a U.S. Code cite takes in bill text.
_CHAPTER_OF_TITLE = re.compile(
    r"\bchapter\s+(?P<num>\d+[A-Za-z]?)\s+of\s+(?:the\s+)?title\s+(?P<title>\d+[A-Za-z]?)\b",
    re.I,
)
_SECTIONS_OF_TITLE = re.compile(
    rf"\b(?:sections?|secs?\.)\s+(?P<nums>{_NUMBER_LIST})"
    rf"(?:\s*\([^)]*\))*+\s+of\s+(?:the\s+)?title\s+(?P<title>\d+[A-Za-z]?)\b",
    re.I,
)
_DIRECT = re.compile(
    rf"\b(?P<title>\d+[A-Za-z]?)\s+U\.?\s*S\.?\s*C\.?\s*(?:§{{1,2}}\s*)?"
    rf"(?P<num>{_SECTION_NUMBER})\b"
)
_TITLE_CODE = re.compile(
    r"\btitle\s+(?P<title>\d+[A-Za-z]?)\s*(?:,|of)?\s*(?:the\s+)?United\s+States\s+Code\b",
    re.I,
)

# The passive amending verbs this parser trusts. The subject is the cite just before the verb.
_AMEND = re.compile(
    r"\b(?:is|are)\b(?:\s+(?:each|further|hereby|also|thereafter|subsequently)){0,4}"
    r"\s+amended\b",
    re.I,
)
_REPEAL = re.compile(
    r"\b(?:is|are)\b(?:\s+(?:each|hereby|also|thereafter|subsequently)){0,4}\s+repealed\b",
    re.I,
)
# Within an amended (or repealed) chapter or title, "in section 603" changes that section.
_IN_SECTION = re.compile(
    rf"\bin\s+(?:the\s+)?sections?\s+(?P<nums>{_NUMBER_LIST})",
    re.I,
)
# A quoted new section: '"§ 613."' or '"§ 612a"'. The quote and section symbol keep it apart
# from a reference to an existing section ("inserting after section 612") and from a cross-
# reference inside the inserted text ("section 552a").
_NEW_SECTION = re.compile(rf'["\']\s*§\s*(?P<num>{_SECTION_NUMBER})')
_ADD_CUE = re.compile(r"\b(?:adding|inserting|inserts?|adds?)\b", re.I)


class _Cite:
    __slots__ = ("start", "end", "kind", "title", "number")

    def __init__(self, start: int, end: int, kind: str, title: str, number: str | None):
        self.start = start
        self.end = end
        self.kind = kind  # section, chapter, or title
        self.title = title
        self.number = number

    @property
    def cite(self) -> str:
        if self.kind == "section":
            return f"{self.title} U.S.C. {self.number}"
        if self.kind == "chapter":
            return f"{self.title} U.S.C. ch. {self.number}"
        return f"{self.title} U.S.C."


class _Action:
    __slots__ = ("start", "end", "kind")

    def __init__(self, start: int, end: int, kind: str):
        self.start = start
        self.end = end
        self.kind = kind  # amends or repeals


def _normalise(body: str) -> str:
    """One line, with the printer's line-break hyphens joined and curly quotes made straight."""
    text = body.translate(_QUOTES).replace("\u00ad", "")
    # "pe- riod", "Au-thorization", "Unit- ed": a hyphen at a line break inside a word.
    text = re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", text)
    # Em dashes separate clauses; in "amended— (1)" they are punctuation, not part of the cite.
    text = text.replace("—", " - ").replace("–", "-")
    return re.sub(r"\s+", " ", text).strip()


def _overlaps(span: tuple[int, int], taken: list[tuple[int, int]]) -> bool:
    """Whether ``span`` overlaps a span in ``taken``.

    ``taken`` holds disjoint spans sorted by start (``_cites`` adds only spans that overlap
    nothing), so they are sorted by end too and only the two neighbours of ``span`` can overlap
    it. A linear scan made a long omnibus section quadratic (decision 0615).
    """
    start, end = span
    i = bisect_left(taken, span)
    if i > 0 and taken[i - 1][1] > start:
        return True
    return i < len(taken) and taken[i][0] < end


def _cites(text: str) -> list[_Cite]:
    """Every U.S. Code cite the text names, with the longer, more specific form winning."""
    cites: list[_Cite] = []
    taken: list[tuple[int, int]] = []
    patterns: tuple[tuple[re.Pattern[str], str], ...] = (
        (_CHAPTER_OF_TITLE, "chapter"),
        (_SECTIONS_OF_TITLE, "section"),
        (_DIRECT, "section"),
        (_TITLE_CODE, "title"),
    )
    for pattern, kind in patterns:
        for match in pattern.finditer(text):
            span = match.span()
            if _overlaps(span, taken):
                continue
            insort(taken, span)
            title = match.group("title")
            if kind == "chapter":
                cites.append(_Cite(span[0], span[1], "chapter", title, match.group("num")))
            elif kind == "section":
                if "nums" in match.groupdict():
                    for number in re.findall(_SECTION_NUMBER, match.group("nums")):
                        cites.append(_Cite(span[0], span[1], "section", title, number))
                else:
                    cites.append(_Cite(span[0], span[1], "section", title, match.group("num")))
            else:
                cites.append(_Cite(span[0], span[1], "title", title, None))
    return sorted(cites, key=lambda cite: (cite.end, cite.start))


def _actions(text: str) -> list[_Action]:
    actions: list[_Action] = []
    for pattern, kind in ((_AMEND, "amends"), (_REPEAL, "repeals")):
        for match in pattern.finditer(text):
            actions.append(_Action(match.start(), match.end(), kind))
    return sorted(actions, key=lambda a: a.start)


def _subjects(text: str, cites: list[_Cite], ends: list[int], action: _Action) -> list[_Cite]:
    """The cites the action's verb applies to: the nearest ones before it in the same clause.

    A list of sections ("sections 601 and 602") shares one span, so every cite in it is a
    subject of the verb.

    ``cites`` is sorted by end and ``ends`` holds their ends. Only a cite ending within
    ``_MAX_GAP`` characters before the verb can qualify, so only that window is read: scanning
    every cite and slicing the text up to each one made a long omnibus section take hours
    (decision 0615).
    """
    lo = bisect_left(ends, action.start - _MAX_GAP)
    hi = bisect_right(ends, action.start)
    eligible: list[_Cite] = []
    for cite in cites[lo:hi]:
        gap = text[cite.end : action.start]
        if re.search(r'[;"]', gap) or re.search(r"\.\s+[A-Z]", gap):
            continue
        before = text[max(0, cite.start - 40) : cite.start]
        if _REFERENCE_LEAD.search(before) and not _PART_LEAD.search(before):
            continue
        eligible.append(cite)
    if not eligible:
        return []
    best_end = max(cite.end for cite in eligible)
    chosen = [cite for cite in eligible if cite.end == best_end]
    # The same verb can govern two cites joined by "and": "section 2 of title 5, United States
    # Code, and section 3 ... are each amended". Walk back only across that conjunction.
    while True:
        start = min(cite.start for cite in chosen)
        previous = max(
            (cite for cite in eligible if cite.end <= start),
            key=lambda cite: cite.end,
            default=None,
        )
        if previous is None or not _CONJUNCTION.fullmatch(text[previous.end : start]):
            break
        chosen.append(previous)
    return sorted(chosen, key=lambda cite: cite.start)


def links_in(body: str) -> list[tuple[str, str]]:
    """The ``(cite, kind)`` pairs one bill section's body changes.

    ``kind`` is ``amends``, ``repeals``, or ``adds``. Only cites in amending language count and
    each pair appears once.
    """
    text = _normalise(body)
    lower = text.lower()
    if "amended" not in lower and "repealed" not in lower:
        return []

    cites = _cites(text)
    ends = [cite.end for cite in cites]
    actions = _actions(text)
    links: set[tuple[str, str]] = set()

    for index, action in enumerate(actions):
        subjects = _subjects(text, cites, ends, action)
        if not subjects:
            continue
        for subject in subjects:
            links.add((subject.cite, action.kind))
        # The amendment instructions of a chapter or title name the sections they change. A
        # quoted section symbol is a new section under the chapter or title, not a change to the
        # section it follows. A section subject's own "in section N" is a paragraph of itself.
        structural = [subject for subject in subjects if subject.kind in ("chapter", "title")]
        if not structural:
            continue
        subject = structural[0]
        next_start = actions[index + 1].start if index + 1 < len(actions) else len(text)
        scope = text[action.end : next_start]
        for match in _IN_SECTION.finditer(scope):
            for number in re.findall(_SECTION_NUMBER, match.group("nums")):
                links.add((f"{subject.title} U.S.C. {number}", action.kind))
        if action.kind == "amends":
            # The first cue in the scope comes before a quoted section exactly when some cue does:
            # the character at match.start() is a quote, so cutting the scope there changes no
            # word boundary. One search per scope, not one per quoted section.
            cue = _ADD_CUE.search(scope)
            for match in _NEW_SECTION.finditer(scope):
                if cue is not None and cue.end() <= match.start():
                    links.add((f"{subject.title} U.S.C. {match.group('num')}", "adds"))

    return sorted(links)
