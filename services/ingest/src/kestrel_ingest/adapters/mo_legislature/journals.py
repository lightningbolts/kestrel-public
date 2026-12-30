"""Parse the Missouri House and Senate journals into roll calls with members' names (K-350,
decision 0421).

Each journal is one PDF per legislative day. Every floor roll call follows a sentence that ends
"by the following vote:", and prints one block per position with the printed count:

* House (`jrnNNN.pdf`): `AYES: 141`, then the names in columns split by two or more spaces,
  then `NOES: 005`, `PRESENT: 001`, `ABSENT WITH LEAVE: 008` and `VACANCIES: 005` (a count, no
  names). A member who shares a family name is printed with the district ("Jones 12"), which
  is stored as "Jones (12)" so the shared name matcher narrows to that district's member.
* Senate (`RDay....pdf`): `YEAS—Senators`, then the names split by single spaces, closed by
  `—21`; `NAYS—Senator Lewis —1`; `Absent—Senators —None`; `Absent with leave`, `Vacancies` and
  sometimes `Excused from voting`. A shared family name carries the district: "Brown (16)".

Positions say aye and nay (AGENTS.md rule 9): AYES and YEAS are aye, NOES and NAYS nay,
PRESENT present, ABSENT WITH LEAVE excused, ABSENT absent, and "Excused from voting" (a member
the body excused from one question) not voting. Vacancies are seats, not members: they are
neither counted nor cast.

The committee reports in the House journal print a committee's vote as "Ayes (8): ..." with no
"following vote" block, and are left out: the score map reads floor votes.

The bill a roll call is on is the last bill the motion sentence names ("On motion of
Representative Owen, HB 2898 was read the third time and passed by the following vote:"; "SS for
SCS for HCS for HB 2002" is HB 2002); a motion that names none ("SA 2 failed of adoption") is on
the last bill named since the roll call before it, else on that roll call's bill. A roll call on
the journal itself ("The Journal of the forty-fifth day was approved") has no bill. The runner
only attaches a roll call to a stored vote on that bill with the same chamber, date, ayes and
nays, so a wrong guess attaches nothing.

The vote-sum check (spec section 12): names that do not add up to a printed count keep the
counts, get no casts, and mark the roll call (`count_failed`); no cast is ever invented.
"""

from __future__ import annotations

import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime

import pypdf

from kestrel_ingest.adapters.mo_legislature.endpoints import LOWER, UPPER
from kestrel_ingest.adapters.mo_legislature.parse import BillRef, ShapeChanged
from kestrel_ingest.snapshot import CastSnap

# printed label (lower case) -> (reported_counts key, cast position); None: a seat count only
_POSITION: dict[str, tuple[str, str] | None] = {
    "ayes": ("aye", "aye"),
    "yeas": ("aye", "aye"),
    "noes": ("nay", "nay"),
    "nays": ("nay", "nay"),
    "present": ("present", "present"),
    "absent with leave": ("excused", "excused"),
    "absent": ("absent", "absent"),
    "excused from voting": ("not voting", "not_voting"),
    "vacancies": None,
    "vacancy": None,
}

_ANCHOR = re.compile(r"following\s+vote\s*:", re.I)
_HOUSE_BLOCK = re.compile(
    r"^\s*(AYES|NOES|PRESENT|ABSENT WITH LEAVE|ABSENT|VACANCIES)\s*:\s*(\d+)\s*$"
)
_SENATE_BLOCK = re.compile(
    r"^\s*(YEAS|NAYS|Present|Absent with leave|Absent|Vacancies|Excused from voting)\s*—\s*(.*)$"
)
_SENATE_END = re.compile(r"—\s*(\d+|None)\s*$")
_CELL_GAP = re.compile(r"\s{2,}")
_HOUSE_DISTRICT = re.compile(r"^(.*\D)\s+(\d{1,3})$")  # "Jones 12"
# A page's running head: "1562 Journal of the House", "Forty-sixth Day–Thursday, April 2, 2026
# 1561", "Journal of the Senate 1094", "1065 Fifty-Fourth Day - Wednesday, April 22, 2026".
_HEAD = re.compile(
    r"^\s*(\d+\s+Journal of the (House|Senate)|Journal of the (House|Senate)\s+\d+"
    r"|\d*\s*[A-Za-z-]+ Day\s*[–—-]\s*\w+day, \w+ \d{1,2}, \d{4}\s*\d*)\s*$"
)
_DAY = re.compile(
    r"DAY\s*[,–—-]\s*(?:MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)\s*,\s*"
    r"([A-Z]+)\s+(\d{1,2})\s*,\s*(\d{4})"
)
_SHORT = r"(HJR|SJR|HCR|SCR|HB|SB|HR|SR)s?\s+(\d+)\b"
_LONG = (
    r"(HOUSE|SENATE)\s+(BILL|JOINT RESOLUTION|CONCURRENT RESOLUTION|RESOLUTION)S?"
    r"\s+NOS?\.\s*(\d+)"
)
_BILL = re.compile(rf"\b(?:{_SHORT}|{_LONG})")
_LONG_TYPE = {
    "BILL": "B",
    "JOINT RESOLUTION": "JR",
    "CONCURRENT RESOLUTION": "CR",
    "RESOLUTION": "R",
}
_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "st", "no", "nos", "sen", "rep", "jr", "sr"}


@dataclass(frozen=True)
class RollCall:
    chamber_id: str
    voted_on: date
    bill: BillRef | None  # None: a roll call on no bill (the journal's approval)
    motion: str  # the sentence before the vote, as printed
    ordinal: int  # the bill's nth roll call in this journal
    counts: dict[str, int]
    casts: tuple[CastSnap, ...]
    count_failed: bool
    day_seq: int  # across all bills in this journal

    @property
    def source_key(self) -> str:
        code = "H" if self.chamber_id == LOWER else "S"
        bill = f"{self.bill.bill_type}{self.bill.number}" if self.bill else "none"
        return f"mo-journal/{code}/{self.voted_on:%Y%m%d}/{bill}/{self.ordinal}"


def journal_text(body: bytes) -> tuple[str, list[str]]:
    """The first page's text (for the date) and the journal's lines without running heads."""
    if not body.startswith(b"%PDF"):
        raise ShapeChanged("not a PDF")
    reader = pypdf.PdfReader(io.BytesIO(body))
    first = ""
    lines: list[str] = []
    for n, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if n == 0:
            first = text
        lines.extend(line.rstrip() for line in text.splitlines() if not _HEAD.match(line))
    return first, lines


def journal_day(first_page: str) -> date:
    m = _DAY.search(" ".join(first_page.split()).upper())
    if m is None:
        raise ShapeChanged("no day heading on the journal's first page")
    return datetime.strptime(f"{m[1].title()} {m[2]} {m[3]}", "%B %d %Y").date()


def bills_named(text: str) -> list[BillRef]:
    out: list[BillRef] = []
    for m in _BILL.finditer(" ".join(text.split())):
        if m[1]:
            out.append(BillRef(m[1], int(m[2])))
        else:
            out.append(BillRef(m[3][0] + _LONG_TYPE[m[4]], int(m[5])))
    return out


def _motion(window: str) -> str:
    """The last sentence of `window`, which ends at the anchor."""
    text = " ".join(window.split())
    start = 0
    for m in re.finditer(r"[.!?]\s+(?=[A-Z])", text[:-1]):
        word = re.findall(r"(\w+)$", text[: m.start()])
        if word and word[0].lower() in _ABBREVIATIONS:
            continue
        start = m.end()
    return text[start:]


def _house_name(name: str) -> str:
    # A piece that starts in lower case is the end of a word the text split ("By rnes",
    # "Warw ick"), and "Mc"/"Mac" alone starts one ("Mc Gaugh").
    name = re.sub(r"(?<=\w) (?=[a-z])|\b(?<=Mc) |\b(?<=Mac) (?=[A-Z])", "", name)
    m = _HOUSE_DISTRICT.match(name)
    return f"{m[1].strip()} ({m[2]})" if m else name


def _same_spelling(roll_calls: list[RollCall]) -> list[RollCall]:
    """A name the text split differently in one roll call ("Mc Gaugh") takes the form the
    journal prints most often for the same letters ("McGaugh")."""
    seen: dict[str, Counter[str]] = defaultdict(Counter)
    for rc in roll_calls:
        for c in rc.casts:
            seen[re.sub(r"\s", "", c.name_raw).lower()][c.name_raw] += 1
    usual = {k: forms.most_common(1)[0][0] for k, forms in seen.items()}
    return [
        replace(
            rc,
            casts=tuple(
                c.model_copy(update={"name_raw": usual[re.sub(r"\s", "", c.name_raw).lower()]})
                for c in rc.casts
            ),
        )
        for rc in roll_calls
    ]


def _senate_names(text: str) -> list[str]:
    """Names split by single spaces; a "(16)" belongs to the name before it."""
    names: list[str] = []
    for token in text.split():
        if names and re.fullmatch(r"\(\d+\)", token):
            names[-1] = f"{names[-1]} {token}"
        else:
            names.append(token)
    return names


def _blocks(
    lines: list[str], i: int, chamber_id: str
) -> tuple[list[tuple[str, int, list[str]]], int]:
    """The position blocks from line i: (label, printed count, names). Stops at the first
    non-blank line that opens no block."""
    out: list[tuple[str, int, list[str]]] = []
    house = chamber_id == LOWER
    while i < len(lines):
        while i < len(lines) and not lines[i].strip():
            i += 1
        if i >= len(lines):
            break
        if house:
            m = _HOUSE_BLOCK.match(lines[i])
            if m is None:
                break
            count = int(m[2])
            i += 1
            names: list[str] = []
            if _POSITION[m[1].lower()] is not None and count:
                while i < len(lines):
                    line = lines[i]
                    if not line.strip():
                        i += 1
                        continue
                    if _HOUSE_BLOCK.match(line) or len(names) >= count:
                        break
                    names.extend(_house_name(c) for c in _CELL_GAP.split(line.strip()) if c)
                    i += 1
            out.append((m[1].lower(), count, names))
            continue
        m = _SENATE_BLOCK.match(lines[i])
        if m is None:
            break
        text = f"—{m[2]}"  # the dash after the label may also close the block ("Vacancies—None")
        i += 1
        while _SENATE_END.search(text) is None and i < len(lines):
            if _SENATE_BLOCK.match(lines[i]):
                break  # a block that never printed its count
            text = f"{text} {lines[i].strip()}"
            i += 1
        end = _SENATE_END.search(text)
        if end is None:
            raise ShapeChanged(f"a Senate vote block with no count: {text[:60]!r}")
        count = 0 if end[1] == "None" else int(end[1])
        body = re.sub(r"^—\s*Senators?\b", "", text[: end.start()]).strip()
        out.append((m[1].lower(), count, _senate_names(body)))
    return out, i


def parse_journal(body: bytes, chamber_id: str) -> tuple[date, list[RollCall]]:
    """The journal's day and every floor roll call in it."""
    if chamber_id not in (LOWER, UPPER):
        raise ValueError(chamber_id)
    first, lines = journal_text(body)
    day = journal_day(first)
    joined = "\n".join(lines)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    out: list[RollCall] = []
    seen: dict[BillRef, int] = {}
    window_start = 0
    last_bill: BillRef | None = None
    for m in _ANCHOR.finditer(joined):
        # the line after the anchor's line
        i = next(k for k in range(len(lines)) if offsets[k + 1] > m.end())
        blocks, end_line = _blocks(lines, i + 1, chamber_id)
        if not blocks:
            continue  # a vote with no roll call printed (a committee report's "Ayes (8):")
        window = joined[window_start : m.end()]
        window_start = offsets[end_line] if end_line < len(lines) else len(joined)
        motion = _motion(window)
        named = bills_named(motion) or bills_named(window)
        bill: BillRef | None = named[-1] if named else last_bill
        if re.search(r"\bJournal\b", motion):
            bill = None
        counts: dict[str, int] = {}
        casts: list[CastSnap] = []
        failed = False
        for label, count, names in blocks:
            position = _POSITION[label]
            if position is None:
                continue
            key, cast = position
            counts[key] = counts.get(key, 0) + count
            failed = failed or len(names) != count
            casts.extend(CastSnap(name_raw=n, position=cast) for n in names)  # type: ignore[arg-type]
        ordinal = 0
        if bill is not None:
            last_bill = bill
            seen[bill] = ordinal = seen.get(bill, 0) + 1
        out.append(
            RollCall(
                chamber_id,
                day,
                bill,
                motion,
                ordinal,
                counts,
                () if failed else tuple(casts),
                failed,
                len(out) + 1,
            )
        )
    return day, _same_spelling(out)


# --- the Senate's journal list ------------------------------------------------------------------

_LIST_LINK = re.compile(r'<a href="(/\d\dinfo/Journals/[^"]+\.pdf)"', re.I)


def parse_senate_list(body: bytes) -> list[str]:
    """The journal PDFs the Senate's list links, as site paths, in page order, each once (none
    for a year that has not convened). A
    card with no day yet links a placeholder file ('RDay21.pdf' with no date) that is listed
    too; the runner skips what it cannot read."""
    text = body.decode("utf-8", "replace")
    if 'id="SelectedYear"' not in text:
        raise ShapeChanged("the Senate journal list has no year selector")
    if "journal-entry-card" not in text:
        return []  # a year before its session convenes: the page lists no day yet
    out: list[str] = []
    for m in _LIST_LINK.finditer(text):
        if m[1] not in out:
            out.append(m[1])
    return out
