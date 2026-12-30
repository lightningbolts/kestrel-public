"""The Federal Register's rules from its keyless API (K-942, decision 0843).

`https://www.federalregister.gov/api/v1/documents.json` lists documents one publication date at
a time (or a small date window). The API caps any query at 10,000 results, so the loader walks
publication dates. Only RULE and PRORULE documents and rule-related NOTICE documents are kept:
a NOTICE relates to a rulemaking when its action or title is a correction, withdrawal, comment
period extension or reopening, hearing, or rulemaking notice and it carries a RIN or a CFR
reference. Its 14 listed fields are stored before parsing (rule 3); a new or changed document's
full-text XML is then read for its authority citations.

A filing's content hash covers the API fields only, so an unchanged listing writes nothing and
does not fetch the full text again (rule 4). The full-text XML is immutable in the Register;
`--force` reads it again to relink authority citations stored since. U.S.C. citations link to
stored `core.statute_nodes` cites and Public Laws link to the enacting `core.bills` row.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any
from xml.etree import ElementTree

from kestrel_ingest.dates import legislative_date

ADAPTER = "us-fr"
API = "https://www.federalregister.gov/api/v1/documents.json"
SITE = "https://www.federalregister.gov"
ZONE = "America/New_York"
DEFAULT_BACKFILL_START = date(2023, 1, 3)  # the 118th Congress convenes
LIVE_DAYS = 7
PER_PAGE = 1000

# The fields the API returns for every listing (decision 0843); full_text_xml_url is the one
# additional field used to fetch the authority citations.
FIELDS = (
    "document_number",
    "title",
    "type",
    "action",
    "abstract",
    "agencies",
    "comments_close_on",
    "cfr_references",
    "docket_ids",
    "regulation_id_numbers",
    "publication_date",
    "effective_on",
    "comment_url",
    "html_url",
    "full_text_xml_url",
)

RULE_TYPES = ("RULE", "PRORULE", "NOTICE")

_NOTICE_ACTION = re.compile(
    r"\b(correction|correcting|withdraw\w*|extension of (?:the )?(?:public )?comment period|"
    r"extending (?:the )?(?:public )?comment period|reopen\w*|comment period|public hearing|"
    r"proposed rule|proposed rulemaking|rulemaking)\b",
    re.I,
)
_WITHDRAW = re.compile(r"\bwithdraw\w*\b|\bwithdrawn\b", re.I)


class FrParseError(ValueError):
    """A response or full-text document that does not read as the API returns it."""


@dataclass(frozen=True)
class Agency:
    id: int | None
    name: str
    raw_name: str | None
    parent_id: int | None
    slug: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class CfrReference:
    title: int
    part: str | None = None
    chapter: str | None = None

    @property
    def cite(self) -> str:
        if self.part:
            return f"{self.title} CFR part {self.part}"
        if self.chapter:
            return f"{self.title} CFR ch. {self.chapter}"
        return f"{self.title} CFR"


@dataclass(frozen=True)
class PublicLaw:
    congress: int
    number: int

    @property
    def cite(self) -> str:
        return f"Public Law {self.congress}-{self.number}"


@dataclass(frozen=True)
class Authority:
    us_codes: tuple[str, ...] = ()
    public_laws: tuple[PublicLaw, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.us_codes or self.public_laws)

    @property
    def statute_cites(self) -> tuple[str, ...]:
        """Every authority cite as a statute-cite string: U.S.C. sections and Public Laws."""
        return (*self.us_codes, *(law.cite for law in self.public_laws))


@dataclass(frozen=True)
class Document:
    document_number: str
    type: str
    title: str
    action: str | None
    abstract: str | None
    agencies: tuple[Agency, ...]
    comments_close_on: date | None
    cfr_references: tuple[CfrReference, ...]
    docket_ids: tuple[str, ...]
    regulation_id_numbers: tuple[str, ...]
    publication_date: date
    effective_on: date | None
    comment_url: str | None
    html_url: str
    full_text_xml_url: str | None


@dataclass
class Filing:
    """One Federal Register rulemaking document, before and after its full text is read."""

    document_number: str
    type: str  # the API's type: 'Rule', 'Proposed Rule', 'Notice'
    kind: str  # the closed core.rule_filings.kind
    title: str
    action: str | None
    abstract: str | None
    agencies: tuple[Agency, ...]
    comments_close_on: date | None
    cfr_references: tuple[CfrReference, ...]
    docket_ids: tuple[str, ...]
    regulation_id_numbers: tuple[str, ...]
    publication_date: date
    effective_on: date | None
    comment_url: str | None
    html_url: str
    full_text_xml_url: str | None
    authority: Authority = field(default_factory=Authority)

    def canonical(self) -> dict[str, object]:
        """The API fields in the content hash; the full text is immutable and not refetched."""
        return {
            "document_number": self.document_number,
            "type": self.type,
            "kind": self.kind,
            "title": self.title,
            "action": self.action,
            "abstract": self.abstract,
            "agencies": [
                [a.id, a.name, a.raw_name, a.parent_id, a.slug, a.url] for a in self.agencies
            ],
            "comments_close_on": _iso(self.comments_close_on),
            "cfr_references": [[r.title, r.part, r.chapter] for r in self.cfr_references],
            "docket_ids": list(self.docket_ids),
            "regulation_id_numbers": list(self.regulation_id_numbers),
            "publication_date": _iso(self.publication_date),
            "effective_on": _iso(self.effective_on),
            "comment_url": self.comment_url,
            "html_url": self.html_url,
            "full_text_xml_url": self.full_text_xml_url,
        }

    def with_authority(self, authority: Authority) -> Filing:
        return replace(self, authority=authority)


@dataclass(frozen=True)
class Page:
    count: int
    next_page_url: str | None
    documents: tuple[Document, ...]


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def today_in_zone() -> date:
    return legislative_date(datetime.now(UTC), ZONE)


def parse_since(value: str | int | date) -> date:
    """A --since value: an ISO date, or a year as its January 1."""
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if re.fullmatch(r"\d{4}", text):
        return date(int(text), 1, 1)
    return date.fromisoformat(text)


def list_url(start: date, end: date) -> str:
    """The API query for every rule and rule-related notice published in [start, end].
    Later pages come from the response's next_page_url."""
    from urllib.parse import urlencode

    params: list[tuple[str, str]] = [
        ("conditions[type][]", "RULE"),
        ("conditions[type][]", "PRORULE"),
        ("conditions[type][]", "NOTICE"),
        ("conditions[publication_date][gte]", start.isoformat()),
        ("conditions[publication_date][lte]", end.isoformat()),
        ("order", "oldest"),
        ("per_page", str(PER_PAGE)),
    ]
    params += [("fields[]", f) for f in FIELDS]
    return f"{API}?{urlencode(params)}"


def _date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def _agency(raw: Any) -> Agency | None:
    if not isinstance(raw, dict) or not raw.get("name"):
        return None
    agency_id = raw.get("id")
    parent_id = raw.get("parent_id")
    return Agency(
        id=int(agency_id) if agency_id is not None else None,
        name=" ".join(str(raw["name"]).split()),
        raw_name=_text(raw.get("raw_name")),
        parent_id=int(parent_id) if parent_id is not None else None,
        slug=_text(raw.get("slug")),
        url=_text(raw.get("url")),
    )


def _cfr_ref(raw: Any) -> CfrReference | None:
    if not isinstance(raw, dict) or raw.get("title") is None:
        return None
    part = _text(raw.get("part"))
    chapter = _text(raw.get("chapter"))
    try:
        title = int(raw["title"])
    except (TypeError, ValueError):
        return None
    return CfrReference(title=title, part=part, chapter=chapter)


def parse_document(raw: dict[str, Any]) -> Document:
    number = _text(raw.get("document_number"))
    title = _text(raw.get("title"))
    type_ = _text(raw.get("type"))
    published = _date(raw.get("publication_date"))
    url = _text(raw.get("html_url"))
    if number is None or title is None or type_ is None or published is None or url is None:
        raise FrParseError(f"document missing a required field: {raw.get('document_number')!r}")
    agencies = [a for item in raw.get("agencies") or [] if (a := _agency(item))]
    cfr = [c for item in raw.get("cfr_references") or [] if (c := _cfr_ref(item))]
    dockets = tuple(d for item in raw.get("docket_ids") or [] if (d := _text(item)))
    rins = tuple(r for item in raw.get("regulation_id_numbers") or [] if (r := _text(item)))
    return Document(
        document_number=number,
        type=type_,
        title=title,
        action=_text(raw.get("action")),
        abstract=_text(raw.get("abstract")),
        agencies=tuple(agencies),
        comments_close_on=_date(raw.get("comments_close_on")),
        cfr_references=tuple(cfr),
        docket_ids=dockets,
        regulation_id_numbers=rins,
        publication_date=published,
        effective_on=_date(raw.get("effective_on")),
        comment_url=_text(raw.get("comment_url")),
        html_url=url,
        full_text_xml_url=_text(raw.get("full_text_xml_url")),
    )


def parse_page(payload: bytes) -> Page:
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as err:
        raise FrParseError(f"not JSON: {err}") from err
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise FrParseError("no results in the response")
    documents = tuple(parse_document(item) for item in data["results"])
    count = int(data.get("count") or len(documents))
    next_url = _text(data.get("next_page_url"))
    return Page(count=count, next_page_url=next_url, documents=documents)


def is_rule_related_notice(doc: Document) -> bool:
    """Whether a NOTICE relates to a rulemaking: a rule-action word and a RIN or CFR cite."""
    if doc.type.lower() != "notice":
        return True
    text = f"{doc.action or ''} {doc.title or ''}"
    if not _NOTICE_ACTION.search(text):
        return False
    return bool(doc.regulation_id_numbers or doc.cfr_references)


def kind_of(doc: Document) -> str:
    """The closed kind for a Register document: Rule -> final, Proposed Rule -> proposed,
    withdrawal for any document whose action or title withdraws, emergency if an emergency rule,
    supplemental for a supplemental proposal, and notice for a rule-related notice."""
    text = f"{doc.action or ''} {doc.title or ''}"
    type_ = doc.type.lower().replace(" ", "")
    if _WITHDRAW.search(text):
        return "withdrawal"
    if type_ == "proposedrule":
        if re.search(r"\bsupplemental\b", text, re.I):
            return "supplemental"
        return "proposed"
    if type_ == "rule":
        if re.search(r"\bemergency\b", text, re.I):
            return "emergency"
        return "final"
    if type_ == "notice":
        return "notice"
    return "other"


def to_filing(doc: Document) -> Filing:
    return Filing(
        document_number=doc.document_number,
        type=doc.type,
        kind=kind_of(doc),
        title=doc.title,
        action=doc.action,
        abstract=doc.abstract,
        agencies=doc.agencies,
        comments_close_on=doc.comments_close_on,
        cfr_references=doc.cfr_references,
        docket_ids=doc.docket_ids,
        regulation_id_numbers=doc.regulation_id_numbers,
        publication_date=doc.publication_date,
        effective_on=doc.effective_on,
        comment_url=doc.comment_url,
        html_url=doc.html_url,
        full_text_xml_url=doc.full_text_xml_url,
    )


# --- authority citations ----------------------------------------------------------------------

_MARKERS = re.compile(
    r"(?P<usc>(?P<usc_title>\d+[A-Za-z]?)\s+U\.?\s*S\.?\s*C\.?(?![A-Za-z]))"
    r"|(?P<pl>\b(?:Pub\.?\s*L\.?|Public\s+Law)\s*(?:No\.?\s*)?"
    r"(?P<pl_congress>\d+)\s*[-–]\s*(?P<pl_number>\d+))"
    r"|(?P<eo>\bE\.?\s*O\.?\s*(?:No\.?\s*)?\d+|Executive\s+Order\b)",
    re.I,
)
_SEP = re.compile(r"[\s,;]*(?:(?:and|or|including|et|seq\.?|to|through)[\s,;]*)*", re.I)
_SECTION = re.compile(r"(?<![\w.-])(\d+[0-9A-Za-z]*(?:-[0-9A-Za-z]+)*)")


def _expand_section(token: str) -> list[str]:
    m = re.fullmatch(r"(\d+)-(\d+)", token)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        if end > start and end - start <= 100:
            return [str(n) for n in range(start, end + 1)]
    return [token]


def _parse_us_body(title: str, body: str) -> list[str]:
    cites: list[str] = []
    pos = 0
    while pos < len(body):
        sep = _SEP.match(body, pos)
        if sep is None:
            break
        pos = sep.end()
        if pos >= len(body):
            break
        m = _SECTION.match(body, pos)
        if m is None:
            break
        token = m.group(1)
        pos = m.end()
        while pos < len(body) and body[pos] == "(":
            depth = 0
            while pos < len(body):
                if body[pos] == "(":
                    depth += 1
                elif body[pos] == ")":
                    depth -= 1
                    pos += 1
                    if depth == 0:
                        break
                    continue
                pos += 1
            else:
                break
        cites.extend(f"{title} U.S.C. {part}" for part in _expand_section(token))
    return cites


def authority_cites(text: str) -> Authority:
    """The U.S.C. sections and Public Laws an authority paragraph cites, in order, once each."""
    us_codes: list[str] = []
    public_laws: list[PublicLaw] = []
    seen_us: set[str] = set()
    seen_laws: set[tuple[int, int]] = set()
    pos = 0
    while True:
        m = _MARKERS.search(text, pos)
        if m is None:
            break
        if m.group("usc"):
            title = m.group("usc_title")
            nxt = _MARKERS.search(text, m.end())
            end = nxt.start() if nxt is not None else len(text)
            semi = text.find(";", m.end())
            if semi != -1:
                end = min(end, semi)
            for cite in _parse_us_body(title, text[m.end() : end]):
                if cite not in seen_us:
                    seen_us.add(cite)
                    us_codes.append(cite)
        elif m.group("pl"):
            congress, number = int(m.group("pl_congress")), int(m.group("pl_number"))
            if (congress, number) not in seen_laws:
                seen_laws.add((congress, number))
                public_laws.append(PublicLaw(congress, number))
        pos = max(m.end(), pos + 1)
    return Authority(tuple(us_codes), tuple(public_laws))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _element_text(element: ElementTree.Element) -> str:
    return " ".join("".join(element.itertext()).split())


def parse_authority_xml(payload: bytes) -> Authority:
    """The authority citations in a Federal Register or eCFR document's `<AUTH>` elements."""
    us_codes: list[str] = []
    public_laws: list[PublicLaw] = []
    seen_us: set[str] = set()
    seen_laws: set[tuple[int, int]] = set()
    root: str | None = None
    try:
        for event, element in ElementTree.iterparse(io.BytesIO(payload), events=("start", "end")):
            if event == "start":
                if root is None:
                    root = _local(element.tag)
                continue
            if _local(element.tag) != "AUTH":
                continue
            authority = authority_cites(_element_text(element))
            for cite in authority.us_codes:
                if cite not in seen_us:
                    seen_us.add(cite)
                    us_codes.append(cite)
            for law in authority.public_laws:
                key = (law.congress, law.number)
                if key not in seen_laws:
                    seen_laws.add(key)
                    public_laws.append(law)
            element.clear()
    except ElementTree.ParseError as err:
        raise FrParseError(f"not XML: {err}") from err
    if root not in ("RULE", "PRORULE", "NOTICE"):
        raise FrParseError(f"unexpected full-text root {root!r}")
    return Authority(tuple(us_codes), tuple(public_laws))


def authority_for(filing: Filing, payload: bytes | None) -> Filing:
    if payload is None:
        return filing
    return filing.with_authority(parse_authority_xml(payload))


def cfr_sections(filing: Filing) -> list[dict[str, Any]]:
    """The filing's cfr_references as rule_filing_sections rows: a rule amends its parts;
    a notice or withdrawal only mentions them."""
    action = "mentions" if filing.kind in ("notice", "withdrawal", "other") else "amends"
    return [
        {"code": "cfr", "cite": ref.cite, "action": action}
        for ref in dict.fromkeys(filing.cfr_references)
    ]
