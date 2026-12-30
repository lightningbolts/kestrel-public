"""Parse the Texas House and Senate journals into roll calls with members' names (K-354,
decision 0425).

The journals are static HTML pages, one per legislative day (and a continuation when a day runs
past midnight), each paragraph a `<div class="textpara">`; the page's `<title>` carries the date
("Tuesday, April 8, 2025 — 40th Day"):

* House (`journals.house.texas.gov/HJRNL/89R/HTML/89RDAY40FINAL.HTM`, continuation
  `89RDAY40CFINAL.HTM`; a called session is `891/HTML/89C1DAY01FINAL.HTM`). A record vote is one
  paragraph that ends in its tally, "CSHB 12, as amended, was passed to engrossment by (Record
  82):  149 Yeas, 0 Nays, 1 Present, not voting.", followed by one paragraph per list: "Yeas —",
  "Nays —", "Present, not voting —", "Absent —", "Absent, Excused —" and "Absent, Excused,
  Committee Meeting —", names split by semicolons ("Bell, C.; Bell, K."). The tally prints the
  yeas, the nays and the present-not-voting members (the Speaker, "Mr. Speaker(C)", is one of
  them); it never prints how many were absent or excused, so those are stored as casts and never
  as counts. The quorum calls ("a quorum was announced present (Record 4)") print no tally and are
  not votes.
* Senate (`journals.senate.texas.gov/SJRNL/89R/HTML/89RSJ04-08-F.HTM`, continuation
  `...-F1.HTM`; a called session is `891/HTML/89S1SJ08-08-F.HTM`). A record vote is a sentence
  "... by the following vote:  Yeas 27, Nays 3." (sometimes ", Present-not voting 1"), followed
  by "Yeas:", "Nays:", "Present-not voting:", "Absent:" and "Absent-excused:" lists split by
  commas ("Hancock, A. Hinojosa, J. Hinojosa"). The Senate prints the yeas only when someone voted
  nay; otherwise the yeas are every senator the lists leave out. A vote followed by "(Same as
  previous roll call)" prints no lists at all: its members voted as on the roll call before it.

Positions say aye and nay (AGENTS.md rule 9): Yeas are aye, Nays nay, "Present, not voting"
not_voting, "Absent" absent, and every "Absent, Excused" or "Absent-excused" list excused.

**The Senate's unnamed yeas.** The day's opening roll call ("The roll was called and the following
Senators were present: ..." and its "Absent-excused:" list) names all 31 senators. A vote that
lists no yeas gets one aye per senator on that roll whom none of its lists names, but only when
that comes to exactly the printed yeas; a "(Same as previous roll call)" vote takes the previous
roll call's casts when its yeas and nays are the same. A continuation journal opens with no roll
call, so the runner hands it the day's roll from the journal it continues.

The vote-sum check (spec section 12): names that do not add up to a printed count keep the
counts, get no casts, and mark the roll call (`count_failed`); no cast is ever invented.

The bill a roll call is on is the first bill its own paragraph names ("HB 912, as amended, was
passed"), else the bill of the last heading or paragraph that named one ("CSSB 1948 ON THIRD
READING", "Senator Perry moved ... CSSB 1948"). The runner attaches a roll call only to a stored
vote with the same chamber, date, ayes and nays, so a wrong guess attaches nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from html.parser import HTMLParser

from kestrel_ingest.adapters.tx_tlo.parse import LOWER, UPPER
from kestrel_ingest.snapshot import CastSnap


class ShapeChanged(ValueError):
    """The journal no longer looks as this parser expects."""


@dataclass(frozen=True)
class BillRef:
    bill_type: str  # 'HB', 'SJR'
    number: int


@dataclass(frozen=True)
class RollCall:
    chamber_id: str
    voted_on: date
    bill: BillRef | None
    motion: str  # the roll call's own paragraph, as printed
    ordinal: int  # its place among the journal's roll calls, from 1
    counts: dict[str, int]  # reported_counts: only what the tally prints
    casts: tuple[CastSnap, ...]
    count_failed: bool
    record: int | None = None  # the House's record vote number
    key: str = ""  # set by `keyed`

    @property
    def source_key(self) -> str:
        return self.key

    def keyed(self, session: str, stem: str) -> RollCall:
        """The roll call under its source key: the session, the journal's file name, and its
        place in the journal ('tx-journal/89R/89RDAY40FINAL/12')."""
        return replace(self, key=f"tx-journal/{session}/{stem}/{self.ordinal}")


@dataclass(frozen=True)
class Journal:
    chamber_id: str
    day: date
    roll_calls: list[RollCall]
    roster: tuple[str, ...]  # the Senate's opening roll call (every senator), else ()


# --- the page -----------------------------------------------------------------------------------


class _Paragraphs(HTMLParser):
    """The text of each `div.textpara` in order, and the page title. Text printed in white (an
    old way of drawing a space) counts as spaces."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.paragraphs: list[str] = []
        self._in_title = False
        self._depth = 0  # div nesting inside the open paragraph (0: none open)
        self._white = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "div":
            if self._depth:
                self._depth += 1
            elif "textpara" in (a.get("class") or "").split():
                self._depth = 1
                self._buf = []
        elif tag == "font" and (a.get("color") or "").lower() == "white":
            self._white += 1
        elif tag == "br" and self._depth:
            self._buf.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "div" and self._depth:
            self._depth -= 1
            if not self._depth:
                self.paragraphs.append(" ".join("".join(self._buf).split()))
        elif tag == "font" and self._white:
            self._white -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif self._depth:
            self._buf.append(" " * len(data) if self._white else data)


def page(body: bytes) -> tuple[str, list[str]]:
    p = _Paragraphs()
    p.feed(body.decode("utf-8", errors="replace"))
    p.close()
    return " ".join(p.title.split()), p.paragraphs


_TITLE_DAY = re.compile(r"\b([A-Z][a-z]+)\s+(\d{1,2}),?\s+(\d{4})\b")


def journal_day(title: str) -> date:
    m = _TITLE_DAY.search(title)
    if m is None:
        raise ShapeChanged(f"no date in the journal's title {title!r}")
    return datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%B %d %Y").date()


# --- bills --------------------------------------------------------------------------------------

_SHORT = r"\b(?:C\s?S)?(HJR|SJR|HCR|SCR|HB|SB|HR|SR)\s+(\d+)\b"
_LONG = r"\b(HOUSE|SENATE)\s+(BILL|JOINT\s+RESOLUTION|CONCURRENT\s+RESOLUTION|RESOLUTION)\s+(\d+)\b"
_BILL = re.compile(rf"{_SHORT}|{_LONG}")
_LONG_TYPE = {
    "BILL": "B",
    "JOINT RESOLUTION": "JR",
    "CONCURRENT RESOLUTION": "CR",
    "RESOLUTION": "R",
}


def first_bill(text: str) -> BillRef | None:
    m = _BILL.search(text)
    if m is None:
        return None
    if m[1]:
        return BillRef(m[1], int(m[2]))
    return BillRef(m[3][0] + _LONG_TYPE[" ".join(m[4].split())], int(m[5]))


# --- names --------------------------------------------------------------------------------------

_CHAIR = re.compile(r"\s*\(C\)$")


def _name(raw: str) -> str:
    """A printed name, without the period that closes its list ("Simmons."), but with an
    initial's ("Jones, J."). "(C)" marks the member in the chair: kept on the Speaker's title
    ("Mr. Speaker(C)", decision 0337), dropped from a member's name."""
    name = " ".join(raw.split())
    if name.endswith(".") and not re.search(r"(?:^|[\s,])[A-Z]\.$", name):
        name = name[:-1].strip()
    if _CHAIR.search(name) and not name.lower().startswith(("mr.", "madam", "speaker")):
        name = _CHAIR.sub("", name)
    return name


def house_names(text: str) -> list[str]:
    return [n for n in (_name(x) for x in text.split(";")) if n and n.lower() != "none"]


# A comma before a lone initial ends a Senate name ("Hancock, A. Hinojosa" is Hancock, then
# A. Hinojosa); a comma after one ("Davis, A.") is not how the Senate prints a shared name.
def senate_names(text: str) -> list[str]:
    return [n for n in (_name(x) for x in text.split(",")) if n and n.lower() != "none"]


# --- the House ----------------------------------------------------------------------------------

_HOUSE_TALLY = re.compile(r"\(Record\s+(\d+)\)\s*:\s*(.*)$", re.S)
_HOUSE_COUNT = re.compile(r"(\d+)\s+(Yeas?|Nays?|Present,\s*not\s+voting)\b", re.I)
_HOUSE_LIST = re.compile(r"^([A-Z][A-Za-z ,]*?)\s*—\s*(.*)$", re.S)
# list label -> cast position, and the reported_counts key of the tally's count for it
_HOUSE_LABELS: dict[str, tuple[str, str | None]] = {
    "yeas": ("aye", "aye"),
    "nays": ("nay", "nay"),
    "present, not voting": ("not_voting", "not voting"),
    "absent": ("absent", None),
    "absent, excused": ("excused", None),
    "absent, excused, committee meeting": ("excused", None),
}
_HOUSE_COUNT_KEY = {"yea": "aye", "yeas": "aye", "nay": "nay", "nays": "nay"}


def _house_counts(tally: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for n, label in _HOUSE_COUNT.findall(tally):
        key = _HOUSE_COUNT_KEY.get(label.lower(), "not voting")
        counts[key] = counts.get(key, 0) + int(n)
    return counts


def _checked(counts: dict[str, int], casts: list[CastSnap]) -> tuple[tuple[CastSnap, ...], bool]:
    """The casts when every printed count equals its position's names, else none and failed."""
    by_position: dict[str, int] = {}
    for c in casts:
        by_position[c.position] = by_position.get(c.position, 0) + 1
    position = {"aye": "aye", "nay": "nay", "not voting": "not_voting"}
    if all(by_position.get(position[k], 0) == n for k, n in counts.items()):
        return tuple(casts), False
    return (), True


def parse_house(title: str, paragraphs: list[str]) -> Journal:
    day = journal_day(title)
    out: list[RollCall] = []
    bill: BillRef | None = None
    i = 0
    while i < len(paragraphs):
        text = paragraphs[i]
        i += 1
        own = first_bill(text)
        m = _HOUSE_TALLY.search(text)
        counts = _house_counts(m[2]) if m else {}
        if m is None or "aye" not in counts or "nay" not in counts:
            if own is not None:
                bill = own
            continue
        bill = own or bill
        casts: list[CastSnap] = []
        while i < len(paragraphs):
            lm = _HOUSE_LIST.match(paragraphs[i])
            label = " ".join(lm[1].split()).lower() if lm else ""
            if lm is None or label not in _HOUSE_LABELS:
                break
            pos = _HOUSE_LABELS[label][0]
            casts += [CastSnap(name_raw=n, position=pos) for n in house_names(lm[2])]  # type: ignore[arg-type]
            i += 1
        kept, failed = _checked(counts, casts)
        out.append(
            RollCall(
                chamber_id=LOWER,
                voted_on=day,
                bill=bill,
                motion=text,
                ordinal=len(out) + 1,
                counts=counts,
                casts=kept,
                count_failed=failed,
                record=int(m[1]),
            )
        )
    return Journal(LOWER, day, out, ())


# --- the Senate ---------------------------------------------------------------------------------

_SENATE_TALLY = re.compile(
    r"following\s+vote\s*:\s*Yeas\s+(\d+)\s*,\s*Nays\s+(\d+)"
    r"(?:\s*,\s*Present[-\s]+not\s+voting\s+(\d+))?",
    re.I,
)
_SAME = re.compile(r"\(\s*Same\s+as\s+previous\s+roll\s+call\s*\)", re.I)
_SENATE_LIST = re.compile(
    r"^(Yeas|Nays|Present[-\s]+not\s+voting|Absent-excused|Absent)\s*:\s*(.*)$", re.I | re.S
)
_SENATE_LABELS = {
    "yeas": "aye",
    "nays": "nay",
    "present-not voting": "not_voting",
    "present not voting": "not_voting",
    "absent": "absent",
    "absent-excused": "excused",
}
_ROLL = re.compile(r"following\s+Senators\s+were\s+present\s*:\s*(.*)$", re.I | re.S)


def senate_roster(paragraphs: list[str]) -> tuple[str, ...]:
    """Every senator on the day's opening roll call: those present and those listed absent."""
    for i, text in enumerate(paragraphs):
        m = _ROLL.search(text)
        if m is None:
            continue
        names = senate_names(m[1])
        for after in paragraphs[i + 1 : i + 3]:
            lm = _SENATE_LIST.match(after)
            if lm is None or not lm[1].lower().startswith("absent"):
                break
            names += senate_names(lm[2])
        return tuple(names)
    return ()


@dataclass(frozen=True)
class _SenateVote:
    text: str
    bill: BillRef | None
    counts: dict[str, int]
    lists: list[tuple[str, list[str]]]


def _senate_votes(paragraphs: list[str]) -> list[_SenateVote]:
    out: list[_SenateVote] = []
    bill: BillRef | None = None
    i = 0
    while i < len(paragraphs):
        text = paragraphs[i]
        i += 1
        own = first_bill(text)
        m = _SENATE_TALLY.search(text)
        if m is None:
            if own is not None:
                bill = own
            continue
        bill = own or bill
        counts = {"aye": int(m[1]), "nay": int(m[2])}
        if m[3] is not None:
            counts["not voting"] = int(m[3])
        lists: list[tuple[str, list[str]]] = []
        while i < len(paragraphs):
            lm = _SENATE_LIST.match(paragraphs[i])
            if lm is None:
                break
            label = " ".join(lm[1].split()).lower()
            lists.append((_SENATE_LABELS[label], senate_names(lm[2])))
            i += 1
        out.append(_SenateVote(text, bill, counts, lists))
    return out


def _casts(lists: list[tuple[str, list[str]]]) -> list[CastSnap]:
    return [CastSnap(name_raw=n, position=pos) for pos, names in lists for n in names]  # type: ignore[arg-type]


def _named_roster(votes: list[_SenateVote]) -> tuple[str, ...]:
    """Every senator, from the journal's first vote that names its yeas and adds up: each
    senator is on one of its lists."""
    for v in votes:
        if any(pos == "aye" for pos, _ in v.lists):
            casts = _casts(v.lists)
            if not _checked(v.counts, casts)[1]:
                return tuple(c.name_raw for c in casts)
    return ()


def parse_senate(title: str, paragraphs: list[str], roster: tuple[str, ...] = ()) -> Journal:
    """`roster`: every senator, as an earlier journal named them, for a journal that continues
    a legislative day after a recess and prints no roll call of its own. The journal's own
    opening roll call comes first, then its first vote that names every senator."""
    day = journal_day(title)
    votes = _senate_votes(paragraphs)
    roster = senate_roster(paragraphs) or _named_roster(votes) or roster
    out: list[RollCall] = []
    previous: RollCall | None = None
    for v in votes:
        casts = _casts(v.lists)
        if _SAME.search(v.text) and not v.lists:
            same = (
                previous is not None
                and previous.counts.get("aye") == v.counts["aye"]
                and previous.counts.get("nay") == v.counts["nay"]
            )
            kept: tuple[CastSnap, ...] = previous.casts if same and previous else ()
            failed = not kept
        else:
            if not any(pos == "aye" for pos, _ in v.lists) and v.counts["aye"]:
                named = {c.name_raw for c in casts}
                implied = [n for n in roster if n not in named]
                if roster and named <= set(roster) and len(implied) == v.counts["aye"]:
                    casts = [CastSnap(name_raw=n, position="aye") for n in implied] + casts
            kept, failed = _checked(v.counts, casts)
        rc = RollCall(
            chamber_id=UPPER,
            voted_on=day,
            bill=v.bill,
            motion=v.text,
            ordinal=len(out) + 1,
            counts=v.counts,
            casts=kept,
            count_failed=failed,
        )
        out.append(rc)
        previous = rc
    return Journal(UPPER, day, out, roster)


def parse_journal(body: bytes, chamber_id: str, roster: tuple[str, ...] = ()) -> Journal:
    if not body.lstrip().lower().startswith((b"<html", b"<?xml", b"<!doctype")):
        raise ShapeChanged("not an HTML page")
    title, paragraphs = page(body)
    if not paragraphs:
        raise ShapeChanged("no textpara paragraphs")
    if chamber_id == LOWER:
        return parse_house(title, paragraphs)
    if chamber_id == UPPER:
        return parse_senate(title, paragraphs, roster)
    raise ValueError(f"not a Texas chamber: {chamber_id}")
