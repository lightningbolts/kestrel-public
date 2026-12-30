"""The Indiana Code from the General Assembly's own per-title HTML (K-662, decision 0671).

The ALISON API's `/ic/titles` answer carries no code, but `iga.in.gov` publishes one HTML file
per title: `/ic/<year>/Title_<n>.html`. One file is a whole title with its article, chapter, and
section headings and the section text, so a full read is 36 requests (one per title), not one
per section. The host asks for the code page as the referrer and sends the CORS origin; the unit
carries both headers. Only the statute text is kept; the history paragraph is stored separately.

The edition is the newest year the ALISON API lists titles for (`/<year>/ic/titles`), or, without
the key, the current year from July on and last year before that (K-684). Each year's files sit
under their own path, so a hard-coded year would read an old code forever.

The cite is `Ind. Code § 22-9-1-2`; bill text writes it as `IC 22-9-1-2`.
"""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.in_iga import endpoints as iga
from kestrel_ingest.http import live_user_agent
from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

BASE = "https://iga.in.gov"
TITLES = tuple(str(number) for number in range(1, 37))
# How far back the plan looks for a published edition (K-684).
EDITION_LOOKBACK = 3


def edition_year(today: date | None = None) -> int:
    """The edition the plan uses when the API cannot say: the code for a year is compiled after
    that year's session, so before July it is still last year's (K-684)."""
    today = today or datetime.now(ZoneInfo("America/Indiana/Indianapolis")).date()
    return today.year if today.month >= 7 else today.year - 1


def official(year: int | str) -> str:
    return f"{BASE}/laws/{year}/ic/titles"


def api_edition(client: Any, today: date | None = None) -> tuple[int, tuple[str, ...]] | None:
    """The newest edition the ALISON API lists, with its title numbers, or None. The API answers
    an unpublished year with an empty list (2025 was empty on 2026-12-09 while 2026 listed 37
    titles), so the plan asks from next year back to the first year with titles (K-684)."""
    today = today or datetime.now(ZoneInfo("America/Indiana/Indianapolis")).date()
    for year in range(today.year + 1, today.year - EDITION_LOOKBACK, -1):
        try:
            resp = client.get(f"{iga.API}/{year}/ic/titles")
        except iga.KeyRejected:  # a year the API refuses is not published
            continue
        if resp.status != 200:
            continue
        try:
            items = json.loads(resp.body).get("items") or []
        except (ValueError, AttributeError):
            continue
        numbers = tuple(str(item.get("number") or "").strip() for item in items)
        numbers = tuple(number for number in numbers if number)
        if numbers:
            return year, numbers
    return None


def _edition(client: object) -> tuple[int, tuple[str, ...]]:
    """The edition to read: the API's newest when the key is set and a plan client is given,
    otherwise `edition_year()` with titles 1 to 36."""
    key = iga.api_key() if client is not None else None
    if key:
        try:
            found = api_edition(iga.IgaHttp(live_user_agent(), key))
        except Exception as err:  # the API is only a guide to the edition; fall back
            print(f"in: no edition from the API ({type(err).__name__}); using the default",
                  file=sys.stderr)  # fmt: skip
            found = None
        if found is not None:
            return found
    return edition_year(), TITLES


_DIV = re.compile(
    r'<div class="(title|article|chapter|section)" id="([^"]+)"[^>]*>'
    r'(.*?)<div style="clear: both;"></div></div>',
    re.S,
)
_SHORT = re.compile(r'<span id="shortdescription"[^>]*>(.*?)</span>', re.S)
_P = re.compile(r"<p[^>]*>(.*?)</p>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_HISTORY = re.compile(r"^(?:As added by|As amended by|Formerly:|Repealed by|P\.L\.)", re.I)

_NUM = r"\d+[A-Za-z]?(?:\.\d+)?(?:-\d+[A-Za-z]?(?:\.\d+)?){2,}"
_IC = re.compile(rf"\bIC\s+({_NUM})\b", re.I)
_OF = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s+of\s+(?:the\s+)?Indiana\s+Code\b", re.I
)
_CODE = re.compile(
    rf"\bInd(?:iana)?\.?\s+Code\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_NUM})", re.I
)
_COMMA = re.compile(rf"\b(?:Section|Sections)\s+({_NUM})\s*,\s*(?:Indiana\s+Code|IC)\b", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in number.split("-"))


def cite_for(level: str, number: str) -> str:
    if level == "title":
        return f"Ind. Code tit. {number}"
    if level == "article":
        return f"Ind. Code art. {number}"
    if level == "chapter":
        return f"Ind. Code ch. {number}"
    return f"Ind. Code § {number}"


def _parse_title(payload: bytes, title: str, year: int | str) -> Parsed:
    text = payload.decode("utf-8", "replace")
    matches = list(_DIV.finditer(text))
    nodes: list[StateNode] = []
    sections: list[Section] = []
    current: dict[str, str | None] = {"title": None, "article": None, "chapter": None}
    levels = {"title": 0, "article": 1, "chapter": 2, "section": 3}
    for index, match in enumerate(matches):
        level, number, header = match.group(1), match.group(2), match.group(3)
        short = _SHORT.search(header)
        heading = _clean(short.group(1)) if short else None
        cite = cite_for(level, number)
        if level == "title":
            parent = None
        elif level == "article":
            parent = current["title"]
        elif level == "chapter":
            parent = current["article"] or current["title"]
        else:
            parent = current["chapter"] or current["article"] or current["title"]
        if level != "section":
            current[level] = cite
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body_html = text[match.end() : end]
        nodes.append(
            StateNode(
                level=level,
                cite=cite,
                parent_cite=parent,
                sort_key=_sort_key(number),
                heading=heading,
                official_url=f"{official(year)}/{title}#{number}",
                depth=levels[level],
            )
        )
        if level != "section":
            continue
        paragraphs = [part for part in (_clean(p) for p in _P.findall(body_html)) if part]
        history: list[str] = []
        while paragraphs and _HISTORY.match(paragraphs[-1]):
            history.insert(0, paragraphs.pop())
        sections.append(
            Section(
                cite=cite,
                title=heading or "",
                body="\n".join(paragraphs),
                history="\n".join(history) or None,
                notes=None,
            )
        )
    return Parsed(nodes=nodes, sections=sections)


class IndianaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:in/government"
    abbr = "in"
    name = "Indiana Code"
    short = "Ind. Code"
    prefixes = ("Ind. Code", "IC", "Indiana Code")
    time_zone = "America/Indiana/Indianapolis"
    home_url = f"{official(edition_year())}/1"
    source = "in-code"
    hosts = ("iga.in.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        # The title HTML's Last-Modified is only on the file itself; a HEAD without the code
        # page's Referer gets the single-page shell, so the plan does not invent a stamp from it.
        year, titles = _edition(client)
        return [
            FetchUnit(
                url=f"{BASE}/ic/{year}/Title_{number}.html",
                kind="title",
                group=f"Ind. Code tit. {number}",
                sort=int(number),
                headers=(
                    ("Referer", f"{official(year)}/{number}"),
                    ("Origin", BASE),
                ),
            )
            for number in titles
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "title":
            raise ValueError(f"{unit.kind}: unknown unit")
        match = re.search(r"/ic/(\d{4})/Title_(\d+)\.html", unit.url)
        if match is None:
            raise ValueError(f"not a title URL: {unit.url}")
        return _parse_title(payload, match.group(2), match.group(1))

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_IC, _OF, _CODE, _COMMA):
            for match in pattern.finditer(text):
                found.add(f"Ind. Code § {match.group(1)}")
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return (
            cite.removeprefix("Ind. Code § ")
            .removeprefix("Ind. Code tit. ")
            .removeprefix("Ind. Code art. ")
            .removeprefix("Ind. Code ch. ")
        )


CODE = IndianaCode()
