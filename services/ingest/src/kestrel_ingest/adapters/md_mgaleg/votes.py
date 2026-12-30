"""Maryland roll call PDFs: the floor tally sheets and the committee voting records.

A floor sheet (`/2026RS/votes/house/0062.pdf`, `/2026RS/votes/senate/0034.pdf`) prints the
sequence number, the calendar date and time, the counts ('97 Yeas 30 Nays 3 Not Voting 0 Excused
11 Absent'), and one section of names per position ('Voting Yea - 97'). The names sit in five
columns; pypdf hands each name over as its own text segment, so a two-word name ('Palakovich
Carr', 'White Holland', 'Mr. President') stays whole.

A committee record (`/2026RS/votes_comm/hb0001_ent.pdf`) is a table: a member per row and a check
mark under Yea, Nay, Abstain, Excused, or Absent, then a Totals row. The check marks carry no
text of their own, so they are placed by their x position under the column headings (pypdfium2
character boxes).

Both are checked against their own printed counts (spec section 15, the vote sum check). A sheet
whose names do not add up keeps its counts and drops its casts, with `count_failed`, so its
alerts wait for review. A sheet whose shape changed raises `ShapeChanged`.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pypdf
import pypdfium2 as pdfium

from kestrel_ingest.adapters.md_mgaleg.history import ShapeChanged

TZ = "America/New_York"

# Floor sections, in the order the sheet prints them, and the cast position of each (rule 9).
_SECTIONS = (
    ("Voting Yea", "aye"),
    ("Voting Nay", "nay"),
    ("Not Voting", "not_voting"),
    ("Excused from Voting", "excused"),
    ("Excused (Absent)", "absent"),
)
_SECTION = re.compile(
    r"^(Voting Yea|Voting Nay|Not Voting|Excused from Voting|Excused \(Absent\)) - (\d+)$"
)
_COUNTS = re.compile(
    r"(\d+) Yeas (\d+) Nays (\d+) Not Voting (\d+) Excused (\d+) Absent", re.IGNORECASE
)
_SEQ = re.compile(r"SEQ NO\. (\d+)")
_WHEN = re.compile(
    r"Calendar Date: ([A-Z][a-z]{2}) (\d{1,2}), (\d{4}) (\d{1,2}):(\d{2}) \((AM|PM)\)"
)
_MONTHS = {
    m: i for i, m in enumerate(("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec").split(), 1)
}
_END = "* Indicates Vote Change"
_WATERMARK = re.compile(r"^-\s*COPY\s*-$")  # a reprinted sheet's stamp
# A reprinted House sheet can hand the stamp over joined to the closing line ("COPY - *
# Indicates Vote Change", decision 0427): that line still ends the names.
_STAMPED_END = re.compile(r"^-?\s*COPY\s*-?\s*" + re.escape(_END))


@dataclass(frozen=True)
class Cast:
    name: str
    position: str  # aye, nay, present, not_voting, excused, absent


@dataclass(frozen=True)
class Sheet:
    """One parsed roll call PDF."""

    chamber: str  # 'house', 'senate', or 'committee' (the history row names its chamber)
    voted_on: date
    voted_at: datetime | None
    counts: dict[str, int]  # by cast position, as printed
    casts: tuple[Cast, ...]
    count_failed: bool  # the names did not add up to the counts: casts dropped
    final_action: str | None = None  # a committee record's 'Final Action' code ('FWA')
    sequence: int | None = None  # a floor sheet's 'SEQ NO.'


def _segments(body: bytes) -> list[list[str]]:
    """The first page's text as lines, each a list of the text segments pypdf reports."""
    reader = pypdf.PdfReader(io.BytesIO(body))
    if not reader.pages:
        raise ShapeChanged("a roll call PDF with no pages")
    lines: list[list[str]] = [[]]

    def visit(text: str, *_: Any) -> None:
        for i, piece in enumerate(text.split("\n")):
            if i:
                lines.append([])
            if piece.strip():
                lines[-1].append(" ".join(piece.split()))

    for page in reader.pages:
        page.extract_text(visitor_text=visit)
        lines.append([])
    return [line for line in lines if line]


def _when(text: str) -> tuple[date, datetime]:
    m = _WHEN.search(text)
    if not m:
        raise ShapeChanged("a floor roll call with no calendar date")
    hour = int(m[4]) % 12 + (12 if m[6] == "PM" else 0)
    at = datetime(int(m[3]), _MONTHS[m[1]], int(m[2]), hour, int(m[5]), tzinfo=ZoneInfo(TZ))
    return at.date(), at


def parse_floor(body: bytes) -> Sheet:
    lines = _segments(body)
    flat = [" ".join(line) for line in lines]
    text = "\n".join(flat)
    seq = _SEQ.search(text)
    counts_m = _COUNTS.search(text)
    if seq is None or counts_m is None:
        raise ShapeChanged("a floor roll call with no sequence number or counts")
    if "House of Delegates" in text:
        chamber = "house"
    elif "Senate of Maryland" in text:
        chamber = "senate"
    else:
        raise ShapeChanged("a floor roll call that names no chamber")
    voted_on, voted_at = _when(text)
    counts = dict(zip((p for _, p in _SECTIONS), (int(n) for n in counts_m.groups()), strict=True))

    casts: list[Cast] = []
    headed: dict[str, int] = {}
    position: str | None = None
    for line, joined in zip(lines, flat, strict=True):
        m = _SECTION.match(joined)
        if m:
            position = dict(_SECTIONS)[m[1]]
            headed[position] = int(m[2])
            continue
        if joined.startswith(_END) or _STAMPED_END.match(joined) or _WATERMARK.match(joined):
            position = None
            continue
        if position is not None:
            casts.extend(Cast(name.lstrip("*").strip(), position) for name in line)
    if set(headed) != set(counts):
        raise ShapeChanged("a floor roll call is missing a section heading")
    by_position = {p: sum(1 for c in casts if c.position == p) for p in counts}
    failed = by_position != counts or headed != counts
    return Sheet(
        chamber,
        voted_on,
        voted_at,
        counts,
        () if failed else tuple(casts),
        failed,
        sequence=int(seq[1]),
    )


# --- committee voting records ---------------------------------------------------------------------

_COLUMNS = (("Yea", "aye"), ("Nay", "nay"), ("Abstain", "present"), ("Excused", "excused"))
_COLUMNS_ABSENT = ("Absent", "absent")
_VOTE_DATE = re.compile(r"Vote Date:\s*(\d{1,2})/(\d{1,2})/(\d{4})")
_FINAL = re.compile(r"Final Action:\s*([A-Z]+)")
_TOTALS = re.compile(r"Totals\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)")
_CHECK = "✓"


def parse_committee(body: bytes) -> Sheet:
    doc = pdfium.PdfDocument(body)
    try:
        casts: list[Cast] = []
        texts: list[str] = []
        for page in doc:
            tp = page.get_textpage()
            n = tp.count_chars()
            text = tp.get_text_range()
            texts.append(text)
            casts.extend(_committee_page(tp, n, text))
        joined = "\n".join(texts)
    finally:
        doc.close()
    d = _VOTE_DATE.search(joined)
    totals = _TOTALS.search(joined)
    if d is None or totals is None:
        raise ShapeChanged("a committee voting record with no vote date or totals")
    positions = [p for _, p in (*_COLUMNS, _COLUMNS_ABSENT)]
    counts = dict(zip(positions, (int(n) for n in totals.groups()), strict=True))
    by_position = {p: sum(1 for c in casts if c.position == p) for p in positions}
    failed = by_position != counts
    final = _FINAL.search(joined)
    return Sheet(
        "committee",
        date(int(d[3]), int(d[1]), int(d[2])),
        None,
        counts,
        () if failed else tuple(casts),
        failed,
        final_action=final[1] if final else None,
    )


def _committee_page(tp: Any, n: int, text: str) -> list[Cast]:
    """The casts on one page: each check mark below the heading row, under the nearest
    column, on the row of the name at the left."""
    heading = tp.search("Name", match_case=True, match_whole_word=True).get_next()
    if heading is None:
        return []  # a continuation page with no table
    head_top = tp.get_charbox(heading[0])[1]
    columns: list[tuple[float, str]] = []
    for word, position in (*_COLUMNS, _COLUMNS_ABSENT):
        found = tp.search(word, match_case=True, match_whole_word=True).get_next()
        if found is None:
            raise ShapeChanged(f"a committee voting record with no {word} column")
        box = tp.get_charbox(found[0])
        columns.append((box[0], position))
    first_column = min(x for x, _ in columns)
    totals = tp.search("Totals", match_case=True).get_next()
    floor_y = tp.get_charbox(totals[0])[1] if totals else 0.0

    checks: list[tuple[float, float]] = []
    for i in range(n):
        if text[i] != _CHECK:
            continue
        left, bottom, right, top = tp.get_charbox(i)
        if bottom >= head_top - 2 or bottom <= floor_y + 2:
            continue  # the motion boxes above the table, or below the totals
        checks.append(((left + right) / 2, (bottom + top) / 2))
    out: list[Cast] = []
    for x, y in checks:
        # The member's name: the text left of the first column on the check mark's row.
        name = _member(tp.get_text_bounded(0, y - 7, first_column - 4, y + 7))
        if not name:
            raise ShapeChanged("a committee check mark on no member's row")
        position = min(columns, key=lambda c: abs(c[0] - x))[1]
        out.append(Cast(name, position))
    return out


def _member(name: str) -> str:
    """'Guyton, M., Vice' and 'Korman, M., Chair' as the member's name: 'Guyton, M.'."""
    return re.sub(r",?\s*(?:Vice|Chair)(?:\s.*)?$", "", " ".join(name.split()))
