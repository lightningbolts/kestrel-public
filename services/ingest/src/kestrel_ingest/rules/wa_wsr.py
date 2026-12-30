"""The Washington State Register from the Code Reviser's file server (K-938, decision 0839).

    /law/wsr/                     a listing of year folders ('2026/')
    /law/wsr/2026/                a listing of issue folders ('24/') and yearly indexes
    /law/wsr/2026/24/             one '.htm' per filing ('26-24-057.htm'), each with its listing
                                  stamp, and the issue's table of contents, '26-24.htm'
    /law/wsr/2026/24/26-24.htm    every filing in the issue: agency, number, and type
    /law/wsr/AgencyWac.htm        every agency, the agency it files under, and its WAC titles

A filing opens with fields for its number, its kind, and its agency, then '[Filed November 24,
2026, 9:48 a.m.]' (an adopted rule adds ', effective December 24, 2026'), then labelled
paragraphs ('Title of Rule and Other Identifying Information: ...'), then the rule text, where
each section follows a NEW SECTION or AMENDATORY SECTION line and repealed sections are listed
under REPEALER.

Contact people's names, phone numbers, and emails are never kept: the labelled paragraphs that
carry them are not read, and the parts that are kept are scrubbed of any phone number or email
(decision 0839). The filing's own URL is the way to reach the agency.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from urllib.parse import urljoin

from kestrel_ingest.identity import parse_wa_bill_id, wa_biennium
from kestrel_ingest.rules.text import (
    FIELD,
    WSR_NUMBER,
    first_date,
    lines,
    rcw_cites,
    scrub,
    wac_cites,
    written_dates,
    written_time,
)
from kestrel_ingest.statutes.wa_rcw import Entry, parse_listing

ADAPTER = "wa-wsr"
ROOT = "https://lawfilesext.leg.wa.gov/law/wsr/"
AGENCIES = ROOT + "AgencyWac.htm"
TITLE_MAX = 300
SUMMARY_MAX = 4000

# Filing kinds that belong to a rulemaking (rulemakings.stage is the kind, a withdrawal making it
# 'withdrawn'). A notice of public meetings and every other filing stand alone.
RULEMAKING_KINDS = frozenset(
    {"preproposal", "proposed", "supplemental", "expedited", "emergency", "final", "withdrawal"}
)

__all__ = ["Entry", "parse_listing"]


class WsrParseError(ValueError):
    """A file that does not read as a register filing."""


# --- listings -------------------------------------------------------------------------------


def years(entries: list[Entry]) -> list[tuple[int, Entry]]:
    """The year folders of the register root, oldest first ('1978-1996' is not one year)."""
    found = []
    for e in entries:
        if e.is_dir and re.fullmatch(r"\d{4}", e.name):
            found.append((int(e.name), e))
    return sorted(found, key=lambda x: x[0])


def issues(entries: list[Entry], year: int) -> list[tuple[str, Entry]]:
    """The issue folders of a year listing: ('26-24', entry), oldest first."""
    yy = f"{year % 100:02d}"
    found = [(f"{yy}-{e.name}", e) for e in entries if e.is_dir and re.fullmatch(r"\d{2}", e.name)]
    return sorted(found)


def issue_published_on(issue: str) -> date | None:
    """The official publication date of an issue: the first and third Wednesdays of each month
    (RCW 34.08.020), from its number ('26-24' is the third Wednesday of December 2026). The
    recorded 2026 issues confirm the number follows that schedule even when posted earlier."""
    m = re.fullmatch(r"(\d{2})-(\d{2})", issue)
    if m is None:
        return None
    yy, number = int(m.group(1)), int(m.group(2))
    if not 1 <= number <= 24:
        return None
    year = 1900 + yy if yy >= 78 else 2000 + yy
    month = (number + 1) // 2
    first = date(year, month, 1)
    wednesday = first + timedelta(days=(2 - first.weekday()) % 7)
    return wednesday if number % 2 else wednesday + timedelta(days=14)


@dataclass(frozen=True)
class IssueFiles:
    filings: dict[str, Entry]  # '26-24-057' -> its listing entry
    toc: Entry | None  # '26-24.htm'


def issue_files(entries: list[Entry], issue: str) -> IssueFiles:
    """The filings an issue folder holds, and its table of contents. A filing from an earlier
    issue reprinted here ('26-23-081' in 26-24) is listed too; it keeps its own number."""
    filings = {}
    toc = None
    for e in entries:
        if e.is_dir:
            continue
        if re.fullmatch(WSR_NUMBER, e.name):
            filings[e.name] = e
        elif e.name == issue:
            toc = e
    return IssueFiles(filings, toc)


@dataclass(frozen=True)
class TocRow:
    number: str
    # As the table names them. A board's filing is listed under the board and again under the
    # department it files with: ('Board of Osteopathic Medicine and Surgery',
    # 'Health, Department of').
    agencies: tuple[str, ...]
    type_code: str  # 'PERM', 'PROP', 'PREP', 'EXPE', 'EMER', 'MISC'


_TOC_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<td[^>]*?(?:/>|>(.*?)</td>)", re.S | re.I)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def parse_toc(payload: bytes) -> dict[str, TocRow]:
    """An issue's table of contents: each filing's agency and type. A row with no agency is the
    agency of the row above it."""
    text = payload.decode("utf-8-sig", "replace")
    out: dict[str, TocRow] = {}
    agency = ""
    for row in _TOC_ROW.findall(text):
        cells = [_text(c or "") for c in _CELL.findall(row)]
        if len(cells) < 5:
            continue
        name, number, _pdf, type_code = cells[1], cells[2], cells[3], cells[4]
        if name:
            agency = name
        if re.fullmatch(WSR_NUMBER, number) and agency:
            have = out.get(number)
            names = have.agencies if have else ()
            if agency not in names:
                names = (*names, agency)
            out[number] = TocRow(number, names, type_code.upper())
    if not out:
        raise WsrParseError("no filings in the table of contents")
    return out


# --- agencies -------------------------------------------------------------------------------


@dataclass(frozen=True)
class AgencyRow:
    name: str  # 'Accountancy, Board of'
    parent: str | None  # the agency it files under: 'Health, Department of'
    titles: tuple[str, ...]  # WAC titles: ('4',)
    url: str | None  # its list of filings


_AGENCY_ROW = re.compile(r"<tr\b[^>]*>\s*<td\b[^>]*>(.*?)</td>\s*</tr>", re.S | re.I)
_HREF = re.compile(r"<a href\s*=\s*([^\s>]+)[^>]*>(.*?)</a>", re.S | re.I)


def parse_agencies(payload: bytes, url: str = AGENCIES) -> list[AgencyRow]:
    """AgencyWac.htm: one row per agency name the register has used."""
    text = payload.decode("utf-8-sig", "replace")
    out = []
    for row in _AGENCY_ROW.findall(text):
        parts = re.split(r"<td[^>]*valign[^>]*>", row, maxsplit=1)
        first, second = parts[0], parts[1] if len(parts) > 1 else ""
        anchors = _HREF.findall(first)
        if not anchors:
            continue
        href, name = anchors[0]
        name = _text(name)
        parent = None
        if "See also" in first and len(anchors) > 1:
            parent = _text(anchors[1][1]).rstrip(")").strip() or None
        titles = tuple(
            t for t in (_text(a[1]) for a in _HREF.findall(second)) if re.fullmatch(r"\d+[A-Z]?", t)
        )
        out.append(AgencyRow(name, parent, titles, urljoin(url, html.unescape(href))))
    if not out:
        raise WsrParseError("no agencies in the agency table")
    return out


def normalize_agency(name: str) -> str:
    """One key for every way the register writes an agency: 'Health, Department of',
    'DEPARTMENT OF HEALTH', and 'department of health' are all 'department of health'. A name
    'X, Y' is read as 'Y X'; a leading 'the' and punctuation are dropped."""
    text = " ".join(html.unescape(name).replace("’", "'").split())
    if "," in text:
        head, _, tail = text.rpartition(",")
        if tail.strip() and len(tail.split()) <= 4:
            text = f"{tail.strip()} {head.strip()}"
    text = re.sub(r"[^\w\s]", " ", text.lower())
    words = text.split()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


# --- filings --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hearing:
    held_on: date
    starts_at: time | None
    place: str | None
    link: str | None


@dataclass(frozen=True)
class SectionChange:
    cite: str  # 'WAC 16-104-005' or a chapter, 'WAC 173-167'
    action: str  # 'adds', 'amends', 'repeals', 'mentions'
    caption: str | None


@dataclass(frozen=True)
class BillMention:
    cited: str  # the words: 'SHB 2088 (chapter 18, Laws of 2026)'
    bill: str | None  # 'SHB 2088'
    law_chapter: int | None  # 18
    law_year: int | None  # 2026
    year: int | None  # the session year the words give, from the session law or a '2026 session'


@dataclass
class Filing:
    number: str
    source_kind: str  # 'PROPOSED RULES'
    kind: str
    agency: str  # the filing's own agency line: 'DEPARTMENT OF HEALTH'
    sub_agency: str | None  # '(Board of Osteopathic Medicine and Surgery)' without parentheses
    filed_on: date | None
    effective_on: date | None
    title: str | None
    summary: str | None
    comments_close_on: date | None = None
    intended_adoption_on: date | None = None
    expires_on: date | None = None
    prior_numbers: list[str] = field(default_factory=list)
    authority: list[str] = field(default_factory=list)
    implements: list[str] = field(default_factory=list)
    sections: list[SectionChange] = field(default_factory=list)
    hearings: list[Hearing] = field(default_factory=list)
    bills: list[BillMention] = field(default_factory=list)

    def canonical(self) -> dict[str, object]:
        """Every parsed field, for the content hash: a reformatted file with the same filing
        writes nothing (rule 4)."""
        return {
            "number": self.number,
            "source_kind": self.source_kind,
            "kind": self.kind,
            "agency": self.agency,
            "sub_agency": self.sub_agency,
            "filed_on": _iso(self.filed_on),
            "effective_on": _iso(self.effective_on),
            "title": self.title,
            "summary": self.summary,
            "comments_close_on": _iso(self.comments_close_on),
            "intended_adoption_on": _iso(self.intended_adoption_on),
            "expires_on": _iso(self.expires_on),
            "prior_numbers": self.prior_numbers,
            "authority": self.authority,
            "implements": self.implements,
            "sections": [[s.cite, s.action, s.caption] for s in self.sections],
            "hearings": [
                [_iso(h.held_on), h.starts_at.isoformat() if h.starts_at else None, h.place, h.link]
                for h in self.hearings
            ],
            "bills": [[b.cited, b.bill, b.law_chapter, b.law_year, b.year] for b in self.bills],
        }


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def kind_of(source_kind: str, body: str) -> str:
    """The closed kind for the source's words. A proposal that continues or supplements an
    earlier one is 'supplemental'."""
    k = " ".join(source_kind.upper().split())
    if k.startswith("WITHDRAWAL"):
        return "withdrawal"
    if k.startswith("PREPROPOSAL"):
        return "preproposal"
    if k.startswith("PROPOSED"):
        if re.search(rf"\b(?:Supplemental Notice to|Continuance of) WSR {WSR_NUMBER}", body):
            return "supplemental"
        return "proposed"
    if k.startswith("EXPEDITED"):
        return "expedited"
    if k.startswith("EMERGENCY"):
        return "emergency"
    if k.startswith("PERMANENT"):
        return "final"
    if k == "NOTICE OF PUBLIC MEETINGS":
        return "notice"
    return "other"


# Labelled paragraphs, by the start of the label. A paragraph not here is never kept: the
# labels that name people (comments to, assistance, personnel, proponent) are left out on purpose.
_LABELS = {
    "title": (
        "Title of Rule and Other Identifying Information:",
        "Subject of Possible Rule Making:",
    ),
    "purpose": (
        "Purpose of the Proposal and Its Anticipated Effects, Including Any Changes in Existing"
        " Rules:",
        "Purpose of the Proposal and Its Anticipated Effects:",
        "Purpose:",
    ),
    "hearing": ("Hearing Location(s):", "Hearing Location:"),
    "adoption": ("Date of Intended Adoption:",),
    "comments": ("Submit Written Comments to:",),
    "authority": (
        "Statutory Authority for Adoption:",
        "Statutes Authorizing the Agency to Adopt Rules on this Subject:",
    ),
    "implements": ("Statute Being Implemented:",),
    "affected": ("Citation of Rules Affected by this Order:",),
}
_ANY_LABEL = re.compile(r"^[A-Z][A-Za-z0-9 ,()'/-]{2,120}:(?:\s|$)")
_FILED = re.compile(r"^\[(?:.*?[—–-]\s*)?Filed\s+(.*?)\]$", re.I)
# The earlier filing a filing continues. Only these phrases: a filing also names unrelated
# filings ("the commission recently adopted rules, under WSR 26-11-022").
_PRIOR = (
    re.compile(rf"\bwas filed as WSR ({WSR_NUMBER})"),
    re.compile(
        rf"\bAdopted under (?:preproposal statement of inquiry|notice) filed as WSR ({WSR_NUMBER})",
        re.I,
    ),
    re.compile(rf"\b(?:Supplemental Notice to|Continuance of) WSR ({WSR_NUMBER})"),
)
_WITHDRAWN = re.compile(rf"\b(?:in|under) WSR ({WSR_NUMBER})")
_MARKER = re.compile(
    r"^(NEW SECTION|NEW CHAPTER|AMENDATORY SECTION|REPEALER|RECODIFICATION|DECODIFICATION)"
)


def _is_label(p: str) -> bool:
    return bool(_ANY_LABEL.match(p)) or any(p.startswith(s) for v in _LABELS.values() for s in v)


def _labelled(paragraphs: list[str]) -> dict[str, list[str]]:
    """Each known label's paragraph, with the unlabelled paragraphs after it (a purpose's second
    paragraph, a hearing's second location) up to the next label. A paragraph after the last
    label of the notice (a signature, a contact line) is never kept (decision 0839)."""
    found: dict[str, list[str]] = {}
    current: str | None = None
    last = max((i for i, p in enumerate(paragraphs) if _is_label(p)), default=-1)
    for i, p in enumerate(paragraphs):
        if i > last:
            break
        key = next(
            (k for k, starts in _LABELS.items() for s in starts if p.startswith(s)),
            None,
        )
        if key is not None:
            current = key
            label = next(s for s in _LABELS[key] if p.startswith(s))
            rest = p[len(label) :].lstrip(" ,:")
            found.setdefault(key, []).append(rest)
        elif _ANY_LABEL.match(p) or _MARKER.match(p):
            current = None
        elif current in ("hearing", "purpose"):
            found[current].append(p)
        else:
            current = None
    return found


def _clip(text: str, n: int) -> str:
    text = scrub(text)
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;") + "…"


def _sentence(text: str) -> str:
    """The first sentence, without a trailing colon or semicolon."""
    m = re.match(r"(.+?[.:;])(?:\s+[A-Z(•]|$)", text)
    return (m.group(1) if m else text).rstrip(":;").strip()


_DANGLING = frozenset(
    {
        "a",
        "about",
        "above",
        "after",
        "against",
        "an",
        "and",
        "around",
        "as",
        "at",
        "be",
        "because",
        "before",
        "behind",
        "below",
        "between",
        "but",
        "by",
        "during",
        "for",
        "from",
        "in",
        "including",
        "into",
        "of",
        "on",
        "or",
        "per",
        "that",
        "the",
        "through",
        "to",
        "under",
        "until",
        "upon",
        "via",
        "which",
        "while",
        "with",
        "within",
        "without",
    }
)
_TRAILING_CONNECTOR = re.compile(
    r"(?is)^(.*?)[,;:]?\s+"
    r"(?:by|to|through|with|for|including|as follows|and|or|of|in|on|at|from|that|which)"
    r"\s*[.:;]?$"
)


def _dangling(text: str) -> bool:
    text = text.rstrip()
    if not text or text[-1] in ",;:-–—":
        return True
    words = re.findall(r"[A-Za-z]+", text)
    return bool(words) and words[-1].lower() in _DANGLING


def _trim_trailing_phrase(text: str) -> str:
    text = text.strip().strip(" ,;:-–—")
    while True:
        m = _TRAILING_CONNECTOR.match(text)
        if m is None or not m.group(1).strip():
            break
        text = m.group(1).rstrip(" ,;:-–—")
    return text.strip()


def _purpose_title(purpose: str) -> str:
    """A title from a purpose paragraph: prefer its whole clause, else its whole first
    sentence, else a cut at a word with an ellipsis. Never stop on a dangling connector."""
    text = " ".join(purpose.split())
    sentence = _sentence(text)
    m = re.match(
        r"(?is)^(?:this\s+)?(?:rule[- ]making\s+order|rulemaking\s+order)\s+amends\s+(.+)$",
        sentence,
    )
    if m:
        clause = _trim_trailing_phrase(m.group(1))
        if clause and not _dangling(clause):
            return clause[0].upper() + clause[1:]
    trimmed = _trim_trailing_phrase(sentence)
    if trimmed and not _dangling(trimmed):
        return trimmed
    whole = re.match(r"(?s)^(.+?[.!?])(?:\s|$)", text)
    if whole:
        candidate = whole.group(1).strip()
        if candidate and not _dangling(candidate):
            return candidate
    base = (trimmed or sentence or text).rstrip(" ,;:-–—")
    if base and not base.endswith("…"):
        return f"{base}…"
    return base


def parse_filing(payload: bytes, number: str) -> Filing:
    """One filing's facts. Raises WsrParseError for a file that is not a filing."""
    rows = lines(payload)
    fields: dict[str, str] = {}
    field_name: str | None = None
    body: list[str] = []
    in_rule_text = False
    rule_rows: list[tuple[str | None, str]] = []  # (field, line) after the rule text starts
    for row in rows:
        if row.startswith(FIELD):
            field_name = row[1:] or None
            if field_name == "Citations":
                in_rule_text = True
            if in_rule_text:
                rule_rows.append((FIELD, field_name or ""))
            continue
        if field_name in ("WSRNumber", "WSRRegType", "WSRAgencyName"):
            fields[field_name] = f"{fields.get(field_name, '')} {row}".strip()
            continue
        if _MARKER.match(row) and fields:
            in_rule_text = True
        if in_rule_text:
            rule_rows.append((field_name, row))
        else:
            body.append(row)
    if fields.get("WSRNumber", "").removeprefix("WSR ").strip() != number:
        raise WsrParseError(f"{number}: the file names {fields.get('WSRNumber')!r}")
    source_kind = " ".join(fields.get("WSRRegType", "").split())
    agency = " ".join(fields.get("WSRAgencyName", "").split())
    sub_agency = None
    filed_on = effective_on = None
    paragraphs: list[str] = []
    for p in body:
        if (
            not paragraphs
            and sub_agency is None
            and re.fullmatch(r"\(.+\)", p)
            and filed_on is None
        ):
            sub_agency = p[1:-1].strip()
            continue
        m = _FILED.match(p)
        if m and filed_on is None:
            parts = re.split(r"\beffective\b", m.group(1), maxsplit=1, flags=re.I)
            filed, effective = parts[0], parts[1] if len(parts) > 1 else ""
            filed_on = first_date(filed)
            effective_on = first_date(effective) if effective else None
            continue
        paragraphs.append(p)
    text = "\n".join(paragraphs)
    kind = kind_of(source_kind, text)
    labelled = _labelled(paragraphs)

    title = _sentence(labelled["title"][0]) if labelled.get("title") else None
    purpose = " ".join(labelled.get("purpose", [])) or None
    priors = _priors(text, kind)
    if title is None:
        # Only labelled parts are kept: a filing without a title label is named by its purpose
        # (an adopted rule), the filing it withdraws, or its kind.
        if kind in ("final", "emergency") and purpose:
            title = _purpose_title(purpose)
        elif kind == "withdrawal" and priors:
            title = f"Withdrawal of WSR {priors[0]}"
        else:
            title = source_kind.capitalize()
    filing = Filing(
        number=number,
        source_kind=source_kind,
        kind=kind,
        agency=agency,
        sub_agency=sub_agency,
        filed_on=filed_on,
        effective_on=effective_on,
        title=_clip(title, TITLE_MAX) if title else None,
        summary=_clip(purpose, SUMMARY_MAX) if purpose else None,
    )
    if adoption := labelled.get("adoption"):
        filing.intended_adoption_on = first_date(adoption[0])
    if comments := labelled.get("comments"):
        dates = written_dates(comments[0].rsplit(" by ", 1)[-1]) or written_dates(comments[0])
        filing.comments_close_on = dates[-1] if dates else None
    if kind == "expedited" and filing.comments_close_on is None:
        m = re.search(r"RECEIVED BY\s+(.*)", text, re.I)
        filing.comments_close_on = first_date(m.group(1)) if m else None
    if m := re.search(
        r"\b(?:expires?|expiration date)\b[^.]*?(\w+ \d{1,2}, \d{4})", purpose or "", re.I
    ):
        filing.expires_on = first_date(m.group(1))
    filing.authority = [c for p in labelled.get("authority", []) for c in rcw_cites(p)]
    filing.implements = [c for p in labelled.get("implements", []) for c in rcw_cites(p)]
    filing.hearings = _hearings(labelled.get("hearing", []))
    filing.prior_numbers = priors
    subject = " ".join(labelled.get("title", [])) or title or ""
    filing.sections = _sections(rule_rows, labelled.get("affected", []), kind, subject)
    filing.bills = bill_mentions(text)
    return filing


def _priors(text: str, kind: str) -> list[str]:
    found: dict[str, None] = {}
    for pattern in _PRIOR:
        for m in pattern.finditer(text):
            found[m.group(1)] = None
    if kind == "withdrawal":
        for m in _WITHDRAWN.finditer(text):
            found[m.group(1)] = None
    return list(found)


_HEARING_AT = re.compile(
    r"\bOn\s+((?:January|February|March|April|May|June|July|August|September|October|November"
    r"|December)\s+\d{1,2}(?:\s*[-–]\s*\d{1,2})?,\s*\d{4})(?:,\s*(?:at|from|beginning at)\s+"
    r"(\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?|noon))?",
    re.I,
)
_URL = re.compile(r"https?://[^\s,;)]+[^\s,;).]")


def _hearings(paragraphs: list[str]) -> list[Hearing]:
    """'On January 6, 2027, at 10:00 a.m., via Microsoft Teams ...' as a hearing per 'On'. The
    place is the first clause after the time, with no phone number or email."""
    text = " ".join(paragraphs)
    hits = list(_HEARING_AT.finditer(text))
    out: list[Hearing] = []
    for i, m in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        rest = text[m.end() : end]
        link_m = _URL.search(rest)
        clause = re.split(r";|\.\s+(?=[A-Z])", _URL.sub("", rest).lstrip(" ,"), maxsplit=1)[0]
        clause = re.split(
            r",?\s*(?:Meeting ID|Webinar ID|Conference ID|Passcode|Password|or dial)\b",
            clause,
            flags=re.I,
        )[0]
        clause = re.sub(r"\s+at\s*$", "", clause.strip(" ,"))
        clause = re.sub(r"^(?:at|in)\s+", "", clause.strip()).rstrip(" ,.")
        place = scrub(clause) or None
        held = first_date(m.group(1))
        if held is None:
            continue
        out.append(
            Hearing(
                held_on=held,
                starts_at=written_time(m.group(2)) if m.group(2) else None,
                place=place[:500] if place else None,
                link=link_m.group(0) if link_m else None,
            )
        )
    return out


def _sections(
    rule_rows: list[tuple[str | None, str]], affected: list[str], kind: str, subject: str
) -> list[SectionChange]:
    """The sections the rule text adds, amends, and repeals, then any the 'Citation of Rules
    Affected' paragraph names that the text did not (a filing printed without its text)."""
    found: dict[tuple[str, str], str | None] = {}
    marker: str | None = None
    cite: str | None = None
    for f, row in rule_rows:
        if f == FIELD:
            continue
        if m := _MARKER.match(row):
            marker = m.group(1)
            continue
        if f == "Citations":
            cites = wac_cites(row)
            cite = cites[0] if cites else None
            if cite and marker in ("NEW SECTION", "NEW CHAPTER", "AMENDATORY SECTION"):
                found.setdefault(
                    (cite, "amends" if marker == "AMENDATORY SECTION" else "adds"), None
                )
        elif f == "CaptionsTitles" and cite:
            for key in list(found):
                if key[0] == cite and found[key] is None:
                    found[key] = row
        elif marker == "REPEALER" and f is None:
            head, _, caption = row.partition(" | ")
            for c in wac_cites(head):
                found.setdefault((c, "repeals"), caption.strip() or None)
    for p in affected:
        for part in re.split(r";", p):
            low = part.lower()
            action = (
                "repeals"
                if "repeal" in low
                else "amends"
                if "amend" in low
                else "adds"
                if "new" in low
                else None
            )
            if action is None:
                continue
            for c in wac_cites(part):
                if not any(k[0] == c for k in found):
                    found[(c, action)] = None
    if kind == "preproposal" and not found:
        for c in wac_cites(subject):
            found[(c, "mentions")] = None
    return [SectionChange(c, a, cap) for (c, a), cap in found.items()]


# --- bills ----------------------------------------------------------------------------------

_SHORT_BILL = r"(?:[2-9]?E)?(?:[2-9]?S)?(?:HB|SB|HJM|SJM|HJR|SJR|HCR|SCR)"
_LONG_BILL = (
    r"(?:(?:Engrossed|Reengrossed|Second|Third|Substitute)\s+)*(?:House|Senate)\s+"
    r"(?:Bill|Joint Memorial|Joint Resolution|Concurrent Resolution)"
)
_BILL = re.compile(
    rf"\b(?:(?P<short>{_SHORT_BILL})\s*(?P<n1>\d{{4}})|(?P<long>{_LONG_BILL})\s+(?:No\.\s*)?(?:\({_SHORT_BILL}\)\s*)?(?P<n2>\d{{4}}))\b"
)
# 'chapter 18, Laws of 2026', but not a special session's 'Laws of 2025, 1st sp. sess.'.
_LAW = re.compile(
    r"\bchapter\s+(\d{1,4}),\s+Laws\s+of\s+(\d{4})(?!,?\s*(?:\d+(?:st|nd|rd|th)|first|second|third)\s+sp)",
    re.I,
)
_SESSION_YEAR = re.compile(r"\b(\d{4})\s+(?:regular\s+)?(?:legislative\s+)?session\b", re.I)
_LONG_TYPE = {
    ("house", "bill"): "HB",
    ("senate", "bill"): "SB",
    ("house", "joint memorial"): "HJM",
    ("senate", "joint memorial"): "SJM",
    ("house", "joint resolution"): "HJR",
    ("senate", "joint resolution"): "SJR",
    ("house", "concurrent resolution"): "HCR",
    ("senate", "concurrent resolution"): "SCR",
}
_NEAR = 40  # characters between a bill number and its session law for the two to be one cite


def _bill_id(m: re.Match[str]) -> str:
    if m.group("short"):
        return f"{m.group('short')} {m.group('n1')}"
    words = m.group("long").lower().split()
    chamber = "house" if "house" in words else "senate"
    rest = " ".join(words[words.index(chamber) + 1 :])
    prefix = ""
    if "engrossed" in words or "reengrossed" in words:
        prefix += "E"
    if "substitute" in words:
        prefix += "2S" if "second" in words else "3S" if "third" in words else "S"
    return f"{prefix}{_LONG_TYPE[(chamber, rest)]} {m.group('n2')}"


def _bill_identity(bill: str | None) -> tuple[str, int] | None:
    """A bill's identity without its version label (rule 6), or None."""
    if bill is None:
        return None
    try:
        parsed = parse_wa_bill_id(bill)
    except ValueError:
        return None
    return (parsed.bill_type, parsed.base_number)


def bill_mentions(text: str) -> list[BillMention]:
    """Each bill and session law the text names, a bill and a session law within a few words of
    each other read as one ('SHB 2088 (chapter 18, Laws of 2026)'). Each sentence's own session
    year ('the 2026 legislative session') is kept for a bill named without a session law."""
    Key = tuple[tuple[str, int] | None, int | None, int | None, str | None]
    out: dict[Key, tuple[str, str | None, int | None, int | None, int | None]] = {}
    key: Key
    for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z])|\n", text):
        bills = list(_BILL.finditer(sentence))
        laws = list(_LAW.finditer(sentence))
        session_years = {int(y) for y in _SESSION_YEAR.findall(sentence)}
        used: set[int] = set()
        for b in bills:
            law = next(
                (
                    law
                    for law in laws
                    if id(law) not in used
                    and (0 <= law.start() - b.end() <= _NEAR or 0 <= b.start() - law.end() <= _NEAR)
                ),
                None,
            )
            bill = _bill_id(b)
            if law is not None:
                used.add(id(law))
                lo, hi = min(b.start(), law.start()), max(b.end(), law.end())
                cited = sentence[lo:hi].strip(" ,(")
                if cited.count("(") > cited.count(")"):
                    cited += ")"
                chapter, law_year = int(law.group(1)), int(law.group(2))
                key = (_bill_identity(bill), chapter, law_year, wa_biennium(law_year))
                out.setdefault(key, (cited, bill, chapter, law_year, law_year))
            else:
                year = next(iter(session_years)) if len(session_years) == 1 else None
                cited = b.group(0)
                key = (
                    _bill_identity(bill),
                    None,
                    None,
                    wa_biennium(year) if year is not None else None,
                )
                out.setdefault(key, (cited, bill, None, None, year))
        for law in laws:
            if id(law) in used:
                continue
            chapter, law_year = int(law.group(1)), int(law.group(2))
            key = (None, chapter, law_year, wa_biennium(law_year))
            out.setdefault(key, (law.group(0), None, chapter, law_year, law_year))
    with_law: dict[tuple[str, int], set[str]] = {}
    for identity, law_chapter, _, biennium in out:
        if identity is not None and law_chapter is not None and biennium is not None:
            with_law.setdefault(identity, set()).add(biennium)
    return [
        BillMention(cited, bill, chapter, law_year, year)
        for (identity, chapter, _, biennium), (cited, bill, chapter, law_year, year) in out.items()
        if not (
            chapter is None
            and identity in with_law
            and (biennium is None or biennium in with_law[identity])
        )
    ]
