"""Minnesota Legislature roll calls (house.mn.gov and mnsenate.gov, decision 0097).

* House: the vote list, `POST /Votes/GetVoteSummary` with `{"SessionKey": <key>, "sortOption":
  "Date"}`, gives one row for each bill and day with a recorded floor vote. A bill's vote page,
  `/Votes/Details?SessionKey=<key>&BillNumber=HF0124`, lists every roll call on it, oldest first:
  the order of business, the question, the amendment, the yeas and nays, the journal page, the
  date (no time), and the members who voted aye and nay by surname, with initials when two
  share one ("Anderson, P. E."). Members who did not vote are not listed. The session keys
  come from the "Other Legislative Sessions" list on `/Votes/Summary`.
* Senate: roll calls are printed only in the daily journal, a PDF listed on
  `/journals/journal_list.php`. The text gives "The roll was called, and there were yeas 63 and
  nays 0, as follows:", then the members who voted aye and nay by surname (some have two words:
  Maye Quade, Johnson Stewart), with page headers in between. The PDF ends each printed line
  with a zero-width space, so each name is one item even where a line holds several. The
  question and the bill are in the text before the roll call; the outcome follows it.

Positions say aye and nay (AGENTS.md rule 9). Dates are the legislature's own, Central (rule 7).
"""

from __future__ import annotations

import html
import io
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.congress.votes import direction, motion_kind, result
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/Chicago"
HOUSE = "https://www.house.mn.gov"
SENATE = "https://www.mnsenate.gov"
SOURCE = "mn-legislature"  # ingest.raw_objects.source and the vote source_key prefix
CHAMBER_ID = {"House": "mn-lower", "Senate": "mn-upper"}
# Members elected (Minn. Const. art. IV, s. 2 and Minn. Stat. 2.021 and 2.031).
SEATS = {"mn-lower": 134, "mn-upper": 67}

HOUSE_SUMMARY_URL = f"{HOUSE}/Votes/Summary"
HOUSE_LIST_URL = f"{HOUSE}/Votes/GetVoteSummary"
JOURNAL_LIST_URL = f"{SENATE}/journals/journal_list.php"


def house_list_body(key: int) -> bytes:
    return json.dumps({"SessionKey": key, "sortOption": "Date"}).encode()


def house_details_url(key: int, bill: str) -> str:
    return f"{HOUSE}/votes/Details?BillNumber={bill}&SessionKey={key}"


def fold(name: str) -> str:
    """A name for matching: accents dropped, lower case, hyphens as spaces, spaces collapsed."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(plain.replace("-", " ").replace("’", "'").lower().split())


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


@dataclass(frozen=True)
class BillRef:
    bill_type: str  # 'HF' or 'SF'
    number: int

    @property
    def key(self) -> str:  # the House site's bill number, 'HF0124'
        return f"{self.bill_type}{self.number:04d}"


def bill_ref(text: str) -> BillRef | None:
    m = re.fullmatch(r"\s*([HS])\.?\s*F\.?\s*(?:No\.?\s*)?0*(\d{1,5})\s*", text, re.I)
    return BillRef(f"{m[1].upper()}F", int(m[2])) if m else None


_ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
}


def session_identifier(label: str) -> str | None:
    """The Open States session identifier for a session's name on either site:
    '2025 - 2026 Regular Session' -> '2025-2026', '2025 Special Session' -> '2025s1',
    '2020 Seventh Special Session' -> '2020s7'."""
    t = " ".join(label.split()).lower()
    m = re.fullmatch(r"(\d{4})\s*-\s*(\d{4}) regular session", t)
    if m:
        return f"{m[1]}-{m[2]}"
    m = re.fullmatch(r"(\d{4})(?: (\w+))? special session", t)
    if m:
        n = _ORDINALS.get(m[2] or "first")
        return f"{m[1]}s{n}" if n else None
    return None


def parse_house_sessions(page: bytes) -> dict[str, int]:
    """The House session key for each Open States session identifier."""
    text = page.decode("utf-8", "replace")
    found: dict[str, int] = {}
    for key, label in re.findall(r'href="/Votes/Summary/(\d+)"[^>]*>([^<]+)</a>', text):
        ident = session_identifier(html.unescape(label))
        if ident:
            found.setdefault(ident, int(key))
    return found


def parse_house_list(body: bytes) -> dict[str, list[date]]:
    """The days each bill had a recorded House vote, by the House's bill number ('HF0124').
    Each "/Date(ms)/" is midnight Central."""
    days: dict[str, set[date]] = {}
    for row in json.loads(body):
        m = re.search(r"\((-?\d+)", str(row["Date"]))
        if not m:
            raise ValueError(f"vote list date {row['Date']!r}")
        on = datetime.fromtimestamp(int(m[1]) / 1000, UTC).astimezone(ZoneInfo(TZ)).date()
        days.setdefault(str(row["Number"]).upper(), set()).add(on)
    return {bill: sorted(d) for bill, d in days.items()}


@dataclass(frozen=True)
class HouseRollCall:
    bill: BillRef
    voted_on: date
    order: int  # the roll call's place among the bill's House roll calls that day, from 1
    business: str  # the order of business: 'CALENDAR FOR THE DAY'
    question: str  # 'Passage', 'Amendment', 'Repassage, as amended by the Senate'
    amendment: str  # 'H0001A3 (Sencer-Mura)' or ''
    journal_page: str
    counts: dict[str, int]
    casts: tuple[tuple[str, CastPosition], ...]  # (name as printed, position)

    @property
    def day_seq(self) -> int:
        return int(self.journal_page) if self.journal_page.isdecimal() else self.order

    @property
    def motion(self) -> str:
        parts = [self.question or "Roll call"]
        if self.amendment:
            parts.append(self.amendment)
        return " ".join(parts)


_PANEL = re.compile(
    r'<div class="collapsible-panel"(.*?)(?=<div class="collapsible-panel"|$)', re.S
)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_NAMES = re.compile(r"Those who voted in the (affirmative|negative) were:(.*?)</table>", re.S)


def parse_house_details(page: bytes) -> list[HouseRollCall]:
    """Every roll call on a bill's House vote page, oldest first."""
    text = page.decode("utf-8", "replace")
    found: list[HouseRollCall] = []
    seen: dict[tuple[str, date], int] = {}
    for panel in _PANEL.findall(text):
        row = re.search(r"<tbody>\s*<tr>(.*?)</tr>", panel, re.S)
        if row is None:
            raise ValueError("vote panel without a summary row")
        cells = _CELL.findall(row[1])
        if len(cells) < 7:
            raise ValueError(f"vote row has {len(cells)} cells")
        bill = bill_ref(_text(cells[0]))
        if bill is None:
            raise ValueError(f"vote row bill {_text(cells[0])!r}")
        desc = [_text(p) for p in re.split(r"<br\s*/?>", cells[1], flags=re.I)]
        amend = [_text(p) for p in re.split(r"<br\s*/?>", cells[2], flags=re.I) if _text(p)]
        voted_on = datetime.strptime(_text(cells[6]), "%m/%d/%Y").date()
        casts: list[tuple[str, CastPosition]] = []
        for side, table in _NAMES.findall(panel):
            position: CastPosition = "aye" if side == "affirmative" else "nay"
            for cell in re.findall(r"<td>([^<]*)", table):
                name = " ".join(html.unescape(cell).split())
                if name:
                    casts.append((name, position))
        n = seen[(bill.key, voted_on)] = seen.get((bill.key, voted_on), 0) + 1
        found.append(
            HouseRollCall(
                bill=bill,
                voted_on=voted_on,
                order=n,
                business=desc[1] if len(desc) > 1 else "",
                question=" ".join(desc[2:]).strip(),
                amendment=(
                    f"{amend[0]} ({', '.join(amend[1:])})" if len(amend) > 1 else "".join(amend)
                ),
                journal_page=_text(cells[5]),
                counts={"aye": int(_text(cells[3])), "nay": int(_text(cells[4]))},
                casts=tuple(casts),
            )
        )
    return found


def house_name(raw: str) -> tuple[str, str | None]:
    """A printed name as (surname, first initial): 'Anderson, P. E.' -> ('anderson', 'p'),
    'Hansen, R.' -> ('hansen', 'r'), 'Pérez-Vega' -> ('perez vega', None)."""
    surname, _, rest = raw.partition(",")
    initial = re.match(r"\s*([A-Za-z])", rest)
    return fold(surname), initial[1].lower() if initial else None


@dataclass(frozen=True)
class Journal:
    session: str  # the Open States session identifier
    url: str
    stem: str  # the file name without '.pdf': '20250410020', '2025060901_ss1'
    day: date


_JOURNAL_HEAD = re.compile(r"<h3 class='card-title'>([^<]*)</h3>")
_JOURNAL_PDF = re.compile(r'href="(/journals/+[^"]*?/((\d{8})\d*(?:_ss\d+)?)\.pdf)"')


def parse_journal_list(page: bytes) -> list[Journal]:
    """The daily journals on the Senate's list, each once, by session. A heading such as
    '2025-2026 Biennium, Journals of the 2025 Special Session' names the session of the links
    under it; the index and other files are left out."""
    text = page.decode("utf-8", "replace")
    heads = list(_JOURNAL_HEAD.finditer(text))
    found: dict[str, Journal] = {}
    for i, head in enumerate(heads):
        m = re.search(r"(\d{4})-(\d{4}) Biennium, Journals of the (\d{4}) (.+)", head[1])
        if m is None:
            continue
        session = (
            f"{m[1]}-{m[2]}"
            if m[4].strip().lower() == "regular session"
            else session_identifier(f"{m[3]} {m[4]}")
        )
        if session is None:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        for path, stem, day in _JOURNAL_PDF.findall(text[head.end() : end]):
            url = SENATE + re.sub(r"/{2,}", "//", path)  # the site's own '//' is kept
            found.setdefault(
                stem, Journal(session, url, stem, datetime.strptime(day, "%Y%m%d").date())
            )
    return sorted(found.values(), key=lambda j: (j.day, j.stem))


@dataclass(frozen=True)
class SenateRollCall:
    number: int  # the roll call's place among the journal's yea-and-nay roll calls, from 1
    page: int  # the PDF page it starts on, from 0
    yeas: int
    nays: int
    ayes: tuple[str, ...]
    noes: tuple[str, ...]
    bill: BillRef | None
    motion: str
    outcome: str  # the sentence after the roll call: 'So the bill passed ...'
    order: int = 0  # its place among the journal's roll calls on its bill, from 1 (0: no bill)

    @property
    def names_match(self) -> bool:
        """Do the names read equal the printed counts? When they do not, the casts are not
        stored (decision 0097)."""
        return len(self.ayes) == self.yeas and len(self.noes) == self.nays


_HEADER = (
    re.compile(r"\[?\d+(?:ST|ND|RD|TH) DAY\]?"),
    re.compile(r"JOURNAL OF THE SENATE"),
    re.compile(r"\d+[a-z]?"),
    re.compile(r"[A-Z]+DAY, [A-Z]+ \d{1,2}, \d{4}"),
)
_ROLL = re.compile(r"The roll was called, and there were yeas (\d+) and nays (\d+), as follows:")
_NAME = re.compile(r"[A-Z][A-Za-z'’\-]*\.?(?:,? [A-Z][A-Za-z'’\-]*\.?){0,3}")
_BILL_TEXT = re.compile(r"\b([HS])\.\s?F\.\s?No\.\s?(\d{1,5})\b", re.I)
# What a roll call is about, in the text before it: the last of these names its bill.
_SUBJECT = re.compile(
    r"\b(?:([HS])F (\d+)(?: was read the third time|:| was read the second time)"
    r"|(?:moved to amend|moved that|with respect to|report on|amendments? (?:by the House )?to"
    r"|repassage of|passage of|concur in the amendments? (?:by the House )?to)"
    r"(?: the [^.]{0,80}? amendment to| [^.:]{0,200}?)? ([HS])F (\d+))",
    re.I,
)
# A question on one of these is not on a bill.
_NOT_BILL = re.compile(r"\b(?:resolution|confirm|appointment|elect(?:ion|ed)?)\b", re.I)
_QUESTION = re.compile(
    r"(The question (?:was taken|being taken|recurred) on [^\n]*?[.?\"](?=\s|$)"
    r"|Senator [A-Z][\w'’ -]{1,40}? moved [^\n]*?(?:[:.](?=\s|$)))"
)


def pdf_items(body: bytes) -> list[tuple[int, str]]:
    """The journal's printed items, (PDF page, text), without page headers. Every item ends
    with a zero-width space in the PDF's text."""
    reader = pypdf.PdfReader(io.BytesIO(body))
    items: list[tuple[int, str]] = []
    for i, page in enumerate(reader.pages):
        for raw in re.split(r"[​\n]", page.extract_text()):
            item = " ".join(raw.split())
            if item and not any(h.fullmatch(item) for h in _HEADER):
                items.append((i, item))
    return items


def _names(items: list[tuple[int, str]], i: int) -> tuple[list[str], int]:
    got = []
    while i < len(items) and _NAME.fullmatch(items[i][1]) and not items[i][1].isupper():
        got.append(items[i][1])
        i += 1
    return got, i


def _skip_proxies(items: list[tuple[int, str]], i: int) -> int:
    """Skip Rule 40 statements ("Pursuant to Rule 40, Senator X cast the affirmative vote on
    behalf of the following Senator: Y."): the member voted for is already in the list."""
    while i < len(items) and items[i][1].startswith("Pursuant to Rule 40"):
        i += 1
        while i < len(items) and not items[i - 1][1].endswith("."):
            i += 1
    return i


def _bills_as_tokens(text: str) -> str:
    """'H.F. No. 1355' as 'HF 1355', so a sentence's periods are its own."""
    return _BILL_TEXT.sub(lambda m: f"{m[1].upper()}F {m[2]}", text)


_GENERIC = re.compile(r"The question was taken on the adoption of the (?:amendment|motion)\.")


def _motion(window: str) -> str:
    """The question put, or, when it is only "the adoption of the amendment" or "of the
    motion", the motion it puts ("Senator Nelson moved to amend S.F. 2370 (A3)")."""
    found = _QUESTION.findall(window)
    if not found:
        return ""
    m = found[-1].strip()
    if _GENERIC.fullmatch(m):
        moved = [f for f in found if " moved " in f]
        m = moved[-1].strip() if moved else m
    m = re.sub(r"\s+as follows(?: \(([^)]*)\))?:$", lambda x: f" ({x[1]})" if x[1] else "", m)
    return m.rstrip(":")


def _printed(motion: str) -> str:
    return re.sub(r"\b([HS])F (\d+)", r"\1.F. \2", motion)


def parse_journal(body: bytes) -> list[SenateRollCall]:
    """Every yea-and-nay roll call in a daily journal, in order. The attendance roll call
    ("the following Senators were present") is not one."""
    items = pdf_items(body)
    found: list[SenateRollCall] = []
    start = 0  # where the text about the next roll call begins
    last_bill: BillRef | None = None
    on_bill: dict[BillRef, int] = {}
    for k, (page, item) in enumerate(items):
        m = _ROLL.fullmatch(item)
        if m is None:
            continue
        j = k + 1
        ayes: list[str] = []
        noes: list[str] = []
        if j < len(items) and items[j][1].startswith("Those who voted in the affirmative"):
            ayes, j = _names(items, j + 1)
        j = _skip_proxies(items, j)
        if j < len(items) and items[j][1].startswith("Those who voted in the negative"):
            noes, j = _names(items, j + 1)
        j = _skip_proxies(items, j)
        window = _bills_as_tokens(" ".join(t for _, t in items[start:k]))
        motion = _motion(window)
        subjects = list(_SUBJECT.finditer(window))
        bill: BillRef | None = None
        if subjects:
            s = subjects[-1]
            bill = BillRef(f"{(s[1] or s[3]).upper()}F", int(s[2] or s[4]))
        elif "recurred" in motion or "amendment" in motion.lower():
            bill = last_bill  # a question on an amendment moved before the last roll call
        named = re.search(r"\b([HS])F (\d+)", motion)
        if named:  # "moved to suspend Rule 26.1 ... designating H.F. 4102 a Special Order"
            bill = BillRef(f"{named[1]}F", int(named[2]))
        if bill is not None and _NOT_BILL.search(motion):
            bill = None
        outcome = " ".join(t for _, t in items[j : j + 2])
        if bill is not None:
            on_bill[bill] = on_bill.get(bill, 0) + 1
        found.append(
            SenateRollCall(
                number=len(found) + 1,
                page=page,
                yeas=int(m[1]),
                nays=int(m[2]),
                ayes=tuple(ayes),
                noes=tuple(noes),
                bill=bill,
                motion=_printed(motion),
                outcome=outcome,
                order=on_bill[bill] if bill is not None else 0,
            )
        )
        last_bill = bill
        start = j
    return found


# --- votes -------------------------------------------------------------------------------------


def mn_motion_kind(motion: str) -> str:
    m = motion.lower()
    if "veto" in m or "objections of the governor" in m or "notwithstanding" in m:
        return "override"
    if "decision of the president" in m or "decision of the speaker" in m:
        return "procedural"
    if "urgency" in m or "suspend" in m:
        return "procedural"
    if "repassage" in m or "passage" in m or "third time" in m:
        return "passage"
    if "moved to amend" in m:
        return "amendment"
    if "conference committee" in m and "report" in m:
        return "concurrence"
    if "concur" in m:
        return "concurrence"
    return motion_kind(motion)


# A bill that borrows for capital improvements says so in its title. Such a law needs three
# fifths of each chamber (Minn. Const. art. XI, s. 5(a)). Appropriation bonds are not public
# debt under that section and say "state appropriation bonds", which this does not match.
_BONDING = re.compile(r"sale and issuance of state (?:general obligation )?bonds", re.I)


def is_bonding(title: str | None) -> bool:
    """Does the bill's title authorize state general obligation bonds?"""
    return bool(title and _BONDING.search(" ".join(title.split())))


def threshold(kind: str, motion: str, bonding: bool = False) -> str:
    """What the roll call needs (decision 0097). Passage and repassage need a majority of the
    members elected (Minn. Const. art. IV, s. 22), or three fifths of them for a bill that
    issues state bonds (art. XI, s. 5(a)); a veto override two-thirds of them (art. IV,
    s. 23). Suspending the rules needs a supermajority set by each chamber's rules: 'other'.
    Anything else needs a majority of those voting."""
    if kind == "override":
        return "two_thirds_elected"
    if kind == "passage":
        return "three_fifths_elected" if bonding else "majority_elected"
    m = motion.lower()
    if "suspend" in m or "urgency" in m:
        return "other"
    return "majority_voting"


def counted_result(counts: dict[str, int], need: str, seats: int) -> str | None:
    """The outcome from the counts, for a page that prints none."""
    aye, nay = counts.get("aye", 0), counts.get("nay", 0)
    if need == "majority_elected":
        return "pass" if aye > seats // 2 else "fail"
    if need == "two_thirds_elected":
        return "pass" if aye * 3 >= seats * 2 else "fail"
    if need == "three_fifths_elected":
        return "pass" if aye * 5 >= seats * 3 else "fail"
    if need == "majority_voting":
        return "pass" if aye > nay else "fail"
    return None


def outcome_result(text: str) -> str | None:
    """The outcome the journal prints after a roll call."""
    t = text.lower()
    failed = ("did not prevail", "not adopted", "failed", "not passed", "not repassed")
    if any(w in t for w in failed):
        return "fail"
    if "prevailed" in t or "repassed" in t or "was sustained" in t:
        return "pass"
    return result(text)


def house_key(session: str, roll: HouseRollCall) -> str:
    """The roll call's place among the bill's House roll calls on its day: the page lists
    them oldest first, and a journal page number can change when the permanent journal is
    compiled."""
    return f"{SOURCE}:house:{session}:{roll.bill.key}:{roll.voted_on:%Y%m%d}:{roll.order}"


def senate_key(session: str, journal: str, roll: SenateRollCall) -> str:
    """The roll call's place among the journal's roll calls on its bill. Not the page, which
    can change when the journal is posted again, and not its place in the whole journal, so a
    roll call added or dropped on another bill moves no key."""
    bill = roll.bill.key if roll.bill else "none"
    return f"{SOURCE}:senate:{session}:{journal}:{bill}:{roll.order or roll.number}"


def house_snap(
    session: str, roll: HouseRollCall, person: dict[str, str | None], bonding: bool = False
) -> VoteSnap:
    """A House roll call as a VoteSnap. `person` maps a printed name to a core.people id;
    `bonding` says the bill issues state bonds."""
    motion = roll.motion
    kind = mn_motion_kind(motion)
    need = threshold(kind, motion, bonding)
    return VoteSnap(
        source_key=house_key(session, roll),
        day_seq=roll.day_seq,
        chamber_id="mn-lower",
        voted_on=roll.voted_on,
        motion=motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, motion),  # type: ignore[arg-type]
        threshold=need,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=counted_result(roll.counts, need, SEATS["mn-lower"]),  # type: ignore[arg-type]
        reported_counts=dict(roll.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, person_id=person.get(name), source_member_id=name)
            for name, pos in roll.casts
        ),
    )


def senate_snap(
    session: str,
    journal: Journal,
    roll: SenateRollCall,
    person: dict[str, str | None],
    bonding: bool = False,
) -> VoteSnap:
    """A Senate roll call as a VoteSnap. Its casts are stored only when the names read equal
    the printed counts; otherwise the vote keeps the counts and no casts, and is marked as
    failing the count check so its alerts wait for review (decision 0097)."""
    motion = roll.motion or f"Roll call {roll.number}"
    kind = mn_motion_kind(motion)
    need = threshold(kind, motion, bonding)
    counts = {"aye": roll.yeas, "nay": roll.nays}
    casts: tuple[CastSnap, ...] = ()
    sides: tuple[tuple[tuple[str, ...], CastPosition], ...] = (
        (roll.ayes, "aye"),
        (roll.noes, "nay"),
    )
    if roll.names_match:
        casts = tuple(
            CastSnap(name_raw=name, position=pos, person_id=person.get(name), source_member_id=name)
            for names, pos in sides
            for name in names
        )
    found = outcome_result(roll.outcome)
    return VoteSnap(
        source_key=senate_key(session, journal.stem, roll),
        day_seq=roll.number,
        chamber_id="mn-upper",
        voted_on=journal.day,
        motion=motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, motion),  # type: ignore[arg-type]
        threshold=need,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=found or counted_result(counts, need, SEATS["mn-upper"]),  # type: ignore[arg-type]
        reported_counts=counts,
        casts=casts,
        count_failed=not roll.names_match,
    )


def central_today(now: datetime | None = None) -> date:
    return (now or datetime.now(ZoneInfo(TZ))).astimezone(ZoneInfo(TZ)).date()
