"""The North Dakota Century Code from the Legislature's JSON export (K-653, decision 0663).

`ndlegis.gov/api/data/century_code.json` carries every title, chapter, and section in one file,
with each section's text and its chapter's PDF URL. The file's `Last-Modified` header is the
change marker; an unchanged file is skipped before the 67 MB download on a rerun.

The cite is `N.D. Cent. Code § 14-02.4-03`; a chapter is `N.D. Cent. Code ch. 14-02.4`. Only the
section text is kept, not the publisher's notes.
"""

from __future__ import annotations

import json
import re

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

JSON = "https://ndlegis.gov/api/data/century_code.json"

# The forms a Century Code cite takes in bill text and in the code itself. The decimal can be in
# any part: "12.1-31-03" (title), "14-02.4-03" (chapter), and "19-03.1-05" all occur.
_SECTION_NUM = r"\d+(?:\.\d+)?-\d+(?:\.\d+)?-\d+(?:\.\d+)?"
_CHAPTER_NUM = r"\d+(?:\.\d+)?-\d+(?:\.\d+)?"
_CODE = r"(?:N\.\s*D\.\s*(?:Cent\.\s*Code|C\.\s*C\.)|North\s+Dakota\s+Century\s+Code)"
_CITE = re.compile(rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_SECTION_NUM})\b", re.I)
_OF_CODE = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_SECTION_NUM})\s+of\s+"
    rf"(?:the\s+)?{_CODE}\b",
    re.I,
)
_NDCC = re.compile(
    rf"\b(?:N\.\s*D\.\s*C\.\s*C\.|NDCC)\s*,?\s*(?:§{{1,2}})?\s*({_SECTION_NUM})\b", re.I
)
# "Chapter 51-38 of the North Dakota Century Code" names a chapter, not a section.
_CHAPTER_OF_CODE = re.compile(rf"\bChapter\s+({_CHAPTER_NUM})\s+of\s+(?:the\s+)?{_CODE}\b", re.I)
# Some bills drop the "of": "section 19-03.1-05 the North Dakota Century Code".
_BEFORE_CODE = re.compile(rf"\b({_SECTION_NUM})\s*,?\s*(?:of\s+)?(?:the\s+)?{_CODE}\b", re.I)


def cite_for(number: str) -> str:
    """The canonical cite for a section or chapter number."""
    if number.count("-") >= 2:
        return f"N.D. Cent. Code § {number}"
    return f"N.D. Cent. Code ch. {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("-"))


def _stamp(client: object) -> str | None:
    """The file's own Last-Modified or ETag, from a HEAD when the loader exposes one."""
    http = getattr(client, "client", None)
    if http is None or not hasattr(http, "head"):
        return None
    try:
        answer = http.head(JSON)
    except Exception:  # a failed HEAD leaves the unit unstamped
        return None
    return getattr(answer, "last_modified", None) or getattr(answer, "etag", None)


class NorthDakotaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:nd/government"
    abbr = "nd"
    name = "North Dakota Century Code"
    short = "N.D. Cent. Code"
    prefixes = ("N.D. Cent. Code", "N.D.C.C.", "North Dakota Century Code")
    time_zone = "America/Chicago"
    home_url = "https://ndlegis.gov/cencode/"
    source = "nd-century-code"
    hosts = ("ndlegis.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The one JSON file, stamped with the server's file date."""
        return [
            FetchUnit(
                url=JSON,
                kind="code",
                stamp=_stamp(client),
                group="N.D. Cent. Code",
                sort=0,
            )
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        try:
            code = json.loads(payload)
        except ValueError as err:
            raise ValueError(f"not a Century Code export: {err}") from err
        nodes: list[StateNode] = []
        sections: list[Section] = []
        for title_number, title in (code.get("titles") or {}).items():
            title_cite = f"N.D. Cent. Code tit. {title_number}"
            nodes.append(
                StateNode(
                    level="title",
                    cite=title_cite,
                    parent_cite=None,
                    sort_key=_sort_key(title_number),
                    heading=title.get("title_name"),
                    official_url="https://ndlegis.gov/cencode/",
                    depth=0,
                )
            )
            for chapter_number, chapter in (title.get("chapters") or {}).items():
                chapter_number = chapter.get("id") or chapter_number
                chapter_cite = cite_for(chapter_number)
                source_url = chapter.get("source_url") or "https://ndlegis.gov/cencode/"
                nodes.append(
                    StateNode(
                        level="chapter",
                        cite=chapter_cite,
                        parent_cite=title_cite,
                        sort_key=_sort_key(chapter_number),
                        heading=chapter.get("chapter_title"),
                        official_url=source_url,
                        depth=1,
                    )
                )
                for section in (chapter.get("sections") or {}).values():
                    number = section.get("id") or section.get("section_num")
                    if not number:
                        continue
                    cite = cite_for(number)
                    title_text = section.get("title") or number
                    body = " ".join(str(section.get("text") or "").split())
                    if not body:
                        continue
                    page = section.get("page")
                    official = f"{source_url}#page={page}" if page else source_url
                    nodes.append(
                        StateNode(
                            level="section",
                            cite=cite,
                            parent_cite=chapter_cite,
                            sort_key=_sort_key(number),
                            heading=title_text,
                            official_url=official,
                            depth=2,
                        )
                    )
                    sections.append(
                        Section(
                            cite=cite,
                            title=title_text,
                            body=body,
                            history=None,
                            notes=None,
                        )
                    )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE, _NDCC, _BEFORE_CODE, _CHAPTER_OF_CODE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("N.D. Cent. Code § ").removeprefix("N.D. Cent. Code ch. ")


CODE = NorthDakotaCode()
