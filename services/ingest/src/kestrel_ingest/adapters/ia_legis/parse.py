"""Iowa Legislature pages and journals (legis.iowa.gov, K-131, decision 0162).

* **Session Daily** is the change list. The page loads its table from a fragment,
  `sessiondaily?action=getSessionDailyBills&v.template=legislation/sessionDailyTable&layout=false
  &date=MM/DD/YYYY&ga=<GA>&dailyAction=1,...,9`, of about 30 KB. It lists the bills with an
  action "filed on this date" in nine sections (voted out of either chamber or its committees,
  passed on file, withdrawn, sent to, vetoed or signed by the Governor). Every section's code
  must be passed: with none, the fragment is empty.
* **Bill history**, `billTracking/billHistory?ga=<GA>&billName=HF2801`, is the bill's dated
  action list with its journal page references, its sponsors, and its title. The page also
  prints the histories of related bills (the study bill it came from); only the first table is
  the bill's own.
* **BillBook**, `legislation/BillBook?ga=<GA>&ba=HF2801`, lists the bill's versions in its
  `billVersions` select. Each version's document is at a fixed path by its first letter.
* **Journals**, `docs/publications/{HJNL,SJNL}/<YYYYMMDD>_{HJNL,SJNL}.pdf`, print every roll
  call: the question and the bill, then the members by position under "Yeas, 38:" (Senate) or
  "The ayes were, 82:" (House). Each journal posts the evening of its day.

Bill identity matches the Open States reader (decision 0144): the General Assembly's two years
are the session ('2025-2026' for the 91st), the letters are the bill type, and the number is the
base number. Action text and chamber follow the form the Open States Iowa scraper stores, so the
action hash (rule 8) is the same from both sources and a bill Open States wrote first is taken
over without a second alert: the text of the action cell with its whitespace collapsed and a
trailing journal reference ('S.J. 410.') dropped; the Senate when the cell names the Senate
Journal, the House when it names the House Journal, else the joint chamber.

Positions say aye and nay (rule 9). Dates are the legislature's own, Central (rule 7).
"""

from __future__ import annotations

import hashlib
import html
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

import pypdf

from kestrel_ingest.adapters.ia_legis.fiscal import fiscal_links
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.congress.votes import direction
from kestrel_ingest.congress.votes import motion_kind as congress_motion_kind
from kestrel_ingest.pipeline.normalize import clean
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

SOURCE = "ia-legis"  # bills: ingest.runs.adapter, ingest.cursors.adapter, raw_objects.source
JOURNAL_SOURCE = "ia-legis-journal"  # roll calls: raw_objects.source (precedence.ROLL_CALL_SOURCE)
TZ = "America/Chicago"
IA = jurisdiction_id(BY_ABBR["ia"])
BASE = "https://www.legis.iowa.gov"
LOWER, UPPER, JOINT = "ia-lower", "ia-upper", "ia-joint"

# The nine Session Daily sections and their codes on the page's checkboxes.
SECTIONS = {
    "Voted out of Senate": 1,
    "Voted out of Senate Committee": 2,
    "Passed on File": 3,
    "Voted out of House": 4,
    "Voted out of House Committee": 5,
    "Withdrawn": 6,
    "Sent to Governor": 7,
    "Vetoed by Governor": 8,
    "Signed by Governor": 9,
}
DAILY_ACTIONS = ",".join(str(c) for c in sorted(SECTIONS.values()))

# Bill types and the chamber that numbers them. Study bills (HSB, SSB) are committee drafts
# with their own numbers; Open States stores them as bills too.
BILL_TYPES = {
    "HF": LOWER,
    "HJR": LOWER,
    "HCR": LOWER,
    "HR": LOWER,
    "HSB": LOWER,
    "SF": UPPER,
    "SJR": UPPER,
    "SCR": UPPER,
    "SR": UPPER,
    "SSB": UPPER,
}
_NAME = re.compile(r"^(?P<type>[A-Z]+?)\s*0*(?P<num>[1-9]\d*)$")


class NotABill(ValueError):
    """A Session Daily row or history page that names no bill Kestrel stores."""


# --- sessions and URLs ---------------------------------------------------------------------------


def general_assembly(today: date) -> int:
    """The General Assembly sitting on `today`: the 91st covers 2025 and 2026."""
    start = today.year if today.year % 2 else today.year - 1
    return 91 + (start - 2025) // 2


def session_identifier(ga: int) -> str:
    """core.sessions.identifier of a General Assembly, as Open States names it: '2025-2026'."""
    start = 2025 + 2 * (ga - 91)
    return f"{start}-{start + 1}"


def session_daily_url(day: date, ga: int) -> str:
    return (
        f"{BASE}/legislation/billTracking/sessiondaily?action=getSessionDailyBills"
        f"&v.template=legislation/sessionDailyTable&layout=false&date={day:%m/%d/%Y}"
        f"&ga={ga}&dailyAction={DAILY_ACTIONS}"
    )


def history_url(ga: int, name: str) -> str:
    return f"{BASE}/legislation/billTracking/billHistory?ga={ga}&billName={name}"


def billbook_url(ga: int, name: str) -> str:
    return f"{BASE}/legislation/BillBook?ga={ga}&ba={name}"


def journal_url(chamber_id: str, day: date) -> str:
    code = "HJNL" if chamber_id == LOWER else "SJNL"
    return f"{BASE}/docs/publications/{code}/{day:%Y%m%d}_{code}.pdf"


# --- bill names --------------------------------------------------------------------------------


@dataclass(frozen=True)
class BillName:
    bill_type: str
    number: int

    @property
    def name(self) -> str:
        """The site's form: 'HF2801'."""
        return f"{self.bill_type}{self.number}"

    @property
    def identifier(self) -> str:
        """core.bills.identifier, as Open States writes it: 'HF 2801'."""
        return f"{self.bill_type} {self.number}"

    @property
    def chamber_id(self) -> str:
        return BILL_TYPES[self.bill_type]


def bill_name(raw: str) -> BillName:
    m = _NAME.match(" ".join(raw.split()).upper().replace(".", ""))
    if not m or m["type"] not in BILL_TYPES:
        raise NotABill(f"not an Iowa bill: {raw!r}")
    return BillName(m["type"], int(m["num"]))


# --- HTML helpers ------------------------------------------------------------------------------


def _text(fragment: str) -> str:
    """The text of an HTML fragment, as a browser's text content: tags dropped, entities
    decoded, whitespace collapsed."""
    return clean(html.unescape(re.sub(r"<[^>]+>", "", fragment)))


def _decode(body: bytes) -> str:
    return body.decode("utf-8", "replace")


# --- Session Daily -----------------------------------------------------------------------------


@dataclass(frozen=True)
class DailyEntry:
    section: str  # 'Signed by Governor'
    bill: BillName
    status: str  # the title cell: the title, then the action as Session Daily prints it

    def digest(self, day: date) -> str:
        """One line's identity, for the cursor: the same line read twice is not new."""
        text = "\x1f".join((day.isoformat(), self.section, self.bill.name, self.status))
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def parse_session_daily(body: bytes) -> tuple[list[DailyEntry], list[str]]:
    """(entries, skipped). A section the adapter does not know raises: the fragment changed
    shape, and a silent skip would lose actions."""
    text = _decode(body)
    if "sessionDailyTable" not in text:
        raise ValueError("not a Session Daily fragment")
    entries: list[DailyEntry] = []
    skipped: list[str] = []
    for chunk in text.split("<h4>")[1:]:
        section = _text(chunk.split("<", 1)[0])
        if section not in SECTIONS:
            raise ValueError(f"unknown Session Daily section {section!r}")
        for row in re.findall(r"<tr>(.*?)</tr>", chunk, re.S):
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            m = re.search(r"billName=([A-Za-z]+\d+)", row)
            if m is None or len(cells) < 2:
                continue
            try:
                name = bill_name(m[1])
            except NotABill:
                skipped.append(m[1])
                continue
            entries.append(DailyEntry(section, name, _text(cells[1])))
    return entries, skipped


# --- bill history ------------------------------------------------------------------------------

_DATE = re.compile(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")
_JOURNAL_REF = re.compile(r"(H|S)\.J\.\s+\d+\.$")

# Action classes from the action text, in lower case (Open Civic Data names). Every rule that
# matches adds its classes. They follow the Open States Iowa categorizer's rules, so a stage
# computed from either source's actions is the same.
_RULES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^introduced ((?!referred to).)", ("introduction",)),
    (r"^introduced.*referred to", ("introduction", "referral-committee")),
    (r"^referred to", ("referral-committee",)),
    (r"^read first time", ("reading-1",)),
    (r"^(sent to governor)", ("executive-receipt",)),
    (r"^(reported signed by governor)", ("executive-signature",)),
    (r"^(signed by governor)", ("executive-signature",)),
    (r"^(vetoed by governor)", ("executive-veto",)),
    (r"^(item veto)", ("executive-veto-line-item",)),
    (r"passed (house|senate)", ("passage",)),
    (r"amendment (s|h)-\d+ filed.*((?!adopted).)", ("amendment-introduction",)),
    (r"amendment (s|h)-\d+ filed.*adopted", ("amendment-introduction", "amendment-passage")),
    (r"amendment (s|h)-\d+( as amended,)? adopted", ("amendment-passage",)),
    (r"amendment (s|n)-\d+ lost", ("amendment-failure",)),
    (r"^(resolution filed)", ("introduction",)),
    (r"^(resolution adopted)", ("passage",)),
    (r"^committee report", ("committee-passage",)),
    (r"subcommittee recommends passage", ("committee-passage-favorable",)),
    (r"^withdrawn", ("withdrawal",)),
)
_CLASS_RULES = tuple((re.compile(p), c) for p, c in _RULES)

_CLASSIFICATION = {
    "HR": "resolution",
    "SR": "resolution",
    "HJR": "joint resolution",
    "SJR": "joint resolution",
    "HCR": "concurrent resolution",
    "SCR": "concurrent resolution",
    "HSB": "proposed bill",
    "SSB": "proposed bill",
}


def action_classes(description: str) -> tuple[ActionClass, ...]:
    text = description.lower()
    out: list[ActionClass] = []
    for pattern, classes in _CLASS_RULES:
        if pattern.search(text):
            out.extend(c for c in classes if c not in out)
    return tuple(out)


def action_of(acted_on: date, cell: str) -> ActionSnap | None:
    """One history row's action, in the form Open States stores (see the module docstring).
    None for a row with no text."""
    text = _text(cell)
    if "S.J." in text or "SCS" in text:
        chamber, actor = UPPER, "chamber"
    elif "H.J." in text or "HCS" in text:
        chamber, actor = LOWER, "chamber"
    else:
        chamber, actor = JOINT, "other"
    description = _JOURNAL_REF.sub("", text).strip()
    if not description or re.search(r"END OF \d+ ACTIONS", description):
        return None
    if "$history" in description:
        return None
    return ActionSnap(
        acted_on=acted_on,
        chamber_id=chamber,
        actor=actor,  # type: ignore[arg-type]
        description=description,
        classification=action_classes(description),
    )


@dataclass(frozen=True)
class History:
    bill: BillName
    title: str
    sponsors: tuple[SponsorSnap, ...]
    actions: tuple[ActionSnap, ...]
    signed_url: str | None  # the signed enrolled bill, once the Governor acts


def _sponsors(by_html: str, chamber_id: str) -> tuple[SponsorSnap, ...]:
    """'By COMMITTEE ON WAYS AND MEANS', or 'By Driscoll, Thompson and Sires'. A committee is
    one sponsor; members are split on commas and 'and'."""
    ids = {
        clean(html.unescape(n)): i for i, n in re.findall(r"personID=(\d+)[^>]*>([^<]+)<", by_html)
    }
    text = re.sub(r"^By\s+", "", _text(by_html))
    if not text:
        return ()
    if text.upper() == text or text.upper().startswith("COMMITTEE"):
        names = [text]
    else:
        names = [n.strip() for n in re.split(r",\s*|\s+and\s+", text) if n.strip()]
    return tuple(
        SponsorSnap(
            name_raw=name,
            kind="primary",
            ordinal=i,
            chamber_id=chamber_id,
            source_member_id=ids.get(name),
        )
        for i, name in enumerate(names, start=1)
    )


def parse_history(body: bytes, expected: BillName) -> History:
    text = _decode(body)
    head = re.search(r"Bill History for <a[^>]*>([^<]+)</a>", text)
    if head is None:
        raise NotABill(f"no bill history for {expected.identifier}")
    table = re.search(r'<table class="billActionTable[^"]*"(.*?)</table>', text, re.S)
    if table is None:
        raise ValueError(f"no action table for {expected.identifier}")
    block = re.search(
        r'<div style="margin-left:10px;">\s*(?:<div class="divideVert">(.*?)</div>)?\s*'
        r"<div>(.*?)</div>",
        text,
        re.S,
    )
    by_html, title_html = (block[1] or "", block[2]) if block else ("", "")
    title = re.split(r"\(Formerly|\(See", _text(title_html), maxsplit=1)[0].strip()
    actions: list[ActionSnap] = []
    signed = None
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table[1], re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if not cells:
            continue
        day = _text(cells[0])
        if _DATE.match(day) and len(cells) >= 3:
            action = action_of(datetime.strptime(day, "%B %d, %Y").date(), cells[-1])
            if action is not None:
                actions.append(action)
            continue
        if day:
            continue
        for href, label in re.findall(r'href="([^"]+)"[^>]*>([^<]*)</a>', row):
            if "signed" in label.lower() and signed is None:
                signed = href if href.startswith("http") else f"{BASE}{href}"
    return History(
        expected,
        title,
        _sponsors(by_html, expected.chamber_id),
        tuple(actions),
        signed,
    )


# --- BillBook versions -------------------------------------------------------------------------


def parse_versions(body: bytes, ga: int, bill: BillName) -> tuple[VersionSnap, ...]:
    """Each version in the BillBook's `billVersions` select, as an HTML page and a PDF. The
    document folder is 'LG' and the version code's first letter (LGI introduced, LGE enrolled),
    the paths Open States also stores, so a version it stored first is taken over by its URL."""
    text = _decode(body)
    select = re.search(r'<select name="billVersions" id="billVersions">(.*?)</select>', text, re.S)
    if select is None:
        return ()
    out: list[VersionSnap] = []
    folders: set[str] = set()
    for code, label in re.findall(r'<option value="(\w+)"[^>]*>(.*?)</option>', select[1], re.S):
        folder = f"LG{code[0].upper()}"
        if folder in folders:
            # 'Enrolled with Governor's Action' (eg) and 'Enrolled' (e) are one document: the
            # first listed, the latest, names it.
            continue
        folders.add(folder)
        name = _text(label)
        out.append(
            VersionSnap(
                source_version_key=f"{code}/html",
                version_label=name,
                url=f"{BASE}/docs/publications/{folder}/{ga}/attachments/{bill.name}.html",
                media_type="text/html",
            )
        )
        out.append(
            VersionSnap(
                source_version_key=f"{code}/pdf",
                version_label=name,
                url=f"{BASE}/docs/publications/{folder}/{ga}/{bill.name}.pdf",
                media_type="application/pdf",
            )
        )
    return tuple(out)


def snapshot(
    history: History, versions: tuple[VersionSnap, ...], ga: int, page: bytes | None = None
) -> BillSnapshot:
    """The bill as its history page (`page`, for the fiscal notes it links) and BillBook show it."""
    bill = history.bill
    if history.signed_url:
        versions = (
            *versions,
            VersionSnap(
                source_version_key="signed/pdf",
                version_label="Signed Enrolled Bill (PDF)",
                url=history.signed_url,
                media_type="application/pdf",
            ),
        )
    dates = [a.acted_on for a in history.actions]
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{ga}/{bill.name}",
        jurisdiction_id=IA,
        session_identifier=session_identifier(ga),
        bill_type=bill.bill_type,
        base_number=bill.number,
        identifier=bill.identifier,
        origin_chamber_id=bill.chamber_id,
        title=history.title or bill.identifier,
        classification=(_CLASSIFICATION.get(bill.bill_type, "bill"),),
        introduced_on=min(dates) if dates else None,
        actions=history.actions,
        versions=versions,
        sponsors=history.sponsors,
        simple_resolution=bill.bill_type in ("HR", "SR"),
        fiscal_links=fiscal_links(page, ga) if page is not None else (),
    )


# --- journals ----------------------------------------------------------------------------------

# Page headers: '1046  JOURNAL OF THE SENATE  1st Day' on even pages, and on odd pages either
# '1st Day  FRIDAY, OCTOBER 2, 2026  1047' or the journal's name before the page number.
_HEADER = re.compile(
    r"^\s*(?:\d+\s+JOURNAL OF THE (?:HOUSE|SENATE)\b.*"
    r"|.*\bJOURNAL OF THE (?:HOUSE|SENATE)\s+\d+"
    r"|\d+(?:st|nd|rd|th) Day\s+[A-Z]+DAY, [A-Z]+ \d{1,2}, \d{4}\s+\d+)\s*$"
)
_QUESTION = re.compile(
    r"On the question\s+[“\"](?P<q>.+?)[”\"]\s*\((?P<bill>(?:[A-Z]\.){2,4})\s*(?P<num>\d+)\)",
    re.S,
)
_BLOCK = re.compile(
    r"^\s*(?:The\s+)?(?P<label>yeas|ayes|nays|absent or not voting|absent|present|excused)"
    r"(?:\s+were)?,\s*(?P<count>\d+|none)\s*[:.]",
    re.I,
)
_POSITION: dict[str, tuple[str, CastPosition]] = {
    # printed label -> (reported_counts key, cast position)
    "yeas": ("aye", "aye"),
    "ayes": ("aye", "aye"),
    "nays": ("nay", "nay"),
    "absent": ("absent", "absent"),
    "absent or not voting": ("not voting", "not_voting"),
    "present": ("present", "present"),
    "excused": ("excused", "excused"),
}
_CELL_GAP = re.compile(r"\s{2,}")
# Members elected (Iowa Const. art. III, ss. 34 and 35, Iowa Code 41.1).
SEATS = {LOWER: 100, UPPER: 50}


@dataclass(frozen=True)
class RollCall:
    chamber_id: str
    voted_on: date
    bill: BillName
    question: str
    ordinal: int  # the bill's nth roll call in this journal
    counts: dict[str, int]
    casts: tuple[CastSnap, ...]
    count_failed: bool
    result: Literal["pass", "fail"] | None

    @property
    def source_key(self) -> str:
        code = "HJNL" if self.chamber_id == LOWER else "SJNL"
        return f"{code}/{self.voted_on:%Y%m%d}/{self.bill.name}/{self.ordinal}"


def journal_lines(body: bytes) -> list[str]:
    """The journal's printed lines in layout mode, so the members' columns keep their gaps,
    without page headers."""
    reader = pypdf.PdfReader(io.BytesIO(body))
    lines: list[str] = []
    for page in reader.pages:
        for line in page.extract_text(extraction_mode="layout").splitlines():
            if not _HEADER.match(line):
                lines.append(line.rstrip())
    return lines


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _names(lines: list[str], i: int, count: int) -> tuple[list[str], int]:
    """The members listed from line i, in columns split by two or more spaces. A line indented
    well past the first column, with one name, ends the name before it ('Speaker' then
    'Grassley'). Stops at a paragraph (indented prose), the next position, or once `count`
    names are read and no continuation follows."""
    names: list[str] = []
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            if len(names) >= count:
                break
            continue
        if _BLOCK.match(line) or "On the question" in line:
            break
        cells = [c for c in _CELL_GAP.split(line.strip()) if c]
        if names and _indent(line) >= 10 and len(cells) == 1:
            names[-1] = f"{names[-1]} {cells[0]}"
            i += 1
            continue
        if len(names) >= count or _indent(line) >= 3:
            break
        names.extend(cells)
        i += 1
    return names, i


def _result(lines: list[str], i: int) -> Literal["pass", "fail"] | None:
    tail = " ".join(line.strip() for line in lines[i : i + 4]).lower()
    if re.search(r"\b(failed|lost|not adopted|did not pass|was defeated)\b", tail):
        return "fail"
    if re.search(r"\b(passed|adopted|prevailed|concurred|was declared)\b", tail):
        return "pass"
    return None


def parse_journal(body: bytes, chamber_id: str, day: date) -> list[RollCall]:
    """Every roll call in one day's journal. A roll call whose names do not add up to a
    printed count keeps its counts, gets no casts, and is marked (the vote-sum check)."""
    lines = journal_lines(body)
    joined = "\n".join(lines)
    starts = [m for m in _QUESTION.finditer(joined)]
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    out: list[RollCall] = []
    seen: dict[str, int] = {}
    for n, m in enumerate(starts):
        end_offset = starts[n + 1].start() if n + 1 < len(starts) else len(joined)
        i = next(k for k in range(len(lines)) if offsets[k + 1] > m.end())
        stop = next((k for k in range(i, len(lines)) if offsets[k] >= end_offset), len(lines))
        counts: dict[str, int] = {}
        casts: list[CastSnap] = []
        failed = False
        last = i
        while i < stop:
            b = _BLOCK.match(lines[i])
            if b is None:
                i += 1
                continue
            key, position = _POSITION[b["label"].lower()]
            count = 0 if b["count"].lower() == "none" else int(b["count"])
            counts[key] = counts.get(key, 0) + count
            names, i = _names(lines, i + 1, count) if count else ([], i + 1)
            failed = failed or len(names) != count
            casts.extend(CastSnap(name_raw=name, position=position) for name in names)
            last = i
        if not counts:
            continue  # a question decided by voice, with no roll call
        try:
            bill = bill_name(m["bill"].replace(".", "") + m["num"])
        except NotABill:
            continue
        seen[bill.name] = seen.get(bill.name, 0) + 1
        out.append(
            RollCall(
                chamber_id,
                day,
                bill,
                clean(m["q"]),
                seen[bill.name],
                counts,
                () if failed else tuple(casts),
                failed,
                _result(lines, last),
            )
        )
    return out


def motion_kind(question: str) -> str:
    q = question.lower()
    if "objections of the governor" in q or "notwithstanding" in q:
        return "override"
    return congress_motion_kind(question)


def threshold(kind: str) -> str:
    """Iowa passes a bill by a constitutional majority, a majority of the members elected
    (Iowa Const. art. III, s. 17), and overrides a veto by two-thirds of them (art. III, s. 16).
    An amendment needs a majority of those voting."""
    if kind in ("passage", "concurrence"):
        return "majority_elected"
    if kind == "override":
        return "two_thirds_elected"
    if kind == "amendment":
        return "majority_voting"
    return "other"


def vote_snap(rc: RollCall) -> VoteSnap:
    kind = motion_kind(rc.question)
    return VoteSnap(
        source_key=rc.source_key,
        chamber_id=rc.chamber_id,
        voted_on=rc.voted_on,
        motion=rc.question,
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, rc.question),  # type: ignore[arg-type]
        threshold=threshold(kind),  # type: ignore[arg-type]
        result=rc.result,
        reported_counts=rc.counts,
        casts=rc.casts,
        count_failed=rc.count_failed,
    )
