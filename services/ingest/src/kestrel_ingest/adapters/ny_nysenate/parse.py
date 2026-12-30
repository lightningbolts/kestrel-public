"""Open Legislation payloads into a BillSnapshot (K-107, decision 0207).

The bill response (`/api/3/bills/{session}/{printNo}?view=no_fulltext`) holds every amendment
version, the actions of both houses and the Senate's committee and floor votes. The Assembly's
votes come from its own page (`assembly.parse_votes`) and join the same snapshot.

Identity (rule 6): a bill is its session's two-year identifier ('2025-2026' for session year
2025), its type letter (S, A, J, K, ...) and its base number. An amendment letter (S1234A) is a
version, never a new bill. This is the key Open States uses for New York ('S 1234'), so both
sources land on one row and precedence decides which wins (decision 0014).

Open Legislation gives local New York dates with no offset, which are the legislative dates as
they stand (rule 7). The response shape is checked as it is read: a missing field raises
`ShapeChanged` and the bill fails with an error instead of writing a wrong row.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from typing import Any

from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate.assembly import LOWER, Committees, own_committee
from kestrel_ingest.identity import BillKey
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    CommitteeSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ny-nysenate"
NY = "ocd-jurisdiction/country:us/state:ny/government"
TZ = "America/New_York"
UPPER = "ny-upper"
CHAMBERS = {"SENATE": UPPER, "ASSEMBLY": LOWER}
SENATE_SEATS = 63  # a bill passes with a majority of the members elected, 32

# Open Legislation's vote codes. AYEWR is "aye with reservations": an aye (rule 9). ABD is an
# abstention.
VOTE_CODES: dict[str, CastPosition] = {
    "AYE": "aye",
    "AYEWR": "aye",
    "NAY": "nay",
    "EXC": "excused",
    "ABS": "absent",
    "ABD": "not_voting",
}

# Single-house resolutions: final once their own house adopts them.
SIMPLE_RESOLUTION_TYPES = {"J", "K"}

_PRINT_NO = re.compile(r"^([A-Z])(\d+)([A-Z]?)$")

# Action text -> classes, in order; the first match wins. The text is Open Legislation's own,
# upper case ('REFERRED TO HEALTH', 'PASSED SENATE', 'SIGNED CHAP.123').
_ACTIONS: list[tuple[re.Pattern[str], tuple[ActionClass, ...]]] = [
    (re.compile(r"^SIGNED CHAP"), ("executive-signature",)),
    (re.compile(r"^VETOED"), ("executive-veto",)),
    (re.compile(r"^DELIVERED TO GOVERNOR"), ("executive-receipt",)),
    (re.compile(r"^(?:RE)?PASSED (?:SENATE|ASSEMBLY)"), ("passage",)),
    (re.compile(r"^ADOPTED\b"), ("passage",)),
    (re.compile(r"^(?:LOST|DEFEATED)\b"), ("failure",)),
    (re.compile(r"\bENACTING CLAUSE STRICKEN"), ("withdrawal",)),
    (re.compile(r"^(?:VOTE RECONSIDERED|RECALLED FROM)"), ("reconsideration",)),
    (re.compile(r"^SUBSTITUTED (?:BY|FOR)\b"), ("substitution",)),
    (re.compile(r"^AMEND(?:ED)?\b.*\bRECOMMIT"), ("amendment-passage", "referral-committee")),
    (re.compile(r"^AMEND(?:ED)?\b"), ("amendment-passage",)),
    (
        re.compile(r"^REPORTED\b.*\b(?:REFERRED|COMMITTED) TO\b"),
        ("committee-passage", "referral-committee"),
    ),
    (re.compile(r"^REPORTED\b"), ("committee-passage",)),
    (re.compile(r"^1ST REPORT CAL"), ("committee-passage",)),
    (re.compile(r"^2ND REPORT CAL"), ("reading-2",)),
    (re.compile(r"^(?:ADVANCED|ORDERED|RESTORED) TO THIRD READING"), ("reading-3",)),
    (re.compile(r"^(?:RE)?(?:REFERRED|COMMITTED) TO\b"), ("referral-committee",)),
    (re.compile(r"^TABLED\b"), ("deferral",)),
]
_REFERRAL = re.compile(r"\b(?:REFERRED|COMMITTED|RECOMMIT(?:TED)?) TO\s+(.+?)\s*$")
_EXECUTIVE: set[ActionClass] = {"executive-signature", "executive-veto"}


class ShapeChanged(ValueError):
    """An Open Legislation response no longer has the shape this parser reads."""


def _get(obj: Any, *path: str) -> Any:
    for name in path:
        if not isinstance(obj, dict) or name not in obj:
            raise ShapeChanged(f"no {'.'.join(path)} in the Open Legislation response")
        obj = obj[name]
    return obj


def _items(obj: Any, *path: str) -> list[Any]:
    """`{"items": [...], "size": n}` lists; a null block is empty."""
    block = _get(obj, *path) if path else obj
    if block is None:
        return []
    items = _get(block, "items")
    if not isinstance(items, list):
        raise ShapeChanged(f"{'.'.join(path)}.items is not a list")
    return items


def loads(body: bytes) -> dict[str, Any]:
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("success") is not True:
        message = data.get("message") if isinstance(data, dict) else None
        raise ShapeChanged(f"Open Legislation answered without success: {message!r}")
    return data


def session_identifier(session: int) -> str:
    """Session year 2025 -> '2025-2026', the core.sessions identifier."""
    start = session if session % 2 else session - 1
    return f"{start}-{start + 1}"


def session_year(today: date) -> int:
    """The session year (odd) that covers today."""
    return today.year if today.year % 2 else today.year - 1


def bill_key(base_print_no: str, session: int, chamber: str) -> BillKey:
    m = _PRINT_NO.match(base_print_no)
    if not m or m[3]:
        raise ShapeChanged(f"not a base print number: {base_print_no!r}")
    return BillKey(
        jurisdiction_id=NY,
        session_identifier=session_identifier(session),
        chamber_id=CHAMBERS[chamber],
        bill_type=m[1],
        base_number=int(m[2]),
    )


def ref_key(session: int, base_print_no: str) -> str:
    return f"{session}/{base_print_no}"


# --- the change list and the listing --------------------------------------------------------------


def update_page(body: bytes) -> tuple[list[dict[str, Any]], int, int]:
    """One page of the bill update feed: its items, the total, and the last offset on it."""
    data = loads(body)
    items = _items(data, "result")
    for item in items:
        _get(item, "id", "basePrintNo")
        _get(item, "id", "session")
        _get(item, "processedDateTime")
    return items, int(_get(data, "total")), int(_get(data, "offsetEnd"))


def listing_page(body: bytes) -> tuple[list[tuple[int, str]], int, int]:
    """One page of a session listing with `idsOnly=true`: (session, base print no) pairs."""
    data = loads(body)
    ids = [(int(_get(i, "session")), str(_get(i, "basePrintNo"))) for i in _items(data, "result")]
    return ids, int(_get(data, "total")), int(_get(data, "offsetEnd"))


# --- one bill -------------------------------------------------------------------------------------


def classify(text: str) -> tuple[ActionClass, ...]:
    for pattern, classes in _ACTIONS:
        if pattern.search(text):
            return classes
    return ()


def _action(item: dict[str, Any], first: bool) -> ActionSnap:
    text = " ".join(str(_get(item, "text")).split())
    classes = classify(text)
    if first and ("referral-committee" in classes or not classes):
        classes = ("introduction", *classes)
    executive = bool(set(classes) & _EXECUTIVE)
    referral = _REFERRAL.search(text) if "referral-committee" in classes else None
    return ActionSnap(
        acted_on=date.fromisoformat(str(_get(item, "date"))[:10]),
        chamber_id=None if executive else CHAMBERS[str(_get(item, "chamber"))],
        actor="executive"
        if executive
        else "committee"
        if "committee-passage" in classes
        else "chamber",
        description=text,
        classification=classes,
        committee_ref=referral[1] if referral else None,
    )


def _member_name(member: dict[str, Any]) -> str:
    return str(member.get("fullName") or member.get("shortName") or "").strip()


def _sponsors(result: dict[str, Any], active: dict[str, Any], chamber: str) -> list[SponsorSnap]:
    sponsor = _get(result, "sponsor") or {}
    member = sponsor.get("member")
    out: list[SponsorSnap] = []
    if member:
        out.append(
            SponsorSnap(
                name_raw=_member_name(member),
                kind="primary",
                ordinal=1,
                source_member_id=str(member["memberId"]) if member.get("memberId") else None,
                chamber_id=chamber,
            )
        )
    elif sponsor.get("rules"):
        out.append(SponsorSnap(name_raw="Rules Committee", kind="primary", ordinal=1))
    elif sponsor.get("budget"):
        out.append(SponsorSnap(name_raw="Budget Bill", kind="primary", ordinal=1))
    for block in ("coSponsors", "multiSponsors"):
        for m in _items(active.get(block)) if active.get(block) else []:
            out.append(
                SponsorSnap(
                    name_raw=_member_name(m),
                    kind="cosponsor",
                    ordinal=len(out) + 1,
                    source_member_id=str(m["memberId"]) if m.get("memberId") else None,
                    chamber_id=chamber,
                )
            )
    return out


def _versions(result: dict[str, Any], session: int) -> list[VersionSnap]:
    amendments = _get(result, "amendments", "items")
    if not isinstance(amendments, dict):
        raise ShapeChanged("amendments.items is not a map")
    out = []
    for version in sorted(amendments):
        a = amendments[version]
        print_no = str(_get(a, "printNo"))
        published = a.get("publishDate")
        out.append(
            VersionSnap(
                source_version_key=print_no,
                version_label=print_no,
                note="stricken" if a.get("stricken") else None,
                version_date=date.fromisoformat(published[:10]) if published else None,
                url=endpoints.version_pdf(session, print_no),
                media_type="application/pdf",
            )
        )
    return out


def _senate_votes(
    result: dict[str, Any], session: int, base_print_no: str, committee_of: Committees
) -> tuple[list[VoteSnap], list[CommitteeSnap]]:
    votes: list[VoteSnap] = []
    committees: dict[str, CommitteeSnap] = {}
    seen: Counter[str] = Counter()
    for item in _items(result, "votes"):
        kind = str(_get(item, "voteType"))
        voted_on = date.fromisoformat(str(_get(item, "voteDate"))[:10])
        version = str(item.get("version") or "")
        casts: list[CastSnap] = []
        members = _get(item, "memberVotes", "items")
        if not isinstance(members, dict):
            raise ShapeChanged("memberVotes.items is not a map")
        for code in sorted(members):
            if code not in VOTE_CODES:
                raise ShapeChanged(f"unknown Open Legislation vote code {code!r}")
            for m in _items(members[code]):
                casts.append(
                    CastSnap(
                        name_raw=_member_name(m),
                        position=VOTE_CODES[code],
                        source_member_id=str(m["memberId"]) if m.get("memberId") else None,
                    )
                )
        tally = Counter(c.position for c in casts)
        counts = {
            p: tally[p] for p in ("aye", "nay", "excused", "absent", "not_voting") if tally[p]
        }
        counts.setdefault("aye", 0)
        counts.setdefault("nay", 0)
        committee = item.get("committee") if kind == "COMMITTEE" else None
        ckey = None
        chamber = UPPER  # the documented votes are the Senate's; a committee names its house
        if committee:
            name = str(_get(committee, "name"))
            chamber = CHAMBERS[str(committee.get("chamber") or "SENATE")]
            snap = committee_of(chamber, name)
            ckey = snap.source_key
            committees[ckey] = snap
        base = f"ny/{session}/{base_print_no}{version}/senate/{kind.lower()}/{voted_on}"
        votes.append(
            VoteSnap(
                source_key=_occurrence(seen, f"{base}/{ckey}" if ckey else base),
                chamber_id=chamber,
                committee_source_key=ckey,
                voted_on=voted_on,
                motion=f"{committees[ckey].name} committee vote"
                if ckey
                else f"Senate floor vote on {base_print_no}{version}",
                motion_kind="committee" if kind == "COMMITTEE" else "passage",
                threshold="majority_committee" if kind == "COMMITTEE" else "majority_elected",
                result=None
                if kind == "COMMITTEE"
                else "pass"
                if counts["aye"] > SENATE_SEATS // 2
                else "fail",
                reported_counts=counts,
                casts=tuple(casts),
            )
        )
    return votes, list(committees.values())


def _occurrence(seen: Counter[str], key: str) -> str:
    seen[key] += 1
    return key if seen[key] == 1 else f"{key}#{seen[key]}"


def vote_sequence(
    actions: list[ActionSnap], chamber: str, day: date, committee: bool
) -> int | None:
    """Only an unambiguous matching action can place a dated vote in the bill history."""
    kinds = {"committee-passage"} if committee else {"passage", "failure"}
    matches = [
        i
        for i, action in enumerate(actions, 1)
        if action.chamber_id == chamber
        and action.acted_on == day
        and kinds.intersection(action.classification)
    ]
    return matches[0] if len(matches) == 1 else None


def parse_bill(
    body: bytes,
    *,
    today: date,
    assembly_votes: list[VoteSnap] | None = None,
    assembly_committees: list[CommitteeSnap] | None = None,
    committee_of: Committees = own_committee,
) -> BillSnapshot:
    data = loads(body)
    result = _get(data, "result")
    base = str(_get(result, "basePrintNo"))
    session = int(_get(result, "session"))
    bill_type = _get(result, "billType")
    chamber = str(_get(bill_type, "chamber"))
    key = bill_key(base, session, chamber)
    resolution = bool(_get(bill_type, "resolution"))
    amendments = _get(result, "amendments", "items")
    active_version = str(result.get("activeVersion") or "")
    active = amendments.get(active_version) or amendments.get("") or {}

    actions = [_action(a, i == 0) for i, a in enumerate(_items(result, "actions"))]
    committees: dict[str, CommitteeSnap] = {}
    votes, senate_committees = _senate_votes(result, session, base, committee_of)
    for c in (*senate_committees, *(assembly_committees or ())):
        committees[c.source_key] = c
    published = str(result.get("publishedDateTime") or "")
    first_version = min(
        (str(a.get("publishDate")) for a in amendments.values() if a.get("publishDate")),
        default=published[:10] or None,
    )
    end_of_session = date(session_year(date(session, 1, 1)) + 1, 12, 31)
    title = " ".join(str(_get(result, "title") or "").split())
    return BillSnapshot(
        source=SOURCE,
        source_key=ref_key(session, base),
        jurisdiction_id=NY,
        session_identifier=key.session_identifier,
        bill_type=key.bill_type,
        base_number=key.base_number,
        identifier=f"{key.bill_type} {key.base_number}",
        origin_chamber_id=key.chamber_id,
        title=title or f"{key.bill_type} {key.base_number}",
        description=" ".join(str(result.get("summary") or "").split()) or None,
        classification=("resolution",) if resolution else ("bill",),
        subjects=(str(active["lawSection"]),) if active.get("lawSection") else (),
        introduced_on=date.fromisoformat(first_version[:10]) if first_version else None,
        actions=tuple(actions),
        versions=tuple(_versions(result, session)),
        sponsors=tuple(_sponsors(result, active, key.chamber_id)),
        votes=tuple(
            v.model_copy(
                update={
                    "day_seq": vote_sequence(
                        actions, v.chamber_id, v.voted_on, v.motion_kind == "committee"
                    )
                }
            )
            for v in (*votes, *(assembly_votes or ()))
        ),
        committees=tuple(committees.values()),
        simple_resolution=resolution and key.bill_type in SIMPLE_RESOLUTION_TYPES,
        session_ended=today > end_of_session,
    )


# Assembly actions after which the Assembly page may hold a vote: a committee report, or a floor
# vote (a pass, a loss, or the bill going back to the Senate).
_ASSEMBLY_VOTE_ACTION = re.compile(
    r"^(?:REPORTED|(?:RE)?PASSED ASSEMBLY|LOST|DEFEATED|RETURNED TO SENATE|DELIVERED TO SENATE)"
)


def needs_assembly_page(body: bytes) -> bool:
    """The bill has an Assembly action that comes with a recorded vote."""
    return assembly_vote_date(body) is not None


def assembly_vote_date(body: bytes) -> date | None:
    """The date of the bill's newest Assembly action that comes with a recorded vote, or None
    when it has none (K-282: an Assembly page read soon after this date may still gain the
    vote)."""
    result = _get(loads(body), "result")
    dates = [
        date.fromisoformat(str(_get(a, "date"))[:10])
        for a in _items(result, "actions")
        if _get(a, "chamber") == "ASSEMBLY" and _ASSEMBLY_VOTE_ACTION.search(str(_get(a, "text")))
    ]
    return max(dates, default=None)
