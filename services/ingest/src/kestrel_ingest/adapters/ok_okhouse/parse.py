"""Oklahoma House floor votes on former.okhouse.gov (K-152, decision 0178).

* The vote list, `/Legislation/ShowVotes.aspx`, is the change list. Its first page shows the
  current year's floor roll calls, newest first, 20 to a page, and names the Legislature in its
  heading ("House Floor Votes for 2026 - 60th Legislature"). Each row gives the date, the
  measure (`SB1589`), its title and author, the action with its result ("VETO OVERRIDE WITHOUT
  EMER. PASSED"), the Yea/Nay counts, and a "Details" link that opens the roll call's text file
  (`openRadWindow('OKH01971.TXT')`).
* The roll call itself is a fixed-width text file, `/<NN>LEG/OKH<rcs>.TXT` (for example
  `/60LEG/OKH01971.TXT`), served with an ETag and Last-Modified. It prints the session, the
  measure, the action and result, the counts with the roll call number, date and time
  (Central), then each position's members, four to a line in columns 19 characters wide.

Positions say aye and nay (AGENTS.md rule 9): YEAS are aye and NAYS are nay. EXCUSED is
excused. CONSTITUTIONAL PRIVILEGE is a member who declares a personal interest and does not
vote (Okla. Const. art. 5, sec. 24), stored as not voting. VACANCY is a count of empty seats,
not a position, so it is kept apart from the casts.

The file is checked against itself before anything is written: each position's names must
number what its heading says, and the headings must match the summary counts. A file that
fails is an error, never a partial roll call (the vote-sums rule, decision 0149 section 1).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.congress.votes import direction, motion_kind, result
from kestrel_ingest.openstates.identifiers import parse_openstates_identifier
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/Chicago"
HOST = "https://former.okhouse.gov"
LIST_URL = f"{HOST}/Legislation/ShowVotes.aspx"
SOURCE = "ok-okhouse"  # ingest.runs.adapter, ingest.raw_objects.source, the vote key prefix
CHAMBER = "ok-lower"
SEATS = 101  # Okla. Const. art. 5, sec. 10(b)


class ShapeChanged(ValueError):
    """The page or file no longer looks as the parser expects: stop, write nothing."""


def roll_call_url(legislature: int, file: str) -> str:
    return f"{HOST}/{legislature}LEG/{file}"


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


# --- the vote list -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ListRow:
    file: str  # 'OKH01971.TXT'
    voted_on: date
    measure: str  # 'SB1589'
    title: str
    author: str
    action: str  # 'VETO OVERRIDE WITHOUT EMER. PASSED'
    yeas: int
    nays: int

    @property
    def rcs(self) -> int:
        return int(re.sub(r"\D", "", self.file))


@dataclass(frozen=True)
class VoteList:
    year: int
    legislature: int  # 60 for the 60th Legislature (2025 and 2026)
    total: int | None  # the grid's item count for the year, every page
    rows: tuple[ListRow, ...]  # as listed: newest first


_HEADING = re.compile(r"House Floor Votes for (\d{4}) - (\d+)(?:st|nd|rd|th) Legislature")
_ROW = re.compile(r'<tr class="rg(?:Alt)?Row"[^>]*>(.*?)</tr>', re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_FILE = re.compile(r"openRadWindow\('([A-Z]+\d+\.TXT)'\)", re.I)
_TOTAL = re.compile(r"<strong>(\d+)</strong>\s*items in")
_COUNTS = re.compile(r"(\d+)\s*/\s*(\d+)")


def parse_vote_list(page: bytes) -> VoteList:
    text = page.decode("utf-8", "replace")
    head = _HEADING.search(text)
    if head is None:
        raise ShapeChanged("the vote list has no 'House Floor Votes for <year>' heading")
    rows = []
    for match in _ROW.finditer(text):
        cells = _CELL.findall(match[1])
        found = _FILE.search(cells[0]) if cells else None
        if len(cells) != 7 or found is None:
            raise ShapeChanged(f"a vote list row with {len(cells)} cells: {_text(match[1])[:120]}")
        counts = _COUNTS.fullmatch(_text(cells[6]))
        if counts is None:
            raise ShapeChanged(f"vote list counts {_text(cells[6])!r}")
        rows.append(
            ListRow(
                file=found[1].upper(),
                voted_on=datetime.strptime(_text(cells[1]), "%m/%d/%Y").date(),
                measure=_text(cells[2]).replace(" ", "").upper(),
                title=_text(cells[3]),
                author=_text(cells[4]),
                action=_text(cells[5]),
                yeas=int(counts[1]),
                nays=int(counts[2]),
            )
        )
    total = _TOTAL.search(text)
    if not rows and "No records to display" not in text:
        raise ShapeChanged("the vote list has no rows and no empty-grid message")
    return VoteList(
        year=int(head[1]),
        legislature=int(head[2]),
        total=int(total[1]) if total else None,
        rows=tuple(rows),
    )


# --- one roll call -----------------------------------------------------------------------------

# The heading of each position's block in the file, and the position it stores (rule 9).
_POSITIONS: dict[str, CastPosition] = {
    "YEAS": "aye",
    "NAYS": "nay",
    "EXCUSED": "excused",
    "CONSTITUTIONAL PRIVILEGE": "not_voting",
}
# The summary's labels, beside the roll call number, date, and time.
_SUMMARY: dict[str, CastPosition] = {
    "YEAS": "aye",
    "NAYS": "nay",
    "EXC": "excused",
    "C/P": "not_voting",
}
_COLUMN = 19  # the width of a name column
_LEFT = 4  # the first column's indent


@dataclass(frozen=True)
class Measure:
    bill_type: str  # 'SB'
    base_number: int  # 1589
    identifier: str  # 'SB 1589'


def measure_of(raw: str) -> Measure:
    """'SB1589' -> SB 1589, the Open States identifier the bill is stored under."""
    m = re.fullmatch(r"([A-Z]+)\s*0*([1-9]\d*)", raw.strip().upper())
    if m is None:
        raise ShapeChanged(f"measure {raw!r}")
    found = parse_openstates_identifier("ok", f"{m[1]} {m[2]}")
    return Measure(found.bill_type, found.base_number, found.identifier)


@dataclass(frozen=True)
class RollCall:
    rcs: int
    session: str  # 'Second Regular Session', 'First Extraordinary Session'
    legislature: int  # 60
    measure: str | None  # 'SB1589'; None for a vote on no measure (a rules motion)
    action: str  # 'VETO OVERRIDE WITHOUT EMER.'
    outcome: str  # 'PASSED' or 'FAILED'
    voted_at: datetime  # Central
    counts: dict[str, int]  # by position
    casts: tuple[tuple[str, CastPosition], ...]  # (printed name, position), as printed
    vacancies: int

    @property
    def motion(self) -> str:
        return f"{self.action} {self.outcome}".strip()

    @property
    def special(self) -> bool:
        return "regular" not in self.session.lower()


def _names(line: str) -> list[str]:
    """The names on one line of a position's block, read by column."""
    out = []
    for start in range(_LEFT, len(line), _COLUMN):
        name = " ".join(line[start : start + _COLUMN].split())
        if name:
            out.append(name)
    return out


_SUMMARY_LINE = re.compile(r"^\s*(YEAS|NAYS|EXC|C/P)\s*:\s*(\d+)\s*(.*?)\s*$")
_BLOCK = re.compile(r"^\s{0,8}([A-Z][A-Z /]*[A-Z]):\s*(\d+)\s*$")
_LEGISLATURE = re.compile(r"(\d+)(?:st|nd|rd|th) Oklahoma Legislature", re.I)


def parse_roll_call(body: bytes) -> RollCall:
    lines = body.decode("cp1252", "replace").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = [line.rstrip() for line in lines]
    try:
        top = next(i for i, x in enumerate(lines) if "OKLAHOMA HOUSE OF REPRESENTATIVES" in x)
    except StopIteration:
        raise ShapeChanged("not an Oklahoma House roll call") from None
    rest = lines[top + 1 :]
    heads = [x.strip() for x in rest[:4] if x.strip()]
    legislature = next((_LEGISLATURE.search(x) for x in heads if _LEGISLATURE.search(x)), None)
    if len(heads) < 2 or legislature is None:
        raise ShapeChanged("a roll call with no session or Legislature line")
    session = heads[0]
    first_summary = next((i for i, x in enumerate(rest) if _SUMMARY_LINE.match(x)), None)
    leg_line = next((i for i, x in enumerate(rest) if _LEGISLATURE.search(x)), None)
    if first_summary is None or leg_line is None or leg_line > first_summary:
        raise ShapeChanged("a roll call with no YEAS summary")
    # The action block is the run of lines just above the summary: the action words on the
    # left, the result on the right of its first line ("VETO OVERRIDE       PASSED" /
    # "WITHOUT EMER."). Above it, the measure block: the measure and its author on the left,
    # the title on the right. A vote on no measure (a rules motion) leaves it blank, and a
    # motion on an amendment prints '*'.
    end = first_summary
    while end > leg_line and not rest[end - 1].strip():
        end -= 1
    start = end
    while start > leg_line + 1 and rest[start - 1].strip():
        start -= 1
    action_lines = rest[start:end]
    if not action_lines:
        raise ShapeChanged("a roll call with no action")
    action = " ".join(" ".join(x[: _LEFT + 20].split()) for x in action_lines).strip()
    outcome = " ".join(" ".join(x[_LEFT + 20 :].split()) for x in action_lines).strip()
    above = [x for x in rest[leg_line + 1 : start] if x.strip()]
    first = above[0][_LEFT : _LEFT + 20].strip() if above else ""
    measure: str | None = first if re.fullmatch(r"[A-Z]+\d+", first) else None
    if first and measure is None and first != "*":
        raise ShapeChanged(f"roll call measure {first!r}")
    counts: dict[str, int] = {}
    extras: list[str] = []
    for line in rest[first_summary : first_summary + 4]:
        m = _SUMMARY_LINE.match(line)
        if m is None:
            raise ShapeChanged(f"roll call summary line {line!r}")
        counts[_SUMMARY[m[1]]] = int(m[2])
        extras.append(m[3])
    rcs = re.fullmatch(r"RCS#\s*(\d+)", extras[0])
    if rcs is None:
        raise ShapeChanged(f"roll call number {extras[0]!r}")
    try:
        voted_at = datetime.strptime(f"{extras[1]} {extras[2]}", "%m/%d/%Y %I:%M %p")
    except ValueError:
        raise ShapeChanged(f"roll call date and time {extras[1]!r} {extras[2]!r}") from None
    # Each position's block: its heading, then lines of names until the next heading.
    casts: list[tuple[str, CastPosition]] = []
    printed: dict[str, int] = {}
    vacancies = 0
    current: CastPosition | None = None
    for line in rest[first_summary + 4 :]:
        block = _BLOCK.match(line)
        if block is not None:
            label = " ".join(block[1].split())
            if label == "VACANCY":
                vacancies = int(block[2])
                current = None
                continue
            if label not in _POSITIONS:
                raise ShapeChanged(f"roll call position {label!r}")
            current = _POSITIONS[label]
            printed[current] = printed.get(current, 0) + int(block[2])
            continue
        if not line.strip():
            continue
        if current is None:
            raise ShapeChanged(f"names outside a position block: {line.strip()!r}")
        casts.extend((name, current) for name in _names(line))
    # The vote-sums check: the summary, the block headings, and the names agree.
    named: dict[str, int] = {}
    for cast in casts:
        named[cast[1]] = named.get(cast[1], 0) + 1
    for position in set(counts) | set(printed) | set(named):
        want = counts.get(position, 0)
        if printed.get(position, 0) != want or named.get(position, 0) != want:
            raise ShapeChanged(
                f"roll call {rcs[1]} {position}: summary {want}, heading "
                f"{printed.get(position, 0)}, names {named.get(position, 0)}"
            )
    if extras[3] and extras[3] != rcs[1]:
        raise ShapeChanged(f"roll call numbers {rcs[1]} and {extras[3]} differ")
    return RollCall(
        rcs=int(rcs[1]),
        session=session,
        legislature=int(legislature[1]),
        measure=measure,
        action=action,
        outcome=outcome,
        voted_at=voted_at.replace(tzinfo=ZoneInfo(TZ)),
        counts=counts,
        casts=tuple(casts),
        vacancies=vacancies,
    )


# --- as a VoteSnap -----------------------------------------------------------------------------


def ok_motion_kind(action: str) -> str:
    """The Oklahoma House's floor actions first, then the shared rules.

    * THIRD READING is passage in the house of origin or the second house; FOURTH READING is
      final passage again after the measure comes back amended or from conference.
    * An EMERGENCY vote is on the emergency clause alone (art. 5, sec. 58): 'other'.
    * VETO OVERRIDE is an override; RECONSIDER is a motion to reconsider.
    * CONFERENCE COMMITTEE REPORT and ADOPT CONFERENCE are passage; CONCUR or ADOPT ... SENATE
      AMENDMENTS is concurrence."""
    a = " ".join(action.upper().split())
    if "VETO" in a or "OVERRIDE" in a:
        return "override"
    if "RECONSIDER" in a:
        return "reconsider"
    if a.startswith("EMERGENCY") or a == "EMER.":
        return "other"
    if "READING" in a:
        return "passage"
    if "CONFERENCE" in a or "CCR" in a.split():
        return "passage"
    if "CONCUR" in a or ("SENATE" in a and "AMEND" in a):
        return "concurrence"
    return motion_kind(action)


def threshold(action: str) -> str:
    """What the roll call needs. Passage needs a majority of the members elected (art. 5, sec.
    34); the emergency clause two-thirds of the members elected (art. 5, sec. 58); a veto
    override two-thirds of the members elected (art. 6, sec. 11), but three-fourths for a
    measure with an emergency clause, which the threshold list has no value for: 'other'. A
    revenue bill's passage needs three-fourths (art. 5, sec. 33) and the file does not say
    which bills raise revenue, so passage stays a majority of the members elected."""
    a = " ".join(action.upper().split())
    if "VETO" in a or "OVERRIDE" in a:
        return "two_thirds_elected" if "WITHOUT EMER" in a else "other"
    if a.startswith("EMERGENCY") or a == "EMER.":
        return "two_thirds_elected"
    return "majority_elected"


def source_key(legislature: int, rcs: int) -> str:
    return f"{SOURCE}:{legislature}:{rcs}"


def vote_snap(roll: RollCall, person: dict[str, str | None]) -> VoteSnap:
    """One roll call as a VoteSnap. `person` maps a printed name to a core.people id."""
    kind = ok_motion_kind(roll.action)
    outcome = roll.outcome.upper()
    passed = "pass" if "PASS" in outcome or "ADOPT" in outcome else None
    return VoteSnap(
        source_key=source_key(roll.legislature, roll.rcs),
        chamber_id=CHAMBER,
        voted_on=roll.voted_at.date(),
        voted_at=roll.voted_at,
        motion=roll.motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, roll.motion),  # type: ignore[arg-type]
        threshold=threshold(roll.action),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=("fail" if "FAIL" in outcome else passed) or result(roll.motion),  # type: ignore[arg-type]
        reported_counts=dict(roll.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, person_id=person.get(name), source_member_id=name)
            for name, pos in roll.casts
        ),
    )
