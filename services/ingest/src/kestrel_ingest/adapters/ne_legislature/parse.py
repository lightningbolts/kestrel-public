"""Nebraska Legislature pages (nebraskalegislature.gov, K-148, decision 0261).

The Clerk publishes no feed or API, so the adapter reads the same HTML and CSV pages a person
does, at the site's `Crawl-delay: 3`:

* Three lists per legislative day, each a CSV print of a calendar page:
  - the floor agenda, `/calendar/agenda.php?day=YYYY-MM-DD&print=csv`: every bill on the day's
    agenda;
  - the journal summary, `/calendar/summary.php?day=...&print=csv`: every action the journal
    recorded that day;
  - introduced legislation, `/calendar/legislation.php?day=...&print=csv`.
  Each row names the document ('LB737', 'LB1237A', 'LR5CA') and its `Document ID`, the key of
  its bill page. `search_by_date.php`, which would list a day's changes, is disallowed.
* A bill page, `/bills/view_bill.php?DocumentID=63128`: title, introducer, date of
  introduction, the text copies, and the history newest first. Each history row has the
  journal date, the description, the journal page, and a link to its recorded vote.
* A recorded vote, `/bills/view_votes.php?KeyID=14001`: the stage, the date, the motion, the
  totals, and the senators by position.

Identity follows the Open States reader (decision 0144): the A and CA suffixes join the bill
type (`LBA` 1237, `LRCA` 5), so LB 1237 and LB 1237A stay two bills, and the display keeps
the source form ('LB 1237A'). The numbering session is the legislature, '109' for 2025-2026,
as Open States names it. Nebraska has one house, `ne-legislature`; every history row is that
house's record, so every action carries its chamber, a governor's action too (as Open States
stores them, so the action hashes match).

The site's HTML is not a documented interface. Each parser checks the page's shape and raises
`ShapeChanged` instead of guessing (decision 0149, section 1, rule 9).
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from kestrel_ingest.adapters.ne_legislature.fiscal import fiscal_links
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ne-legislature"
NE = JURISDICTIONS["ne"].id
TZ = JURISDICTIONS["ne"].timezone  # America/Chicago: Lincoln (rule 7)
CHAMBER = "ne-legislature"
BASE = "https://nebraskalegislature.gov"
ELECTED = 49  # senators; a vote's threshold counts the whole body


class ShapeChanged(ValueError):
    """A page no longer has the shape the parser was written for."""


# --- URLs ------------------------------------------------------------------------------------


def agenda_url(day: date) -> str:
    return f"{BASE}/calendar/agenda.php?day={day.isoformat()}&print=csv"


def summary_url(day: date) -> str:
    return f"{BASE}/calendar/summary.php?day={day.isoformat()}&print=csv"


def introduced_url(day: date) -> str:
    return f"{BASE}/calendar/legislation.php?day={day.isoformat()}&print=csv"


def bill_url(document_id: int) -> str:
    return f"{BASE}/bills/view_bill.php?DocumentID={document_id}"


def vote_url(key: int) -> str:
    return f"{BASE}/bills/view_votes.php?KeyID={key}"


# --- the calendar ----------------------------------------------------------------------------


def legislature_of(day: date) -> int:
    """The legislature that numbers the bills of `day`'s year: the 109th sits in 2025 and 2026,
    the 110th in 2027 and 2028."""
    start = day.year if day.year % 2 else day.year - 1
    return (start - 1807) // 2


def first_year(legislature: int) -> int:
    return 1807 + 2 * legislature


def convening_day(year: int) -> date:
    """The first Wednesday after the first Monday in January, when a regular session convenes
    (Nebraska Constitution, article III, section 10)."""
    first_monday = date(year, 1, 1) + timedelta(days=(7 - date(year, 1, 1).weekday()) % 7)
    return first_monday + timedelta(days=2)


def legislature_name(legislature: int) -> str:
    start = first_year(legislature)
    return f"{legislature}th Legislature ({start}-{start + 1})"


# --- documents -------------------------------------------------------------------------------

_DOCUMENT = re.compile(r"^(?P<type>LB|LR)(?P<num>[1-9]\d*)(?P<suffix>A|CA)?$")


@dataclass(frozen=True)
class Document:
    name: str  # as the Clerk writes it: 'LB1237A'
    bill_type: str  # 'LBA'
    number: int  # 1237
    identifier: str  # display form, as Open States stores it: 'LB 1237A'


def document(raw: str) -> Document:
    name = re.sub(r"[\s*]", "", raw).upper()
    m = _DOCUMENT.match(name)
    if not m:
        raise ValueError(f"not a Nebraska document: {raw!r}")
    suffix = m["suffix"] or ""
    number = int(m["num"])
    return Document(name, m["type"] + suffix, number, f"{m['type']} {number}{suffix}")


@dataclass(frozen=True)
class ListRow:
    document: str  # 'LB737'
    document_id: int


def _calendar_rows(body: bytes) -> tuple[list[str], list[list[str]]]:
    """The header and rows of a calendar CSV print; ([], []) for an empty list."""
    text = body.decode("utf-8-sig", errors="replace")
    if not text.strip():
        return [], []
    if text.lstrip().startswith("<"):
        # A day with no agenda: the CSV print falls back to the agenda page itself. Only an
        # agenda page that names no bill means an empty list; anything else is a new shape.
        if re.search(r"<title>[^<]*Agenda for ", text) and "view_bill.php?DocumentID=" not in text:
            return [], []
        raise ShapeChanged("calendar CSV answered with an HTML page")
    rows = [r for r in csv.reader(io.StringIO(text), skipinitialspace=True) if any(r)]
    header = [h.strip() for h in rows[0]]
    if "Document ID" not in header or "Document" not in header:
        raise ShapeChanged(f"calendar CSV header {header!r}")
    return header, rows[1:]


def parse_list(body: bytes) -> list[ListRow]:
    """The documents a calendar CSV names, once each, in the order first named. A row with no
    document (a confirmation report on the agenda) is skipped."""
    header, rows = _calendar_rows(body)
    if not header:
        return []
    name_at, id_at = header.index("Document"), header.index("Document ID")
    seen: dict[str, ListRow] = {}
    for row in rows:
        if len(row) <= max(name_at, id_at):
            continue
        name, doc_id = row[name_at].strip(), row[id_at].strip().strip('"')
        if not name or not doc_id:
            continue
        doc = document(name)
        if not doc_id.isdigit():
            raise ShapeChanged(f"document id {doc_id!r} for {name}")
        seen.setdefault(doc.name, ListRow(doc.name, int(doc_id)))
    return list(seen.values())


def parse_summary(body: bytes) -> dict[str, tuple[str, ...]]:
    """Per document, the actions a journal summary CSV records, in order, each as the bill
    page's history writes it (spaces collapsed). The summary of a day is the history rows of
    that journal day, so it tells which bills changed without reading their pages (K-281)."""
    header, rows = _calendar_rows(body)
    if not header:
        return {}
    if "Description" not in header:
        raise ShapeChanged(f"journal summary header {header!r}")
    name_at, text_at = header.index("Document"), header.index("Description")
    id_at = header.index("Document ID")
    out: dict[str, list[str]] = {}
    for row in rows:
        # A row with no Document ID (the day's confirmations) is not a bill's action.
        if len(row) <= max(name_at, text_at, id_at) or not row[id_at].strip().strip('"'):
            continue
        text = " ".join(row[text_at].split())
        if text:
            out.setdefault(document(row[name_at]).name, []).append(text)
    return {name: tuple(texts) for name, texts in out.items()}


# --- bill pages ------------------------------------------------------------------------------


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _date(text: str, fmt: str) -> date:
    return datetime.strptime(" ".join(text.split()), fmt).date()


_TITLE = re.compile(r"<h2>\s*((?:LB|LR)\d+(?:A|CA)?)\s+-\s+(.*?)</h2>", re.S)
_INTRODUCER = re.compile(r"<li>\s*Introduced By:(.*?)</li>", re.S)
_INTRODUCED_ON = re.compile(r"<li>\s*Date of Introduction:\s*<a[^>]*>([^<]+)</a>", re.S)
_HISTORY = re.compile(r'<table class="table history[^"]*">(.*?)</table>', re.S)
_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_VOTE_LINK = re.compile(r"view_votes\.php\?KeyID=(\d+)")
_TEXT_COPY = re.compile(r"<a href='\.\./FloorDocs/(\d+)/PDF/(\w+)/([\w.-]+\.pdf)'>([^<]+)</a>")
# Text copies of the bill itself; the other FloorDocs links (committee statement, fiscal note,
# statement of intent) are about the bill, not versions of it.
VERSION_FOLDERS = ("Intro", "Engrossed", "Final", "Slip")


@dataclass(frozen=True)
class HistoryRow:
    acted_on: date
    description: str
    vote_key: int | None


@dataclass(frozen=True)
class BillPage:
    document: Document
    title: str
    introducers: tuple[str, ...]
    introduced_on: date | None
    versions: tuple[VersionSnap, ...]
    history: tuple[HistoryRow, ...]  # oldest first

    @property
    def vote_keys(self) -> list[int]:
        """Every recorded vote the history links, oldest first, once each."""
        return list(dict.fromkeys(r.vote_key for r in self.history if r.vote_key is not None))


def parse_bill_page(body: bytes) -> BillPage:
    page = body.decode("utf-8", errors="replace")
    title = _TITLE.search(page)
    history = _HISTORY.search(page)
    if title is None or history is None:
        raise ShapeChanged("bill page without its title or history table")
    doc = document(title[1])
    rows: list[HistoryRow] = []
    for tr in _ROW.findall(history[1]):
        cells = _CELL.findall(tr)
        if not cells:
            continue  # the header row
        if len(cells) < 3:
            raise ShapeChanged(f"{doc.name}: history row with {len(cells)} cells")
        vote = _VOTE_LINK.search(cells[3]) if len(cells) > 3 else None
        rows.append(
            HistoryRow(
                _date(_text(cells[0]), "%b %d, %Y"),
                _text(cells[1]),
                int(vote[1]) if vote else None,
            )
        )
    rows.reverse()  # the page lists the newest first
    introducer = _INTRODUCER.search(page)
    names: tuple[str, ...] = ()
    if introducer is not None:
        anchors = re.findall(r"<a[^>]*>(.*?)</a>", introducer[1], re.S)
        names = tuple(n for n in (_text(a) for a in anchors or [introducer[1]]) if n)
    introduced = _INTRODUCED_ON.search(page)
    versions: dict[str, VersionSnap] = {}
    for leg, folder, file, label in _TEXT_COPY.findall(page):
        if folder not in VERSION_FOLDERS:
            continue
        key = f"{leg}/{folder}/{file}"
        versions.setdefault(
            key,
            VersionSnap(
                source_version_key=key,
                version_label=_text(label),
                url=f"{BASE}/FloorDocs/{leg}/PDF/{folder}/{file}",
                media_type="application/pdf",
            ),
        )
    return BillPage(
        doc,
        _text(title[2]),
        names,
        _date(introduced[1], "%B %d, %Y") if introduced else None,
        tuple(versions.values()),
        tuple(rows),
    )


_NONCE = re.compile(rb'\snonce="[0-9a-f]+"')


def page_fingerprint(body: bytes) -> str:
    """The first 16 hex characters of the SHA-256 of a bill page with its per-response CSP
    nonces taken out. Two reads of an unchanged page differ only in the nonce (checked on the
    site on 2026-11-29), so equal fingerprints mean an unchanged page (K-281)."""
    return hashlib.sha256(_NONCE.sub(b"", body)).hexdigest()[:16]


def covers(page: BillPage, day: date, descriptions: Iterable[str]) -> bool:
    """Whether the page's history of journal day `day` holds every action a summary lists."""
    held = {r.description.lower() for r in page.history if r.acted_on == day}
    return all(d.lower() in held for d in descriptions)


# --- actions ---------------------------------------------------------------------------------

# A member's amendment ('AM2986', 'FA366') or motion ('MO584') and what happened to it.
_AMENDMENT = re.compile(r"\b(?P<kind>AM|FA|MO)\d+\b.*?\b(?P<verb>[a-z]+)$", re.I)
_REFERRED = re.compile(r"^Referred to (?:the )?(?P<committee>.+?)(?: Committee)?$", re.I)

# (pattern on the description, classes, actor). The first match wins; order matters.
_RULES: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...], str], ...] = (
    (re.compile(r"^Date of introduction$", re.I), ("introduction",), "chamber"),
    (re.compile(r"^Referred to ", re.I), ("referral-committee",), "chamber"),
    (re.compile(r"^Placed on General File\b", re.I), ("committee-passage",), "committee"),
    (re.compile(r"^Indefinitely postponed\b", re.I), ("failure",), "chamber"),
    (re.compile(r"^Advanced to Enrollment and Review Initial\b", re.I), ("reading-2",), "chamber"),
    (
        re.compile(r"^Passed on Final Reading\b|^Passed notwithstanding", re.I),
        ("passage",),
        "chamber",
    ),
    (re.compile(r"^Failed on Final Reading\b", re.I), ("failure",), "chamber"),
    (re.compile(r"^Adopted$", re.I), ("passage",), "chamber"),
    (re.compile(r"^Presented to Governor\b", re.I), ("executive-receipt",), "executive"),
    (re.compile(r"^Approved by Governor\b", re.I), ("executive-signature",), "executive"),
    (re.compile(r"^Line[- ]item veto", re.I), ("executive-veto-line-item",), "executive"),
    (
        re.compile(r"\bVetoed by Governor\b|^Returned by Governor", re.I),
        ("executive-veto",),
        "executive",
    ),
    (re.compile(r"^Becomes? law without Governor", re.I), ("became-law",), "executive"),
    (
        re.compile(r"notwithstanding the objections of the Governor", re.I),
        ("veto-override-passage",),
        "chamber",
    ),
    (re.compile(r"^Withdrawn\b", re.I), ("withdrawal",), "chamber"),
)
_OVERRIDE_FAILED = re.compile(r"^Failed to become law notwithstanding", re.I)
_AMENDMENT_CLASSES: dict[str, tuple[ActionClass, ...]] = {
    "filed": ("amendment-introduction",),
    "adopted": ("amendment-passage",),
    "withdrawn": ("amendment-withdrawal",),
    "failed": ("amendment-failure",),
    "lost": ("amendment-failure",),
}


def classify(description: str) -> tuple[tuple[ActionClass, ...], str, str | None]:
    """(classes, actor, committee) for one history description. Unknown text gets no class: the
    stage machine moves only on what it can name."""
    amendment = _AMENDMENT.search(description)
    if amendment and amendment["kind"].upper() in ("AM", "FA"):
        return _AMENDMENT_CLASSES.get(amendment["verb"].lower(), ()), "chamber", None
    if amendment:
        return (), "chamber", None  # a motion: its result is in the next rows
    if _OVERRIDE_FAILED.match(description):
        return ("veto-override-failure",), "chamber", None
    for pattern, classes, actor in _RULES:
        if pattern.search(description):
            committee = None
            if "referral-committee" in classes:
                m = _REFERRED.match(description)
                committee = m["committee"] if m else None
            return classes, actor, committee
    return (), "chamber", None


def actions_of(page: BillPage) -> tuple[ActionSnap, ...]:
    out = []
    for row in page.history:
        classes, actor, committee = classify(row.description)
        out.append(
            ActionSnap(
                acted_on=row.acted_on,
                chamber_id=CHAMBER,
                actor=actor,  # type: ignore[arg-type]
                description=row.description,
                classification=classes,
                committee_ref=committee,
            )
        )
    return tuple(out)


# --- recorded votes --------------------------------------------------------------------------

_POSITIONS: dict[str, CastPosition] = {
    "yes": "aye",
    "no": "nay",
    "present not voting": "present",
    "absent not voting": "absent",
    "excused not voting": "excused",
}
_FIELD = r"<b>{}:</b>\s*</span>\s*<span[^>]*>(.*?)</span>"
_TOTAL = re.compile(
    r"<b>(Yes|No|Present Not Voting|Absent Not Voting|Excused Not Voting):</b>\s*(\d+)"
)
# One position's card in the list by vote: its heading ('Yes : 35') and its grid of names.
_GROUP = re.compile(
    r'<div class="card-header[^"]*">\s*([A-Za-z ]+?)\s*:\s*\d+\s*</div>'
    r'(.*?)(?=<div class="card-header|$)',
    re.S,
)
_NAME = re.compile(r'<div class="col[^"]*">\s*(.*?)\s*</div>', re.S)


@dataclass(frozen=True)
class VotePage:
    key: int
    document: str
    stage: str  # 'Final Reading', 'Select File'
    voted_on: date
    motion: str  # 'AM 2986 Rountree', or '' for a vote on the bill itself
    totals: dict[str, int]  # by position
    casts: tuple[CastSnap, ...]


def parse_vote_page(key: int, body: bytes) -> VotePage:
    page = body.decode("utf-8", errors="replace")
    stage = re.search(_FIELD.format("Stage"), page, re.S)
    when = re.search(_FIELD.format("Date of Vote"), page, re.S)
    head = re.search(r'card-header leg-header">\s*((?:LB|LR)\d+(?:A|CA)?)\s', page)
    if stage is None or when is None or head is None:
        raise ShapeChanged(f"vote {key}: no stage, date, or document")
    motion = re.search(_FIELD.format("Motion/Amendment"), page, re.S)
    totals: dict[str, int] = {}
    for label, n in _TOTAL.findall(page):
        totals[_POSITIONS[label.lower()]] = int(n)
    if set(totals) != set(_POSITIONS.values()):
        raise ShapeChanged(f"vote {key}: totals {totals}")
    start, end = page.find('id="by_vote_viewport"'), page.find('id="alpha_viewport"')
    if start < 0 or end < start:
        raise ShapeChanged(f"vote {key}: no list by vote")
    casts: list[CastSnap] = []
    for label, names in _GROUP.findall(page[start:end]):
        position = _POSITIONS.get(" ".join(label.split()).lower())
        if position is None:
            raise ShapeChanged(f"vote {key}: position {label!r}")
        # The grid pads its last row with empty cells.
        found = [_text(n) for n in _NAME.findall(names)]
        casts.extend(CastSnap(name_raw=n, position=position) for n in found if n)
    return VotePage(
        key,
        document(head[1]).name,
        _text(stage[1]),
        _date(_text(when[1]), "%B %d, %Y"),
        _text(motion[1]) if motion else "",
        totals,
        tuple(casts),
    )


_PASS = re.compile(r"\b(?:passed|adopted|advanced|prevailed)\b", re.I)
_FAIL = re.compile(r"\b(?:failed|not adopted|not advanced|lost)\b", re.I)


def vote_result(description: str) -> str | None:
    """'pass' or 'fail' from the history row that links the vote. A failed override ('Failed
    to become law notwithstanding ...') fails; 'Passed on Final Reading' passes."""
    if _FAIL.search(description):
        return "fail"
    if _PASS.search(description):
        return "pass"
    return None


def vote_snap(vote: VotePage, description: str) -> VoteSnap:
    """One recorded vote, with the history row that links it (its result and, for a vote on
    the bill itself, its motion)."""
    motion = vote.motion or description
    text = f"{vote.stage} {motion} {description}".lower()
    emergency = "emergency clause" in text
    if "notwithstanding the objections" in text or "override" in text:
        kind, threshold = "override", "three_fifths_elected"
    elif "cloture" in text:
        kind, threshold = "cloture", "two_thirds_elected"
    elif "reconsider" in text:
        kind, threshold = "reconsider", "majority_elected"
    elif re.match(r"^(?:AM|FA)\s*\d", vote.motion, re.I):
        kind, threshold = "amendment", "majority_elected"
    elif vote.motion:
        kind, threshold = "procedural", "majority_elected"
    elif vote.stage.lower() == "final reading" or re.match(r"^adopted$", description, re.I):
        kind = "passage"
        threshold = "two_thirds_elected" if emergency else "majority_elected"
    else:
        kind, threshold = "other", "majority_elected"  # advancing on General or Select File
    direction = 1 if kind in ("passage", "override", "cloture") or "advanced" in text else None
    return VoteSnap(
        source_key=f"{SOURCE}/vote/{vote.key}",
        day_seq=vote.key,
        chamber_id=CHAMBER,
        voted_on=vote.voted_on,
        motion=f"{vote.stage}: {motion}" if vote.stage else motion,
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        result=vote_result(description),  # type: ignore[arg-type]
        reported_counts=vote.totals,
        casts=vote.casts,
    )


# --- the snapshot ----------------------------------------------------------------------------


def parse_bill(page_body: bytes, votes: dict[int, bytes], legislature: int) -> BillSnapshot:
    """One bill from its page and the bodies of the votes the page links. A vote whose body is
    missing raises: the caller fetches every linked vote first."""
    page = parse_bill_page(page_body)
    doc = page.document
    described = {r.vote_key: r.description for r in page.history if r.vote_key is not None}
    vote_snaps = []
    for key in page.vote_keys:
        if key not in votes:
            raise KeyError(f"{doc.name}: vote {key} not fetched")
        vote = parse_vote_page(key, votes[key])
        if vote.document != doc.name:
            raise ShapeChanged(f"vote {key} is for {vote.document}, not {doc.name}")
        vote_snaps.append(vote_snap(vote, described[key]))
    resolution = doc.bill_type == "LR"
    classification = (
        "constitutional amendment"
        if doc.bill_type == "LRCA"
        else "resolution"
        if resolution
        else "bill"
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{legislature}/{doc.name}",
        jurisdiction_id=NE,
        session_identifier=str(legislature),
        bill_type=doc.bill_type,
        base_number=doc.number,
        identifier=doc.identifier,
        origin_chamber_id=CHAMBER,
        title=page.title,
        classification=(classification,),
        introduced_on=page.introduced_on,
        actions=actions_of(page),
        versions=page.versions,
        sponsors=tuple(
            SponsorSnap(name_raw=name, kind="primary", ordinal=i, chamber_id=CHAMBER)
            for i, name in enumerate(page.introducers, start=1)
        ),
        votes=tuple(vote_snaps),
        # One house: its passage is final passage, passed_both. A resolution is not flagged
        # simple_resolution, as the Open States reader does not, so both compute one stage.
        unicameral=True,
        fiscal_links=fiscal_links(page_body, legislature),
    )
