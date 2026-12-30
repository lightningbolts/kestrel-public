"""Parse the Maine Bill Tracker backend (K-139, decision 0149 ME row).

The backend is the Legislature's own but undocumented, so its shape may change without notice
(decision 0149, rule 9). Every row is checked against the fields and types read here, and a
row that does not fit raises `ShapeChanged` naming the entity and the field, so a run stops
with a clear error instead of writing bad rows.

A bill is a legislative item with an LD number. Its key is the legislature (the numbering
session, '132'), the origin chamber (an SP paper is a Senate paper, an HP paper a House paper;
an IB paper, a citizen-initiated bill, takes the chamber of its earliest stamp, or none before
its first stamp, decision 0444), and the LD number (rule 6): 'LD 1' of the 132nd and 'LD 1' of
the 133rd are two bills.

* Actions are the item's stamps. A stamp's text carries `[B]` bold marks and `^` line breaks;
  both are dropped and spaces collapsed. `StampDate` is Maine wall time (rule 7: the date is
  taken as printed). Stamps are ordered by date, then by ID.
* The governor's action is not a stamp. It is in the item's own `GovernorAction` and
  `GovernorActionDate` fields, so it becomes one executive action with the Bill Tracker's
  meaning of the code (S signed, ES signed as an emergency, LNS and ELNS law without
  signature). Any other code adds no action.
* Roll calls carry member positions: Y (aye), N (nay), E (excused), X (absent), and Z
  (restricted from voting, so not voting). `NotVoting` counts the X positions, which the
  chambers print as "Absent". Any other code is a shape change.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.pipeline.normalize import clean as normalize_text
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VoteSnap,
)

SOURCE = "me-legislature"
TZ = "America/New_York"
ME = jurisdiction_id(BY_ABBR["me"])
CHAMBERS = {"H": "me-lower", "S": "me-upper"}
ORIGIN = {"HP": "me-lower", "SP": "me-upper"}
# A citizen-initiated bill (Maine Constitution Art. IV pt. 3 s. 18) is presented by petition,
# not filed in a chamber; its origin is the chamber of its earliest stamp (decision 0444).
INITIATED = "IB"


class ShapeChanged(ValueError):
    """The backend no longer answers in the shape this adapter reads."""


# --- shape checks --------------------------------------------------------------------------------

_INT = (int,)
_STR = (str,)
_OPT_INT = (int, type(None))
_OPT_STR = (str, type(None))
_BOOL = (bool,)

STAMP = {
    "StampID": _INT,
    "LegislativeItemID": _INT,
    "StampDate": _STR,
    "Chamber": _OPT_STR,
    "StampText": _OPT_STR,
}
ROLLCALL_ROW = {
    "RollcallID": _INT,
    "LegislativeItemID": _OPT_INT,
    "SessionID": _INT,
    "Chamber": _OPT_STR,
    "RollcallDateTime": _OPT_STR,
}
ROLLCALL = {
    **ROLLCALL_ROW,
    "SerialNumber": _OPT_INT,
    "MotionText": _OPT_STR,
    "ActionText": _OPT_STR,
    "Outcome": _OPT_STR,
    "Yeas": _OPT_INT,
    "Nays": _OPT_INT,
    "Excused": _OPT_INT,
    "NotVoting": _OPT_INT,
    "RollcallDetails": (list,),
}
DETAIL = {"RollcallID": _INT, "MemberCode": _STR, "Vote": _OPT_STR}
SPONSOR = {
    "LegislativeItemID": _INT,
    "MemberCode": _STR,
    "SponsorType": _OPT_STR,
    "SeqNbr": _OPT_INT,
}
GOVERNOR = {
    "LegislativeItemID": _INT,
    "SessionID": _INT,
    "LDNum": _OPT_INT,
    "GovernorAction": _OPT_STR,
    "GovernorActionDate": _OPT_STR,
    "Chapter": _OPT_STR,
}
ITEM = {
    "LegislativeItemID": _INT,
    "SessionID": _INT,
    "LDNum": _OPT_INT,
    "PaperType": _OPT_STR,
    "PaperNum": _OPT_INT,
    "OriginalTitle": _OPT_STR,
    "EmergencyStatus": _BOOL,
    "GovernorAction": _OPT_STR,
    "GovernorActionDate": _OPT_STR,
    "Chapter": _OPT_STR,
    "FinalLawType": _OPT_STR,
    "Stamps": (list,),
    "Sponsors": (list,),
    "Rollcalls": (list,),
}
SESSION = {"SessionID": _INT, "SessionType": _OPT_STR, "SessionYear": _OPT_INT}
MEMBER = {
    "MemberCode": _STR,
    "Chamber": _OPT_STR,
    "FirstName": _OPT_STR,
    "MiddleName": _OPT_STR,
    "LastName": _OPT_STR,
    "JrSr": _OPT_STR,
}


def check(entity: str, row: Any, fields: Mapping[str, tuple[type, ...]]) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ShapeChanged(f"{entity}: expected an object, got {type(row).__name__}")
    for name, types in fields.items():
        if name not in row:
            raise ShapeChanged(f"{entity}: field {name} is missing")
        value = row[name]
        # bool is an int in Python; an int field must not take a bool.
        if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
            raise ShapeChanged(
                f"{entity}: field {name} is {type(value).__name__}, expected "
                + " or ".join(t.__name__ for t in types)
            )
    return row


def rows(entity: str, body: bytes, fields: Mapping[str, tuple[type, ...]]) -> list[dict[str, Any]]:
    """A JSON array of rows, each checked."""
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"{entity}: not JSON ({e})") from e
    if not isinstance(doc, list):
        raise ShapeChanged(f"{entity}: expected a JSON array, got {type(doc).__name__}")
    return [check(entity, row, fields) for row in doc]


def _when(entity: str, value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as e:
        raise ShapeChanged(f"{entity}: not a date and time: {value!r}") from e


def _day(entity: str, value: str | None) -> date | None:
    return None if value is None else _when(entity, value).date()


# --- the change lists ----------------------------------------------------------------------------


@dataclass(frozen=True)
class FeedRow:
    row_id: int  # StampID or RollcallID
    item_id: int | None


def stamp_feed(body: bytes) -> list[FeedRow]:
    return [FeedRow(r["StampID"], r["LegislativeItemID"]) for r in rows("Stamp", body, STAMP)]


def rollcall_feed(body: bytes) -> list[FeedRow]:
    return [
        FeedRow(r["RollcallID"], r["LegislativeItemID"])
        for r in rows("Rollcall", body, ROLLCALL_ROW)
    ]


def governor_digests(body: bytes) -> dict[str, str]:
    """Per item id, what the governor's fields say: a change in any of them is a change."""
    out: dict[str, str] = {}
    for r in rows("LegislativeItem", body, GOVERNOR):
        out[str(r["LegislativeItemID"])] = "|".join(
            str(r[k] or "") for k in ("GovernorAction", "GovernorActionDate", "Chapter")
        )
    return out


_LEGISLATURE = re.compile(r"^(\d{3})(?:st|nd|rd|th) Legislature$")


@dataclass(frozen=True)
class Legislature:
    number: int  # 132
    first_year: int  # 2025, the year it convened its first regular session


def sessions(body: bytes) -> dict[int, Legislature]:
    """SessionID -> legislature. The early rows ('2001-2002') name no legislature and are left
    out; a bill in one of them is skipped."""
    out: dict[int, Legislature] = {}
    for r in rows("LegislativeSession", body, SESSION):
        m = _LEGISLATURE.match((r["SessionType"] or "").strip())
        if m and r["SessionYear"]:
            out[r["SessionID"]] = Legislature(int(m[1]), int(r["SessionYear"]))
    return out


def default_session(body: bytes) -> int:
    """The SessionID the Bill Tracker opens on: the current legislature."""
    found = [
        r["SessionID"]
        for r in rows("LegislativeSession", body, {**SESSION, "IsDefault": _BOOL})
        if r["IsDefault"]
    ]
    if len(found) != 1:
        raise ShapeChanged(f"LegislativeSession: {len(found)} default sessions, expected 1")
    return int(found[0])


@dataclass(frozen=True)
class Member:
    name: str
    chamber_id: str | None


def members(body: bytes) -> dict[str, Member]:
    out: dict[str, Member] = {}
    for r in rows("Member", body, MEMBER):
        parts = [r["FirstName"], r["MiddleName"], r["LastName"], r["JrSr"]]
        name = normalize_text(" ".join(p for p in parts if p))
        out[r["MemberCode"]] = Member(name or r["MemberCode"], CHAMBERS.get(r["Chamber"] or ""))
    return out


def ordinal(n: int) -> str:
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# --- stamps to actions ---------------------------------------------------------------------------

_MARKUP = re.compile(r"\[/?[A-Z]+\]", re.I)


def stamp_text(raw: str) -> str:
    return normalize_text(" ".join(_MARKUP.sub("", raw).replace("^", " ").split()))


# The committee's name is the run of capital words after "Committee on" ("JUDICIARY pursuant
# to Joint Rule 308.2", "HEALTH AND HUMAN SERVICES. In concurrence.").
_REFERRED = re.compile(
    r"(?i:\bREFERRED to the Committee on) ([A-Z][A-Z,'&-]+(?: [A-Z][A-Z,'&-]+)*)\b"
)
# The Senate's first step on its own papers: "Committee on JUDICIARY suggested and ordered
# printed REFERENCE to the Committee on JUDICIARY".
_SUGGESTED = re.compile(
    r"(?i:\bsuggested and ordered printed\s+REFERENCE to the Committee on)"
    r" ([A-Z][A-Z,'&-]+(?: [A-Z][A-Z,'&-]+)*)\b"
)
_RECEIVED = re.compile(
    r"\b(?:Received by the (?:Secretary of the Senate|Clerk of the House)|presented by)\b", re.I
)
_ENGROSSED = re.compile(
    r"\bPASSED TO BE ENGROSSED\b|\bCONCURRED to\b.*\bPASSAGE TO BE ENGROSSED\b", re.I
)
_ENACTED = re.compile(r"\bPASSED TO BE ENACTED\b|\bFINALLY PASSED\b", re.I)
_REPORT = re.compile(r"\bReports? (?:was |were )?READ and ACCEPTED\b|\bReport was ACCEPTED\b", re.I)
_OUGHT_NOT = re.compile(r"\bOught Not to Pass\b[^.]*\bACCEPTED\b", re.I)
_OUGHT = re.compile(r"\bOught to Pass\b[^.]*\bACCEPTED\b", re.I)
_READ_ONCE = re.compile(r"\bREAD ONCE\b", re.I)
_AMENDMENT = re.compile(r"\bAmendment \"[A-Z]+\" \([HS]-\d+\)[^.]*\bADOPTED\b", re.I)
_DEAD = re.compile(r"\bLegislative Files\b.*\bDEAD\b", re.I)
_RECONSIDER = re.compile(r"\bRECONSIDER", re.I)
_FAILED = re.compile(r"\b(?:FAILED|FAILS)\b", re.I)
_CONCUR = re.compile(r"\bin concurrence\b|\bRECEDED and CONCURRED\b", re.I)
_VETO_SUSTAINED = re.compile(r"\bVeto\b.*\bSUSTAINED\b", re.I)
_VETO_OVERRIDDEN = re.compile(r"\bnotwithstanding the objections of the Governor\b", re.I)


def stamp_parts(raw: str) -> list[str]:
    """The parts of one stamp: a stamp records several steps of one sitting, one per `^^`
    break ("Report READ and ACCEPTED.^^READ ONCE.^^... PASSED TO BE ENGROSSED")."""
    return [t for t in (normalize_text(p) for p in _MARKUP.sub("", raw).split("^")) if t]


def classify_part(text: str) -> list[ActionClass]:
    """Open Civic Data classes for one part of a stamp, from what it says the chamber did. A
    part that reconsiders, or whose motion failed, moves no stage."""
    out: list[ActionClass] = []
    if _RECEIVED.search(text) or _SUGGESTED.search(text):
        out.append("introduction")
    if _REFERRED.search(text) or _SUGGESTED.search(text):
        out.append("referral-committee")
    if _RECONSIDER.search(text):
        return [*out, "reconsideration"]
    if not _FAILED.search(text):
        if _OUGHT_NOT.search(text):
            out.append("committee-passage-unfavorable")
        elif _OUGHT.search(text):
            out.append("committee-passage-favorable")
        elif _REPORT.search(text):
            out.append("committee-passage")
        if _READ_ONCE.search(text):
            out.append("reading-1")
        if _AMENDMENT.search(text):
            out.append("amendment-passage")
        if _ENGROSSED.search(text):
            out += ["reading-3", "passage"]
        elif _ENACTED.search(text):
            out.append("passage")
        if _VETO_OVERRIDDEN.search(text):
            out.append("veto-override-passage")
    if _VETO_SUSTAINED.search(text):
        out.append("veto-override-failure")
    if _CONCUR.search(text) and "passage" in out:
        out.append("concurrence")
    if _DEAD.search(text):
        out.append("failure")
    return out


def classify(raw: str) -> tuple[ActionClass, ...]:
    """The classes of every part of one stamp, in order, each once."""
    return tuple(dict.fromkeys(c for part in stamp_parts(raw) for c in classify_part(part)))


def committee_ref(text: str) -> str | None:
    m = _REFERRED.search(text) or _SUGGESTED.search(text)
    return normalize_text(m[1].rstrip(",'&-")).title() if m else None


# The Bill Tracker's legend for the governor's action codes.
GOVERNOR_ACTIONS: dict[str, tuple[str, ActionClass]] = {
    "S": ("Signed by the Governor", "executive-signature"),
    "ES": ("Signed by the Governor as an emergency measure", "executive-signature"),
    "LNS": ("Became law without the Governor's signature", "became-law"),
    "ELNS": ("Became law without the Governor's signature as an emergency measure", "became-law"),
}
LAW_TYPES = {"ACTPUB": "P.L.", "ACTPS": "P.&S.L.", "RESOLV": "Resolves"}


# --- roll calls ----------------------------------------------------------------------------------

# Z is "Restricted": a member the House barred from voting (the chamber's own stamp prints
# "Restricted - 1"). No reported count includes it, so it is not voting.
POSITIONS = {"Y": "aye", "N": "nay", "E": "excused", "X": "absent", "Z": "not_voting"}


def motion_kind(motion: str) -> str:
    m = motion.upper()
    if "OVERRID" in m or "VETO" in m:
        return "override"
    if "RECON" in m:
        return "reconsider"
    if "ENACT" in m or "FINAL PASSAGE" in m or "ENGROSS" in m:
        return "passage"
    if "RECEDE" in m or "CONCUR" in m or "INSIST" in m or "ADHERE" in m:
        return "concurrence"
    if m.startswith("ADOPT") or "AMENDMENT" in m:
        return "amendment"
    if "REPORT" in m or " REP" in f" {m} " or "OTP" in m or "ONTP" in m:
        return "committee"
    if "TABLE" in m or "SUSPEN" in m or "POSTPONE" in m or "RULE" in m:
        return "procedural"
    return "other"


def vote_snap(r: dict[str, Any], people: Mapping[str, Member], emergency: bool) -> VoteSnap:
    check("Rollcall", r, ROLLCALL)
    chamber = CHAMBERS.get(r["Chamber"] or "")
    if chamber is None:
        raise ShapeChanged(f"Rollcall {r['RollcallID']}: chamber {r['Chamber']!r}")
    voted_on = _day("Rollcall", r["RollcallDateTime"])
    if voted_on is None:
        raise ShapeChanged(f"Rollcall {r['RollcallID']}: no RollcallDateTime")
    motion = normalize_text(r["MotionText"] or r["ActionText"] or "Roll call")
    kind = motion_kind(motion)
    casts = []
    for d in r["RollcallDetails"]:
        check("RollcallDetail", d, DETAIL)
        position = POSITIONS.get(d["Vote"] or "")
        if position is None:
            raise ShapeChanged(f"RollcallDetail {r['RollcallID']}: vote code {d['Vote']!r}")
        member = people.get(d["MemberCode"])
        casts.append(
            CastSnap(
                name_raw=member.name if member else d["MemberCode"],
                position=position,  # type: ignore[arg-type]
                source_member_id=d["MemberCode"],
            )
        )
    counts = {
        k: int(r[f])
        for k, f in (
            ("aye", "Yeas"),
            ("nay", "Nays"),
            ("excused", "Excused"),
            ("absent", "NotVoting"),
        )
        if r[f] is not None
    }
    # Maine's constitution: an emergency measure is enacted by two thirds of all elected, and a
    # veto is overridden by two thirds of those present and voting; anything else, a majority.
    if kind == "override":
        threshold = "two_thirds_present"
    elif emergency and "ENACT" in motion.upper():
        threshold = "two_thirds_elected"
    else:
        threshold = "majority_voting"
    outcome = (r["Outcome"] or "").upper()
    return VoteSnap(
        source_key=f"rollcall/{r['RollcallID']}",
        day_seq=r["SerialNumber"],
        chamber_id=chamber,
        voted_on=voted_on,
        motion=motion,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        result="pass" if outcome == "PREVAILS" else "fail" if outcome == "FAILS" else None,
        reported_counts=counts,
        casts=tuple(sorted(casts, key=lambda c: (c.source_member_id or "", c.name_raw))),
    )


# --- one bill ------------------------------------------------------------------------------------


def snapshot(
    item: Any, legislatures: Mapping[int, Legislature], people: Mapping[str, Member]
) -> BillSnapshot:
    r = check("LegislativeItem", item, ITEM)
    item_id = r["LegislativeItemID"]
    ld = r["LDNum"]
    if not ld:
        raise ShapeChanged(f"LegislativeItem {item_id}: no LD number")
    legislature = legislatures.get(r["SessionID"])
    if legislature is None:
        raise ValueError(
            f"LegislativeItem {item_id}: SessionID {r['SessionID']} names no legislature"
        )
    stamps = sorted(
        (check("Stamp", s, STAMP) for s in r["Stamps"]),
        key=lambda s: (_when("Stamp", s["StampDate"]), s["StampID"]),
    )
    if r["PaperType"] == INITIATED:
        origin = next((CHAMBERS[s["Chamber"]] for s in stamps if s["Chamber"] in CHAMBERS), None)
    else:
        origin = ORIGIN.get(r["PaperType"] or "")
        if origin is None:
            raise ValueError(f"LD {ld}: paper type {r['PaperType']!r} names no chamber")
    actions: list[ActionSnap] = []
    for s in stamps:
        text = stamp_text(s["StampText"] or "")
        if not text:
            continue
        chamber = CHAMBERS.get(s["Chamber"] or "")
        actions.append(
            ActionSnap(
                acted_on=_when("Stamp", s["StampDate"]).date(),
                chamber_id=chamber,
                actor="chamber" if chamber else "other",
                description=text,
                classification=classify(s["StampText"] or ""),
                committee_ref=committee_ref(text),
            )
        )
    governed = GOVERNOR_ACTIONS.get(r["GovernorAction"] or "")
    governor_on = _day("LegislativeItem", r["GovernorActionDate"])
    if governed and governor_on:
        actions.append(
            ActionSnap(
                acted_on=governor_on,
                chamber_id=None,
                actor="executive",
                description=governed[0],
                classification=(governed[1],),
            )
        )
    cite = None
    if r["Chapter"] and r["FinalLawType"] in LAW_TYPES:
        cite = f"{LAW_TYPES[r['FinalLawType']]} {legislature.first_year}, c. {r['Chapter'].strip()}"

    sponsors: list[SponsorSnap] = []
    for s in sorted(
        (check("Sponsor", s, SPONSOR) for s in r["Sponsors"]),
        key=lambda s: (s["SponsorType"] != "P", s["SeqNbr"] or 0, s["MemberCode"]),
    ):
        member = people.get(s["MemberCode"])
        sponsors.append(
            SponsorSnap(
                name_raw=member.name if member else s["MemberCode"],
                kind="primary" if s["SponsorType"] == "P" else "cosponsor",
                ordinal=len(sponsors) + 1,
                source_member_id=s["MemberCode"],
                chamber_id=member.chamber_id if member else None,
            )
        )
    votes = sorted(
        (vote_snap(v, people, r["EmergencyStatus"]) for v in r["Rollcalls"]),
        key=lambda v: (v.voted_on, v.source_key),
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{legislature.number}/LD {ld}",
        jurisdiction_id=ME,
        session_identifier=str(legislature.number),
        bill_type="LD",
        base_number=int(ld),
        identifier=f"LD {ld}",
        origin_chamber_id=origin,
        title=normalize_text(r["OriginalTitle"] or f"LD {ld}"),
        classification=("bill",),
        introduced_on=min((a.acted_on for a in actions), default=None),
        session_law_cite=cite,
        actions=tuple(actions),
        sponsors=tuple(sponsors),
        votes=tuple(votes),
    )


def items(body: bytes) -> list[Any]:
    """The items of a LegislativeItem read, unchecked: `snapshot` checks each one, so one
    malformed bill fails alone."""
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"LegislativeItem: not JSON ({e})") from e
    if not isinstance(doc, list):
        raise ShapeChanged(f"LegislativeItem: expected a JSON array, got {type(doc).__name__}")
    return doc


def item_ids(body: bytes) -> list[int]:
    return [
        int(check("LegislativeItem", i, {"LegislativeItemID": _INT})["LegislativeItemID"])
        for i in items(body)
    ]


def snapshots(
    body: bytes, legislatures: Mapping[int, Legislature], people: Mapping[str, Member]
) -> Sequence[BillSnapshot]:
    return [snapshot(i, legislatures, people) for i in items(body)]
