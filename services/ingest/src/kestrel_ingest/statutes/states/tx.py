"""The Texas codes from the Legislature's own bulk HTML zips (K-660).

`statutes.capitol.texas.gov` is an Angular app whose download page names one zipped HTML chapter
set per code; the files themselves are served from `tcss.legis.texas.gov/resources/Zips`. One zip
per code is a whole code (for example the Labor Code is 83 chapter files), so a full read is 29
requests rather than the roughly 100,000 section pages decision 0661 counted. The zip's
`Last-Modified` header is the unit stamp. Only statute text is kept: each section's `Acts ...`,
`Added by`, and `Amended by` history paragraphs are dropped.

The cite is `Tex. Lab. Code § 21.051`; a chapter is `Tex. Lab. Code ch. 21` and a code is
`Tex. Lab. Code`. Bill text writes it as "Section 21.051, Labor Code, is amended".
"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://statutes.capitol.texas.gov"
FILES = "https://tcss.legis.texas.gov/resources"
CODES_JSON = f"{ROOT}/assets/StatuteCodeDownloads.json"
ZIP = f"{FILES}/Zips/{{code}}.htm.zip"
OFFICIAL = ROOT

# The abbreviations the download JSON uses, with the code's own name and the cite the code uses.
# The Constitution, Vernon's Civil Statutes, and the uncodified insurance acts are not codes.
CODES: dict[str, tuple[str, str]] = {
    "AG": ("Agriculture Code", "Tex. Agric. Code"),
    "AL": ("Alcoholic Beverage Code", "Tex. Alco. Bev. Code"),
    "WL": ("Auxiliary Water Laws", "Tex. Aux. Water Laws"),
    "BC": ("Business & Commerce Code", "Tex. Bus. & Com. Code"),
    "BO": ("Business Organizations Code", "Tex. Bus. Orgs. Code"),
    "CP": ("Civil Practice and Remedies Code", "Tex. Civ. Prac. & Rem. Code"),
    "CR": ("Code of Criminal Procedure", "Tex. Code Crim. Proc."),
    "ED": ("Education Code", "Tex. Educ. Code"),
    "EL": ("Election Code", "Tex. Elec. Code"),
    "ES": ("Estates Code", "Tex. Est. Code"),
    "FA": ("Family Code", "Tex. Fam. Code"),
    "FI": ("Finance Code", "Tex. Fin. Code"),
    "GV": ("Government Code", "Tex. Gov't Code"),
    "HS": ("Health and Safety Code", "Tex. Health & Safety Code"),
    "HR": ("Human Resources Code", "Tex. Hum. Res. Code"),
    "IN": ("Insurance Code", "Tex. Ins. Code"),
    "LA": ("Labor Code", "Tex. Lab. Code"),
    "LG": ("Local Government Code", "Tex. Loc. Gov't Code"),
    "NR": ("Natural Resources Code", "Tex. Nat. Res. Code"),
    "OC": ("Occupations Code", "Tex. Occ. Code"),
    "PW": ("Parks and Wildlife Code", "Tex. Parks & Wild. Code"),
    "PE": ("Penal Code", "Tex. Penal Code"),
    "PR": ("Property Code", "Tex. Prop. Code"),
    "SD": ("Special District Local Laws Code", "Tex. Spec. Dist. Loc. Laws Code"),
    "TX": ("Tax Code", "Tex. Tax Code"),
    "TN": ("Transportation Code", "Tex. Transp. Code"),
    "UT": ("Utilities Code", "Tex. Util. Code"),
    "WA": ("Water Code", "Tex. Water Code"),
}

_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"<title>(.*?)</title>", re.I | re.S)
_CHAPTER_TITLE = re.compile(r"^.*?CHAPTER\s+([0-9A-Za-z]+)\.?\s*(.*?)$", re.I | re.S)
_MEMBER = re.compile(r"^(?:[A-Za-z0-9]+)\.([0-9A-Za-z]+)\.htm$")
_SECTION = re.compile(r"<a[^>]*>Sec\.\s*(\d+[A-Za-z]?\.\d+[A-Za-z]?)\.\s*(.*?)</a>", re.S)
_HISTORY = re.compile(
    r"^(?:Acts\s+\d{4}|Added by|Amended by|Renumbered|Repealed by|Effective\s+\d)", re.I
)
_NUMBER = r"(\d+[A-Za-z]?\.\d+[A-Za-z]?)"
_CHAPTER_NUMBER = r"(\d+[A-Za-z]?)"
# The same number with no group, for lists inside one outer group: a group in each repeat would
# shift the code name's group number (K-668).
_BARE_NUMBER = r"\d+[A-Za-z]?\.\d+[A-Za-z]?"


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _is_history(paragraph: str) -> bool:
    return bool(_HISTORY.match(paragraph))


def _code_from_url(url: str) -> str:
    match = re.search(r"/([A-Z0-9]+)\.htm\.zip$", urlsplit(url).path, re.I)
    return match.group(1).upper() if match else ""


def _stamp(client: object, url: str) -> str | None:
    """The zip's own Last-Modified, when the client can read a header."""
    inner = getattr(client, "client", None) or client
    head = getattr(inner, "head", None)
    if head is None:
        return None
    try:
        response = head(url)
    except Exception:
        return None
    return getattr(response, "last_modified", None) or getattr(response, "etag", None)


class TexasCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:tx/government"
    abbr = "tx"
    name = "Texas Codes"
    short = "Tex. Code"
    prefixes = tuple(prefix for _, prefix in CODES.values()) + ("Tex. Stat.",)
    time_zone = "America/Chicago"
    home_url = f"{ROOT}/"
    source = "tx-statutes"
    hosts = ("statutes.capitol.texas.gov", "tcss.legis.texas.gov")

    def plan(self, client: object) -> list[FetchUnit]:
        """One zip per code; the HEAD stamp skips a code whose zip has not changed."""
        raw = client.get(CODES_JSON)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no code list at {CODES_JSON}")
        payload = getattr(raw, "payload", raw)
        try:
            data = json.loads(payload)
        except (ValueError, TypeError) as err:
            raise ValueError(f"not a code list: {err}") from err
        units: list[FetchUnit] = []
        for item in data.get("StatuteCode", []):
            code = str(item.get("code", "")).upper()
            if code not in CODES:
                continue
            url = ZIP.format(code=code)
            units.append(
                FetchUnit(
                    url=url,
                    kind="code",
                    group=CODES[code][1],
                    sort=int(item.get("codeID") or 0),
                    stamp=_stamp(client, url),
                )
            )
        if not units:
            raise RuntimeError(f"no codes at {CODES_JSON}")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "code":
            raise ValueError(f"{unit.kind}: unknown unit")
        code = _code_from_url(unit.url)
        if code not in CODES:
            return Parsed()
        name, prefix = CODES[code]
        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=prefix,
                parent_cite=None,
                sort_key=f"{unit.sort:04d}",
                heading=name,
                official_url=f"{ROOT}/GetStatute.aspx?Code={code}",
                depth=0,
            )
        ]
        sections: list[Section] = []
        try:
            archive = zipfile.ZipFile(io.BytesIO(payload))
        except zipfile.BadZipFile as err:
            raise ValueError(f"not a zip: {err}") from err
        with archive:
            members = sorted(
                (name for name in archive.namelist() if name.lower().endswith(".htm")),
                key=lambda item: _member_key(item),
            )
            for member in members:
                chapter = _MEMBER.match(member.rsplit("/", 1)[-1])
                if chapter is None:
                    continue
                number = chapter.group(1)
                page = archive.read(member).decode("utf-8-sig", "replace")
                heading = _chapter_heading(page, number)
                chapter_cite = f"{prefix} ch. {number}"
                nodes.append(
                    StateNode(
                        level="chapter",
                        cite=chapter_cite,
                        parent_cite=prefix,
                        sort_key=f"{unit.sort:04d}.{_pad(number)}",
                        heading=heading,
                        official_url=f"{ROOT}/Docs/{code}/htm/{code}.{number}.htm",
                        depth=1,
                    )
                )
                nodes.extend(self._sections(page, code, number, prefix, chapter_cite, sections))
        return Parsed(nodes=nodes, sections=sections)

    def _sections(
        self,
        page: str,
        code: str,
        chapter: str,
        prefix: str,
        chapter_cite: str,
        out: list[Section],
    ) -> list[StateNode]:
        starts = list(_SECTION.finditer(page))
        nodes: list[StateNode] = []
        for index, match in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(page)
            number = match.group(1)
            heading = _clean(match.group(2)).strip() or None
            paragraphs = [
                _clean(part)
                for part in re.split(r"</p\s*>|<br\s*/?>", page[match.end() : end], flags=re.I)
                if _clean(part) and not _is_history(_clean(part))
            ]
            if not paragraphs or (heading or "").upper().startswith("REPEALED"):
                continue
            cite = f"{prefix} § {number}"
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite,
                    sort_key=f"{_pad(chapter)}.{number.removeprefix(chapter + '.')}",
                    heading=heading,
                    official_url=f"{ROOT}/Docs/{code}/htm/{code}.{chapter}.htm#{number}",
                    depth=2,
                )
            )
            out.append(
                Section(
                    cite=cite,
                    title=heading or number,
                    body="\n".join(paragraphs),
                    history=None,
                    notes=None,
                )
            )
        return nodes

    def cites_in_text(self, text: str) -> set[str]:
        names = sorted(
            ((name, prefix) for name, prefix in CODES.values()),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        by_name = {name: prefix for name, prefix in names}
        alternatives = "|".join(re.escape(name) for name in by_name)
        # The Legislature's own HTML turns the spaces before a label into A's ("SECTIONA1.AASection
        # 365.012"), so a cite may run straight out of a letter (K-668).
        lead = r"(?<![A-Za-z])A*"
        pattern = re.compile(
            lead + r"(?:Section|Sections|Secs?\.?)\s+"
            rf"{_NUMBER}(?:\([0-9A-Za-z]+\))*\s*,\s*"
            rf"(?:the\s+)?(?:Texas\s+)?({alternatives})\b",
            re.I,
        )
        list_pattern = re.compile(
            lead + r"Sections?\s+"
            rf"({_BARE_NUMBER}(?:\([0-9A-Za-z]+\))*"
            rf"(?:\s*(?:,|and)\s*{_BARE_NUMBER}(?:\([0-9A-Za-z]+\))*)+)"
            rf"\s*,\s*(?:the\s+)?(?:Texas\s+)?({alternatives})\b",
            re.I,
        )
        chapter_pattern = re.compile(
            lead + r"Chapter\s+"
            rf"{_CHAPTER_NUMBER}\s*,\s*(?:the\s+)?(?:Texas\s+)?({alternatives})\b",
            re.I,
        )
        add_chapter = re.compile(
            rf"{lead}({alternatives})\s*,\s*is\s+amended\s+by\s+adding\s+Chapter\s+"
            rf"{_CHAPTER_NUMBER}",
            re.I,
        )
        found: set[str] = set()
        for match in pattern.finditer(text):
            prefix = by_name[_canonical_name(match.group(2), by_name)]
            found.add(f"{prefix} § {match.group(1)}")
        for match in list_pattern.finditer(text):
            prefix = by_name[_canonical_name(match.group(2), by_name)]
            found.update(
                f"{prefix} § {number}" for number in re.findall(_BARE_NUMBER, match.group(1))
            )
        for match in chapter_pattern.finditer(text):
            prefix = by_name[_canonical_name(match.group(2), by_name)]
            found.add(f"{prefix} ch. {match.group(1)}")
        for match in add_chapter.finditer(text):
            prefix = by_name[_canonical_name(match.group(1), by_name)]
            found.add(f"{prefix} ch. {match.group(2)}")
        abbreviate = "|".join(re.escape(prefix.removeprefix("Tex. ")) for _, prefix in names)
        for match in re.finditer(
            rf"\bTex\.\s*({abbreviate})\s*(?:§{{1,2}}\s*){_NUMBER}", text, re.I
        ):
            found_prefix = _prefix_for_abbreviation(match.group(1), names)
            if found_prefix is not None:
                found.add(f"{found_prefix} § {match.group(2)}")
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in self.prefixes:
            if cite.startswith(prefix + " § "):
                return f"{_code_token(prefix)}-{cite.removeprefix(prefix + ' § ')}"
            if cite.startswith(prefix + " ch. "):
                return f"{_code_token(prefix)}-{cite.removeprefix(prefix + ' ch. ')}"
            if cite == prefix:
                return _code_token(prefix)
        return cite


def _member_key(name: str) -> tuple[int, str]:
    match = _MEMBER.match(name.rsplit("/", 1)[-1])
    if match is None:
        return (0, name)
    number = match.group(1)
    digits = re.match(r"\d+", number)
    return (int(digits.group(0)) if digits else 0, number)


def _chapter_heading(page: str, number: str) -> str | None:
    title = _TITLE.search(page)
    if title is None:
        return None
    match = _CHAPTER_TITLE.match(_clean(title.group(1)))
    if match is None:
        return None
    return match.group(2).strip(" .") or None


def _canonical_name(name: str, by_name: dict[str, str]) -> str:
    for known in by_name:
        if known.lower() == name.lower():
            return known
    return name


def _prefix_for_abbreviation(abbreviation: str, names: list[tuple[str, str]]) -> str | None:
    for _, prefix in names:
        if prefix.removeprefix("Tex. ").lower() == abbreviation.strip().lower():
            return prefix
    return None


def _code_token(prefix: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", prefix.removeprefix("Tex. ").replace("Code", ""))


CODE = TexasCode()
