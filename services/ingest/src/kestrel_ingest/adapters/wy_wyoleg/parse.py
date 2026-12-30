"""Wyoming API payloads to BillSnapshots (K-137, decision 0149, rules 6 to 9).

The API is undocumented (decision 0149, section 1, item 9), so `check_list` and `check_bill`
test every payload's shape first and raise `ShapeChanged` when a field the parser reads is
missing or has another type. The runner stops on it instead of writing bad rows.

What the payloads say, as read on 2026-11-26 (decision 0172):

* **Times are Mountain wall-clock times with a false `Z`.** `statusDate` and `voteDate` read
  like UTC, but across 16 bills of the 2026 session the actions cluster from 10:00 to 17:00 and
  dip at noon: the floor's day in Cheyenne. Read as UTC they would fall at 3 AM to 10 AM. So
  the parser drops the `Z` and reads the time in America/Denver (rule 7).
* **A bill number** is the type and four digits, 'HB0002' or 'SF0001'. The key is the session
  year, the type and the number (rule 6): Wyoming numbers bills afresh each year, and Open
  States names its Wyoming sessions by year.
* **Roll calls** name their members in one comma-separated string per position, and a member's
  initial is its own item: 'Brown, G, Brown, L, Byron'. A one- or two-letter item joins the name
  before it. When the names do not add up to the counts, the casts are left out and the vote
  fails the count check (section 6, vote sums).
* **Committee votes** (`voteType` 'C', negative ids) are members' votes in a committee meeting,
  with ayes and nays, not report signatures, so they are stored as committee roll calls.
* **Counts** print as yes, no, excused, absent, conflict ('53-4-5-0-0'). A member who declares
  a conflict does not vote: stored as present.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wy_wyoleg import endpoints
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "wy-wyoleg"
WY = "ocd-jurisdiction/country:us/state:wy/government"
TZ = "America/Denver"
MOUNTAIN = ZoneInfo(TZ)

CHAMBERS = {"H": "wy-lower", "S": "wy-upper"}
LOCATIONS = {"House": "wy-lower", "Senate": "wy-upper"}
BILL_NUMBER = re.compile(r"^(?P<type>[A-Z]{2,3})(?P<num>\d{4})$")
KINDS = {"B": "bill", "F": "bill", "J": "joint resolution", "R": "resolution"}
# The rules resolutions the Legislative Service Office numbers before each general session
# (decision 0290): the API files House rules (HR) under billType 'HJ' and joint rules (JR) under
# 'SJ'. The number is the public identifier; each maps to (API billType, origin, kind).
RULES = {
    "HR": ("HJ", "wy-lower", "resolution"),
    "JR": ("SJ", None, "joint resolution"),
}


class ShapeChanged(ValueError):
    """The API answered with a shape the parser does not know: stop, write nothing."""


@dataclass(frozen=True)
class ListRow:
    number: str  # 'HB0002'
    last_action: str
    last_action_date: str
    status: str


def clean(text: str | None) -> str:
    return " ".join((text or "").split())


# --- shape checks ------------------------------------------------------------------------------


def _need(row: Any, where: str, fields: Mapping[str, tuple[type, ...]]) -> None:
    if not isinstance(row, dict):
        raise ShapeChanged(f"{where}: expected an object, got {type(row).__name__}")
    for name, types in fields.items():
        if name not in row:
            raise ShapeChanged(f"{where}: no field {name!r}")
        if not isinstance(row[name], types):
            raise ShapeChanged(
                f"{where}: {name!r} is {type(row[name]).__name__}, not "
                + " or ".join(t.__name__ for t in types)
            )


_S = (str,)
_SN = (str, type(None))
_I = (int,)
_L = (list,)
_LN = (list, type(None))

LIST_ROW = {"billNum": _S, "lastAction": _SN, "lastActionDate": _SN, "billStatus": _SN}
BILL = {
    "bill": _S,
    "year": _I,
    "billType": _S,
    "catchTitle": _SN,
    "billTitle": _SN,
    "specialSessionValue": (str, int, type(None)),
    "effectiveDate": _SN,
    "chapter": _SN,
    "introduced": _SN,
    "substitute": _SN,
    "engrossedVersion": _SN,
    "enrolledAct": _SN,
    "billActions": _L,
    "rollCalls": _L,
    "sponsors": _L,
    "vetoes": _LN,
}
ACTION = {"statusDate": _S, "statusMessage": _SN, "location": _SN}
ROLL_CALL = {
    "voteID": _I,
    "chamber": _S,
    "voteDate": _S,
    "voteType": _S,
    "action": _SN,
    "amendmentNumber": _SN,
    **{f"{k}VotesCount": _I for k in ("yes", "no", "excused", "absent", "conflict")},
    **{f"{k}Votes": _SN for k in ("yes", "no", "excused", "absent", "conflict")},
}
SPONSOR = {"name": _S, "primarySponsor": (bool,), "house": _SN}
VETO = {"vetoLinkText": _SN, "vetoLinkPath": _SN}


def check_list(body: bytes) -> list[ListRow]:
    """The change list's rows. Raises ShapeChanged on any other shape."""
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"bill list: not JSON ({e})") from e
    _need(doc, "bill list", {"value": _L})
    if doc.get("@odata.nextLink"):  # never seen: one answer holds a whole session
        raise ShapeChanged("bill list: the server paged its answer")
    rows = []
    for i, row in enumerate(doc["value"]):
        _need(row, f"bill list row {i}", LIST_ROW)
        if not BILL_NUMBER.match(row["billNum"]):
            raise ShapeChanged(f"bill list row {i}: bill number {row['billNum']!r}")
        rows.append(
            ListRow(
                row["billNum"],
                clean(row["lastAction"]),
                row["lastActionDate"] or "",
                row["billStatus"] or "",
            )
        )
    return rows


def check_bill(body: bytes, number: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"{number}: not JSON ({e})") from e
    _need(doc, number, BILL)
    if doc["bill"] != number:
        raise ShapeChanged(f"{number}: the API answered for {doc['bill']!r}")
    for i, a in enumerate(doc["billActions"]):
        _need(a, f"{number} action {i}", ACTION)
        local_time(a["statusDate"])
    for i, r in enumerate(doc["rollCalls"]):
        _need(r, f"{number} roll call {i}", ROLL_CALL)
        local_time(r["voteDate"])
        if r["chamber"] not in CHAMBERS or r["voteType"] not in ("F", "C"):
            raise ShapeChanged(f"{number} roll call {i}: {r['chamber']!r} {r['voteType']!r}")
    for i, s in enumerate(doc["sponsors"]):
        _need(s, f"{number} sponsor {i}", SPONSOR)
    for i, v in enumerate(doc["vetoes"] or []):
        _need(v, f"{number} veto {i}", VETO)
    return dict(doc)


# --- values ------------------------------------------------------------------------------------


def local_time(value: str) -> datetime:
    """'2026-02-18T23:54:16Z' -> 11:54:16 PM Mountain on Feb 18: the `Z` is false."""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?Z?", value)
    if not m:
        raise ShapeChanged(f"unknown time {value!r}")
    return datetime.fromisoformat(m[1]).replace(tzinfo=MOUNTAIN)


def us_date(value: str | None) -> date | None:
    """'7/1/2026' -> 2026-07-01."""
    if not value:
        return None
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value.strip())
    if not m:
        raise ShapeChanged(f"unknown date {value!r}")
    return date(int(m[3]), int(m[1]), int(m[2]))


def split_number(number: str) -> tuple[str, int]:
    m = BILL_NUMBER.match(number)
    if not m:
        raise ShapeChanged(f"unknown bill number {number!r}")
    return m["type"], int(m["num"])


def names(text: str | None) -> list[str]:
    """'Brown, G, Brown, L, Byron' -> ['Brown, G', 'Brown, L', 'Byron']: an item of one or two
    letters is the initial of the name before it."""
    out: list[str] = []
    for item in (clean(p) for p in (text or "").split(",")):
        if not item:
            continue
        if out and re.fullmatch(r"[A-Za-z]{1,2}\.?", item):
            out[-1] = f"{out[-1]}, {item}"
        else:
            out.append(item)
    return out


# --- actions -----------------------------------------------------------------------------------

_COMMITTEE = re.compile(
    r"\b(?P<code>[HSJ]\d{2})(?:\s*-\s*(?P<name>[A-Za-z&,' ]+?))?(?=\s*(?::|\d|$))"
)
_CLASSES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple(
    (re.compile(p, re.IGNORECASE), c)
    for p, c in (
        (r"^Bill Number Assigned", ("filing",)),
        (r"Received for Introduction", ("receipt",)),
        (r"Failed Introduction|Did not Consider for Introduction", ("failure",)),
        (r"Introduced and Referred to [HS]\d{2}", ("introduction", "referral-committee")),
        (r"Introduced", ("introduction",)),
        (r"Rerefer to [HSJ]\d{2}", ("referral-committee",)),
        (r"Died in Committee", ("committee-failure", "failure")),
        (r"Recommend (?:Amend and )?Do Not Pass", ("committee-passage-unfavorable",)),
        (r"Recommend (?:Amend and )?Do Pass", ("committee-passage-favorable",)),
        (r"Withdrawn by Sponsor", ("withdrawal", "failure")),
        (r"postponed indefinitely", ("deferral", "failure")),
        (r"COW:.*Did not consider|COW:Failed", ("failure",)),
        (r"2nd Reading:Passed", ("reading-2",)),
        (r"2nd Reading:Failed", ("reading-2", "failure")),
        (r"3rd Reading:Passed", ("reading-3", "passage")),
        (r"3rd Reading:Failed", ("reading-3", "failure")),
        (r"Concur:Passed", ("concurrence",)),
        (r"Override.*Passed|Veto Overridden", ("veto-override-passage",)),
        (r"Override.*Failed|Did Not Override", ("veto-override-failure",)),
        (r"Line Item Veto", ("executive-signature", "executive-veto-line-item")),
        (r"^Governor Signed", ("executive-signature",)),
        (r"^Governor Vetoed", ("executive-veto",)),
        (r"without (?:the Governor's )?signature", ("became-law",)),
        (r"^Assigned Chapter Number", ("became-law",)),
    )
)
# Lines that only look like one of the classes above.
_NO_CLASS = re.compile(r"Reconsideration Motion|Motion to Suspend Rules|Laid Back", re.IGNORECASE)


def classify(description: str) -> tuple[str, ...]:
    if _NO_CLASS.search(description):
        return ()
    for pattern, classes in _CLASSES:
        if pattern.search(description):
            if "committee-passage-favorable" in classes or "committee-passage-unfavorable" in (
                classes
            ):
                return ("committee-passage", *classes)
            return classes
    return ()


def committee_of(description: str) -> tuple[str, str | None] | None:
    """'H09 - Minerals:Recommend Do Pass' -> ('H09', 'Minerals')."""
    m = _COMMITTEE.search(description)
    if not m:
        return None
    return m["code"], clean(m["name"]) or None


def _committee_snap(code: str, name: str | None) -> CommitteeSnap:
    house = code[0]
    lower = (name or "").lower()
    return CommitteeSnap(
        source_key=f"{SOURCE}:{code}",
        name=name or code,
        chamber_id=CHAMBERS.get(house),
        kind="fiscal" if "appropriations" in lower or "revenue" in lower else "policy",
        classification="joint" if house == "J" else "committee",
    )


def add_committee(committees: dict[str, CommitteeSnap], snap: CommitteeSnap) -> str:
    """Keep one snapshot per committee, the first that gives its name ('H09' alone gives none)."""
    held = committees.get(snap.source_key)
    if held is None or (held.name == held.source_key.split(":")[-1] and snap.name != held.name):
        committees[snap.source_key] = snap
    return snap.source_key


def _actor(location: str | None) -> tuple[str | None, str]:
    if location in LOCATIONS:
        return LOCATIONS[location], "chamber"
    if location == "Governor":
        return None, "executive"
    return None, "other"


# --- votes -------------------------------------------------------------------------------------

_POSITIONS = (
    ("yes", "aye", "aye"),
    ("no", "nay", "nay"),
    ("excused", "excused", "excused"),
    ("absent", "absent", "absent"),
    ("conflict", "abstain", "present"),  # a declared conflict: present, not voting
)


def _motion(text: str, committee: bool, amendment: bool, year: int) -> tuple[str, str]:
    """motion_kind and threshold. Wyoming's constitution passes a bill by a majority of the
    members elected to each house (art. 3, sec. 26) and overrides a veto by two thirds of them
    (art. 4, sec. 8). In a budget session a bill other than the budget needs two thirds of the
    members elected to be introduced: 40-22 in the 62-seat House failed HB 79 in 2026 (decision
    0172). Budget sessions are the even years; a general session introduces with no vote."""
    lower = text.lower()
    if committee:
        return "committee", "majority_committee"
    if "override" in lower:
        return "override", "two_thirds_elected"
    if "reconsider" in lower:
        return "reconsider", "other"
    if "introduc" in lower:
        return "procedural", "two_thirds_elected" if year % 2 == 0 else "other"
    if "concur" in lower:
        return "concurrence", "majority_elected"
    if amendment:
        return "amendment", "other"
    if "3rd reading" in lower:
        return "passage", "majority_elected"
    if "motion" in lower:
        return "procedural", "other"
    return "other", "other"


def _result(text: str) -> str | None:
    if re.search(r"\bfail|did not", text, re.IGNORECASE):
        return "fail"
    if re.search(r"\b(passed|do pass|do not pass|introduced|adopted)\b", text, re.IGNORECASE):
        return "pass"
    return None


def parse_vote(r: dict[str, Any], year: int) -> tuple[VoteSnap, CommitteeSnap | None]:
    text = clean(r["action"])
    committee_vote = r["voteType"] == "C"
    committee = committee_of(text) if committee_vote else None
    counts = {label: int(r[f"{field}VotesCount"]) for field, label, _ in _POSITIONS}
    casts: list[CastSnap] = []
    ok = True
    for field, _, position in _POSITIONS:
        listed = names(r[f"{field}Votes"])
        ok = ok and len(listed) == r[f"{field}VotesCount"]
        casts.extend(CastSnap(name_raw=n, position=position) for n in listed)  # type: ignore[arg-type]
    when = local_time(r["voteDate"])
    kind, threshold = _motion(text, committee_vote, bool(r["amendmentNumber"]), year)
    snap = VoteSnap(
        source_key=f"{SOURCE}:{year}:{r['voteID']}",
        chamber_id=CHAMBERS[r["chamber"]],
        committee_source_key=f"{SOURCE}:{committee[0]}" if committee else None,
        voted_on=when.date(),
        voted_at=when,
        motion=text or f"Roll call {r['voteID']}",
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        result=_result(text),  # type: ignore[arg-type]
        reported_counts=counts,
        casts=tuple(casts) if ok else (),
        count_failed=not ok,
    )
    return snap, _committee_snap(*committee) if committee else None


# --- the bill ----------------------------------------------------------------------------------

_VERSIONS = (
    ("introduced", "Introduced"),
    ("substitute", "Substitute"),
    ("engrossedVersion", "Engrossed"),
    ("enrolledAct", "Enrolled Act"),
)


def _versions(doc: dict[str, Any]) -> tuple[VersionSnap, ...]:
    out = []
    for field, label in _VERSIONS:
        path = clean(doc.get(field))
        if path:
            out.append(
                VersionSnap(
                    source_version_key=path,
                    version_label=label,
                    url=endpoints.document(path),
                    media_type="application/pdf",
                )
            )
    return tuple(out)


def _sponsors(rows: Iterable[dict[str, Any]]) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    for s in rows:
        out.append(
            SponsorSnap(
                name_raw=clean(s["name"]),
                kind="primary" if s["primarySponsor"] else "cosponsor",
                ordinal=len(out) + 1,
                chamber_id=CHAMBERS.get(s["house"] or ""),
            )
        )
    return tuple(out)


def _actions(
    rows: Sequence[dict[str, Any]], committees: dict[str, CommitteeSnap]
) -> tuple[ActionSnap, ...]:
    # Oldest first: the API lists the newest first. Equal times keep the API's own order.
    ordered = sorted(enumerate(rows), key=lambda p: (local_time(p[1]["statusDate"]), -p[0]))
    out = []
    for _, a in ordered:
        text = clean(a["statusMessage"])
        if not text:
            continue
        chamber, actor = _actor(a["location"])
        found = committee_of(text)
        committee_key = None
        if found:
            committee_key = add_committee(committees, _committee_snap(*found))
        out.append(
            ActionSnap(
                acted_on=local_time(a["statusDate"]).date(),
                chamber_id=chamber,
                # 'H09 - Minerals:Recommend Do Pass' is the committee's; a referral, the chamber's.
                actor="committee" if found and text.startswith(found[0]) else actor,  # type: ignore[arg-type]
                description=text,
                classification=classify(text),  # type: ignore[arg-type]
                committee_source_key=committee_key,
            )
        )
    return tuple(out)


def parse_bill(body: bytes, number: str) -> BillSnapshot:
    """One BillReferences payload. Raises ShapeChanged on an unknown shape."""
    doc = check_bill(body, number)
    bill_type, base = split_number(number)
    if bill_type in RULES:
        api_type, origin, kind = RULES[bill_type]
    else:
        api_type, origin, kind = (
            bill_type,
            CHAMBERS.get(bill_type[0]),
            KINDS.get(bill_type[-1], "bill"),
        )
    if doc["billType"] != api_type:
        raise ShapeChanged(f"{number}: billType {doc['billType']!r}")
    year = int(doc["year"])
    committees: dict[str, CommitteeSnap] = {}
    actions = _actions(doc["billActions"], committees)
    votes = []
    seen: set[int] = set()
    for r in sorted(doc["rollCalls"], key=lambda r: (local_time(r["voteDate"]), r["voteID"])):
        if r["voteID"] in seen:  # HB 178 of 2026 lists its override vote twice
            continue
        seen.add(r["voteID"])
        vote, committee = parse_vote(r, year)
        votes.append(vote)
        if committee is not None:
            add_committee(committees, committee)
    introduced = next((a.acted_on for a in actions if "introduction" in a.classification), None)
    chapter = re.sub(r"\D", "", doc["chapter"] or "")
    title = clean(doc["catchTitle"]).rstrip(" .") or f"{bill_type} {base}"
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{year}/{number}",
        jurisdiction_id=WY,
        session_identifier=str(year),
        bill_type=bill_type,
        base_number=base,
        identifier=f"{bill_type} {base}",
        origin_chamber_id=origin,
        title=title,
        description=clean(doc["billTitle"]) or None,
        classification=(kind,),
        introduced_on=introduced,
        effective_on=us_date(doc["effectiveDate"]) if chapter else None,  # else a placeholder
        session_law_cite=f"{year} Wyoming Session Laws, chapter {int(chapter)}"
        if chapter
        else None,
        actions=actions,
        versions=_versions(doc),
        sponsors=_sponsors(doc["sponsors"]),
        votes=tuple(votes),
        committees=tuple(committees[k] for k in sorted(committees)),
        simple_resolution=kind == "resolution",
    )
