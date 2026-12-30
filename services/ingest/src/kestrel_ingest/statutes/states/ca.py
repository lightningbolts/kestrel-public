"""The California Codes from the Legislature's bulk pubinfo download (K-662, decision 0671).

`leginfo.legislature.ca.gov` answers a Cloudflare challenge, but the Legislature's own bulk
host `downloads.leginfo.legislature.ca.gov` is open. Its yearly `pubinfo_<year>.zip` carries the
whole code: `CODES_TBL` (each code's name), `LAW_TOC_TBL` and `LAW_TOC_SECTIONS_TBL` (the tree),
`LAW_SECTION_TBL` (one row per section), and one `LAW_SECTION_TBL_<id>.lob` file per section's
text. One archive is the whole code, so the plan is one fetch.

The directory listing is the source of the current edition and its last-modified stamp; a run
whose stored stamp still matches is skipped. Section text is the Legislature's CAML HTML; only
that text is kept, never a publisher's annotations. The cite is `Cal. Lab. Code § 1102.5`.
"""

from __future__ import annotations

import html
import io
import re
import zipfile

from kestrel_ingest.adapters.ca_leginfo.pubinfo import records
from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://downloads.leginfo.legislature.ca.gov/"
OFFICIAL = "https://leginfo.legislature.ca.gov"
TREE = "Cal. Code"

# The codes the pubinfo archive carries, in the short form the state's own cites use.
SHORT: dict[str, str] = {
    "BPC": "Bus. & Prof.",
    "CCP": "Civ. Proc.",
    "CIV": "Civ.",
    "COM": "Com.",
    "CORP": "Corp.",
    "EDC": "Ed.",
    "ELEC": "Elec.",
    "EVID": "Evid.",
    "FAM": "Fam.",
    "FIN": "Fin.",
    "FGC": "Fish & Game",
    "FAC": "Food & Agric.",
    "GOV": "Gov.",
    "HNC": "Harb. & Nav.",
    "HSC": "Health & Safety",
    "INS": "Ins.",
    "LAB": "Lab.",
    "MVC": "Mil. & Vet.",
    "PEN": "Pen.",
    "PROB": "Prob.",
    "PCC": "Pub. Cont.",
    "PRC": "Pub. Res.",
    "PUC": "Pub. Util.",
    "RTC": "Rev. & Tax.",
    "SHC": "Sts. & Hy.",
    "UIC": "Unemp. Ins.",
    "VEH": "Veh.",
    "WAT": "Water",
    "WIC": "Welf. & Inst.",
}

# A bill's own way of naming a code: "Labor", "Civil", "Business and Professions", and so on.
CODE_NAMES: dict[str, str] = {
    "business and professions": "BPC",
    "code of civil procedure": "CCP",
    "civil": "CIV",
    "commercial": "COM",
    "corporations": "CORP",
    "education": "EDC",
    "elections": "ELEC",
    "evidence": "EVID",
    "family": "FAM",
    "financial": "FIN",
    "fish and game": "FGC",
    "food and agricultural": "FAC",
    "government": "GOV",
    "harbors and navigation": "HNC",
    "health and safety": "HSC",
    "insurance": "INS",
    "labor": "LAB",
    "military and veterans": "MVC",
    "penal": "PEN",
    "probate": "PROB",
    "public contract": "PCC",
    "public resources": "PRC",
    "public utilities": "PUC",
    "revenue and taxation": "RTC",
    "streets and highways": "SHC",
    "unemployment insurance": "UIC",
    "vehicle": "VEH",
    "water": "WAT",
    "welfare and institutions": "WIC",
}

# Apache's directory row: pubinfo_2027.zip, then its last-modified date.
_ROW = re.compile(
    r'<a href="(pubinfo_(\d{4})\.zip)"[^>]*>[^<]*</a></td>'
    r'<td align="right">\s*([^<]*?)\s*</td>',
    re.I,
)
_NUM = r"\d+(?:\.\d+)*[A-Za-z]?"
_CAL = re.compile(
    rf"\bCal(?:ifornia)?\.?\s+([A-Z][A-Za-z&. ]*?)\s+Code\s*,?\s*"
    rf"(?:§{{1,2}}|sections?|secs?\.?)\s*({_NUM})",
    re.I,
)
_BARE = re.compile(
    rf"\b([A-Z][A-Za-z&. ]*?)\s+Code\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_NUM})",
    re.I,
)
_OF = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s+of\s+(?:the\s+)?"
    r"([A-Z][A-Za-z&. ]*?)\s+Code\b",
    re.I,
)
_OF_LIST = re.compile(
    r"\bSections?\s+([0-9A-Za-z.,\sand]{1,200}?)\s+of\s+(?:the\s+)?"
    r"([A-Z][A-Za-z&. ]*?)\s+Code\b",
    re.I,
)
_COMMA = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s*,\s*([A-Z][A-Za-z&. ]*?)\s+Code\b",
    re.I,
)
_CPC = re.compile(rf"\bCode of Civil Procedure\s*,?\s*(?:§{{1,2}}|sections?)\s*({_NUM})", re.I)
# "Section 22757.12.3 is added to the Business and Professions Code" names the code after the
# section number and the verb, not in an "of the ... Code" phrase (K-668).
_TO_CODE = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s+(?:is|are)\s+"
    r"(?:added|amended|repealed|renumbered|deleted)\s+to\s+"
    r"(?:the\s+)?([A-Z][A-Za-z&. ]*?)\s+Code\b",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _caml_text(text: str) -> str:
    """The section's CAML HTML as paragraphs, one per line."""
    paragraphs: list[str] = []
    for part in re.split(r"</p\s*>", text, flags=re.I):
        cleaned = _clean(part)
        if cleaned:
            paragraphs.append(cleaned)
    return "\n".join(paragraphs)


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in number.split("-"))


def _code_cite(abbr: str) -> str:
    return f"Cal. {SHORT[abbr]} Code"


def cite_for(abbr: str, number: str) -> str:
    return f"{_code_cite(abbr)} § {number}"


def _code_abbr(name: str) -> str | None:
    """The code a bill's own phrase names, such as 'Labor' or 'Cal. Lab.'."""
    value = re.sub(r"\s+", " ", name.lower().replace(".", " ")).strip()
    value = value.removeprefix("california ").removeprefix("cal ")
    value = value.removesuffix(" code").strip()
    return CODE_NAMES.get(value)


def _table(z: zipfile.ZipFile, names: dict[str, str], table: str) -> list[list[str | None]]:
    name = names.get(f"{table}.DAT")
    if name is None:
        return []
    return records(z.read(name).decode("utf-8", "replace"))


def _parse_zip(payload: bytes) -> Parsed:
    root = StateNode(
        level="title",
        cite=TREE,
        parent_cite=None,
        sort_key="0000",
        heading="California Codes",
        official_url=f"{OFFICIAL}/faces/codes.xhtml",
        depth=0,
    )
    nodes: list[StateNode] = [root]
    sections: list[Section] = []
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        names = {name.upper(): name for name in z.namelist()}
        codes = _table(z, names, "CODES_TBL")
        names_by_abbr: dict[str, str] = {}
        for row in codes:
            if len(row) < 2 or not row[0]:
                continue
            abbr = row[0].strip()
            if abbr not in SHORT:
                continue  # the Constitution is not a code
            names_by_abbr[abbr] = (row[1] or "").split(" - ")[0].strip()
            nodes.append(
                StateNode(
                    level="part",
                    cite=_code_cite(abbr),
                    parent_cite=TREE,
                    sort_key=f"0001-{abbr}",
                    heading=names_by_abbr[abbr],
                    official_url=f"{OFFICIAL}/faces/codes_displayText.xhtml?lawCode={abbr}",
                    depth=1,
                )
            )
        for row in _table(z, names, "LAW_SECTION_TBL"):
            if len(row) < 16:
                continue
            abbr = (row[1] or "").strip()
            number = (row[2] or "").strip().removesuffix(".")
            lob = (row[14] or "").strip()
            active = row[15]
            if abbr not in SHORT or not number or not lob or active not in (None, "Y"):
                continue
            member = names.get(lob.upper())
            if member is None:
                continue
            cite = cite_for(abbr, number)
            heading = f"{number}."
            body = _caml_text(z.read(member).decode("utf-8", "replace"))
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=_code_cite(abbr),
                    sort_key=f"{abbr}-{_sort_key(number)}",
                    heading=heading,
                    official_url=(
                        f"{OFFICIAL}/faces/codes_displaySection.xhtml"
                        f"?lawCode={abbr}&sectionNum={number}"
                    ),
                    depth=2,
                )
            )
            sections.append(Section(cite=cite, title=heading, body=body, history=None, notes=None))
    return Parsed(nodes=nodes, sections=sections)


class CaliforniaCodes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ca/government"
    abbr = "ca"
    name = "California Codes"
    short = "Cal. Code"
    prefixes = ("Cal.", "California")
    time_zone = "America/Los_Angeles"
    home_url = f"{OFFICIAL}/faces/codes.xhtml"
    source = "ca-code"
    hosts = ("downloads.leginfo.legislature.ca.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        raw = client.get(ROOT)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no directory listing at {ROOT}")
        payload = getattr(raw, "payload", raw)
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        newest: tuple[int, str, str] | None = None
        for match in _ROW.finditer(text):
            name = match.group(1)
            year = int(match.group(2))
            stamp = " ".join(match.group(3).split())
            if newest is None or year > newest[0]:
                newest = (year, name, stamp)
        if newest is None:
            raise RuntimeError(f"no pubinfo zip on {ROOT}")
        _, name, stamp = newest
        return [
            FetchUnit(
                url=f"{ROOT}{name}",
                kind="zip",
                stamp=stamp or None,
                group=TREE,
                sort=0,
            )
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "zip":
            raise ValueError(f"{unit.kind}: unknown unit")
        return _parse_zip(payload)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()

        def add(abbr: str | None, number: str | None) -> None:
            if abbr and number:
                found.add(cite_for(abbr, number))

        for pattern in (_CAL, _BARE):
            for match in pattern.finditer(text):
                add(_code_abbr(match.group(1)), match.group(2))
        for pattern in (_OF, _COMMA):
            for match in pattern.finditer(text):
                add(_code_abbr(match.group(2)), match.group(1))
        for match in _TO_CODE.finditer(text):
            add(_code_abbr(match.group(2)), match.group(1))
        for match in _OF_LIST.finditer(text):
            abbr = _code_abbr(match.group(2))
            if abbr:
                for number in re.split(r"\s*(?:,|and)\s*", match.group(1)):
                    if re.fullmatch(_NUM, number):
                        add(abbr, number)
        for match in _CPC.finditer(text):
            add("CCP", match.group(1))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        if cite == TREE:
            return "CA"
        if " § " in cite:
            head, number = cite.split(" § ", 1)
            for abbr, short in SHORT.items():
                if head == f"Cal. {short} Code":
                    return f"{abbr}-{number}"
        for abbr, short in SHORT.items():
            if cite == f"Cal. {short} Code":
                return abbr
        return cite


CODE = CaliforniaCodes()
