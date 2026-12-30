"""The Kentucky Revised Statutes from the Legislative Research Commission (K-658).

`apps.legislature.ky.gov/law/statutes/` has one page per chapter that lists the chapter's
sections (catchline and the official section URL) and one PDF per section with the statute text.
The chapter page prints the KRS database's last update date, which is the change marker: when it
moves, every chapter is read again. A section PDF is small and has no annotations; the
"History:" and commission notes after the text are kept as history/notes, never in the body.

The cite is ``KRS 344.040``; a chapter is ``KRS ch. 344``. robots.txt answers 404 (no rules), the
site's disclaimer says the statutes are public law, and decision 0369 approves the source.
"""

from __future__ import annotations

import html
import io
import re

from pypdf import PdfReader

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://apps.legislature.ky.gov/law/statutes"
INDEX = f"{ROOT}/"
OFFICIAL = ROOT

_CHAPTER_LINK = re.compile(
    r'<a[^>]+class="chapter"[^>]+href="chapter\.aspx\?id=(\d+)"[^>]*>(.*?)</a>', re.I | re.S
)
_CHAPTER_NUMBER = re.compile(r"^\s*CHAPTER\s+(\d+[A-Za-z]?)\b", re.I)
_UPDATED = re.compile(r'id="Banner1_runDate"[^>]*>\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*<', re.I)
_SECTION_LINK = re.compile(
    r'<a[^>]+class="statute"[^>]+href="statute\.aspx\?id=(\d+)"[^>]*>(.*?)</a>', re.I | re.S
)
_TAG = re.compile(r"<[^>]+>")

_NUMBER = r"\d+[A-Za-z]?\.\d+[A-Za-z0-9]*"
_CITE = re.compile(rf"\bKRS\s+({_NUMBER})\b", re.I)
_OF_STATUTES = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_NUMBER})\s+of\s+(?:the\s+)?"
    r"Kentucky\s+Revised\s+Statutes\b",
    re.I,
)
_CHAPTER_CITE = re.compile(r"\bKRS\s+ch(?:apter)?\.?\s+(\d+[A-Za-z]?)\b", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    """``344`` -> ``KRS ch. 344``; ``344.040`` -> ``KRS 344.040``."""
    if "." in number:
        return f"KRS {number}"
    return f"KRS ch. {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("."))


def _iso_date(month: str, day: str, year: str) -> str:
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


class KentuckyRevisedStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ky/government"
    abbr = "ky"
    name = "Kentucky Revised Statutes"
    short = "KRS"
    prefixes = ("KRS", "K.R.S.", "Kentucky Revised Statutes")
    time_zone = "America/New_York"
    home_url = INDEX
    source = "ky-krs"
    hosts = ("apps.legislature.ky.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each chapter page gives the chapter's sections; each section is one PDF."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no chapter list at {INDEX}")
        page = _payload(raw)
        chapters: dict[str, str] = {}
        for match in _CHAPTER_LINK.finditer(page):
            found = _CHAPTER_NUMBER.match(_clean(match.group(2)))
            if found is not None:
                chapters.setdefault(found.group(1), match.group(1))
        if not chapters:
            raise RuntimeError(f"no chapters on {INDEX}")

        units: list[FetchUnit] = []
        for number in sorted(chapters, key=_sort_key):
            url = f"{ROOT}/chapter.aspx?id={chapters[number]}"
            chapter_raw = client.get(url)  # type: ignore[attr-defined]
            if chapter_raw is None:
                raise RuntimeError(f"no chapter page at {url}")
            chapter = _payload(chapter_raw)
            stamp = None
            updated = _UPDATED.search(chapter)
            if updated is not None:
                stamp = _iso_date(updated.group(1), updated.group(2), updated.group(3))
            group = cite_for(number)
            sort_match = re.match(r"\d+", number)
            sort = int(sort_match.group(0)) if sort_match else 0
            for link, text in _SECTION_LINK.findall(chapter):
                label = _clean(text)
                first = label.split(" ", 1)[0] if label else ""
                if not first.startswith("."):
                    continue
                heading = label[len(first) :].strip(" .;:") or None
                units.append(
                    FetchUnit(
                        url=f"{ROOT}/statute.aspx?id={link}",
                        # The heading travels in `kind`: the chapter page already read it and
                        # the PDF's wrapped catchline is harder to split from its text.
                        kind=f"section::{heading or ''}",
                        stamp=stamp,
                        group=group,
                        sort=sort,
                    )
                )
        if not any(unit.kind.startswith("section::") for unit in units):
            # A chapter with no discoverable sections is a parse failure, not a silent removal.
            raise RuntimeError("no sections found on the Kentucky chapter pages")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        kind, _, heading_text = unit.kind.partition("::")
        heading: str | None = heading_text or None
        if kind != "section":
            raise ValueError(f"{unit.kind}: unknown unit")
        text = _pdf_text(payload)
        number = re.search(rf"^\s*({_NUMBER})\b", text)
        if number is None:
            return Parsed()
        cite = cite_for(number.group(1))
        chapter = number.group(1).split(".", 1)[0]
        chapter_cite = cite_for(chapter)
        if not heading:
            heading = _heading_from_text(text, number.group(1))
        body, history = _split_history(text)
        body = _strip_heading(body, number.group(1), heading)
        body = _clean_pdf_body(body)
        if not body:
            return Parsed()
        node = StateNode(
            level="section",
            cite=cite,
            parent_cite=chapter_cite,
            sort_key=_sort_key(number.group(1)),
            heading=heading,
            official_url=unit.url,
            depth=1,
        )
        chapter_node = StateNode(
            level="chapter",
            cite=chapter_cite,
            parent_cite=None,
            sort_key=_sort_key(chapter),
            heading=None,
            official_url=f"{OFFICIAL}/",
            depth=0,
        )
        section = Section(cite=cite, title=heading or "", body=body, history=history, notes=None)
        return Parsed(nodes=[chapter_node, node], sections=[section])

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for match in _CITE.finditer(text):
            found.add(cite_for(match.group(1)))
        for match in _OF_STATUTES.finditer(text):
            found.add(cite_for(match.group(1)))
        for match in _CHAPTER_CITE.finditer(text):
            found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("KRS ch. ").removeprefix("KRS ")


def _payload(raw: object) -> str:
    payload = getattr(raw, "payload", raw)
    return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)


def _pdf_text(payload: bytes) -> str:
    reader = PdfReader(io.BytesIO(payload))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _heading_from_text(text: str, number: str) -> str | None:
    """The catchline before the first subsection marker, for a PDF whose heading we lack."""
    lines = text.splitlines()
    start = 0
    for index, line in enumerate(lines):
        if re.match(rf"^\s*{re.escape(number)}\b", line):
            start = index
            break
    heading: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^\(?\d+\)", stripped) or re.match(r"^\([a-z]\)", stripped):
            break
        heading.append(stripped)
        if stripped.endswith("."):
            break
    return " ".join(heading).strip(" .;:") or None


def _split_history(text: str) -> tuple[str, str | None]:
    match = re.search(r"(?m)^(History:|Effective:)", text)
    if match is None:
        return text, None
    # `Effective:` is followed by `History:`; keep both out of the statute body.
    body = text[: match.start()]
    rest = text[match.start() :].strip()
    history = rest or None
    return body, history


def _strip_heading(body: str, number: str, heading: str | None) -> str:
    text = re.sub(rf"^\s*{re.escape(number)}\s*", "", body)
    if heading:
        folded = re.sub(r"\s+", " ", text).strip()
        target = re.sub(r"\s+", " ", heading).strip()
        if folded.startswith(target):
            # Re-find the heading in the original (line-wrapped) text.
            pattern = r"\s*".join(re.escape(word) for word in target.split())
            found = re.search(pattern, text, re.I | re.S)
            if found is not None:
                text = text[found.end() :]
    return text.lstrip(" .;:-")


def _clean_pdf_body(text: str) -> str:
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^KRS Chapter\b", stripped, re.I):
            continue
        if re.match(r"^Includes enactments through\b", stripped, re.I):
            continue
        if re.match(r"^Kentucky Revised Statutes\b", stripped, re.I):
            continue
        lines.append(" ".join(stripped.split()))
    return " ".join(lines).strip()


CODE = KentuckyRevisedStatutes()
