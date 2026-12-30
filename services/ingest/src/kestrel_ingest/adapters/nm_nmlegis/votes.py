"""New Mexico roll call PDFs (K-147, decision 0382, spec section 15, AGENTS.md rule 9).

Both chambers print one roll call per PDF in the session's `votes` folder: a heading, a grid of
members in two columns, an X under each member's position, and the totals.

* **House** (`HB0009HVOTE.PDF`): 'DATE:01/30/2026 4:59:43 PM', 'RCS# 25', the measure ('HB 9/a',
  'HAFC/HB 2,& 3'), the motion in spaced capitals ('F I N A L  P A S S A G E'), the counts
  ('YEAS: 40 NAYS: 29 PNV: 0 EXCUSED: 1 ABSENT: 0'), then columns YEA, NAY, PNV (present, not
  voting), EXC and ABSENT. An X with a star is a vote from the virtual console.
* **Senate** (`HB0009SVOTE.PDF`, `HB0009FS1.PDF`, `010.084.PDF`): 'DATE: 02/03/26', 'RCS# 47', the
  measure in words ('HOUSE BILL 9, AS AMENDED', 'SENATE FLOOR AMENDMENT #2 (TOWNSEND) 233773.1 TO
  HOUSE BILL 9'), columns YES, NO, ABS, EXC and REC (recused), the totals ('TOTAL => 24 15 2 1 0')
  and the result ('PASSED: 24-15', 'FAILED TO PASS: 19-20').

The grid is read from pypdf's layout text, where each character sits at its printed position: an
X belongs to the column heading nearest it. The roll call names its own measure, and the vote
belongs to that measure, whatever the file is called: the House files the one roll call on HB 2
and HB 3 twice, and a Senate roll call may be named by legislative day and number only
(`010.084.PDF`). A chamber numbers its roll calls once a session ('RCS#'), so the vote's key is
the year, the chamber and that number, and a copy filed under a second name is the same vote.

Yes, Yea and Y become aye (rule 9). The casts are checked against the printed counts (spec
section 6, vote sums): a roll call whose X's do not add up keeps its counts and drops its casts,
with `count_failed`, so its alerts wait for review.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.nm_nmlegis.listing import _TYPE_ALT, TYPES, ShapeChanged

MOUNTAIN = ZoneInfo("America/Denver")
CHAMBERS = {"H": "nm-lower", "S": "nm-upper"}

# Column heading -> (reported-count label, cast position). The labels are the committer's
# (pipeline.commit._COUNT_POSITIONS); a recusal is a member present who does not vote.
_HOUSE_COLUMNS = {
    "YEA": ("aye", "aye"),
    "NAY": ("nay", "nay"),
    "PNV": ("not voting", "not_voting"),
    "EXC": ("excused", "excused"),
    "ABSENT": ("absent", "absent"),
}
_SENATE_COLUMNS = {
    "YES": ("aye", "aye"),
    "NO": ("nay", "nay"),
    "ABS": ("absent", "absent"),
    "EXC": ("excused", "excused"),
    "REC": ("present", "present"),
}
_HOUSE_COUNTS = re.compile(
    r"YEAS:\s*(\d+)\s+NAYS:\s*(\d+)\s+PNV:\s*(\d+)\s+EXCUSED:\s*(\d+)\s+ABSENT:\s*(\d+)"
)
_SENATE_COUNTS = re.compile(r"TOTAL\s*=>\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)")
_RCS = re.compile(r"RCS#\s*(\d+)")
_HOUSE_DATE = re.compile(
    r"DATE:\s*(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})\s*([AP]M)"
)
_SENATE_DATE = re.compile(r"DATE:\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
_RESULT = re.compile(r"^(PASSED|FAILED TO PASS|FAILED|ADOPTED|NOT ADOPTED)\b", re.M)
_RUN = re.compile(r"\S+(?: \S+)*")  # a run of text: words split by single spaces
_MARK = re.compile(r"^X\*?$")
_STOP = re.compile(r"TOTAL\s*=>|CERTIFIED CORRECT|via Virtual Voting|^\(Speaker\)")
_HEADINGS = (
    "OFFICIAL ROLL CALL",
    "NEW MEXICO",
    "LEGISLATURE",
    "SECOND SESSION",
    "FIRST SESSION",
    "LEGISLATIVE DAY",
    "RCS#",
    "YEAS:",
)

# A measure in words, 'HOUSE BILL 9' or 'HOUSE BILLS 2 AND 3', or in short, 'HB 2,& 3'.
_LONG_TYPES = {v: k for k, v in TYPES.items()}
_LONG = re.compile(
    r"\b("
    + "|".join(t.replace(" ", r"\s+") for t in sorted(_LONG_TYPES, key=len, reverse=True))
    + r")S?\s+(\d+)",
    re.I,
)
_SHORT = re.compile(rf"(?:^|/|\s)({_TYPE_ALT})\s*(\d+)\b")


@dataclass(frozen=True)
class Cast:
    name: str
    position: str  # aye, nay, present, not_voting, excused, absent


@dataclass(frozen=True)
class RollCall:
    chamber: str  # 'H' or 'S'
    sequence: int  # RCS#
    voted_on: date
    voted_at: datetime | None  # the House prints the time; the Senate only the day
    measure: tuple[str, int] | None  # the measure the roll call names
    title: str  # the measure line(s) as printed
    motion: str  # 'Final Passage', or the Senate's measure line
    result: str | None  # 'pass' or 'fail' when printed
    counts: dict[str, int]  # reported-count label -> number, as printed
    casts: tuple[Cast, ...]
    count_failed: bool

    @property
    def chamber_id(self) -> str:
        return CHAMBERS[self.chamber]

    def source_key(self, source: str, year: int) -> str:
        return f"{source}:{year}:{self.chamber}:{self.sequence}"


def layout_text(body: bytes) -> list[str]:
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        pages = [p.extract_text(extraction_mode="layout") or "" for p in reader.pages]
    except Exception as e:  # noqa: BLE001 - any PDF error is a shape change
        raise ShapeChanged(f"roll call PDF: unreadable ({type(e).__name__}: {e})") from e
    if not pages:
        raise ShapeChanged("roll call PDF: no pages")
    return [line.rstrip() for page in pages for line in page.splitlines()]


def measure_named(text: str) -> tuple[str, int] | None:
    """The measure a roll call names: in words, the last one ('... FOR SENATE BILL 96'), else
    the short form ('HAFC/HB 2,& 3' -> HB 2: a merged measure is voted as its first)."""
    long = _LONG.findall(text)
    if long:
        words, number = long[-1]
        return _LONG_TYPES[" ".join(words.upper().split())], int(number)
    short = _SHORT.search(text)
    if short:
        return short[1], int(short[2])
    return None


def _columns(line: str, names: dict[str, tuple[str, str]]) -> list[tuple[float, str]]:
    """The heading line's column labels with the centre of each, left to right."""
    out = []
    for m in _RUN.finditer(line):
        for w in re.finditer(r"\S+", m[0]):
            if w[0] in names:
                start = m.start() + w.start()
                out.append((start + len(w[0]) / 2, w[0]))
    return out


def _grid(
    lines: list[str], start: int, names: dict[str, tuple[str, str]]
) -> tuple[list[Cast], bool]:
    """Read the member rows after the heading line at `start`. Returns the casts and whether
    every row read cleanly (each name with exactly one X under its own half's headings)."""
    columns = _columns(lines[start], names)
    if len(columns) != 2 * len(names):
        raise ShapeChanged(f"roll call PDF: column headings {lines[start].strip()!r}")
    half = len(names)
    casts: list[Cast] = []
    clean = True
    for line in lines[start + 1 :]:
        if _STOP.search(line):
            break
        if not line.strip():
            continue
        runs = [(m.start(), m[0]) for m in _RUN.finditer(line)]
        # A name and its X are split by two spaces or more; a name keeps its single spaces.
        name: tuple[int, str] | None = None
        seen = 0
        for pos, text in runs:
            if _MARK.match(text):
                if name is None:
                    clean = False
                    continue
                centre = pos + len(text) / 2
                col = min(range(len(columns)), key=lambda i: abs(columns[i][0] - centre))
                if (col >= half) != (seen == 2):
                    clean = False  # the X sits under the other member's headings
                casts.append(Cast(name[1], names[columns[col][1]][1]))
                name = None
            else:
                if name is not None:
                    clean = False  # a name with no X
                name = (pos, text)
                seen += 1
        if name is not None:
            clean = False
    return casts, clean


def _house_motion(lines: list[str], measure_line: int, counts_line: int) -> str:
    words = [ln.strip() for ln in lines[measure_line + 1 : counts_line] if ln.strip()]
    text = " ".join(words)
    # 'F I N A L  P A S S A G E' -> 'FINAL PASSAGE'
    spaced = re.fullmatch(r"(?:[A-Z&] ?)+(?:\s{2,}(?:[A-Z&] ?)+)*", text)
    if spaced:
        text = " ".join(w.replace(" ", "") for w in re.split(r"\s{2,}", text))
    return text.title() or "Roll call"


def parse_roll_call(body: bytes) -> RollCall:
    lines = layout_text(body)
    text = "\n".join(lines)
    if "HOUSE OF REPRESENTATIVES" in text:
        chamber = "H"
    elif "STATE SENATE" in text:
        chamber = "S"
    else:
        raise ShapeChanged("roll call PDF: names no chamber")
    rcs = _RCS.search(text)
    if not rcs:
        raise ShapeChanged("roll call PDF: no RCS#")
    names = _HOUSE_COLUMNS if chamber == "H" else _SENATE_COLUMNS
    heading = next(
        (i for i, ln in enumerate(lines) if len(_columns(ln, names)) == 2 * len(names)),
        None,
    )
    if heading is None:
        raise ShapeChanged("roll call PDF: no column headings")
    # The measure: the lines after the RCS# line and before the motion, counts or headings.
    rcs_line = next(i for i, ln in enumerate(lines) if _RCS.search(ln))
    if chamber == "H":
        counts_m = _HOUSE_COUNTS.search(text)
        if not counts_m:
            raise ShapeChanged("roll call PDF: no House counts")
        counts_line = next(i for i, ln in enumerate(lines) if _HOUSE_COUNTS.search(ln))
        when = _HOUSE_DATE.search(text)
        if not when:
            raise ShapeChanged("roll call PDF: no House date")
        hour = int(when[4]) % 12 + (12 if when[7] == "PM" else 0)
        stamp = datetime(
            int(when[3]),
            int(when[1]),
            int(when[2]),
            hour,
            int(when[5]),
            int(when[6]),
            tzinfo=MOUNTAIN,
        )
        voted_at: datetime | None = stamp
        voted_on = stamp.date()
        body_lines = [i for i in range(rcs_line + 1, counts_line) if lines[i].strip()]
        if not body_lines:
            raise ShapeChanged("roll call PDF: no House measure line")
        title = lines[body_lines[0]].strip()
        motion = _house_motion(lines, body_lines[0], counts_line)
        result = None
        values = [int(n) for n in counts_m.groups()]
    else:
        counts_m = _SENATE_COUNTS.search(text)
        if not counts_m:
            raise ShapeChanged("roll call PDF: no Senate totals")
        when_s = _SENATE_DATE.search(text)
        if not when_s:
            raise ShapeChanged("roll call PDF: no Senate date")
        year = int(when_s[3])
        voted_on = date(year + 2000 if year < 100 else year, int(when_s[1]), int(when_s[2]))
        voted_at = None
        title = " ".join(
            ln.strip()
            for ln in lines[rcs_line + 1 : heading]
            if ln.strip() and not any(h in ln for h in _HEADINGS)
        )
        if not title:
            raise ShapeChanged("roll call PDF: no Senate measure line")
        motion = title
        found = _RESULT.search(text[counts_m.end() :])
        result = None
        if found:
            result = "pass" if found[1] in ("PASSED", "ADOPTED") else "fail"
        values = [int(n) for n in counts_m.groups()]
    labels = [label for label, _ in names.values()]
    counts = dict(zip(labels, values, strict=True))
    casts, clean = _grid(lines, heading, names)
    tally: dict[str, int] = {}
    for c in casts:
        tally[c.position] = tally.get(c.position, 0) + 1
    by_label = {label: position for label, position in names.values()}
    ok = clean and all(tally.get(by_label[k], 0) == n for k, n in counts.items())
    ok = ok and sum(tally.values()) == sum(counts.values())
    return RollCall(
        chamber=chamber,
        sequence=int(rcs[1]),
        voted_on=voted_on,
        voted_at=voted_at,
        measure=measure_named(title),
        title=title,
        motion=motion,
        result=result,
        counts=counts,
        casts=tuple(casts) if ok else (),
        count_failed=not ok,
    )
