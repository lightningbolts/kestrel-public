"""Vermont General Assembly roll calls (legislature.vermont.gov, decision 0098).

* Each roll call has a summary page, `/bill/roll-call/<year>/<VoteHeaderID>`, numbered from 1
  through the biennium (the year is the biennium's second year). It gives the bill, the date
  and time, the question, the totals (yes, no, absent), Pass or Fail, and a link to the page of
  the House or Senate Journal that prints the roll call. Its member table is filled by a path
  robots.txt disallows (`/bill/loadBillRollCallDetails/`), so it is never read.
* The journal, `/Documents/<year>/Docs/JOURNAL/hjYYMMDD.pdf` or `sjYYMMDD.pdf`, names each
  member. The House prints columns of "Surname of Town" under "Those who voted in the
  affirmative are:", "... in the negative are:", and "Those members absent with leave of the
  House and not voting are:". The Senate prints sentences: "Those Senators who voted in the
  affirmative were: Baruth, Beck, ... White."
* `/people/loadAll/<year>/House` and `/Senate` list the members with the site's PersonID, which
  core's people links carry (`/people/single/<year>/<PersonID>`).

The journal's names must add up to the summary's totals; when they do not, the roll call is
stored with its totals and no casts. Positions say aye and nay (AGENTS.md rule 9). Times are
Eastern (rule 7).
"""

from __future__ import annotations

import html
import io
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.congress.votes import direction, motion_kind
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/New_York"
BASE = "https://legislature.vermont.gov"
SOURCE = "vt-legislature"  # ingest.raw_objects.source and the vote source_key prefix
CHAMBER_ID = {"House": "vt-lower", "Senate": "vt-upper"}
SENATE_SEATS = 30


def roll_call_url(year: int, n: int) -> str:
    return f"{BASE}/bill/roll-call/{year}/{n}"


def people_url(year: int, chamber: str) -> str:
    return f"{BASE}/people/loadAll/{year}/{chamber}"


def journal_url(year: int, name: str) -> str:
    return f"{BASE}/Documents/{year}/Docs/JOURNAL/{name}.pdf"


def session_year(identifier: str) -> int | None:
    """The site's year for an Open States session identifier ('2025-2026' -> 2026). Special
    sessions ('2021.1') are not read (decision 0098)."""
    m = re.fullmatch(r"(\d{4})-(\d{4})", identifier.strip())
    return int(m[2]) if m and int(m[2]) == int(m[1]) + 1 else None


def fold(text: str) -> str:
    """Letters only, lower case: the journal's kerning splits words ('V yhovsky')."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", plain.lower())


# --- the summary page -----------------------------------------------------------------------------


@dataclass(frozen=True)
class BillRef:
    bill_type: str  # core's bill_type: 'H', 'S', 'JRS', 'HCR', ...
    number: int

    @property
    def key(self) -> str:
        return f"{self.bill_type}.{self.number}"


@dataclass(frozen=True)
class Summary:
    number: int
    bill: BillRef | None
    voted_at: datetime
    motion: str
    counts: dict[str, int]  # aye, nay, absent
    passed: bool | None
    chamber: str  # 'House' or 'Senate'
    journal: str | None  # 'hj260529', the journal file without '.pdf'
    page: int | None  # the journal's PDF page, from 1


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def parse_bill(text: str) -> BillRef | None:
    """'H.727' -> H 727, 'J.R.S.56' -> JRS 56, 'H.C.R.12' -> HCR 12."""
    m = re.match(r"\s*((?:[A-Z]\.)+)\s*(\d+)\b", text)
    return BillRef(m[1].replace(".", ""), int(m[2])) if m else None


def parse_summary(page: bytes, number: int) -> Summary | None:
    """The summary page's fields. None for the site's 'Page not found'."""
    text = page.decode("utf-8", "replace")
    table = re.search(r'<dl class="summary-table[^"]*">(.*?)</dl>', text, re.S)
    if table is None:
        return None
    fields = {
        _text(k): v for k, v in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", table[1], re.S)
    }
    heading = re.search(r'<h4 class="page-subtitle[^"]*">(.*?)</h4>', text, re.S)
    bill = parse_bill(_text(heading[1])) if heading else None
    when = datetime.strptime(_text(fields["Date"]), "%m/%d/%Y %I:%M:%S %p")
    counts = {
        "aye": int(_text(fields.get("Total Yes", "0")) or 0),
        "nay": int(_text(fields.get("Total No", "0")) or 0),
        "absent": int(_text(fields.get("Total Absent", "0")) or 0),
    }
    outcome = _text(fields.get("Pass/Fail", "")).lower()
    link = fields.get("Journal Page", "")
    href = re.search(r'href="[^"]*/JOURNAL/([hs]j\d{6})(?:\.pdf)?(?:#page=(\d+))?"', link, re.I)
    journal = href[1].lower() if href else None
    page_no = int(href[2]) if href and href[2] else None
    label = _text(link)
    if re.search(r"\bHJ\b", label) or (journal or "").startswith("hj"):
        chamber = "House"
    elif re.search(r"\bSJ\b", label) or (journal or "").startswith("sj"):
        chamber = "Senate"
    else:
        chamber = "Senate" if sum(counts.values()) <= SENATE_SEATS else "House"
    return Summary(
        number=number,
        bill=bill,
        voted_at=when.replace(tzinfo=ZoneInfo(TZ)),
        motion=_text(fields.get("Question", "")),
        counts=counts,
        passed={"pass": True, "fail": False}.get(outcome),
        chamber=chamber,
        journal=journal,
        page=page_no,
    )


def journal_name(summary: Summary) -> str:
    """The journal that prints the roll call: the summary's link, else the day's journal."""
    if summary.journal:
        return summary.journal
    prefix = "hj" if summary.chamber == "House" else "sj"
    return prefix + summary.voted_at.strftime("%y%m%d")


# --- the journal ----------------------------------------------------------------------------------


@dataclass
class Line:
    page: int  # from 0
    x: float
    y: float
    text: str


def _fragments(body: bytes) -> list[tuple[int, float, float, str]]:
    """(page, x, y, text) for each piece of text the PDF draws, in order. pypdf reports a piece
    drawn inside a text array without a position, then reports that position with an empty
    piece right after it."""
    reader = pypdf.PdfReader(io.BytesIO(body))
    out: list[tuple[int, float, float, str]] = []
    for number, page in enumerate(reader.pages):
        placed: list[bool] = []  # whether each piece on this page has its own position

        def visit(
            text: str,
            cm: list[float],
            tm: list[float],
            *_: object,
            number: int = number,
            placed: list[bool] = placed,
        ) -> None:
            x = tm[4] * cm[0] + cm[4]
            y = tm[5] * cm[3] + cm[5]
            has = (x, y) != (0.0, 0.0)
            if not text.strip():
                if has and placed and not placed[-1]:
                    out[-1] = (number, x, y, out[-1][3])
                    placed[-1] = True
                return
            if has:
                out.append((number, x, y, text))
            else:
                last = out[-1] if placed else (number, 0.0, 0.0, "")
                out.append((number, last[1], last[2], text))
            placed.append(has)

        page.extract_text(visitor_text=visit)
    return out


def journal_lines(body: bytes) -> list[Line]:
    """Each printed line with its position, in the order the PDF draws them. Text extraction
    without positions runs the House's columns together.

    The House sometimes draws a row of its name columns left to right. A piece that starts at
    one of the journal's column positions, over 100 points right of where its line starts,
    begins a new line when it starts with a capital: a column position is an x where at least
    20 lines start."""
    pieces = _fragments(body)
    starts: Counter[float] = Counter()
    previous: tuple[int, float] | None = None
    for page, x, y, _ in pieces:
        if previous != (page, round(y)):
            starts[round(x, 1)] += 1
        previous = (page, round(y))
    columns = [x for x, n in starts.items() if n >= 20]
    lines: list[Line] = []
    for page, x, y, text in pieces:
        last = lines[-1] if lines else None
        same = last is not None and last.page == page and abs(last.y - y) < 1 and x >= last.x
        if (
            same
            and last is not None
            and x - last.x > 100
            and text.lstrip()[:1].isupper()
            and any(abs(x - c) < 0.5 for c in columns)
        ):
            same = False
        if same and last is not None:
            last.text += text
        else:
            lines.append(Line(page, x, y, text))
    for line in lines:
        line.text = " ".join(line.text.split())
    return [line for line in lines if line.text]


@dataclass
class Block:
    """One roll call's names in the journal."""

    page: int  # the page of its first heading, from 0
    casts: dict[str, list[str]] = field(default_factory=dict)
    closed: bool = False

    def counts(self) -> dict[str, int]:
        return {pos: len(self.casts.get(pos, [])) for pos in ("aye", "nay", "absent")}

    def pairs(self) -> list[tuple[str, CastPosition]]:
        order: tuple[CastPosition, ...] = ("aye", "nay", "absent")
        return [(name, pos) for pos in order for name in self.casts.get(pos, [])]


_HOUSE_HEADS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(those|the)(members?)?whovotedintheaffirmative(are|is)"), "aye"),
    (re.compile(r"(those|the)(members?)?whovotedinthenegative(are|is)"), "nay"),
    (re.compile(r"(those|the)(members?)?absentwithleaveofthehouseandnotvoting(are|is)"), "absent"),
)
_RUNNING_HEAD = 680.0  # a line above this y is the page's running head
_ENTRY = 45  # longest House entry, in characters


def _house_head(text: str) -> str | None:
    f = fold(text)
    for pattern, pos in _HOUSE_HEADS:
        if pattern.fullmatch(f):
            return pos
    return None


def _segment_entries(seg: list[Line]) -> list[tuple[bool, str]]:
    """(continues the previous entry, text) for one page's run of a House list. A line indented
    3 to 40 points from a column's start continues the entry above it."""
    starts: list[float] = []
    for x in sorted({round(line.x, 1) for line in seg}):
        if starts and any(abs(x - s) <= 2 for s in starts):
            continue
        if starts and any(3 < x - s < 40 for s in starts):
            continue
        starts.append(x)
    out: list[tuple[bool, str]] = []
    for line in seg:
        aligned = any(abs(line.x - s) <= 2 for s in starts)
        alone = len(seg) == 1 and "of" not in fold(line.text)
        out.append((not aligned or alone, line.text))
    return out


def house_blocks(lines: list[Line]) -> list[Block]:
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        pos = _house_head(lines[i].text)
        if pos is None:
            i += 1
            continue
        if pos == "aye" or not blocks or blocks[-1].closed:
            blocks.append(Block(lines[i].page))
        block = blocks[-1]
        names = block.casts.setdefault(pos, [])
        i += 1
        segments: list[list[Line]] = []
        seg: list[Line] = []
        top = prev = None
        while i < len(lines):
            line = lines[i]
            if _house_head(line.text) is not None:
                break
            if prev is not None and line.page != prev.page:
                if line.y > _RUNNING_HEAD:
                    i += 1
                    continue
                segments.append(seg)
                seg, top, prev = [], None, None
            fits = len(line.text) <= _ENTRY
            if prev is None:
                if not fits:
                    break
                top = line.y
            elif not (
                fits
                and (
                    (abs(line.x - prev.x) < 40 and 6 < prev.y - line.y < 20)
                    or (top is not None and line.x - prev.x > 60 and abs(line.y - top) < 2)
                )
            ):
                break
            seg.append(line)
            prev = line
            i += 1
        segments.append(seg)
        for part in segments:
            for continues, text in _segment_entries(part):
                if fold(text) == "none":
                    continue
                if continues and names:
                    names[-1] = f"{names[-1]} {text}"
                else:
                    names.append(text)
        names[:] = [n.replace("*", "").strip() for n in names]
        if pos == "absent":
            block.closed = True
    return blocks


_SENATE_HEADS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?:Those Senators|The Senator) who voted in the affirmative (?:were|was):"),
        "aye",
    ),
    (re.compile(r"(?:Those Senators|The Senator) who voted in the negative (?:were|was):"), "nay"),
    (re.compile(r"(?:Those Senators|The Senator) absent and not voting (?:were|was):"), "absent"),
)


def senate_blocks(lines: list[Line]) -> list[Block]:
    """The Senate's sentences: each list runs from its heading to the first period."""
    text, pages = "", []
    for line in lines:
        pages.append((len(text), line.page))
        text += line.text + " "
    heads = sorted(
        (m.start(), m.end(), pos) for pattern, pos in _SENATE_HEADS for m in pattern.finditer(text)
    )

    def page_at(offset: int) -> int:
        found = 0
        for start, page in pages:
            if start > offset:
                break
            found = page
        return found

    blocks: list[Block] = []
    for start, end, pos in heads:
        stop = text.find(".", end)
        body = text[end : stop if stop >= 0 else len(text)]
        names = [n.replace("*", "").strip() for n in body.split(",")]
        names = [n for n in names if n and fold(n) != "none"]
        if pos == "aye" or not blocks or blocks[-1].closed or pos in blocks[-1].casts:
            blocks.append(Block(page_at(start)))
        blocks[-1].casts[pos] = names
        if pos == "absent":
            blocks[-1].closed = True
    return blocks


def journal_blocks(body: bytes, chamber: str) -> list[Block]:
    lines = journal_lines(body)
    return house_blocks(lines) if chamber == "House" else senate_blocks(lines)


def find_block(blocks: list[Block], summary: Summary) -> Block | None:
    """The journal block that prints the roll call: of the blocks that add up to the
    summary's totals, the one nearest the linked page, or the only one when the link gives no
    page."""
    found = [b for b in blocks if b.counts() == summary.counts]
    if summary.page:
        linked = summary.page - 1
        near = [b for b in found if abs(b.page - linked) <= 2]
        near.sort(key=lambda b: abs(b.page - linked))
        return near[0] if near else None
    return found[0] if len(found) == 1 else None


def find_casts(blocks: list[Block], summary: Summary) -> list[tuple[str, CastPosition]] | None:
    """The names that print the roll call, or None when no block adds up."""
    block = find_block(blocks, summary)
    return None if block is None else block.pairs()


# --- members --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SiteMember:
    person_id: str  # the site's PersonID
    last: str
    first: str
    town: str


def parse_people(body: bytes) -> list[SiteMember]:
    rows = json.loads(body).get("data", [])
    return [
        SiteMember(
            str(r["PersonID"]),
            str(r.get("LastName") or ""),
            str(r.get("FirstName") or ""),
            str(r.get("vTown") or r.get("Town") or ""),
        )
        for r in rows
    ]


def match_member(name: str, chamber: str, members: list[SiteMember]) -> SiteMember | None:
    """The member a journal name means, only when exactly one fits. House names are
    'Surname of Town'; Senate names are surnames."""
    key = fold(name)
    initial = re.match(r"(.+?),\s*([A-Z])\.\s*(of\s*.+)$", name)
    if chamber == "House" and initial:  # 'Morgan, L. of Milton'
        key = fold(initial[1] + initial[3])
        members = [m for m in members if m.first[:1].upper() == initial[2]]
    if chamber == "House":
        found = [m for m in members if fold(f"{m.last} of {m.town}") == key]
        if not found:
            surname = fold(re.split(r"\s+of\s+|of(?=[A-Z])", name, maxsplit=1)[0])
            found = [m for m in members if fold(m.last) == surname]
    else:
        found = [m for m in members if fold(m.last) == key]
        if not found:
            found = [m for m in members if fold(f"{m.first}{m.last}") == key]
    return found[0] if len(found) == 1 else None


def person_id_of(url: str) -> str | None:
    """The site's PersonID in a core.people link."""
    m = re.search(r"legislature\.vermont\.gov/people/single/\d+/(\d+)", url)
    return m[1] if m else None


# --- the vote -------------------------------------------------------------------------------------


def threshold(motion: str) -> str:
    """What the roll call needs (decision 0098). A veto override needs two-thirds of the
    members present (Vt. Const. ch. II, s. 11). Suspending the rules needs three-quarters in the
    House and two-thirds in the Senate, which the schema has no value for: 'other'. Anything
    else needs a majority of those voting."""
    m = motion.lower()
    if "notwithstanding" in m or "refusal to approve" in m or "objections of the governor" in m:
        return "two_thirds_present"
    if "suspend" in m and "rule" in m:
        return "other"
    return "majority_voting"


def vt_motion_kind(motion: str) -> str:
    m = motion.lower()
    if "notwithstanding" in m or "refusal to approve" in m:
        return "override"
    if "suspend" in m and "rule" in m:
        return "procedural"
    if re.search(r"\bconcur\b", m) and "amendment" not in m:
        return "concurrence"
    if "confirm" in m:
        return "other"
    if "third time" in m or "be adopted" in m or "pass" in m:
        if "amend" in m and "pass" not in m:
            return "amendment"
        return "passage"
    return motion_kind(motion)


def source_key(year: int, n: int) -> str:
    return f"{SOURCE}:{year}:{n}"


def vote_snap(
    year: int,
    summary: Summary,
    casts: list[tuple[str, CastPosition, str | None, str | None]],
) -> VoteSnap:
    """A roll call as a VoteSnap. Each cast is (printed name, position, core.people id, the
    site's PersonID or the printed name); an empty list stores the totals alone."""
    kind = vt_motion_kind(summary.motion)
    return VoteSnap(
        source_key=source_key(year, summary.number),
        chamber_id=CHAMBER_ID[summary.chamber],
        voted_on=summary.voted_at.date(),
        voted_at=summary.voted_at,
        motion=summary.motion[:500] or f"Roll call {summary.number}",
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, summary.motion),  # type: ignore[arg-type]
        threshold=threshold(summary.motion),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=None if summary.passed is None else ("pass" if summary.passed else "fail"),
        reported_counts=dict(summary.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, person_id=person, source_member_id=member)
            for name, pos, person, member in casts
        ),
    )
