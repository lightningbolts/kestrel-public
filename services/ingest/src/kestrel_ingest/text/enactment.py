"""Effective dates, expirations, and partial vetoes from a Washington session law (spec section
18, B7; K-68, decision 0256).

The session law PDF ("Session Law", source version key ending `.SL`) is the bill as enacted. It
holds everything B7 needs, in three places:

- **The certificate of enrollment** (page 1, no margin numbers). The code reviser prints the
  act's effective date there, already resolved: an emergency clause becomes the governor's
  approval date, and a vetoed emergency clause leaves the general date (90 days after the
  session). `EFFECTIVE DATE: April 1, 2026—Except for section 4, which takes effect July 1,
  2027.` The certificate also prints "(partial veto)" and the approval line.
- **The text** (margin-numbered lines, read by `pdf_lines.extract`). A section the governor
  vetoed keeps its text, with its heading starred: `*NEW SECTION. Sec. 4.` Expirations are
  sentences in the text: `This section expires June 30, 2035.` inside a section, or `Section 5
  of this act expires June 30, 2035.` A contingency (`If specific funding ... is not provided
  by June 30, 2026, ... this act is null and void.`) has no date that can be stated, so it is
  kept with no date and the page shows "Not available" (spec section 18, rules for part B).
- **The notes and the governor's message** (no margin numbers). `*Sec. 4 was vetoed. See
  message at end of chapter.` follows the vetoed section, and the message itself follows the
  passage dates at the end, from "Note: Governor's explanation of partial veto is as follows:"
  to "--- END ---".

Nothing here guesses. A date that does not parse is stored as None, never estimated. A sentence
inside a vetoed section is not law, so it gives no date. `parse` is pure: bytes in, an
`Enactment` out, with no database and no network.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pypdf import PdfReader

from kestrel_ingest.text.pdf_lines import extract

PARSER_VERSION = "k68-v1"

Kind = Literal["effective", "expires", "contingent"]

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        "January February March April May June July August September October November"
        " December".split()
    )
}
_DATE = re.compile(r"\b(" + "|".join(_MONTHS) + r") (\d{1,2}), (\d{4})\b")
_NUMBERED = re.compile(r"^ *\d{1,3} {2,}\S")
# A section heading in the clean text, starred when the governor vetoed it.
_HEADING = re.compile(r"(?m)^(\*?)(?:NEW SECTION\. )?Sec\. (\d+)\.")
_VETO_NOTE = re.compile(r"\*Sec\. (\d+) was (partially )?vetoed\.")
_MESSAGE_START = "Note: Governor's explanation of partial veto is as follows:"
_MESSAGE_END = "--- END ---"
# The running footer of a session law page ('p. 18 E2SHB 2215.SL').
_FOOTER = re.compile(r"^p\. \d+ \S+ \d+(?:-\S+)?\.SL$")
_SECTIONS = r"(?:[Ss]ections? [\d,()a-z ]+?(?: (?:and|through) \d+)*)"


@dataclass(frozen=True)
class DateItem:
    kind: Kind
    on_date: date | None  # None when the text states no date that parses: "Not available"
    sections: tuple[int, ...]  # the sections it covers; () is the whole act
    except_sections: tuple[int, ...]  # sections left out of a whole-act date
    cite: str  # where it is stated: 'Certificate of enrollment' or 'Sec. 7'
    quote: str  # the words it comes from


@dataclass(frozen=True)
class VetoedSection:
    section: int
    partial: bool  # an item veto inside the section, not the whole section
    heading: str  # 'NEW SECTION. Sec. 4.', or 'Sec. 4.' when the heading was not found
    excerpt: str  # the section's first 300 characters, shown struck through


@dataclass(frozen=True)
class Enactment:
    approved_on: date | None
    partial_veto: bool
    dates: tuple[DateItem, ...]
    vetoed: tuple[VetoedSection, ...]
    veto_message: str | None
    notes: tuple[str, ...] = field(default=())  # what did not parse, for the run log


def _date(s: str) -> date | None:
    m = _DATE.search(s)
    if not m:
        return None
    try:
        return date(int(m[3]), _MONTHS[m[1]], int(m[2]))
    except ValueError:
        return None


def section_numbers(s: str) -> tuple[int, ...]:
    """'section 4' -> (4,); 'sections 3 and 5' -> (3, 5); 'sections 1 through 5' -> (1..5);
    'sections 2, 3, and 7' -> (2, 3, 7). A subsection mark ('3(1)') counts as its section."""
    out: list[int] = []
    for a, b in re.findall(r"(\d+)(?:\([^)]*\))*(?: through (\d+))?", s):
        lo = int(a)
        out.extend(range(lo, int(b) + 1) if b else [lo])
    return tuple(sorted(set(out)))


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _plain_lines(reader: PdfReader) -> list[list[str]]:
    """Each page's lines that carry no margin number, spaces collapsed, blanks dropped."""
    pages = []
    for page in reader.pages:
        text = page.extract_text(extraction_mode="layout") or ""
        pages.append(
            [_clean(ln) for ln in text.splitlines() if ln.strip() and not _NUMBERED.match(ln)]
        )
    return pages


def _cover(first: list[str]) -> tuple[str | None, date | None, bool]:
    """The certificate's EFFECTIVE DATE statement, the approval date, and its partial veto mark."""
    effective = None
    for i, ln in enumerate(first):
        if ln.startswith("EFFECTIVE DATE:"):
            parts = [ln]
            for nxt in first[i + 1 :]:
                if nxt.startswith("Passed by"):
                    break
                parts.append(nxt)
            effective = _clean(" ".join(parts))
            break
    approved = None
    for ln in first:
        if ln.startswith("Approved "):
            approved = _date(ln)
            break
    return effective, approved, any(ln == "(partial veto)" for ln in first)


def _cover_dates(statement: str) -> list[DateItem]:
    """`EFFECTIVE DATE: April 1, 2026—Except for section 4, which takes effect July 1, 2027.`
    The general date covers the act except the sections each later clause names."""
    cite, body = "Certificate of enrollment", statement.removeprefix("EFFECTIVE DATE:").strip()
    head, _, rest = body.partition("—")
    general = _date(head) if _DATE.fullmatch(head.strip().rstrip(".")) else None
    out: list[DateItem] = []
    excepted: list[int] = []
    for clause in re.split(r";\s*(?:and\s+)?", rest.removeprefix("Except for ")) if rest else []:
        m = re.match(r"(?:Except for )?(" + _SECTIONS + r"), which takes? effect (.+)", clause)
        if not m:
            out.append(DateItem("contingent", None, (), (), cite, statement))
            continue
        secs = section_numbers(m[1])
        excepted.extend(secs)
        on = _date(m[2]) if _DATE.match(m[2]) else None
        out.append(DateItem("effective", on, secs, (), cite, statement))
    item = DateItem("effective", general, (), tuple(sorted(set(excepted))), cite, statement)
    return [item, *out]


def _sections(text: str) -> list[tuple[int, bool, str, str]]:
    """(number, starred, heading, body) for each section of the clean text, in order."""
    found = list(_HEADING.finditer(text))
    out = []
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        body = text[m.start() : end].strip()
        out.append((int(m[2]), bool(m[1]), m.group(0).lstrip("*"), body))
    return out


def _sentences(body: str) -> list[str]:
    # A sentence ends at a period followed by a space or a line end; "Sec. 3." and "RCW
    # 43.216.802" do not end one, because the period is followed by a digit or ends a heading.
    parts = re.split(r"(?<=[a-z0-9)\]])\.(?=\s+[A-Z(\"]|\s*$)", body)
    return [_clean(p) + "." for p in parts if p.strip()]


_THIS_SECTION = re.compile(r"\bThis section (expires|takes effect) (.*)")
_THESE = re.compile(r"\b(" + _SECTIONS + r") of this act (?:expires?|takes? effect)\b")
_THIS_ACT = re.compile(r"^This act (expires|takes effect) (.*)")


def _text_dates(sections: list[tuple[int, bool, str, str]]) -> list[DateItem]:
    """Expirations, dated effective sentences, and contingencies stated in sections that are law."""
    out: list[DateItem] = []
    for number, starred, heading, body in sections:
        if starred:
            continue  # vetoed: not law
        cite = f"Sec. {number}"
        for s in _sentences(body.removeprefix("*").removeprefix(heading)):
            low = s.lower()
            if s.startswith("If ") and "null and void" in low and "any provision" not in low:
                out.append(DateItem("contingent", None, (), (), cite, s))
                continue
            if m := _THIS_SECTION.search(s):
                kind: Kind = "expires" if m[1] == "expires" else "effective"
                if kind == "effective" and "immediately" in m[2]:
                    continue  # the certificate states the resolved date
                on = _date(m[2]) if _DATE.match(m[2]) else None
                out.append(DateItem(kind, on, (number,), (), cite, s))
            elif m := _THESE.search(s):
                kind = "expires" if "expire" in s[m.end(1) :][:20] else "effective"
                tail = s[m.end() :].strip()
                on = _date(tail) if _DATE.match(tail) else None
                out.append(DateItem(kind, on, section_numbers(m[1]), (), cite, s))
            elif m := _THIS_ACT.search(s):
                if m[1] == "expires":
                    on = _date(m[2]) if _DATE.match(m[2]) else None
                    out.append(DateItem("expires", on, (), (), cite, s))
    return out


def _message(pages: list[list[str]]) -> str | None:
    lines = [ln for page in pages for ln in page]
    try:
        start = lines.index(_MESSAGE_START)
    except ValueError:
        return None
    body = []
    for ln in lines[start + 1 :]:
        if ln == _MESSAGE_END:
            break
        if not _FOOTER.match(ln):
            body.append(ln)
    return " ".join(body).strip() or None


def _vetoed(
    pages: list[list[str]],
    message: str | None,
    sections: list[tuple[int, bool, str, str]],
) -> list[VetoedSection]:
    partial: dict[int, bool] = {}
    for ln in (ln for page in pages for ln in page):
        for m in _VETO_NOTE.finditer(ln):
            partial[int(m[1])] = partial.get(int(m[1]), True) and bool(m[2])
    for number, starred, _, _ in sections:
        if starred:
            partial.setdefault(number, False)
    approval = r"without my approval as to (.+?),? (?:[A-Z][a-z]+ )+"
    if message and (said := re.search(approval, message)):
        for n in section_numbers(said[1]):
            partial.setdefault(n, "(" in said[1])
    by_number = {n: (h, b) for n, _, h, b in sections}
    out = []
    for n in sorted(partial):
        heading, body = by_number.get(n, (f"Sec. {n}.", ""))
        out.append(VetoedSection(n, partial[n], heading, body.lstrip("*")[:300]))
    return out


def _dedupe(items: list[DateItem]) -> list[DateItem]:
    """One item per kind, date, and sections, the first stated (the certificate before the text)."""
    seen: set[tuple[str, date | None, tuple[int, ...], tuple[int, ...]]] = set()
    out = []
    for it in items:
        key = (it.kind, it.on_date, it.sections, it.except_sections)
        if it.on_date is not None and key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def parse(pdf: bytes) -> Enactment:
    """What a Washington session law says about when it takes effect, what expires, and what the
    governor vetoed."""
    reader = PdfReader(io.BytesIO(pdf))
    pages = _plain_lines(reader)
    text = extract(pdf).text
    statement, approved, marked = _cover(pages[0] if pages else [])
    sections = _sections(text)
    message = _message(pages)
    vetoed = _vetoed(pages, message, sections)
    gone = {v.section for v in vetoed if not v.partial}
    notes: list[str] = []
    items: list[DateItem] = []
    if statement:
        items.extend(_cover_dates(statement))
    else:
        notes.append("no EFFECTIVE DATE on the certificate")
        items.append(DateItem("effective", None, (), (), "Certificate of enrollment", ""))
    # A text date restating the certificate's adds nothing; one in a vetoed section is not law.
    for it in _text_dates(sections):
        if it.sections and set(it.sections) <= gone:
            continue
        if it.kind == "effective" and any(
            c.kind == "effective" and c.on_date == it.on_date and c.sections == it.sections
            for c in items
        ):
            continue
        items.append(it)
    for it in items:
        if it.on_date is None:
            notes.append(f"{it.cite}: no date parsed from {it.quote[:80]!r}")
    return Enactment(
        approved_on=approved,
        partial_veto=marked or bool(vetoed),
        dates=tuple(_dedupe(items)),
        vetoed=tuple(vetoed),
        veto_message=message,
        notes=tuple(notes),
    )
