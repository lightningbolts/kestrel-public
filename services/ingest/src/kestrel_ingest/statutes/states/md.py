"""The Maryland Code from the General Assembly's Statutes Text pages (K-658).

`mgaleg.maryland.gov/mgawebsite/Laws/Statutes` lists every article; its own JSON endpoints
(`api/Laws/GetArticles`, `api/Laws/GetSections`) list the article codes and each article's section
numbers, and `Laws/StatuteText?article=<code>&section=<cite>` returns one section's statute text
as a small HTML fragment. That is the cheapest official free form: the whole-article PDF is
several megabytes and repeats publisher annotations, while the HTML fragment is the public text
only. robots.txt answers 404 (no rules); the privacy notice has no bar; the code is public law.

The cite is ``Md. Code Ann., Lab. & Empl. § 3-702``. The free HTML gives the section number and
text but no catchline, so section headings are empty; the article's own heading is stored on the
article node.
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import quote

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://mgaleg.maryland.gov"
SITE = f"{ROOT}/mgawebsite"
ARTICLES = f"{SITE}/api/Laws/GetArticles?enactments=false"
SECTIONS = f"{SITE}/api/Laws/GetSections"
SECTION_TEXT = f"{SITE}/Laws/StatuteText"
OFFICIAL = f"{SITE}/Laws/Statutes"

# The article code in the site's links and the official short form the Maryland style uses.
_ARTICLES: dict[str, tuple[str, str]] = {
    "gag": ("Agriculture", "Agric."),
    "gab": ("Alcoholic Beverages and Cannabis", "Alc. Bev."),
    "gbo": ("Business Occupations and Professions", "Bus. Occ. & Prof."),
    "gbr": ("Business Regulation", "Bus. Reg."),
    "gcl": ("Commercial Law", "Com. Law"),
    "gca": ("Corporations and Associations", "Corps. & Ass'ns"),
    "gcs": ("Correctional Services", "Corr. Servs."),
    "gcj": ("Courts and Judicial Proceedings", "Cts. & Jud. Proc."),
    "gcr": ("Criminal Law", "Crim. Law"),
    "gcp": ("Criminal Procedure", "Crim. Proc."),
    "gec": ("Economic Development", "Econ. Dev."),
    "ged": ("Education", "Educ."),
    "gel": ("Election Law", "Elec. Law"),
    "gen": ("Environment", "Envir."),
    "get": ("Estates and Trusts", "Est. & Trusts"),
    "gfl": ("Family Law", "Fam. Law"),
    "gfi": ("Financial Institutions", "Fin. Inst."),
    "ggp": ("General Provisions", "Gen. Prov."),
    "ghg": ("Health - General", "Health-Gen."),
    "gho": ("Health Occupations", "Health Occ."),
    "ghs": ("Housing and Community Development", "Hous. & Cmty. Dev."),
    "ghu": ("Human Services", "Human Servs."),
    "gin": ("Insurance", "Ins."),
    "gle": ("Labor and Employment", "Lab. & Empl."),
    "glu": ("Land Use", "Land Use"),
    "glg": ("Local Government", "Local Gov't"),
    "gnr": ("Natural Resources", "Nat. Res."),
    "gps": ("Public Safety", "Pub. Safety"),
    "gpu": ("Public Utilities", "Pub. Util."),
    "grp": ("Real Property", "Real Prop."),
    "gsf": ("State Finance and Procurement", "State Fin. & Proc."),
    "gsg": ("State Government", "State Gov't"),
    "gsp": ("State Personnel and Pensions", "State Pers. & Pens."),
    "gtg": ("Tax - General", "Tax-Gen."),
    "gtp": ("Tax - Property", "Tax-Prop."),
    "gtr": ("Transportation", "Transp."),
}

_ARTICLE_OPTION = re.compile(r"^(.*?)\s*-\s*\(([a-z0-9]+)\)\s*$", re.I)
_SECTION_CITE = r"\d+[A-Za-z]?-\d+[A-Za-z0-9.]*"
# A bill can name a three-part section ("§ 9-1E-17") or a dotted part ("6.5-101"), which the
# article list's own section numbers never need. A digit run splits only one way and each
# hyphen starts the next part, so the match is linear (decision 0618).
_CODE_SECTION = r"\d[0-9A-Za-z.]*(?:-[0-9A-Za-z.]+)*"
_HTML_FRAGMENT = re.compile(r'<div id="StatuteText">(.*?)</html>', re.I | re.S)
_ARTICLE_LINE = re.compile(r"Article\s*-\s*([A-Z][A-Za-z ,.&'’-]+)", re.I)
_SECTION_NUMBER = re.compile(r"§\s*(" + _SECTION_CITE + r")\s*\.")
_BUTTONS = re.compile(r"<button\b.*?</button>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_BREAK = re.compile(r"<br\s*/?>|</p\s*>|</div\s*>|</center\s*>", re.I)
_WS = re.compile(r"[ \t\r\f\v]+")


def _article_pattern() -> str:
    """Every loaded article name and short form, joined for one case-insensitive match."""
    names: set[str] = set()
    for name, short in _ARTICLES.values():
        names.update((name, short))
    parts = [r"\s+".join(re.escape(token) for token in name.split()) for name in names]
    return "|".join(sorted(parts, key=len, reverse=True))


_CITE_ANN = re.compile(
    r"\bMd\.\s*Code\s+Ann\.,?\s*([A-Z][A-Za-z.&'’ ]+?),?\s*§{1,2}\s*(" + _CODE_SECTION + r")",
    re.I,
)
_CITE_OF_ARTICLE = re.compile(
    r"§{1,2}\s*(" + _CODE_SECTION + r")\s+of\s+the\s+([A-Z][A-Za-z ]+?)\s+Article\b", re.I
)
_CITE_ARTICLE_FIRST = re.compile(
    r"\b([A-Z][A-Za-z ]+?)\s+Article,?\s*§{1,2}\s*(" + _CODE_SECTION + r")", re.I
)

# A bill names the article before the section ("Article - Transportation 21-1202") or after it
# ("Section(s) 5-709 of Article - Economic Development of the Annotated Code of Maryland").
# Maryland writes the article with an en dash, so the text is normalized to hyphens before
# matching. The article's name is matched from the loaded list instead of a wildcard, so a long
# sentence cannot pair the wrong article with a later number.
_SECTION_TOKEN = rf"{_CODE_SECTION}(?:\([A-Za-z0-9.]+\))?"
_SECTION_LIST = (
    rf"(?>{_SECTION_TOKEN}(?:\s*(?:,\s*and|,|and|through|to|&)\s*"
    rf"(?:{_SECTION_TOKEN}|\([A-Za-z0-9.]+\)))*)"
)
_NUMBER = re.compile(_CODE_SECTION)
_CITE_SECTION_OF_ARTICLE = re.compile(
    rf"\bSection(?:\(s\)|s)?\s+({_SECTION_LIST})\s+of\s+Article\s*-\s*"
    rf"({_article_pattern()})\s+of\s+the\s+Annotated\s+Code\s+of\s+Maryland",
    re.I,
)
_CITE_ARTICLE_THEN_SECTION = re.compile(
    rf"\bArticle\s*-\s*({_article_pattern()})\s+"
    rf"(?:Section(?:\(s\)|s)?\s+)?\[?\s*({_CODE_SECTION})",
    re.I,
)


def _normalize(text: str) -> str:
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[.'’,]", "", text)
    return " ".join(text.split())


def _aliases() -> dict[str, str]:
    found: dict[str, str] = {}
    for _code, (name, short) in _ARTICLES.items():
        cite = f"Md. Code Ann., {short}"
        for alias in (name, short, cite):
            found[_normalize(alias)] = cite
    return found


_ALIASES = _aliases()


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def article_name(code: str) -> str:
    return _ARTICLES.get(code, (code, code))[0]


def article_cite(code: str) -> str:
    return f"Md. Code Ann., {_ARTICLES.get(code, (code, code))[1]}"


def section_cite(code: str, number: str) -> str:
    return f"{article_cite(code)} § {number}"


def _chapter_key(number: str) -> str:
    return _pad(number.split("-", 1)[0]) + "-" + _pad(number.split("-", 1)[-1])


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return "-".join(_pad(p) for p in number.split("-"))


class MarylandCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:md/government"
    abbr = "md"
    name = "Maryland Code"
    short = "Md. Code Ann."
    prefixes = ("Md. Code Ann.", "Maryland Code", "Md. Code")
    time_zone = "America/New_York"
    home_url = OFFICIAL
    source = "md-code"
    hosts = ("mgaleg.maryland.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each article's section list, then one unit per section."""
        raw = client.get(ARTICLES)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no article list at {ARTICLES}")
        articles = _json(_payload(raw))
        units: list[FetchUnit] = []
        for item in articles:
            display = str(item.get("DisplayText") or "")
            code = str(item.get("Value") or "")
            option = _ARTICLE_OPTION.match(display)
            if option is None or not code.startswith("g"):
                continue
            sections_raw = client.get(  # type: ignore[attr-defined]
                f"{SECTIONS}?articleCode={quote(code)}&enactments=false"
            )
            if sections_raw is None:
                raise RuntimeError(f"no section list for {code}")
            sections = _json(_payload(sections_raw))
            group = article_cite(code)
            for index, section in enumerate(sections):
                number = str(section.get("DisplayText") or "").strip()
                if not re.fullmatch(_SECTION_CITE, number):
                    continue
                url = (
                    f"{SECTION_TEXT}?article={quote(code)}&section={quote(number)}&enactments=false"
                )
                units.append(
                    FetchUnit(
                        url=url,
                        kind="article" if index == 0 else "section",
                        group=group,
                        sort=index,
                    )
                )
        if not units:
            raise RuntimeError("no sections in the Maryland article lists")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind not in ("article", "section"):
            raise ValueError(f"{unit.kind}: unknown unit")
        page = payload.decode("utf-8", "replace")
        fragment = _HTML_FRAGMENT.search(page)
        if fragment is None:
            return Parsed()
        body_html = _BUTTONS.sub("", fragment.group(1))
        text = html.unescape(_TAG.sub("", _BREAK.sub("\n", body_html)))
        text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
        text = text.replace("\u2013", "-").replace("\u2014", "-")
        article_match = _ARTICLE_LINE.search(text)
        code = _code_from_url(unit.url)
        number_match = _SECTION_NUMBER.search(text)
        if code is None or number_match is None:
            return Parsed()
        number = number_match.group(1)
        cite = section_cite(code, number)
        body = text[number_match.end() :].strip()
        if not body:
            return Parsed()
        nodes: list[StateNode] = []
        if unit.kind == "article":
            name = article_match.group(1).strip() if article_match else article_name(code)
            nodes.append(
                StateNode(
                    level="article",
                    cite=article_cite(code),
                    parent_cite=None,
                    sort_key=_sort_key(code),
                    heading=name,
                    official_url=f"{SECTION_TEXT}?article={quote(code)}",
                    depth=0,
                )
            )
        nodes.append(
            StateNode(
                level="section",
                cite=cite,
                parent_cite=article_cite(code),
                sort_key=_sort_key(number),
                heading=None,
                official_url=unit.url,
                depth=1,
            )
        )
        section = Section(cite=cite, title="", body=body, history=None, notes=None)
        return Parsed(nodes=nodes, sections=[section])

    def cites_in_text(self, text: str) -> set[str]:
        text = text.replace("\u2013", "-").replace("\u2014", "-")
        found: set[str] = set()
        for match in _CITE_ANN.finditer(text):
            article = _ALIASES.get(_normalize(match.group(1)))
            if article:
                found.add(f"{article} § {match.group(2).rstrip('.')}")
        for match in _CITE_OF_ARTICLE.finditer(text):
            article = _ALIASES.get(_normalize(match.group(2)))
            if article:
                found.add(f"{article} § {match.group(1).rstrip('.')}")
        for match in _CITE_ARTICLE_FIRST.finditer(text):
            article = _ALIASES.get(_normalize(match.group(1)))
            if article:
                found.add(f"{article} § {match.group(2).rstrip('.')}")
        for match in _CITE_SECTION_OF_ARTICLE.finditer(text):
            article = _ALIASES.get(_normalize(match.group(2)))
            if article:
                numbers = _NUMBER.findall(re.sub(r"\([^)]*\)", " ", match.group(1)))
                found.update(f"{article} § {number.rstrip('.')}" for number in numbers)
        for match in _CITE_ARTICLE_THEN_SECTION.finditer(text):
            article = _ALIASES.get(_normalize(match.group(1)))
            if article:
                found.add(f"{article} § {match.group(2).rstrip('.')}")
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.rsplit(" § ", 1)[-1] if " § " in cite else cite.removeprefix("Md. Code Ann., ")


def _payload(raw: object) -> str:
    payload = getattr(raw, "payload", raw)
    return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)


def _json(text: str) -> list[dict[str, object]]:
    try:
        value = json.loads(text)
    except ValueError as err:
        raise ValueError(f"not JSON: {err}") from err
    if not isinstance(value, list):
        raise ValueError("not a JSON list")
    return [item for item in value if isinstance(item, dict)]


def _code_from_url(url: str) -> str | None:
    match = re.search(r"[?&]article=([a-z0-9]+)", url, re.I)
    return match.group(1).lower() if match else None


CODE = MarylandCode()
