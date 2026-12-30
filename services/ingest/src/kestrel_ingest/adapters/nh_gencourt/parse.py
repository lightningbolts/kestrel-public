"""Parse the General Court's dynamic data dump into bill snapshots (K-138, decision 0189).

The dump at `gc.nh.gov/dynamicdatadump/` is a set of pipe-delimited text files, UTF-8 with a
byte order mark and CRLF lines. Their columns are in the General Court's "ODBC and Data Table
Structure" notes; where a file differs from the notes, the column was checked against the
recorded files (decision 0189, section 2):

* `Docket.txt`: every action of the biennium. SessionYear | LSR | StatusDate (when the clerk
  entered it) | CondensedBillNo | LegislativeBody | Description | a last-edit time. A bill
  retained into the second year carries the second year's SessionYear on every row.
* `LSRs.txt`: one row per bill of the current year: the title (column 2), origin body (3), the
  condensed bill number (10), and the introduction date (15).
* `LsrSponsors.txt`: SessionYear | LSR | sequence | PersonID | prime sponsor (1 or 0).
* `legislators.txt`: PersonID | LastName | FirstName | MiddleName | LegislativeBody | ...
* `RollCallSummary.txt`: SessionYear | body | vote number | vote date | bill | yeas | nays |
  col 7 | excused | ... | motion (11) | ... | entry time (14, Senate only). Column 7 is the
  House's "not voting" (not excused plus the presiding officer) but the Senate's members
  present, so only the House reports it.
* `RollCallHistory.txt`: SessionYear | body | vote number | employee number | PersonID | bill |
  vote | (empty).

Roll call totals appear in the Docket action text ("MA RC 305-12", "RC 24Y-0N") minutes after
the vote. The member positions follow in the roll call files: the Senate's the next morning
(decision 0151). A roll call is keyed by what both files say (chamber, bill, day, and tally), so
whichever posts first, the other joins the vote already stored and announces nothing new.

A file whose rows do not have the expected number of columns raises ShapeChanged, and the run
stops instead of writing bad rows.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.openstates.numbering import year_key_session
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    SponsorSnap,
    VoteSnap,
)

SOURCE = "nh-gencourt"
TZ = "America/New_York"
NH = jurisdiction_id(BY_ABBR["nh"])
BASE = "https://gc.nh.gov/dynamicdatadump/"
INDEX_URL = BASE  # loading the index page regenerates the files (decision 0189)

# Part name -> file. The order is the fetch order.
FILES: dict[str, str] = {
    "docket": "Docket.txt",
    "summary": "RollCallSummary.txt",
    "history": "RollCallHistory.txt",
    "lsrs": "LSRs.txt",
    "sponsors": "LsrSponsors.txt",
    "members": "legislators.txt",
}
WIDTHS = {
    "docket": 7,
    "summary": 15,
    "history": 8,
    "lsrs": 39,
    "sponsors": 5,
    "members": 15,
}
CHAMBERS = {"H": "nh-lower", "S": "nh-upper"}

# Bill type -> Open Civic Data classification. Simple resolutions pass in one chamber.
BILL_TYPES: dict[str, str] = {
    "HB": "bill",
    "SB": "bill",
    "HR": "resolution",
    "SR": "resolution",
    "HCR": "concurrent resolution",
    "SCR": "concurrent resolution",
    "HJR": "joint resolution",
    "SJR": "joint resolution",
    "CACR": "constitutional amendment",
    "HCO": "concurrent order",
    "SCO": "concurrent order",
}
SIMPLE = {"HR", "SR"}
_BILL = re.compile(r"^(?P<type>[A-Z]+?)(?P<num>[1-9]\d*)$")

POSITIONS: dict[str, CastPosition] = {
    "Yea": "aye",
    "Nay": "nay",
    "Not Voting/Excused": "excused",
    "Not Voting/Not Excused": "not_voting",
    "Presiding": "not_voting",
}


class ShapeChanged(ValueError):
    """A file no longer has the columns this parser reads."""


def url(name: str) -> str:
    return BASE + FILES[name]


def rows(name: str, body: bytes) -> list[list[str]]:
    """The file's rows, split on '|', each checked for its column count."""
    width = WIDTHS[name]
    out = []
    for n, line in enumerate(body.decode("utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        fields = line.split("|")
        if len(fields) != width:
            raise ShapeChanged(f"{FILES[name]} line {n}: {len(fields)} columns, expected {width}")
        out.append(fields)
    return out


def stamp(text: str) -> datetime:
    """'8/19/2026 3:25:02 PM', Eastern time, as the General Court writes it."""
    return datetime.strptime(text.strip(), "%m/%d/%Y %I:%M:%S %p")


@dataclass(frozen=True)
class BillId:
    bill_type: str
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"


def bill_id(condensed: str) -> BillId | None:
    """'HB1710' -> HB 1710. None for a type not listed (counted and skipped)."""
    m = _BILL.match(condensed.strip())
    if not m or m["type"] not in BILL_TYPES:
        return None
    return BillId(m["type"], int(m["num"]))


# --- actions -------------------------------------------------------------------------------------

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_RC = re.compile(r"\bRC (\d+)Y?-(\d+)N?\b")
_MA = re.compile(r"\bMA\b")
_MF = re.compile(r"\bMF\b")
# "Introduced 01/08/2025 and Referred to Judiciary; SJ 2", "Referred to Finance 03/12/2026  HJ 8"
_REFERRED = re.compile(
    r"\b(?:re)?referred to (?:the )?(?P<c>[A-Z][A-Za-z,&' -]*?)"
    r"(?=\s*(?:;|:|\(|,\s*(?:MA|MF|VV|RC)\b|\d{1,2}/|\b[HS][JC] \d|\bP\. \d|\bRule\b|$))",
    re.IGNORECASE,
)
_FINANCE = re.compile(r"\bRefer(?:red)? to (?:Finance|Ways and Means)\b|\bRule 4-5\b", re.I)
_EXECUTIVE = re.compile(
    r"^(?:Signed by (?:the )?Governor|Vetoed by (?:the )?Governor|Law Without Signature"
    r"|Enacted in accordance with Article)",
    re.I,
)
_COMMITTEE = re.compile(
    r"^(?:(?:Majority |Minority )?Committee Report|Interim Study Report|Retained in Committee)",
    re.I,
)


# The date a journal cite follows: "MA VV 03/12/2026  HJ 8", "05/14/2026;  SJ 12",
# "(In recess 06/04/2026); SJ 14".
_JOURNAL = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\)?[;,]?\s+([HS]J) (\d+)\b")
# A notice of a meeting to come: the date it cites is the meeting's, not the action's.
_NOTICE = re.compile(
    r"^(?:==\w+==\s*)?(?:[\w#.,' -]*?\b(?:Hearing|Session|Meeting)\b[^:;]*:|Special Order\b)",
    re.I,
)
# How far before its entry a cited day may be, or after its last edit, before it is a typo.
_EARLY = 30


def _day(m: re.Match[str], first: int = 1) -> date | None:
    try:
        return date(int(m[first + 2]), int(m[first]), int(m[first + 1]))
    except ValueError:
        return None


def journal_days(docket: Iterable[DocketRow]) -> dict[tuple[str, int, int], date]:
    """('HJ' or 'SJ', number, year) -> the day most rows cite for that journal. A journal is
    one legislative day, so a row that cites another day for it has a typo. The year is the
    cited day's: a bill retained from the first year carries the second year's SessionYear on
    its first-year rows, and each year numbers its journals from 1. Rows of a recessed session
    cite the day it began, not the day they happened, so they do not count."""
    seen: dict[tuple[str, int, int], dict[date, int]] = defaultdict(lambda: defaultdict(int))
    for r in docket:
        if _NOTICE.match(r.description) or "recess" in r.description.lower():
            continue
        for m in _JOURNAL.finditer(r.description):
            day = _day(m)
            if day is not None:
                seen[(m[4], int(m[5]), day.year)][day] += 1
    return {k: max(v.items(), key=lambda kv: (kv[1], kv[0]))[0] for k, v in seen.items()}


def acted_on(row: DocketRow, journals: dict[tuple[str, int, int], date] | None = None) -> date:
    """The day the action happened (rule 7). The clerk often enters a row days before or after
    the action and cites the day in the text ("Introduced 01/07/2026 and referred to ...", "MA
    VV 03/12/2026  HJ 8"). In order:

    * a notice of a hearing, session or meeting to come: the day it was entered;
    * a row that cites a journal: the day that journal's rows cite most (`journal_days`);
    * a cited day from 30 days before entry to the row's last edit: that day;
    * otherwise the day it was entered."""
    entered = row.entered.date()
    text = row.description
    if _NOTICE.match(text):
        return entered
    j = _JOURNAL.search(text)
    cited_j = _day(j) if j is not None else None
    if j is not None and cited_j is not None and journals:
        day = journals.get((j[4], int(j[5]), cited_j.year))
        if day is not None:
            return day
    m = _DATE.search(text)
    if m:
        cited = _day(m)
        latest = max(row.entered, row.edited).date()
        if cited is not None and (entered - cited).days <= _EARLY and cited <= latest:
            return cited
    return entered


def classify(text: str) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one Docket description, from the phrases the clerks use."""
    t = " ".join(text.split())
    low = t.lower()
    out: list[ActionClass] = []
    adopted = bool(_MA.search(t))
    if re.match(r"^signed by (the )?governor", low):
        return ("executive-signature",)
    if re.match(r"^vetoed by (the )?governor", low):
        return ("executive-veto",)
    if low.startswith("law without signature") or low.startswith("enacted in accordance"):
        return ("became-law",)
    if "veto overridden" in low:
        return ("veto-override-passage",)
    if "veto sustained" in low:
        return ("veto-override-failure",)
    if low.startswith("introduced and adopted"):
        return ("introduction", "passage")
    if low.startswith("introduced"):
        out.append("introduction")
    if committee_ref(t) is not None:
        out.append("referral-committee")
    if re.match(r"^(majority )?committee report: ought to pass", low):
        out += ["committee-passage", "committee-passage-favorable"]
    elif re.match(r"^(majority )?committee report: inexpedient to legislate", low):
        out += ["committee-passage", "committee-passage-unfavorable"]
    elif low.startswith("ought to pass") and adopted:
        if "with amendment" in low:
            out.append("amendment-passage")
        if not _FINANCE.search(t):
            out.append("passage")
    elif low.startswith("inexpedient to legislate") and adopted:
        out.append("failure")
    elif "indefinitely postpone" in low and adopted:
        out.append("failure")
    elif re.match(r"^(floor |committee )?amendment\b", low):
        if re.search(r"\bAA\b", t):
            out.append("amendment-passage")
        elif re.search(r"\bAF\b", t):
            out.append("amendment-failure")
    elif re.search(r"\bconcurs? with (the )?(senate|house) amendment", low) and adopted:
        if "non-concur" not in low and "nonconcur" not in low:
            out.append("concurrence")
    elif re.search(r"\b(lay|laid)\b.*\bon (the )?table\b", low) and adopted:
        out.append("deferral")
    elif re.search(r"refer(red)? (for|to) interim study", low) and adopted:
        out.append("deferral")
    return tuple(out)


def actor(text: str) -> str:
    t = " ".join(text.split())
    if _EXECUTIVE.match(t):
        return "executive"
    if _COMMITTEE.match(t):
        return "committee"
    return "chamber"


def committee_ref(text: str) -> str | None:
    m = _REFERRED.search(" ".join(text.split()))
    if not m:
        return None
    name = m["c"].strip(" ,")
    return None if name.lower() in {"committee", "interim study", ""} else name


@dataclass(frozen=True)
class DocketRow:
    session: str
    lsr: str
    entered: datetime
    bill: str
    body: str
    text: str
    edited: datetime

    @property
    def description(self) -> str:
        return " ".join(self.text.split())


def docket_rows(body: bytes) -> list[DocketRow]:
    return [
        DocketRow(r[0], r[1], stamp(r[2]), r[3].strip(), r[4].strip(), r[5], stamp(r[6]))
        for r in rows("docket", body)
    ]


def _actions(
    docket: Sequence[DocketRow], journals: dict[tuple[str, int, int], date]
) -> list[tuple[ActionSnap, DocketRow]]:
    ordered = sorted(docket, key=lambda r: (acted_on(r, journals), r.entered))
    out: list[tuple[ActionSnap, DocketRow]] = []
    for i, r in enumerate(ordered):
        classes = list(classify(r.text))
        if "passage" in classes and r.body == "H":
            # House Rule 47: an Ought to Pass vote on a bill then sent to Finance or Ways and
            # Means is not passage; the vote after that committee reports is.
            later = next((n for n in ordered[i + 1 :] if n.body == r.body), None)
            if later is not None and re.match(
                r"^Referred to (Finance|Ways and Means)", later.description, re.I
            ):
                classes.remove("passage")
        who = actor(r.text)
        snap = ActionSnap(
            acted_on=acted_on(r, journals),
            chamber_id=None if who == "executive" else CHAMBERS.get(r.body),
            actor=who,  # type: ignore[arg-type]
            description=r.description,
            classification=tuple(classes),
            committee_ref=committee_ref(r.text) if "referral-committee" in classes else None,
        )
        out.append((snap, r))
    return out


# --- roll calls ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class RollCall:
    session: str
    body: str
    number: int
    voted_at: datetime  # Senate rows carry midnight: the day only
    bill: str
    yeas: int
    nays: int
    col7: int
    excused: int
    motion: str


def roll_calls(body: bytes) -> list[RollCall]:
    out = []
    for r in rows("summary", body):
        if not r[4].strip():
            continue  # a roll call on no bill (the call of the roll, a rules vote)
        out.append(
            RollCall(
                r[0],
                r[1],
                int(r[2]),
                stamp(r[3]),
                r[4].strip(),
                int(r[5] or 0),
                int(r[6] or 0),
                int(r[7] or 0),
                int(r[8] or 0),
                " ".join(r[11].split()),
            )
        )
    return out


def casts_by_vote(body: bytes) -> dict[tuple[str, str, int], list[tuple[str, str]]]:
    """(session, body, vote number) -> [(PersonID, position text)]."""
    out: dict[tuple[str, str, int], list[tuple[str, str]]] = defaultdict(list)
    for r in rows("history", body):
        out[(r[0], r[1], int(r[2]))].append((r[4].strip(), r[6].strip()))
    return out


@dataclass(frozen=True)
class Member:
    person_id: str
    name: str
    chamber_id: str | None


def members(body: bytes) -> dict[str, Member]:
    out = {}
    for r in rows("members", body):
        name = " ".join(f"{r[2].strip()} {r[1].strip()}".split())
        out[r[0].strip()] = Member(r[0].strip(), name, CHAMBERS.get(r[4].strip()))
    return out


def _member_name(people: dict[str, Member], person_id: str) -> str:
    # A member who left the chamber is no longer in legislators.txt: the id stands in.
    m = people.get(person_id)
    return m.name if m else f"Member {person_id}"


def _motion_kind(text: str) -> str:
    low = text.lower()
    if "veto" in low:
        return "override"
    if "reconsider" in low:
        return "reconsider"
    if "concur" in low:
        return "concurrence"
    if "table" in low or "special order" in low or "interim study" in low:
        return "procedural"
    if low.startswith(("amendment", "floor amendment", "committee amendment", "adopt")):
        return "amendment"
    if low.startswith(("ought to pass", "inexpedient", "otp", "itl", "passed", "adopted")):
        return "passage"
    return "other"


def _result(text: str) -> str | None:
    low = text.lower()
    if "overridden" in low or _MA.search(text):
        return "pass"
    if "sustained" in low or _MF.search(text):
        return "fail"
    return None


def _casts(
    rc: RollCall,
    casts: dict[tuple[str, str, int], list[tuple[str, str]]],
    people: dict[str, Member],
) -> tuple[tuple[CastSnap, ...], bool]:
    """The roll call's casts, and whether they were dropped because they did not add up."""
    found = casts.get((rc.session, rc.body, rc.number), [])
    out = []
    for person_id, vote in sorted(found):
        position = POSITIONS.get(vote)
        if position is None:
            return (), True
        out.append(
            CastSnap(
                name_raw=_member_name(people, person_id),
                position=position,
                source_member_id=person_id,
            )
        )
    by: dict[str, int] = defaultdict(int)
    for c in out:
        by[c.position] += 1
    want = {"aye": rc.yeas, "nay": rc.nays}
    if not out:
        return (), False
    if any(by.get(k, 0) != v for k, v in want.items()):
        return (), True
    return tuple(out), False


def _votes(
    actions: list[tuple[ActionSnap, DocketRow]],
    calls: list[RollCall],
    casts: dict[tuple[str, str, int], list[tuple[str, str]]],
    people: dict[str, Member],
) -> tuple[VoteSnap, ...]:
    free = sorted(calls, key=lambda c: c.number)
    positions = {row: i for i, (_, row) in enumerate(actions, 1)}
    rolls: list[tuple[ActionSnap, DocketRow, int, int, date | None]] = []
    for action, row in actions:
        m = _RC.search(row.description)
        if not m or row.body not in CHAMBERS:
            continue
        rolls.append((action, row, int(m[1]), int(m[2]), printed_day(row.description, m.end())))

    def take(body: str, day: date | None, yeas: int, nays: int) -> RollCall | None:
        match = next(
            (
                c
                for c in free
                if c.body == body and c.voted_at.date() == day and (c.yeas, c.nays) == (yeas, nays)
            ),
            None,
        )
        if match is not None:
            free.remove(match)
        return match

    # A summary row joins the Docket row of its day first. Only then may a Docket row that found
    # none take the row of the day its roll call text prints (decision 0427): a "Special Order"
    # motion is dated as a notice, the day it was entered, though its roll call is the
    # journal's. The vote then takes the roll call's own day, as the summary row alone keys it.
    matched = [take(row.body, action.acted_on, y, n) for action, row, y, n, _ in rolls]
    out: list[VoteSnap] = []
    for (action, row, yeas, nays, printed), match in zip(rolls, matched, strict=True):
        day = action.acted_on
        if match is None and printed is not None and printed != day:
            match = take(row.body, printed, yeas, nays)
            if match is not None:
                day = printed
        out.append(
            _vote(
                vote_key(row.session, row.body, row.bill, day, yeas, nays),
                row.body,
                day,
                row.description,
                yeas,
                nays,
                match,
                casts,
                people,
                positions[row],
            )
        )
    for c in free:  # roll calls the Docket does not name
        out.append(
            _vote(
                vote_key(c.session, c.body, c.bill, c.voted_at.date(), c.yeas, c.nays),
                c.body,
                c.voted_at.date(),
                c.motion or "Roll call",
                c.yeas,
                c.nays,
                c,
                casts,
                people,
            )
        )
    # Two roll calls on one bill, day, and tally (rare): the second takes '/2'.
    seen: dict[str, int] = defaultdict(int)
    keyed = []
    for v in out:
        seen[v.source_key] += 1
        n = seen[v.source_key]
        keyed.append(v if n == 1 else v.model_copy(update={"source_key": f"{v.source_key}/{n}"}))
    return tuple(keyed)


def printed_day(text: str, after: int) -> date | None:
    """The first day the text prints after a roll call's tally: "MF RC 151-180 03/11/2026"."""
    m = _DATE.search(text, after)
    return _day(m) if m else None


def vote_key(session: str, body: str, bill: str, day: date, yeas: int, nays: int) -> str:
    """A roll call's key from what the Docket row and the summary row both say: chamber, bill,
    day, and tally. Either file may post first, and the key stays the same when the other
    follows, so the roll call is announced once."""
    return f"{session}/{body}/{bill}/{day:%Y%m%d}/{yeas}-{nays}"


def _vote(
    key: str,
    body: str,
    voted_on: date,
    motion: str,
    yeas: int,
    nays: int,
    rc: RollCall | None,
    casts: dict[tuple[str, str, int], list[tuple[str, str]]],
    people: dict[str, Member],
    ordinal: int | None = None,
) -> VoteSnap:
    found, failed = _casts(rc, casts, people) if rc is not None else ((), False)
    # House rows carry the vote's time; Senate rows carry midnight, the day only.
    voted_at = None
    if rc is not None and rc.voted_at.time() != datetime.min.time():
        voted_at = rc.voted_at.replace(tzinfo=ZoneInfo(TZ))
    override = "veto" in motion.lower()
    return VoteSnap(
        source_key=key,
        chamber_id=CHAMBERS[body],
        voted_on=voted_on,
        voted_at=voted_at,
        day_seq=rc.number if rc else ordinal,
        motion=motion,
        motion_kind=_motion_kind(motion),  # type: ignore[arg-type]
        threshold="two_thirds_present" if override else "majority_voting",
        record_kind="roll_call",
        result=_result(motion),  # type: ignore[arg-type]
        reported_counts={"yea": yeas, "nay": nays},
        casts=found,
        count_failed=failed,
    )


# --- bills ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Lsr:
    session: str
    lsr: str
    title: str
    body: str
    bill: str
    introduced: date | None


def lsrs(body: bytes) -> dict[str, Lsr]:
    """Condensed bill number -> its LSR row, for the current year."""
    out = {}
    for r in rows("lsrs", body):
        bill = r[10].strip()
        if not bill:
            continue  # a request not yet introduced
        intro = stamp(r[15]).date() if r[15].strip() else None
        out[bill] = Lsr(r[0], r[1], " ".join(r[2].split()), r[3].strip(), bill, intro)
    return out


def sponsors_by_lsr(body: bytes) -> dict[tuple[str, str], list[tuple[int, str, bool]]]:
    out: dict[tuple[str, str], list[tuple[int, str, bool]]] = defaultdict(list)
    for r in rows("sponsors", body):
        out[(r[0], r[1])].append((int(r[2] or 0), r[3].strip(), r[4].strip() == "1"))
    return out


@dataclass(frozen=True)
class Dump:
    """The files of one poll, as bytes by part name."""

    parts: dict[str, bytes]

    def session(self) -> str:
        """The current year: the session of the LSR table."""
        years = {r[0] for r in rows("lsrs", self.parts["lsrs"])}
        if len(years) != 1:
            raise ShapeChanged(f"{FILES['lsrs']}: expected one session year, found {sorted(years)}")
        return years.pop()


def parse_dump(dump: Dump, skipped: list[str] | None = None) -> list[BillSnapshot]:
    """One snapshot per bill of the current year that has Docket rows. A bill the LSR table
    lacks, or a type not listed, is added to `skipped`."""
    skipped = skipped if skipped is not None else []
    session = dump.session()
    titles = lsrs(dump.parts["lsrs"])
    sponsors = sponsors_by_lsr(dump.parts["sponsors"])
    people = members(dump.parts["members"])
    calls_by_bill: dict[str, list[RollCall]] = defaultdict(list)
    for c in roll_calls(dump.parts["summary"]):
        if c.session == session:
            calls_by_bill[c.bill].append(c)
    casts = casts_by_vote(dump.parts["history"])
    docket: dict[str, list[DocketRow]] = defaultdict(list)
    for r in docket_rows(dump.parts["docket"]):
        if r.session == session:
            docket[r.bill].append(r)
    journals = journal_days(r for rs in docket.values() for r in rs)
    out = []
    for bill in sorted(docket):
        parsed = bill_id(bill)
        lsr = titles.get(bill)
        if parsed is None or lsr is None:
            skipped.append(f"{session}/{bill}")
            continue
        out.append(
            snapshot(
                session,
                parsed,
                lsr,
                docket[bill],
                calls_by_bill[bill],
                casts,
                sponsors,
                people,
                journals,
            )
        )
    return out


def snapshot(
    session: str,
    bill: BillId,
    lsr: Lsr,
    docket: Iterable[DocketRow],
    calls: list[RollCall],
    casts: dict[tuple[str, str, int], list[tuple[str, str]]],
    sponsors: dict[tuple[str, str], list[tuple[int, str, bool]]],
    people: dict[str, Member],
    journals: dict[tuple[str, int, int], date],
) -> BillSnapshot:
    actions = _actions(list(docket), journals)
    sponsor_rows = sorted(sponsors.get((lsr.session, lsr.lsr), []), key=lambda s: (not s[2], s[0]))
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{lsr.bill}",
        jurisdiction_id=NH,
        # The General Court numbers its bills across its two-year term (decision 0389).
        session_identifier=year_key_session("nh", int(session), bill.bill_type),
        bill_type=bill.bill_type,
        base_number=bill.base_number,
        identifier=bill.identifier,
        origin_chamber_id=CHAMBERS.get(lsr.body),
        title=lsr.title,
        classification=(BILL_TYPES[bill.bill_type],),
        introduced_on=lsr.introduced,
        actions=tuple(a for a, _ in actions),
        sponsors=tuple(
            SponsorSnap(
                name_raw=_member_name(people, pid),
                kind="primary" if prime else "cosponsor",
                ordinal=n,
                source_member_id=pid,
                chamber_id=people[pid].chamber_id if pid in people else None,
            )
            for n, (_, pid, prime) in enumerate(sponsor_rows, start=1)
        ),
        votes=_votes(actions, calls, casts, people),
        simple_resolution=bill.bill_type in SIMPLE,
    )
