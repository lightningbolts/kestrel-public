"""The Code of Virginia from the Division of Legislative Automated Systems (K-659, decisions
0661 and 0669).

`law.lis.virginia.gov/vacode/` lists every title. A title's whole text is one answer from
`/vacodefull/title<title>/`, carrying the title heading, its chapters, and every section, so a
full read is about 80 requests, not one per section. The site asks robots readers for a
`Crawl-delay` of 10 seconds; `PoliteClient` honors it through the shared robots parser.

The cite is `Va. Code § 40.1-1`; a title is `Va. Code tit. 40.1` and a chapter is
`Va. Code tit. 40.1 ch. 1`. Only the statute text is kept; the source history at the end of a
section goes in the history field, and no annotations are taken.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://law.lis.virginia.gov"
INDEX = f"{ROOT}/vacode/"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(r'href=[\'"]/vacode/title([0-9A-Za-z.]+)/[\'"]', re.I)
_UPDATES = re.compile(r"(\d{4})\s+Updates", re.I)
_TITLE_URL = re.compile(r"/vacodefull/title([0-9A-Za-z.]+)/", re.I)

_TAG = re.compile(r"<[^>]+>")
_CONTENT = re.compile(r"<span id='va_code' class=\"content\">(.*)", re.I | re.S)
_TITLE_NAME = re.compile(
    r"<title>Code of Virginia\s*-\s*Title\s+([0-9A-Za-z.]+)\.\s*(.*?)</title>",
    re.I | re.S,
)
_H2 = re.compile(r"<h2>(.*?)</h2>", re.I | re.S)
_CHAPTER = re.compile(r"<h3>\s*Chapter\s+([0-9A-Za-z.]+)\.\s*(.*?)</h3>", re.I | re.S)
_SECTION = re.compile(
    r"<b>§\s*([0-9]+(?:\.[0-9]+)?-[0-9][0-9A-Za-z.:-]*)\.\s*(.*?)</b>", re.I | re.S
)
_HISTORY = re.compile(
    r"^(?:Code\s+(?:19|20)\d{2}|Code\s+of\s+Va\.|Acts\s+(?:19|20)\d{2}|\d{4},\s+c\.)", re.I
)

# The forms a Virginia Code cite takes in bill text and in the code.
_SECTION_NUM = r"\d{1,2}(?:\.\d+)?-\d+(?:\.\d+)?(?::\d+)?"
_CITE = re.compile(rf"\bVa\.?\s+Code\s*(?:§{{1,2}}\s*)?({_SECTION_NUM})\b", re.I)
_FULL = re.compile(rf"\bCode\s+of\s+Virginia\s*,?\s*(?:§{{1,2}}\s*)?({_SECTION_NUM})\b", re.I)
_OF_CODE = re.compile(rf"\bsection\s+({_SECTION_NUM})\s+of\s+the\s+Code\s+of\s+Virginia\b", re.I)
_BARE = re.compile(rf"§{{1,2}}\s*({_SECTION_NUM})\b")


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    return f"Va. Code § {number}"


def title_cite(title: str) -> str:
    return f"Va. Code tit. {title}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"Va. Code tit. {title} ch. {chapter}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.:-]", number))


def _paragraphs(fragment: str) -> list[str]:
    text = re.sub(r"<br\s*/?>|</p>|</h3>|</div>", "\n", fragment, flags=re.I)
    lines = [_clean(line) for line in text.splitlines()]
    return [line for line in lines if line and line != "\u00a0"]


class VirginiaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:va/government"
    abbr = "va"
    name = "Code of Virginia"
    short = "Va. Code"
    prefixes = ("Va. Code", "Code of Virginia")
    time_zone = "America/New_York"
    home_url = INDEX
    source = "va-code"
    hosts = ("law.lis.virginia.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each title's whole text, stamped with the annual update year."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no Code index at {INDEX}")
        payload = getattr(raw, "payload", raw)
        index = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        updates = _UPDATES.search(index)
        stamp = updates.group(1) if updates else None
        titles = sorted(set(_TITLE_LINK.findall(index)), key=_sort_key)
        if not titles:
            raise RuntimeError(f"no titles under {INDEX}")
        return [
            FetchUnit(
                url=f"{ROOT}/vacodefull/title{title}/",
                kind="title",
                stamp=stamp,
                group=title_cite(title),
                sort=int(re.match(r"\d+", title).group(0)),  # type: ignore[union-attr]
            )
            for title in titles
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        match = _TITLE_URL.search(urlsplit(unit.url).path)
        if match is None:
            return Parsed()
        title = match.group(1)
        name = _TITLE_NAME.search(page)
        heading = _clean(name.group(2)).strip(" .") if name else None
        if heading is None:
            h2 = _H2.search(page)
            heading = _clean(h2.group(1)).strip(" .") if h2 else None
        content = _CONTENT.search(page)
        body = content.group(1) if content else page

        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title),
                heading=heading,
                official_url=f"{ROOT}/vacode/title{title}/",
                depth=0,
            )
        ]
        chapters: list[tuple[int, str, str, str]] = []
        for chapter in _CHAPTER.finditer(body):
            number = chapter.group(1)
            name_text = _clean(chapter.group(2)).strip(" .")
            cite = chapter_cite(title, number)
            chapters.append((chapter.start(), number, cite, name_text or number))
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=cite,
                    parent_cite=title_cite(title),
                    sort_key=_sort_key(f"{title}.{number}"),
                    heading=name_text or None,
                    official_url=f"{ROOT}/vacode/title{title}/chapter{number}/",
                    depth=1,
                )
            )

        sections: list[Section] = []
        starts = list(_SECTION.finditer(body))
        for index, starts_at in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(body)
            number = starts_at.group(1)
            section_title = _clean(starts_at.group(2)).strip(" .;:") or number
            parent = title_cite(title)
            depth = 1
            for pos, _chapter, cite, _name in chapters:
                if pos < starts_at.start():
                    parent = cite
                    depth = 2
            fragment = body[starts_at.end() : end]
            # The next chapter heading ends a section when it is the last one in a chapter.
            cut = fragment.find("<h3>")
            if cut >= 0:
                fragment = fragment[:cut]
            lines = _paragraphs(fragment)
            history = None
            if lines and _HISTORY.match(lines[-1]):
                history = lines.pop()
            if not lines:
                continue
            cite = cite_for(number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=_sort_key(number),
                    heading=section_title,
                    official_url=f"{ROOT}/vacode/{number}/",
                    depth=depth,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=section_title,
                    body="\n".join(lines),
                    history=history,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _FULL, _OF_CODE, _BARE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("Va. Code § ").removeprefix("Va. Code tit. ").replace(" ch. ", "-")


CODE = VirginiaCode()
