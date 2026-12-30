"""Illinois General Assembly sources (ilga.gov and ftp.ilga.gov, K-154, decision 0188).

All of them are the Legislative Information System's own, free and keyless. robots.txt allows
every path read here (it disallows only `/account`, `/admin`, `/search` and `/api`) and asks
for `Crawl-delay: 10` on both hosts, which the client honors (`http.crawl_delay`).

* **Status of Bills report**, `www.ilga.gov/documents/reports/static/Status of Bills-<Weekday>
  .pdf`: every measure acted upon that day, one row each with its sponsor, short description,
  last action, the action's date and chamber. LIS rebuilds the five weekday files; the file of a
  weekday holds the latest such day. It is the change list: a row that differs from the one last
  seen names a bill to read. The task named the "Introduced Bills with Last Action" report, but
  that one lists only the bills introduced that day (decision 0188).
* **Bill status page**, `www.ilga.gov/Legislation/BillStatus?GAID=<g>&DocNum=<n>&DocTypeID=<t>
  &SessionID=<s>`: the title, sponsors with member ids, synopsis, and the whole dated action list.
  Without `SessionID` the page renders with no actions, so the ids come from `/Legislation`.
* **BillStatus XML**, `ftp.ilga.gov/Legislation/<ga>/BillStatus/XML/<ga>00<T><nnnn>.xml`, one
  file per measure, synchronized nightly. Its directory listing gives each file's modification
  time, so the nightly full check reads only the files that changed.
* **Text directory listings**, `ftp.ilga.gov/Legislation/<ga>/<T>/`: one file per printed
  version (`10400HB1016.htm`, `...eng.htm`, `...ham001.htm`). They give the version list; the
  versions' URLs are the PDFs Open States links (`ilga.gov/documents/legislation/...`).

The pages are HTML and PDF without a published schema: a page that no longer has the expected
shape raises `ShapeChanged` instead of storing a partial bill (decision 0149, section 1, rule 9).
Dates are Central time (rule 7). Action text is kept as the page prints it, with spaces collapsed,
so Open States' copy of an action (it reads the same page) has the same rule 8 hash.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from urllib.parse import quote

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.pipeline.normalize import clean
from kestrel_ingest.snapshot import ActionClass, ActionSnap, BillSnapshot, SponsorSnap, VersionSnap

SOURCE = "il-ilga"
IL = jurisdiction_id(BY_ABBR["il"])
TZ = "America/Chicago"
WWW = "https://www.ilga.gov"
FTP = "https://ftp.ilga.gov"
PDF_HOST = "https://ilga.gov"  # the host Open States' version links use
CHAMBERS = {"House": "il-lower", "Senate": "il-upper"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")

# Bill types this adapter writes, and how Open States classifies each. Appointment messages
# (AM), executive orders (EO) and joint session resolutions (JSR) are not bills in Kestrel.
TYPES: dict[str, tuple[str, str]] = {
    # type: (origin chamber, Open States classification)
    "HB": ("il-lower", "bill"),
    "SB": ("il-upper", "bill"),
    "HR": ("il-lower", "resolution"),
    "SR": ("il-upper", "resolution"),
    "HJR": ("il-lower", "joint resolution"),
    "SJR": ("il-upper", "joint resolution"),
    "HJRCA": ("il-lower", "constitutional amendment"),
    "SJRCA": ("il-upper", "constitutional amendment"),
}
# The section labels of the Status of Bills report.
SECTIONS = {
    "House Bills": "HB",
    "Senate Bills": "SB",
    "HR": "HR",
    "SR": "SR",
    "HJR": "HJR",
    "SJR": "SJR",
    "HJRCA": "HJRCA",
    "SJRCA": "SJRCA",
    "HJRCA Bills": "HJRCA",
    "SJRCA Bills": "SJRCA",
}
NOT_BILLS = {"AM", "EO", "JSR", "EO Bills", "JSR Bills", "AM Bills"}


class ShapeChanged(ValueError):
    """A page no longer has the shape this parser reads."""


@dataclass(frozen=True, order=True)
class BillRef:
    bill_type: str  # 'HB', 'SJRCA'
    number: int

    @property
    def code(self) -> str:  # 'HB1016'
        return f"{self.bill_type}{self.number}"

    @property
    def identifier(self) -> str:  # Open States' form: 'HB 1016'
        return f"{self.bill_type} {self.number}"


_CODE = re.compile(r"^(?P<t>HJRCA|SJRCA|HJR|SJR|HB|SB|HR|SR)(?P<n>[1-9]\d*)$")


def bill_ref(code: str) -> BillRef:
    m = _CODE.match(code)
    if not m:
        raise ValueError(f"not an Illinois bill code: {code!r}")
    return BillRef(m["t"], int(m["n"]))


# --- sessions ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Assembly:
    """One General Assembly and the ids the site uses for it (104th: GaId 18, SessionId 114)."""

    number: int
    ga_id: int
    session_id: int

    @property
    def identifier(self) -> str:
        """core.sessions.identifier as Open States names it: '104th', '103rd'."""
        n = self.number
        suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return f"{n}{suffix}"


GA_ID_OFFSET = 86  # GaId 18 is the 104th General Assembly
_LEGISLATION_IDS = re.compile(r"GaId=(\d+)&(?:amp;)?SessionId=(\d+)", re.I)


def legislation_url() -> str:
    return f"{WWW}/Legislation"


def assembly(body: bytes) -> Assembly:
    """The current General Assembly from the `/Legislation` page: the GaId and SessionId its
    links name most often (every list link carries them)."""
    counts: dict[tuple[int, int], int] = {}
    for g, s in _LEGISLATION_IDS.findall(decode(body)):
        counts[(int(g), int(s))] = counts.get((int(g), int(s)), 0) + 1
    if not counts:
        raise ShapeChanged("/Legislation names no GaId and SessionId")
    (ga_id, session_id), _ = max(counts.items(), key=lambda kv: kv[1])
    return Assembly(ga_id + GA_ID_OFFSET, ga_id, session_id)


# --- URLs ----------------------------------------------------------------------------------------


def report_url(weekday: str) -> str:
    return f"{WWW}/documents/reports/static/" + quote(f"Status of Bills-{weekday}.pdf")


def status_url(ga: Assembly, bill: BillRef) -> str:
    return (
        f"{WWW}/Legislation/BillStatus?GAID={ga.ga_id}&DocNum={bill.number}"
        f"&DocTypeID={bill.bill_type}&SessionID={ga.session_id}"
    )


def xml_dir_url(ga: Assembly) -> str:
    return f"{FTP}/Legislation/{ga.number}/BillStatus/XML/"


def xml_name(ga: Assembly, bill: BillRef) -> str:
    return f"{ga.number}00{bill.bill_type}{bill.number:04d}.xml"


def text_dir_url(ga: Assembly, bill_type: str) -> str:
    return f"{FTP}/Legislation/{ga.number}/{bill_type}/"


def version_name(ga: Assembly, bill: BillRef, suffix: str) -> str:
    """The document's own name ('10400HB1016ham001'): the version's key. It is not Open States'
    '<note>|' key, which the bill's Open States rows already hold (one key per bill)."""
    return f"{ga.number}00{bill.bill_type}{bill.number:04d}{suffix}"


def version_url(ga: Assembly, bill: BillRef, suffix: str) -> str:
    stem = version_name(ga, bill, suffix)
    return f"{PDF_HOST}/documents/legislation/{ga.number}/{bill.bill_type}/PDF/{stem}.pdf"


def decode(body: bytes) -> str:
    return body.decode("utf-8", "replace").lstrip("﻿")


def _text(fragment: str) -> str:
    """A fragment's text as a browser (and Open States' `text_content()`) reads it: tags
    dropped without a space, so "<a>Committee</a>; 009" stays "Committee; 009"."""
    return clean(html.unescape(re.sub(r"<[^>]+>", "", fragment)))


def _day(text: str) -> date:
    return datetime.strptime(text.strip(), "%m/%d/%Y").date()


# --- the Status of Bills report ------------------------------------------------------------------


@dataclass(frozen=True)
class ReportRow:
    bill: BillRef
    sponsor: str
    description: str
    action: str
    acted_on: date
    chamber_id: str

    def digest(self) -> str:
        """What a change in the row means: a new last action (its day, chamber, or text)."""
        raw = json.dumps([self.acted_on.isoformat(), self.chamber_id, self.action.lower()])
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Report:
    day: date | None  # 'Acted Upon November 23, 2026'
    generated: datetime | None  # the footer's build time, Central, naive
    rows: tuple[ReportRow, ...]
    skipped: int = 0  # rows of measures that are not bills (appointments)


_NUMBER = re.compile(r"^(?P<n>\d{5})(?P<s>[a-z]?)$")
_AM_NUMBER = re.compile(r"^\d{7}$")
_ROW_DATE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_ACTED = re.compile(r"Acted Upon (\w+ \d{1,2}, \d{4})")
_BUILT = re.compile(r"^(\d{2}/\d{2}/\d{4})$")
_BUILT_TIME = re.compile(r"^(\d{1,2}:\d{2}:\d{2} [AP]M)$")


@dataclass
class _Seg:
    left: float
    bottom: float
    top: float
    text: str


def _segments(page: object) -> list[_Seg]:
    tp = page.get_textpage()  # type: ignore[attr-defined]
    out = []
    for i in range(tp.count_rects()):
        left, bottom, right, top = tp.get_rect(i)
        text = clean(tp.get_text_bounded(left, bottom, right, top).replace("\x02", "-"))
        if text:
            out.append(_Seg(left, bottom, top, text))
    return out


@dataclass
class _Columns:
    top: float  # the header line's top
    sponsor: float
    description: float
    date: float
    action: float
    section: str | None


def report(body: bytes) -> Report:
    """Every bill row of a Status of Bills PDF. Rows are found by position: each starts at a
    bill number in the left column, and the text segments between it and the next number fall
    into the header's columns. Text order alone is not enough: a wrapped description or action
    puts its lines out of order."""
    import pypdfium2 as pdfium  # loaded only by the IL runner

    try:
        doc = pdfium.PdfDocument(body)
    except pdfium.PdfiumError as e:
        raise ShapeChanged(f"not a PDF: {e}") from e
    rows: list[ReportRow] = []
    skipped = 0
    day: date | None = None
    built_day: str | None = None
    built_time: str | None = None
    section: str | None = None
    saw_header = False
    last_columns: _Columns | None = None  # a page that continues the previous one's table
    for index in range(len(doc)):
        segs = _segments(doc[index])
        for s in segs:
            m = _ACTED.search(s.text)
            if m and day is None:
                day = datetime.strptime(m[1], "%B %d, %Y").date()
            if built_day is None and _BUILT.match(s.text) and s.left < 100:
                built_day = s.text
            if built_time is None and _BUILT_TIME.match(s.text):
                built_time = s.text
        headers = sorted(
            (s for s in segs if s.text.startswith("Sponsor") and s.left < 120),
            key=lambda s: -s.top,
        )
        columns: list[_Columns] = []
        for h in headers:
            line = [s for s in segs if abs(s.top - h.top) <= 12 or abs(s.bottom - h.bottom) <= 3]

            def at(prefix: str, line: list[_Seg] = line) -> float:
                found = [s.left for s in line if s.text.startswith(prefix)]
                if not found:
                    raise ShapeChanged(f"report header without {prefix!r}")
                return min(found)

            label = " ".join(
                s.text
                for s in sorted(line, key=lambda s: -s.top)
                if s.left < h.left - 5 and not _NUMBER.match(s.text)
            )
            label = clean(label.replace("Status of Bills", ""))
            columns.append(
                _Columns(
                    h.top,
                    h.left - 6,
                    at("Description") - 6,
                    at("Last Act. Date") - 3,
                    at("Last Action") - 2,
                    label or None,
                )
            )
        if not columns and not saw_header:
            continue
        saw_header = saw_header or bool(columns)
        numbers = sorted(
            (
                s
                for s in segs
                if s.left < 60 and (_NUMBER.match(s.text) or _AM_NUMBER.match(s.text))
            ),
            key=lambda s: -s.top,
        )
        marks = sorted([*(n.top for n in numbers), *(c.top + 12 for c in columns)], reverse=True)
        for n in numbers:
            above = [c for c in columns if c.top > n.top]
            if above:
                col = min(above, key=lambda c: c.top)
                if col.section:
                    section = col.section
            elif columns:
                raise ShapeChanged("a report row above its header")
            elif last_columns is None:
                raise ShapeChanged("a report row before any header")
            else:
                col = last_columns
            below = [m for m in marks if m < n.top - 1]
            floor = max(below) if below else -1.0
            cells = [
                s
                for s in segs
                if s is not n and floor + 3 < s.top <= n.top + 3 and s.left >= col.sponsor
            ]
            if section in NOT_BILLS or _AM_NUMBER.match(n.text):
                skipped += 1
                continue
            bill_type = SECTIONS.get(section or "")
            if bill_type is None:
                raise ShapeChanged(f"unknown report section {section!r}")
            rows.append(_row(bill_type, n, cells, col))
        if columns:
            last_columns = columns[-1]
    generated = None
    if built_day and built_time:
        generated = datetime.strptime(f"{built_day} {built_time}", "%m/%d/%Y %I:%M:%S %p")
    if not saw_header:
        if day is None:
            raise ShapeChanged("not a Status of Bills report")
        return Report(day, generated, (), skipped)  # a day with no actions
    return Report(day, generated, tuple(rows), skipped)


def _row(bill_type: str, number: _Seg, cells: list[_Seg], col: _Columns) -> ReportRow:
    def joined(lo: float, hi: float) -> str:
        part = sorted((s for s in cells if lo <= s.left < hi), key=lambda s: (-s.top, s.left))
        return clean(" ".join(s.text for s in part))

    when = [s for s in cells if col.date <= s.left < col.action and _ROW_DATE.match(s.text)]
    chamber = [s for s in cells if col.date <= s.left < col.action and s.text in ("H", "S")]
    if len(when) != 1 or len(chamber) != 1:
        raise ShapeChanged(f"report row {bill_type} {number.text} without one date and chamber")
    m = _NUMBER.match(number.text)
    assert m is not None
    return ReportRow(
        bill=BillRef(bill_type, int(m["n"])),
        sponsor=joined(col.sponsor, col.description),
        description=joined(col.description, col.date),
        action=joined(col.action, 10_000.0),
        acted_on=_day(when[0].text),
        chamber_id="il-lower" if chamber[0].text == "H" else "il-upper",
    )


# --- the bill status page ------------------------------------------------------------------------


@dataclass(frozen=True)
class PageAction:
    acted_on: date
    chamber_id: str
    description: str


@dataclass(frozen=True)
class PageSponsor:
    name: str
    member_id: str
    chamber_id: str
    chief: bool  # the first sponsor named in its chamber


@dataclass(frozen=True)
class Page:
    title: str
    synopsis: str | None
    sponsors: tuple[PageSponsor, ...]
    actions: tuple[PageAction, ...]
    # The headings of the notes the page prints in full ('Fiscal Note, House Floor Amendment No.
    # 4 (Illinois Commerce Commission)'), every kind, in page order (K-478, `fiscal`).
    notes: tuple[str, ...] = ()


_TITLE = re.compile(r'<h2 class="h5 fw-bold">(.*?)</h2>', re.S)
_SPONSOR_DIV = re.compile(r'<div id="sponsorDiv">(.*?)</div>', re.S)
_SPONSOR_HEAD = re.compile(r"<span[^>]*>\s*(House|Senate) Sponsors\s*</span>")
_SPONSOR_LINK = re.compile(
    r'<a[^>]*href="/(House|Senate)/Members/Details/(\d+)"[^>]*>(.*?)</a>', re.S
)
_SYNOPSIS = re.compile(
    r"<h2[^>]*>\s*Synopsis As [^<]*</h2>\s*<div[^>]*>\s*<span[^>]*>(.*?)</span>", re.S
)
_ACTIONS = re.compile(r"<h2[^>]*>\s*Actions\s*</h2>(.*?)</table>", re.S)
_NOTE_HEAD = re.compile(r'<span class="fw-bold">([^<]*\bNote\b[^<]*)</span>\s*<br\s*/?>')
_ACTION_ROW = re.compile(
    r'<td class="content" width="13%"[^>]*>(.*?)</td>\s*'
    r'<td class="content" width="12%"[^>]*>(.*?)</td>\s*'
    r'<td class="content" width="75%"[^>]*>(.*?)</td>',
    re.S,
)


def status_page(body: bytes) -> Page:
    text = decode(body)
    title = _TITLE.search(text)
    table = _ACTIONS.search(text)
    if title is None or table is None:
        raise ShapeChanged("bill status page without its title or Actions table")
    actions = []
    for raw_day, raw_chamber, raw_action in _ACTION_ROW.findall(table[1]):
        chamber = _text(raw_chamber)
        if chamber not in CHAMBERS:
            raise ShapeChanged(f"bill status action in chamber {chamber!r}")
        actions.append(PageAction(_day(_text(raw_day)), CHAMBERS[chamber], _text(raw_action)))
    if not actions:
        raise ShapeChanged("bill status page with no actions (a missing SessionID?)")
    sponsors: list[PageSponsor] = []
    div = _SPONSOR_DIV.search(text)
    if div is not None:
        heads = list(_SPONSOR_HEAD.finditer(div[1]))
        for i, head in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(div[1])
            chamber_id = CHAMBERS[head[1]]
            for j, link in enumerate(_SPONSOR_LINK.finditer(div[1], head.end(), end)):
                sponsors.append(PageSponsor(_text(link[3]), link[2], chamber_id, j == 0))
    synopsis = _SYNOPSIS.search(text)
    return Page(
        title=_text(title[1]),
        synopsis=(_text(synopsis[1]) or None) if synopsis else None,
        sponsors=tuple(sponsors),
        actions=tuple(actions),
        notes=tuple(_text(n) for n in _NOTE_HEAD.findall(text)),
    )


# --- the BillStatus XML and the FTP listings -----------------------------------------------------


def bill_xml_actions(body: bytes) -> tuple[PageAction, ...]:
    """The dated actions of one BillStatus XML file, for the nightly full check."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ShapeChanged(f"BillStatus XML does not parse: {e}") from e
    actions = root.find("actions")
    if actions is None:
        raise ShapeChanged("BillStatus XML without <actions>")
    out = []
    children = list(actions)
    for i in range(0, len(children) - 2, 3):
        d, c, a = children[i : i + 3]
        if (d.tag, c.tag, a.tag) != ("statusdate", "chamber", "action"):
            raise ShapeChanged("BillStatus XML actions out of order")
        chamber = clean(c.text or "")
        if chamber not in CHAMBERS:
            raise ShapeChanged(f"BillStatus XML action in chamber {chamber!r}")
        out.append(PageAction(_day(d.text or ""), CHAMBERS[chamber], clean("".join(a.itertext()))))
    return tuple(out)


def actions_digest(actions: tuple[PageAction, ...] | list[PageAction]) -> str:
    """One digest of a bill's dated actions, the same from its page and its XML file."""
    raw = json.dumps(
        [[a.acted_on.isoformat(), a.chamber_id, a.description.lower()] for a in actions]
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


_LISTING_ROW = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2} [AP]M)\s+(?:\d+|&lt;dir&gt;)\s+"
    r'<A HREF="[^"]*">([^<]+)</A>',
    re.I,
)


def listing(body: bytes) -> dict[str, str]:
    """An IIS directory listing: file name -> its modification time as listed (Central)."""
    text = decode(body)
    if "[To Parent Directory]" not in text:
        raise ShapeChanged("not an ftp.ilga.gov directory listing")
    return {name: f"{d} {t}" for d, t, name in _LISTING_ROW.findall(text)}


def xml_bill(ga: Assembly, name: str) -> BillRef | None:
    """The bill a BillStatus XML file is for, or None for a measure that is not a bill."""
    m = re.match(rf"^{ga.number}00([A-Z]+)(\d{{4}})\.xml$", name)
    if not m or m[1] not in TYPES:
        return None
    return BillRef(m[1], int(m[2]))


_VERSION_FILE = re.compile(r"^(\d+)00([A-Z]+)(\d{4})(\w*)\.htm$")
_SUFFIX = re.compile(r"^(?:|eng|enr|[hs]am\d{3})$")


def text_versions(ga: Assembly, bill_type: str, names: list[str]) -> dict[int, list[str]]:
    """A text directory listing's version files per bill number: the suffixes ('', 'eng',
    'ham001'), in the order `version_snaps` gives them. Other files (a public act's text)
    are left out."""
    out: dict[int, list[str]] = {}
    for name in names:
        m = _VERSION_FILE.match(name)
        if not m or int(m[1]) != ga.number or m[2] != bill_type or not _SUFFIX.match(m[4]):
            continue
        out.setdefault(int(m[3]), []).append(m[4])
    return {n: sorted(set(s), key=_suffix_order) for n, s in out.items()}


def _suffix_order(suffix: str) -> tuple[int, str]:
    return ({"": 0, "eng": 2, "enr": 3}.get(suffix, 1), suffix)


def version_label(suffix: str) -> str:
    """Open States' note for a version file: 'Introduced', 'House Amendment 001'."""
    if suffix == "":
        return "Introduced"
    if suffix == "eng":
        return "Engrossed"
    if suffix == "enr":
        return "Enrolled"
    chamber = "House" if suffix.startswith("h") else "Senate"
    return f"{chamber} Amendment {suffix[3:]}"


# --- classification ------------------------------------------------------------------------------

# Each pattern is searched in the description (lower case). The first match wins. An amendment's
# own steps come first: "House Committee Amendment No. 1 Referred to Rules Committee" refers the
# amendment, not the bill.
_CLASSES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (
        r"^(house|senate) (committee|floor) amendment no\. \d+ (filed|referred)",
        ("amendment-introduction",),
    ),
    (r"^(house|senate) (committee|floor) amendment no\. \d+ adopted", ("amendment-passage",)),
    (r"^(house|senate) (committee|floor) amendment no\. \d+ (tabled|lost)", ("amendment-failure",)),
    (r"^(house|senate) (committee|floor) amendment no\. \d+ withdrawn", ("amendment-withdrawal",)),
    (r"^(house|senate) (committee|floor) amendment no\. ", ()),
    (r"^(prefiled|filed) with (the )?(clerk|secretary)", ("filing",)),
    (r"^first reading", ("introduction", "reading-1")),
    (r"^arrived? in (the )?(house|senate)", ("receipt",)),
    (r"^(rule [\d\-()a-z]+ / )?(re-)?referred to\b", ("referral-committee",)),
    (r"^assigned to\b", ("referral-committee",)),
    (r"^(be adopted|do pass|do adopt)", ("committee-passage", "committee-passage-favorable")),
    (r"^(postponed - |motion do pass - lost)", ("committee-failure",)),
    (r"^second reading", ("reading-2",)),
    (r"^third reading - .*passed", ("reading-3", "passage")),
    (r"^third reading - .*lost", ("reading-3", "failure")),
    (r"^passed both houses", ("passage",)),
    (r"^(resolution adopted|adopted both houses)", ("passage",)),
    (r"^(house|senate) concurs\b", ("concurrence",)),
    (r"^sent to the governor", ("executive-receipt",)),
    (r"^governor approved", ("executive-signature",)),
    (r"^governor (item|reduction|item/reduction) veto", ("executive-veto-line-item",)),
    (r"^governor (total|amendatory) veto", ("executive-veto",)),
    (r"^(total|amendatory) veto stands", ("veto-override-failure",)),
    (r"override (total|amendatory|item) veto - (house|senate) passed", ("veto-override-passage",)),
    (r"^public act \.", ("became-law",)),
)
_COMPILED = tuple((re.compile(p), c) for p, c in _CLASSES)
_EXECUTIVE = {
    "executive-receipt",
    "executive-signature",
    "executive-veto",
    "executive-veto-line-item",
    "became-law",
}
# 'Referred to Rules Committee', 'Rule 19(a) / Re-referred to Rules Committee', 'Assigned to
# Executive Committee'.
_REFERRAL = re.compile(r"(?:referred|assigned) to (?P<c>.+?)(?: committee)?$", re.I)


def classify(description: str) -> tuple[ActionClass, ...]:
    d = description.lower()
    for pattern, classes in _COMPILED:
        if pattern.search(d):
            return classes
    return ()


def action_snap(action: PageAction) -> ActionSnap:
    classes = classify(action.description)
    actor: Literal["chamber", "executive"] = (
        "executive" if set(classes) & _EXECUTIVE - {"executive-receipt"} else "chamber"
    )
    ref = None
    if "referral-committee" in classes:
        m = _REFERRAL.search(action.description)
        ref = m["c"].strip(" .,;") if m else None
    return ActionSnap(
        acted_on=action.acted_on,
        chamber_id=action.chamber_id,
        actor=actor,
        description=action.description,
        classification=classes,
        committee_ref=ref,
    )


# --- the snapshot --------------------------------------------------------------------------------


def source_key(ga: Assembly, bill: BillRef) -> str:
    return f"{ga.identifier}/{bill.code}"


def snapshot(
    ga: Assembly,
    bill: BillRef,
    page: Page,
    suffixes: tuple[str, ...] | list[str],
    *,
    before: date | None = None,
) -> BillSnapshot:
    """One bill from its status page and its version files. `before`, when given, keeps only
    the actions dated before that day: the quiet first write of a bill that Open States holds
    (decision 0188)."""
    from kestrel_ingest.adapters.il_ilga.fiscal import fiscal_links  # it imports this module

    if bill.bill_type not in TYPES:
        raise ValueError(f"not a bill type this adapter writes: {bill.bill_type}")
    origin, classification = TYPES[bill.bill_type]
    kept = [a for a in page.actions if before is None or a.acted_on < before]
    actions = tuple(action_snap(a) for a in kept)
    filed = next((a.acted_on for a in actions if "filing" in a.classification), None)
    sponsors: list[SponsorSnap] = []
    for s in page.sponsors:
        chief = s.chief and s.chamber_id == origin
        sponsors.append(
            SponsorSnap(
                name_raw=s.name,
                kind="primary" if chief else "cosponsor",
                ordinal=len(sponsors) + 1,
                source_member_id=s.member_id,
                chamber_id=s.chamber_id,
            )
        )
    versions = tuple(
        VersionSnap(
            source_version_key=version_name(ga, bill, sfx),
            version_label=version_label(sfx),
            url=version_url(ga, bill, sfx),
            media_type="application/pdf",
        )
        for sfx in suffixes
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=source_key(ga, bill),
        jurisdiction_id=IL,
        session_identifier=ga.identifier,
        bill_type=bill.bill_type,
        base_number=bill.number,
        identifier=bill.identifier,
        origin_chamber_id=origin,
        title=page.title,
        description=page.synopsis,
        classification=(classification,),
        introduced_on=filed or (actions[0].acted_on if actions else None),
        actions=actions,
        versions=versions,
        sponsors=tuple(sponsors),
        simple_resolution=bill.bill_type in ("HR", "SR"),
        fiscal_links=fiscal_links(ga, bill, page.notes),
    )
