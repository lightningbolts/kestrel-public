"""House Clerk and Senate roll call XML -> VoteSnaps (K-07, spec sections 5 and 15).

* House: `https://clerk.house.gov/evs/<year>/roll<NNN>.xml`, one file per roll call. A roll call
  that is not posted yet comes back as HTTP 200 with a short `<xml>Error ...</xml>` body, so
  `parse_house` raises `NotPosted` on any root other than `rollcall-vote`.
* Senate: `https://www.senate.gov/legislative/LIS/roll_call_lists/vote_menu_<congress>_<session>.xml`
  lists a session's votes, and `.../roll_call_votes/vote<congress><session>/vote_<congress>_
  <session>_<NNNNN>.xml` holds one vote.

Positions say aye and nay (AGENTS.md rule 9): Yea, Aye, and Guilty are aye; Nay, No, and Not
Guilty are nay. Reported counts are stored under the labels the committer maps
(`yea`, `nay`, `present`, `not voting`), so `counts_match` compares casts with the source's
totals. The Senate prints members who did not vote as "absent" in its totals and "Not Voting"
on each member; both are `not_voting` here (decision 0015).

Legislative dates are Eastern (rule 7): `voted_on` is the date the chamber printed, and
`voted_at` the printed time in America/New_York.
"""

from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.congress.identity import CongressBillId, parse_congress_bill_id
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/New_York"
HOUSE_SOURCE = "house-clerk"  # ingest.raw_objects.source of House payloads
SENATE_SOURCE = "senate-lis"

_POSITIONS: dict[str, CastPosition] = {
    "yea": "aye",
    "aye": "aye",
    "yes": "aye",
    "y": "aye",
    "guilty": "aye",
    "nay": "nay",
    "no": "nay",
    "n": "nay",
    "not guilty": "nay",
    "present": "present",
    "present, giving live pair": "present",
    "not voting": "not_voting",
}


class NotPosted(Exception):
    """The House Clerk has no roll call at this number yet."""


class UnsupportedVote(Exception):
    """A roll call whose casts are not positions, such as the election of the Speaker, where
    each member names a candidate. It is skipped and counted."""


@dataclass(frozen=True)
class BillRef:
    congress: int
    bill: CongressBillId


@dataclass(frozen=True)
class ParsedVote:
    vote: VoteSnap
    congress: int
    session: int
    bill: BillRef | None  # None for a vote on no bill: a nomination, a quorum call, the Journal


def house_url(year: int, roll: int) -> str:
    return f"https://clerk.house.gov/evs/{year}/roll{roll:03d}.xml"


def senate_menu_url(congress: int, session: int) -> str:
    return (
        f"https://www.senate.gov/legislative/LIS/roll_call_lists/vote_menu_{congress}_{session}.xml"
    )


def senate_url(congress: int, session: int, number: int) -> str:
    return (
        "https://www.senate.gov/legislative/LIS/roll_call_votes/"
        f"vote{congress}{session}/vote_{congress}_{session}_{number:05d}.xml"
    )


def congress_session(today: date) -> tuple[int, int]:
    """The Congress and session meeting on a day. A Congress starts on January 3 of an odd
    year, so January 1 and 2 belong to the Congress before (its second session)."""
    year = today.year
    if year % 2 == 1 and today < date(year, 1, 3):
        year -= 1
    return (year - 1789) // 2 + 1, 1 if year % 2 == 1 else 2


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def _t(el: ET.Element | None, path: str) -> str:
    if el is None:
        return ""
    found = el.find(path)
    return _clean(found.text) if found is not None else ""


def _int(text: str) -> int:
    return int(text) if text.strip() else 0


def position(raw: str) -> CastPosition:
    found = _POSITIONS.get(_clean(raw).lower())
    if found is None:
        raise UnsupportedVote(f"cast {raw!r}")
    return found


_PROCEDURAL = re.compile(
    r"\b(recommit|table|previous question|proceed|discharge|refer|referral|adjourn|quorum"
    r"|call of the house|journal|point of order|waive|instruct|postpone|commit"
    r"|decision of the chair)\b"
)


def motion_kind(question: str) -> str:
    q = question.lower()
    if "cloture" in q:
        return "cloture"
    if "reconsider" in q:
        return "reconsider"
    if "veto" in q or "objections of the president" in q or "override" in q:
        return "override"
    if re.search(r"\bconcur\b", q):  # not "concurrent resolution"
        return "concurrence"
    if _PROCEDURAL.search(q):
        return "procedural"
    if "amendment" in q or "amdt" in q:
        return "amendment"
    if "nomination" in q or "treaty" in q or "ratification" in q:
        return "other"
    if any(
        p in q for p in ("pass", "suspend the rules", "conference report", "resolution", "the bill")
    ):
        return "passage"
    return "other"


def direction(kind: str, question: str) -> int | None:
    """+1 when an aye moves the bill forward (spec section 15). Only the clear cases are set;
    the derived views treat null as no lean."""
    if "recommit" in question.lower():
        return -1
    if kind in ("passage", "concurrence", "override", "cloture"):
        return 1
    return None


def result(text: str) -> str | None:
    t = text.lower()
    if "veto sustained" in t:
        return "fail"  # an override vote that failed
    fail = ("not agreed", "not sustained", "not well taken", "rejected", "failed", "defeated")
    if any(w in t for w in fail) or "not guilty" in t or "not passed" in t:
        return "fail"
    ok = (
        "passed",
        "agreed",
        "confirmed",
        "adopted",
        "sustained",
        "well taken",
        "overridden",
        "guilty",
        "ratified",
        "invoked",
    )
    if any(w in t for w in ok):
        return "pass"
    return None


def _bill(raw: str, congress: int) -> BillRef | None:
    try:
        return BillRef(congress, parse_congress_bill_id(raw))
    except ValueError:
        return None


# --- House -------------------------------------------------------------------------------------

_HOUSE_DATE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")
_MONTHS = {
    m: i
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}


def _house_when(meta: ET.Element) -> tuple[date, datetime | None]:
    m = _HOUSE_DATE.match(_t(meta, "action-date"))
    if not m:
        raise ValueError(f"House action-date {_t(meta, 'action-date')!r}")
    day = date(int(m[3]), _MONTHS[m[2].lower()], int(m[1]))
    time_el = meta.find("action-time")
    at = None
    if time_el is not None:
        etz = time_el.get("time-etz")
        try:
            if etz:
                t = datetime.strptime(etz, "%H:%M").time()
            else:
                t = datetime.strptime(_clean(time_el.text), "%I:%M %p").time()
            at = datetime.combine(day, t, ZoneInfo(TZ))
        except ValueError:
            at = None
    return day, at


def _house_threshold(vote_type: str) -> str:
    t = vote_type.upper()
    if "2/3" in t:
        return "two_thirds_present"
    if "QUORUM" in t:
        return "other"
    return "majority_voting"


def house_posted(xml: bytes) -> bool:
    """False for the Clerk's answer to a roll call not posted yet: HTTP 200 with
    '<xml>Error sanitizing file ...</xml>'. Anything else counts as posted, so a malformed
    roll call is reported by the parser rather than taken for the end of the list."""
    try:
        return ET.fromstring(xml).tag != "xml"
    except ET.ParseError:
        return True


def parse_house(xml: bytes, people: Mapping[str, str]) -> ParsedVote:
    """One House roll call. `people` maps bioguide ids to core.people ids."""
    root = ET.fromstring(xml)
    if root.tag != "rollcall-vote":
        raise NotPosted(_clean(root.text))
    meta = root.find("vote-metadata")
    if meta is None:
        raise ValueError("no <vote-metadata>")
    congress = int(_t(meta, "congress"))
    session = int(re.sub(r"\D", "", _t(meta, "session")))
    roll = int(_t(meta, "rollcall-num"))
    question = _t(meta, "vote-question")
    kind = motion_kind(question)
    voted_on, voted_at = _house_when(meta)
    totals = meta.find("vote-totals/totals-by-vote")
    counts = {
        "yea": _int(_t(totals, "yea-total")),
        "nay": _int(_t(totals, "nay-total")),
        "present": _int(_t(totals, "present-total")),
        "not voting": _int(_t(totals, "not-voting-total")),
    }
    casts = []
    for rv in root.findall("vote-data/recorded-vote"):
        leg = rv.find("legislator")
        if leg is None:
            continue
        name = leg.get("unaccented-name") or _clean(leg.text)
        party, state = leg.get("party") or "", leg.get("state") or ""
        casts.append(
            CastSnap(
                name_raw=f"{name} ({party}-{state})" if party and state else name,
                position=position(_t(rv, "vote")),
                person_id=people.get(leg.get("name-id") or ""),
            )
        )
    vote = VoteSnap(
        source_key=f"us-house-{congress}-{session}-{roll}",
        chamber_id="us-lower",
        voted_on=voted_on,
        voted_at=voted_at,
        motion=question or _t(meta, "vote-type"),
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, question),  # type: ignore[arg-type]
        threshold=_house_threshold(_t(meta, "vote-type")),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=result(_t(meta, "vote-result")),  # type: ignore[arg-type]
        reported_counts=counts,
        casts=tuple(casts),
    )
    return ParsedVote(vote, congress, session, _bill(_t(meta, "legis-num"), congress))


# --- Senate ------------------------------------------------------------------------------------

_SENATE_DATE = re.compile(r"^([A-Za-z]+) (\d{1,2}), (\d{4}),? *(\d{1,2}:\d{2} [AP]M)?$")

# Matches a senator to core.people: (state, last name, first name, vote date) -> person id.
SenatorMatcher = Callable[[str, str, str, date], str | None]


def _senate_when(text: str) -> tuple[date, datetime | None]:
    m = _SENATE_DATE.match(_clean(text))
    if not m:
        raise ValueError(f"Senate vote_date {text!r}")
    day = datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%B %d %Y").date()
    at = None
    if m[4]:
        t = datetime.strptime(m[4], "%I:%M %p").time()
        at = datetime.combine(day, t, ZoneInfo(TZ))
    return day, at


def _senate_threshold(requirement: str) -> str:
    return {
        "1/2": "majority_voting",
        "2/3": "two_thirds_present",
        "3/5": "three_fifths_elected",
    }.get(requirement.replace(" ", ""), "other")


def _senate_bill(root: ET.Element, congress: int) -> BillRef | None:
    doc = root.find("document")
    doc_congress = _int(_t(doc, "document_congress")) or congress
    found = _bill(f"{_t(doc, 'document_type')}{_t(doc, 'document_number')}", doc_congress)
    if found is not None:
        return found
    # An amendment vote names the amendment as its document and the bill it amends below.
    return _bill(_t(root, "amendment/amendment_to_document_number"), doc_congress)


def senate_posted(xml: bytes) -> bool:
    """False for the HTML page ('Roll Call Vote Unavailable') the Senate serves, with HTTP 200,
    for a vote its menu already lists but whose file is not posted yet."""
    return b"<html" not in xml[:2048].lower()


def parse_senate(xml: bytes, match: SenatorMatcher) -> ParsedVote:
    root = ET.fromstring(xml)
    if root.tag != "roll_call_vote":
        raise ValueError(f"not a Senate roll call: <{root.tag}>")
    congress = int(_t(root, "congress"))
    session = int(_t(root, "session"))
    number = int(_t(root, "vote_number"))
    voted_on, voted_at = _senate_when(_t(root, "vote_date"))
    question = _t(root, "question")
    full_question = _t(root, "vote_question_text") or question
    kind = motion_kind(full_question)
    count = root.find("count")
    counts = {
        "yea": _int(_t(count, "yeas")),
        "nay": _int(_t(count, "nays")),
        "present": _int(_t(count, "present")),
        "not voting": _int(_t(count, "absent")),
    }
    casts = []
    for member in root.findall("members/member"):
        last, first, state = (
            _t(member, "last_name"),
            _t(member, "first_name"),
            _t(member, "state"),
        )
        casts.append(
            CastSnap(
                name_raw=_t(member, "member_full") or f"{last} ({state})",
                position=position(_t(member, "vote_cast")),
                person_id=match(state, last, first, voted_on),
            )
        )
    vote = VoteSnap(
        source_key=f"us-senate-{congress}-{session}-{number}",
        chamber_id="us-upper",
        voted_on=voted_on,
        voted_at=voted_at,
        motion=full_question if len(full_question) <= 300 else question,
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, full_question),  # type: ignore[arg-type]
        threshold=_senate_threshold(_t(root, "majority_requirement")),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=result(_t(root, "vote_result")),  # type: ignore[arg-type]
        reported_counts=counts,
        casts=tuple(casts),
    )
    return ParsedVote(vote, congress, session, _senate_bill(root, congress))


def parse_senate_menu(xml: bytes) -> tuple[int, int, list[int]]:
    """(congress, session, vote numbers) from a session's vote menu."""
    root = ET.fromstring(xml)
    if root.tag != "vote_summary":
        raise ValueError(f"not a Senate vote menu: <{root.tag}>")
    numbers = sorted(int(_t(v, "vote_number")) for v in root.findall("votes/vote"))
    return int(_t(root, "congress")), int(_t(root, "session")), numbers


def name_key(name: str) -> str:
    """A last name for matching: no accents, letters only, lower case."""
    plain = unicodedata.normalize("NFKD", name)
    return "".join(c for c in plain if c.isalpha()).lower()


@dataclass(frozen=True)
class SenateSeat:
    person_id: str
    state: str  # 'WA'
    family_name: str
    given_name: str
    start: date
    end: date | None


def senator_matcher(seats: list[SenateSeat]) -> SenatorMatcher:
    """Match by state and last name among senators serving on the vote date, then by first
    name when two match. No match, or more than one, leaves the cast without a person."""

    def match(state: str, last: str, first: str, on: date) -> str | None:
        found = [
            s
            for s in seats
            if s.state == state.upper()
            and name_key(s.family_name) == name_key(last)
            and s.start <= on
            and (s.end is None or on < s.end)
        ]
        if len(found) > 1:
            first_key = name_key(first)
            found = [s for s in found if name_key(s.given_name).startswith(first_key[:3])]
        ids = {s.person_id for s in found}
        return ids.pop() if len(ids) == 1 else None

    return match
