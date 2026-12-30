"""The Pennsylvania Consolidated Statutes from the General Assembly's own site (K-659,
decisions 0661 and 0669).

`palegis.us/statutes/consolidated` lists each consolidated title. A title's text is one HTML
answer from the statute viewer (`view-statute?75&iFrame=true&txtType=HTM&ttl=<title>`), carrying
the title's table of contents and every section. That is about 80 requests for the whole code,
not one per section.

The survey in decision 0661 named the unconsolidated statutes (`43 Pa. Stat. § 955`), which the
site publishes one act at a time and which cannot be enumerated from a bulk index. This adapter
therefore loads the consolidated statutes, whose cite is `42 Pa.C.S. § 2701`, and still
recognizes unconsolidated cites such as `43 P.S. § 955` in bill text. Only the statute text is
kept; the publisher's comments, cross references, and amendment notes are dropped.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.palegis.us"
INDEX = f"{ROOT}/statutes/consolidated"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(
    r"/statutes/consolidated/view-statute\?txtType=HTM&amp;ttl=([0-9A-Za-z]+)", re.I
)
_TITLE_URL = re.compile(r"(?:^|&)ttl=([0-9A-Za-z]+)", re.I)

_TAG = re.compile(r"<[^>]+>")
_TITLE_NAME = re.compile(r"<title>Title\s+([0-9A-Za-z]+)\s*-\s*(.*?)</title>", re.I | re.S)
_TOC_LINK = re.compile(
    r'href="/statutes/consolidated/view-statute\?txtType=HTM&amp;ttl=([0-9A-Za-z]+)'
    r"&amp;div=([0-9]+)&amp;chpt=([0-9A-Za-z.]+)&amp;sctn=([0-9A-Za-z.-]+)"
    r'&amp;subsctn=([0-9]+)">&#167;\s*([0-9A-Za-z.-]+)\.',
    re.I,
)
_SECTION = re.compile(r"<b>\s*&#167;\s*([0-9A-Za-z.-]+)\.?\s*(?:&nbsp;|\s)*([^<]*)</b>", re.I)
_COMMENT = re.compile(r'<div class="Comment">.*?</div>', re.I | re.S)
_ANNOTATION = re.compile(
    r"<b>\s*(?:Cross\s+References|Effective\s+Date|Source|Enactment|Explanatory\s+Note|"
    r"Official\s+Note|Editorial\s+Note|Commission\s+Comment|Notes?|References)\s*\.\s*</b>",
    re.I,
)

# Forms a Pennsylvania cite takes in bill text and in the code. The consolidated statutes use
# `Pa.C.S.`; the older unconsolidated statutes use `P.S.` or `Pa. Stat.` and a bare number.
_CONSOLIDATED = re.compile(
    r"\b(\d+)\s+Pa\.?\s*C\.?\s*S\.?\s*(?:A\.?\s*)?(?:§{1,2}\s*)?(\d+[0-9A-Za-z.-]*)\b", re.I
)
_UNCONSOLIDATED = re.compile(
    r"\b(\d+)\s+(?:P\.?\s*S\.?|Pa\.?\s*Stat\.?)\s*(?:§{1,2}\s*)?(\d+[0-9A-Za-z.-]*)\b", re.I
)
_OF_TITLE = re.compile(r"\bsection\s+(\d+[0-9A-Za-z.-]*)\s+of\s+Title\s+(\d+)\b", re.I)
# Bills also name a whole consolidated title, either by its title number or by the `Pa.C.S.`
# abbreviation followed by a chapter ("75 Pa.C.S. Ch. 70"). The consolidated tree has no chapter
# level, so a chapter reference names the title that holds it (K-668).
_TITLE_OF_STATUTES = re.compile(
    r"\bTitle\s+(\d+)\s+of\s+(?:the\s+)?Pennsylvania\s+Consolidated\s+Statutes\b", re.I
)
_TITLE_CHAPTER = re.compile(
    r"\b(\d+)\s+Pa\.?\s*C\.?\s*S\.?\s+"
    r"(?:Ch(?:apter)?s?|Subch(?:apter)?s?)\.?\b",
    re.I,
)
# The consolidated titles are the ones the official site publishes with `Pa.C.S.`; the older
# unconsolidated titles keep their session-law numbering. Title 43 is the usual unconsolidated
# labor title.
_CONSOLIDATED_TITLES = frozenset(
    {
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
        "10",
        "11",
        "12",
        "13",
        "15",
        "16",
        "17",
        "18",
        "19",
        "20",
        "21",
        "22",
        "23",
        "24",
        "25",
        "26",
        "27",
        "28",
        "29",
        "30",
        "31",
        "32",
        "33",
        "34",
        "35",
        "36",
        "37",
        "38",
        "39",
        "40",
        "41",
        "42",
        "44",
        "46",
        "48",
        "49",
        "50",
        "51",
        "52",
        "53",
        "54",
        "55",
        "56",
        "57",
        "58",
        "59",
        "60",
        "61",
        "62",
        "63",
        "64",
        "65",
        "66",
        "67",
        "68",
        "69",
        "70",
        "71",
        "72",
        "73",
        "74",
        "75",
        "76",
        "77",
        "78",
        "79",
    }
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _title_number(title: str) -> str:
    return str(int(title)) if title.isdigit() else title


def cite_for(title: str, number: str) -> str:
    return f"{_title_number(title)} Pa.C.S. § {number}"


def title_cite(title: str) -> str:
    return f"{_title_number(title)} Pa.C.S."


def unconsolidated_cite(title: str, number: str) -> str:
    return f"{title} Pa. Stat. § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.-]", number))


def _paragraphs(fragment: str) -> list[str]:
    text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", fragment, flags=re.I)
    lines = [_clean(line) for line in text.splitlines()]
    return [line for line in lines if line and line != "\u00a0"]


class PennsylvaniaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:pa/government"
    abbr = "pa"
    name = "Pennsylvania Consolidated Statutes"
    short = "Pa.C.S."
    prefixes = ("Pa.C.S.", "Pa. Stat.", "P.S.")
    time_zone = "America/New_York"
    home_url = f"{ROOT}/statutes"
    source = "pa-statutes"
    hosts = ("www.palegis.us",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each consolidated title's one text answer."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no statutes index at {INDEX}")
        payload = getattr(raw, "payload", raw)
        index = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        titles = sorted({t for t in _TITLE_LINK.findall(index) if t != "0"}, key=_sort_key)
        if not titles:
            raise RuntimeError(f"no titles under {INDEX}")
        return [
            FetchUnit(
                url=f"{ROOT}/statutes/consolidated/view-statute?75&iFrame=true&txtType=HTM&ttl={title}",
                kind="title",
                group=title_cite(title),
                sort=int(re.match(r"\d+", title).group(0)),  # type: ignore[union-attr]
            )
            for title in titles
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        # A consolidated title's file ends with an appendix of amendatory acts whose section
        # numbers repeat the title's own; they are not the title's sections.
        appendix = re.search(r"APPENDIX\s+TO\s+TITLE\s+\d+", page, re.I)
        if appendix is not None:
            page = page[: appendix.start()]
        match = _TITLE_URL.search(urlsplit(unit.url).query)
        if match is None:
            return Parsed()
        title = match.group(1)
        name = _TITLE_NAME.search(page)
        heading = _clean(name.group(2)).strip(" .") if name else None
        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title),
                heading=heading,
                official_url=f"{ROOT}/statutes/consolidated/view-statute?txtType=HTM&ttl={title}",
                depth=0,
            )
        ]

        toc: dict[str, str] = {}
        for link in _TOC_LINK.finditer(page):
            link_title, div, chapter, section, sub, cited = link.groups()
            if link_title != title:
                continue
            toc[cited] = (
                f"{ROOT}/statutes/consolidated/view-statute?txtType=HTM&ttl={link_title}"
                f"&div={div}&chpt={chapter}&sctn={section}&subsctn={sub}"
            )

        sections: list[Section] = []
        starts = list(_SECTION.finditer(page))
        for index, starts_at in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(page)
            number = starts_at.group(1).rstrip(".")
            section_title = _clean(starts_at.group(2)).strip(" .;:") or number
            body_html = page[starts_at.end() : end]
            body_html = _COMMENT.sub("", body_html)
            annotation = _ANNOTATION.search(body_html)
            if annotation is not None:
                body_html = body_html[: annotation.start()]
            lines = _paragraphs(body_html)
            if not lines:
                continue
            cite = cite_for(title, number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=title_cite(title),
                    sort_key=_sort_key(number),
                    heading=section_title,
                    official_url=toc.get(
                        number,
                        f"{ROOT}/statutes/consolidated/view-statute?txtType=HTM&ttl={title}",
                    ),
                    depth=1,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=section_title,
                    body="\n".join(lines),
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        of_title = [(match.start(), match.end()) for match in _OF_TITLE.finditer(text)]
        for match in _CONSOLIDATED.finditer(text):
            found.add(cite_for(match.group(1), match.group(2)))
        for match in _UNCONSOLIDATED.finditer(text):
            found.add(unconsolidated_cite(match.group(1), match.group(2)))
        for match in _OF_TITLE.finditer(text):
            title, number = match.group(2), match.group(1)
            if title in _CONSOLIDATED_TITLES:
                found.add(cite_for(title, number))
            else:
                found.add(unconsolidated_cite(title, number))
        for pattern in (_TITLE_OF_STATUTES, _TITLE_CHAPTER):
            for match in pattern.finditer(text):
                if any(start <= match.start() < end for start, end in of_title):
                    continue
                title = match.group(1)
                if title in _CONSOLIDATED_TITLES:
                    found.add(title_cite(title))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        if " Pa.C.S. § " in cite:
            title, section = cite.split(" Pa.C.S. § ", 1)
            return f"{title}-{section}"
        if " Pa.C.S." in cite:
            return cite.split(" Pa.C.S.", 1)[0]
        if " Pa. Stat. § " in cite:
            title, section = cite.split(" Pa. Stat. § ", 1)
            return f"{title}-{section}"
        return cite


CODE = PennsylvaniaStatutes()
