"""New Jersey Legislature floor roll calls (njleg.state.nj.us, decision 0096).

* Floor votes: the legislature rebuilds one zip a chamber a calendar year each morning,
  `https://pub.njleg.gov/votes/A2026.zip` (Assembly) and `S2026.zip` (Senate). Each holds one or
  two CSV files (`A2025.txt`, and `A2025End.txt` for the January days before a new Legislature)
  with a row per member per roll call: "Bill", "Full_Name", "Session_Date", "CurrentStatus",
  "Abstract", "Action", "Legislator_Vote". The file gives a date but no time and no roll call
  number. A bill can have two roll calls on one motion in one day; the file lists each one's
  members in a block of their own, in the order the roll calls were taken, so the k-th time a
  member appears in a (bill, date, motion) group is the k-th roll call.
* Printed totals: `https://www.njleg.state.nj.us/api/billDetail/sessionVotes/<bill>/<year>`
  gives a bill's floor roll calls with their counts and Sequence_Number, for the current
  Legislature only (the year is ignored). Voice votes (VoteTypeCode V) have no roll.

Positions say aye and nay (AGENTS.md rule 9): Y is aye, N is nay, A (abstain) is present, and
an empty vote is not voting. Dates are the legislature's own, Eastern (rule 7).
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.congress.votes import direction, motion_kind
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/New_York"
SOURCE = "nj-njleg"  # ingest.raw_objects.source and the vote source_key prefix
FILES = "https://pub.njleg.gov/votes"
API = "https://www.njleg.state.nj.us/api/billDetail/sessionVotes"
CHAMBER_ID = {"A": "nj-lower", "S": "nj-upper"}
SEATS = {"nj-lower": 80, "nj-upper": 40}  # N.J. Const. art. IV, s. I, II

_POSITIONS: dict[str, CastPosition] = {"Y": "aye", "N": "nay", "A": "present", "": "not_voting"}
BILL_TYPES = ("A", "S", "AR", "SR", "AJR", "SJR", "ACR", "SCR")


def session_years(identifier: str) -> tuple[int, int]:
    """The two calendar years of a Legislature ('222' -> (2026, 2027))."""
    if not re.fullmatch(r"\d{3}", identifier.strip()):
        raise ValueError(f"New Jersey session {identifier!r}")
    start = 2026 + 2 * (int(identifier) - 222)
    return start, start + 1


def floor_url(house: str, year: int) -> str:
    return f"{FILES}/{house}{year}.zip"


def totals_url(bill: str, year: int) -> str:
    return f"{API}/{bill}/{year}"


@dataclass(frozen=True)
class BillRef:
    bill_type: str  # core.bills.bill_type: 'A', 'S', 'AJR', ...
    number: int

    @property
    def key(self) -> str:  # the site's bill id, 'A4071'
        return f"{self.bill_type}{self.number}"


def parse_bill(raw: str) -> BillRef:
    m = re.fullmatch(r"([A-Z]+)\s*0*(\d{1,5})", raw.strip().upper())
    if m is None or m[1] not in BILL_TYPES:
        raise ValueError(f"New Jersey bill {raw!r}")
    return BillRef(m[1], int(m[2]))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "vote"


@dataclass(frozen=True)
class FloorRollCall:
    house: str  # 'A' or 'S'
    bill: BillRef
    voted_on: date
    action: str  # the motion as the file prints it: '3RDG FINAL PASSAGE'
    ordinal: int  # 1 for the first roll call on this bill, day, and motion, then 2, ...
    casts: tuple[tuple[str, str], ...]  # (name as printed, vote code)

    @property
    def chamber_id(self) -> str:
        return CHAMBER_ID[self.house]

    def source_key(self, session: str) -> str:
        return (
            f"{SOURCE}:{session}:{self.house}:{self.voted_on.isoformat()}:{self.bill.key}"
            f":{_slug(self.action)}:{self.ordinal}"
        )


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


_HEADER = ["Bill", "Full_Name", "Session_Date", "CurrentStatus", "Abstract", "Action"]


def parse_floor_zip(body: bytes, house: str) -> list[FloorRollCall]:
    """Every roll call in one chamber's yearly zip, oldest first."""
    if house not in CHAMBER_ID:
        raise ValueError(f"New Jersey house {house!r}")
    # (bill, date, action) -> list of roll calls, each a list of (name, code), in file order
    groups: dict[tuple[str, date, str], list[list[tuple[str, str]]]] = {}
    seen: dict[tuple[str, date, str], dict[str, int]] = defaultdict(dict)  # rows per member
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = sorted(n for n in z.namelist() if n.lower().endswith(".txt"))
        if not names:
            raise ValueError("no vote file in the zip")
        for name in names:
            rows = csv.reader(io.StringIO(_decode(z.read(name))))
            header = next(rows, [])
            if [h.strip() for h in header[:6]] != _HEADER:
                raise ValueError(f"{name}: header {header!r}")
            for row in rows:
                if not row or not "".join(row).strip():
                    continue
                bill, member, day, action = row[0].strip(), row[1].strip(), row[2], row[5]
                code = row[6].strip().upper() if len(row) > 6 else ""
                key = (bill, datetime.strptime(day.strip(), "%m/%d/%Y").date(), action.strip())
                calls = groups.setdefault(key, [])
                n = seen[key].get(member, 0)
                seen[key][member] = n + 1
                while len(calls) <= n:
                    calls.append([])
                calls[n].append((member, code))
    found = [
        FloorRollCall(house, parse_bill(bill), day, action, i + 1, tuple(casts))
        for (bill, day, action), calls in groups.items()
        for i, casts in enumerate(calls)
    ]
    return sorted(found, key=lambda r: (r.voted_on, r.bill.bill_type, r.bill.number, r.action))


@dataclass(frozen=True)
class Totals:
    house: str
    voted_on: date
    action: str
    sequence: int
    counts: dict[str, int]  # by position


def parse_totals(body: bytes) -> list[Totals]:
    """A bill's recorded floor roll calls from the vote API, in Sequence_Number order. The API's
    timestamps carry a 'Z' they do not mean; the date is taken as written."""
    data = json.loads(body)
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError("vote API: not a list of four parts")
    found = []
    for r in data[1]:
        if str(r.get("VoteTypeCode", "")).strip().upper() != "R":
            continue  # a voice vote has no roll
        house = str(r.get("HouseForVotes", "")).strip().upper()
        if house not in CHAMBER_ID:
            raise ValueError(f"vote API: house {r.get('HouseForVotes')!r}")
        counts = {
            "aye": int(r["Votes_Yes"]),
            "nay": int(r["Votes_No"]),
            "not_voting": int(r["Not_Voting"]),
            "present": int(r.get("Abstains") or 0),
        }
        found.append(
            Totals(
                house,
                datetime.strptime(str(r["Agenda_Date"]).strip(), "%m/%d/%Y").date(),
                str(r["Action"]).strip(),
                int(r["Sequence_Number"]),
                counts,
            )
        )
    return sorted(found, key=lambda t: t.sequence)


def totals_for(roll: FloorRollCall, totals: list[Totals]) -> Totals | None:
    """The printed counts of a roll call: the API's k-th roll call with the same chamber, day,
    and motion, by Sequence_Number. None when the API does not list it."""
    same = [
        t
        for t in totals
        if t.house == roll.house and t.voted_on == roll.voted_on and t.action == roll.action
    ]
    return same[roll.ordinal - 1] if len(same) >= roll.ordinal else None


# --- names -------------------------------------------------------------------------------------

_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv)\b\.?", re.I)


def fold(name: str) -> str:
    """A name for matching: accents, case, spaces, and punctuation dropped."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", plain.lower())


def vote_name(raw: str) -> tuple[str, str]:
    """A printed name as (folded surname, folded first name): 'Azzariti Jr., John V.' ->
    ('azzariti', 'john'), 'Rodriguez, Ed' -> ('rodriguez', 'ed')."""
    surname, _, given = raw.partition(",")
    first = given.split()[0] if given.split() else ""
    return fold(_SUFFIX.sub(" ", surname)), fold(first)


# --- the vote ----------------------------------------------------------------------------------


def nj_motion_kind(action: str) -> str:
    a = action.upper()
    if "OVERRIDE" in a or "VETO" in a:
        return "override"
    if "FINAL PASSAGE" in a or "3RDG" in a:
        return "passage"
    if a.startswith("CONCUR") or "GOV REC" in a or "ADOPT GR" in a:
        return "concurrence"
    if "RECONSIDER" in a:
        return "reconsider"
    if re.search(r"\bTAB(LE)?\b", a) or "SUSPEND" in a or "RETURN" in a:
        return "procedural"
    if a.startswith("AMEND") or "STRIKE OUT" in a:
        return "amendment"
    return motion_kind(action)


def threshold(kind: str, bill: BillRef) -> str:
    """What the roll call needs (decision 0096). A bill or joint resolution passes, or is
    passed again with the Governor's recommendations, with a majority of the members elected
    (N.J. Const. art. IV, s. IV, par. 6; art. V, s. I, par. 14); a veto is overridden by
    two-thirds of the members elected (art. V, s. I, par. 14). The rules for other motions and
    for simple and concurrent resolutions are the houses' own, so those are 'other'."""
    if kind == "override":
        return "two_thirds_elected"
    if kind in ("passage", "concurrence") and bill.bill_type in ("A", "S", "AJR", "SJR"):
        return "majority_elected"
    return "other"


def outcome(kind: str, rule: str, chamber_id: str, ayes: int) -> str | None:
    """Pass or fail, from the ayes and the members elected. None when the threshold is 'other'
    (the file prints no outcome)."""
    seats = SEATS[chamber_id]
    if rule == "majority_elected":
        return "pass" if ayes > seats // 2 else "fail"
    if rule == "two_thirds_elected":
        return "pass" if 3 * ayes >= 2 * seats else "fail"
    return None


def vote_snap(
    roll: FloorRollCall,
    session: str,
    person: dict[str, str | None],
    totals: Totals | None,
) -> VoteSnap:
    """One roll call as a VoteSnap. `person` maps a printed name to a core.people id. The API
    supplies the roll number and printed counts for the current Legislature."""
    casts = []
    for name, code in roll.casts:
        if code not in _POSITIONS:
            raise ValueError(f"vote code {code!r} for {name}")
        casts.append(
            CastSnap(
                name_raw=name,
                position=_POSITIONS[code],
                person_id=person.get(name),
                source_member_id=name,
            )
        )
    names = [n for n, _ in roll.casts]
    if len(set(names)) != len(names):
        raise ValueError("a member is listed twice on one roll call")
    kind = nj_motion_kind(roll.action)
    rule = threshold(kind, roll.bill)
    ayes = sum(1 for c in casts if c.position == "aye")
    return VoteSnap(
        source_key=roll.source_key(session),
        day_seq=totals.sequence if totals else roll.ordinal,
        chamber_id=roll.chamber_id,
        voted_on=roll.voted_on,
        motion=roll.action[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, roll.action),  # type: ignore[arg-type]
        threshold=rule,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=outcome(kind, rule, roll.chamber_id, ayes),  # type: ignore[arg-type]
        reported_counts=totals.counts if totals else {},
        casts=tuple(casts),
    )


def eastern_today(now: datetime | None = None) -> date:
    return (now or datetime.now(ZoneInfo(TZ))).astimezone(ZoneInfo(TZ)).date()
