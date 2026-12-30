"""The Colorado Revised Statutes from the Office of Legislative Legal Services (K-653).

`olls.info/crs/crs<year>-htm.zip` (the newest the index links, K-684) is one archive of
Word-generated HTML, one file per title. It is a single fetch, and the archive's
`Last-Modified` header is the change marker. The files label their sections in bold
(`8-5-101.` followed by the catchline), while the table of contents at the top of each file
repeats the numbers unbolded, so only the bold headings start a section.

The cite is `C.R.S. § 8-5-101`; an article is `C.R.S. art. 8-5`. Source notes, history, and
editor's notes after a section are dropped; only the statute text is kept.
"""

from __future__ import annotations

import html
import io
import re
import zipfile

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

OFFICIAL = "https://olls.info/crs/"
# The archive when the index cannot be read. The plan takes the newest `crs<year>-htm.zip` the
# index links (K-684), so a new year's edition is read without a code change.
ZIP = "https://olls.info/crs/crs2026-htm.zip"
_ZIP_LINK = re.compile(r'href="(?:[^"]*/)?crs(\d{4})-htm\.zip"', re.I)


def newest_zip(page: str) -> str | None:
    """The newest year's archive the index page links, or None."""
    years = sorted({int(year) for year in _ZIP_LINK.findall(page)})
    return f"{OFFICIAL}crs{years[-1]}-htm.zip" if years else None


def _zip_url(client: object) -> str:
    get = getattr(client, "get", None)
    if get is None:
        return ZIP
    try:
        raw = get(OFFICIAL)
    except Exception:  # the index is only a guide to the newest archive
        return ZIP
    if raw is None:
        return ZIP
    payload = getattr(raw, "payload", raw)
    page = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
    return newest_zip(page) or ZIP


_NAME = re.compile(r"^crs\d{4}-title-(\d+)\.htm$", re.I)
_HEADING = re.compile(r"<title>\s*Title\s+(\S+)\s*-\s*(.*?)\s*-\s*Colorado", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_SECTION_NUM = r"\d+-\d+(?:\.\d+)?-\d+(?:\.\d+)?"
_SECTION = re.compile(
    rf"<b>\s*<span[^>]*>\s*({_SECTION_NUM})\.\s*</span>\s*</b>\s*<span[^>]*>(.*?)</p>",
    re.I | re.S,
)
_CATCH = re.compile(r"<b>(.*?)</b>", re.I | re.S)
_EDITORIAL = re.compile(
    r"^(?:history|source|editor'?s note|cross references?|annotations?|law reviews?|"
    r"prior codifications?|note)",
    re.I,
)

# Forms a Colorado Revised Statutes cite takes in bill text and in the code. A bill writes
# "In Colorado Revised Statutes, 38-30.7-106, amend ..." (the number directly after the code
# name) or "In Colorado Revised Statutes, add 10-16-122.8 as follows".
_LIST = rf"(?>{_SECTION_NUM}(?:\s*(?:,\s*and|,|and|through|to|&)\s*{_SECTION_NUM})*)"
_CODE = r"(?:C\.\s*R\.\s*S\.|Colorado\s+Revised\s+Statutes|Colo\.\s+Rev\.\s+Stat\.)"
_CITE = re.compile(
    rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)?\s*"
    rf"(?:(?:add|amend|repeal|renumber)\s+)?({_LIST})",
    re.I,
)
_OF_CODE = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_LIST})\s*,?\s+"
    rf"(?:of\s+)?(?:the\s+)?{_CODE}",
    re.I,
)
# A subsection reference can sit between the section number and "C.R.S.".
_SUBS = r"(?:\s*\([A-Za-z0-9.]+\)){0,6}"
_BARE = re.compile(rf"\b({_SECTION_NUM}){_SUBS}\s*,\s*{_CODE}", re.I)
_NUMBER = re.compile(_SECTION_NUM)


def _clean(text: str) -> str:
    text = html.unescape(_TAG.sub(" ", text))
    text = text.replace("ï¿½", " ").replace("\ufffd", " ")
    return " ".join(text.split())


def cite_for(number: str) -> str:
    """The canonical cite for a section number."""
    return f"C.R.S. § {number}"


def _article_for(number: str) -> tuple[str, str]:
    """The article number and its canonical cite for a section number."""
    parts = number.split("-")
    article = "-".join(parts[:2])
    return article, f"C.R.S. art. {article}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("-"))


def _stamp(client: object, url: str) -> str | None:
    http = getattr(client, "client", None)
    if http is None or not hasattr(http, "head"):
        return None
    try:
        answer = http.head(url)
    except Exception:  # a failed HEAD leaves the unit unstamped
        return None
    return getattr(answer, "last_modified", None) or getattr(answer, "etag", None)


def _body(fragment: str) -> str:
    lines: list[str] = []
    for part in re.split(r"</p>|<br\s*/?>", fragment, flags=re.I):
        line = _clean(part)
        if not line or _EDITORIAL.match(line):
            continue
        lines.append(line)
    return "\n".join(lines)


class ColoradoStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:co/government"
    abbr = "co"
    name = "Colorado Revised Statutes"
    short = "C.R.S."
    prefixes = ("C.R.S.", "Colorado Revised Statutes", "Colo. Rev. Stat.")
    time_zone = "America/Denver"
    home_url = "https://olls.info/crs/"
    source = "co-crs"
    hosts = ("olls.info",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The newest archive of titles, stamped with the server's file date."""
        url = _zip_url(client)
        return [
            FetchUnit(
                url=url,
                kind="code",
                stamp=_stamp(client, url),
                group="C.R.S.",
                sort=0,
            )
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        try:
            archive = zipfile.ZipFile(io.BytesIO(payload))
        except zipfile.BadZipFile as err:
            raise ValueError(f"not a Colorado Revised Statutes archive: {err}") from err
        nodes: list[StateNode] = []
        sections: list[Section] = []
        for name in sorted(archive.namelist()):
            match = _NAME.match(name)
            if match is None:
                continue
            title_number = str(int(match.group(1)))
            if title_number == "0":
                continue
            text = archive.read(name).decode("cp1252", "replace")
            title_match = _HEADING.search(text)
            heading = _clean(title_match.group(2)).strip(" .") if title_match else None
            title_cite = f"C.R.S. tit. {title_number}"
            nodes.append(
                StateNode(
                    level="title",
                    cite=title_cite,
                    parent_cite=None,
                    sort_key=_sort_key(title_number),
                    heading=heading,
                    official_url=OFFICIAL,
                    depth=0,
                )
            )
            articles: set[str] = set()
            matches = list(_SECTION.finditer(text))
            for index, section_match in enumerate(matches):
                number = section_match.group(1)
                article, article_cite = _article_for(number)
                if article not in articles:
                    articles.add(article)
                    nodes.append(
                        StateNode(
                            level="article",
                            cite=article_cite,
                            parent_cite=title_cite,
                            sort_key=_sort_key(article),
                            heading=None,
                            official_url=OFFICIAL,
                            depth=1,
                        )
                    )
                catch = _CATCH.search(section_match.group(2))
                title = _clean(catch.group(1)).strip() if catch else number
                end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
                body = _body(text[section_match.end() : end])
                if not body:
                    continue
                cite = cite_for(number)
                nodes.append(
                    StateNode(
                        level="section",
                        cite=cite,
                        parent_cite=article_cite,
                        sort_key=_sort_key(number),
                        heading=title,
                        official_url=OFFICIAL,
                        depth=2,
                    )
                )
                sections.append(
                    Section(
                        cite=cite,
                        title=title,
                        body=body,
                        history=None,
                        notes=None,
                    )
                )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE, _BARE):
            for match in pattern.finditer(text):
                for number in _NUMBER.findall(match.group(1)):
                    found.add(cite_for(number))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return re.sub(r"^C\.R\.S\. (?:§|art\.|tit\.) ", "", cite)


CODE = ColoradoStatutes()
