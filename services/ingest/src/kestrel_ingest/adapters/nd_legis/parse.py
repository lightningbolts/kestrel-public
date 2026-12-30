"""Parse the North Dakota Legislative Council's JSON API into bill snapshots (K-144).

The API (https://ndlegis.gov/legislative-api-documentation) is a set of static JSON files, one
per assembly, with no key. Two of them carry what Kestrel needs:

* `bills.json`: every measure of the assembly, with its sponsors, actions (date and time),
  versions and hearings. Since the 2023-24 biennium an action may name its roll call.
* `roll_call.json`: every roll call, with each member's Yea, Nay or Absent.

The files are undocumented in shape beyond the page's models, and may change without notice
(decision 0149, section 1, rule 9): `check_bills` and `check_roll_calls` stop the run with a
clear error when a required field is missing, instead of writing bad rows.

Identity (rule 6): North Dakota numbers its measures once per assembly, special sessions
included, and Open States keys them to the assembly ('69'), so the fast adapter does too.
Dates (rule 7): times in the files are Bismarck's (America/Chicago) with no offset. A floor
action has the time 23:59:59, which means "no time": only its date is kept.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.identity import ND
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "nd-legis"
TZ = "America/Chicago"
_TZINFO = ZoneInfo(TZ)

HOST = "https://ndlegis.gov"
ASSEMBLIES_URL = f"{HOST}/api/data/assemblies.json"

CHAMBERS = {"House": "nd-lower", "Senate": "nd-upper"}
# North Dakota measure types (`name` is '<type> <number>'). The letters fix the chamber.
BILL_TYPES = {
    "HB": "nd-lower",
    "HCR": "nd-lower",
    "HR": "nd-lower",
    "HMR": "nd-lower",
    "SB": "nd-upper",
    "SCR": "nd-upper",
    "SR": "nd-upper",
    "SMR": "nd-upper",
}
SIMPLE_RESOLUTIONS = {"HR", "SR", "HMR", "SMR"}
_NAME = re.compile(r"^(?P<type>[A-Z]+) ?0*(?P<num>[1-9]\d*)$")
NO_TIME = (23, 59, 59)


class ShapeChanged(ValueError):
    """The file no longer has the shape this parser was written for."""


FIRST_YEAR = 2025  # the 69th Legislative Assembly: 2025-2026
FIRST_NUMBER = 69


def current_assembly(today: date) -> str:
    """The assembly sitting on `today` ('69-2025'): it convenes in January of odd years."""
    start = today.year if today.year % 2 else today.year - 1
    return f"{FIRST_NUMBER + (start - FIRST_YEAR) // 2}-{start}"


def assembly_url(assembly_year: str, name: str) -> str:
    """`/api/assembly/69-2025/data/bills.json`."""
    return f"{HOST}/api/assembly/{assembly_year}/data/{name}.json"


def newest_assembly(body: bytes) -> str:
    """The newest assembly's year ('69-2025') in `assemblies.json`."""
    data = json.loads(body)
    if not isinstance(data, dict) or not data:
        raise ShapeChanged("assemblies.json: expected an object keyed by assembly number")
    newest = max(data.values(), key=lambda a: int(a["assembly"]))
    return str(newest["assembly_year"])


def assembly_number(assembly_year: str) -> str:
    """'69-2025' -> '69', the Open States and core.sessions identifier."""
    return assembly_year.split("-", 1)[0]


# --- shape checks ------------------------------------------------------------------------------

_BILL_KEYS = ("name", "title", "chamber", "actions", "sponsors", "versions", "hearings")
_ACTION_KEYS = ("id", "description", "date", "chamber")
_ROLL_KEYS = ("id", "chamber", "date", "description", "passed", "total_yeas", "total_nays")


def _require(obj: Any, keys: Iterable[str], where: str) -> None:
    if not isinstance(obj, dict):
        raise ShapeChanged(f"{where}: expected an object")
    missing = [k for k in keys if k not in obj]
    if missing:
        raise ShapeChanged(f"{where}: missing {', '.join(missing)}")


def check_bills(data: Any) -> dict[str, dict[str, Any]]:
    """The `bills` object of `bills.json`, keyed by the source's own bill key, after a shape
    check of every bill and action."""
    _require(data, ("assembly", "bills"), "bills.json")
    bills = data["bills"]
    if not isinstance(bills, dict):
        raise ShapeChanged("bills.json: `bills` is not an object")
    for key, bill in bills.items():
        _require(bill, _BILL_KEYS, f"bills.json {key}")
        for action in bill["actions"]:
            _require(action, _ACTION_KEYS, f"bills.json {key} action")
    return bills


def check_roll_calls(data: Any) -> dict[str, dict[str, Any]]:
    """`roll_call.json` (`{"assembly": 69, ..., "roll_call": [...]}`) as roll call id -> roll
    call, after a shape check."""
    _require(data, ("assembly", "roll_call"), "roll_call.json")
    rows = data["roll_call"]
    if not isinstance(rows, list):
        raise ShapeChanged("roll_call.json: `roll_call` is not a list")
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        _require(row, (*_ROLL_KEYS, "bill", "member_votes"), "roll_call.json roll call")
        if not isinstance(row["member_votes"], list):
            raise ShapeChanged(f"roll_call.json {row['id']}: `member_votes` is not a list")
        out[str(row["id"])] = row
    return out


def rolls_by_bill(rolls: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
    """Bill name ('HB 1001') -> its roll call ids, in file order. A roll call names its bill
    even when no action links it (a vote on an amendment, a reconsideration)."""
    out: dict[str, list[str]] = {}
    for rid, row in rolls.items():
        if row.get("bill"):
            out.setdefault(" ".join(str(row["bill"]).split()).upper(), []).append(rid)
    return out


# --- values ------------------------------------------------------------------------------------


def local_time(text: str) -> datetime:
    """A source time ('2025-02-20T13:37:00') in Bismarck's zone."""
    return datetime.fromisoformat(text).replace(tzinfo=_TZINFO)


def has_time(text: str) -> bool:
    t = datetime.fromisoformat(text)
    return (t.hour, t.minute, t.second) != NO_TIME


def chamber_of(name: str | None) -> str | None:
    return CHAMBERS.get(name or "")


def split_name(name: str) -> tuple[str, int]:
    m = _NAME.match(" ".join(name.split()).upper())
    if not m or m["type"] not in BILL_TYPES:
        raise ValueError(f"not a North Dakota measure: {name!r}")
    return m["type"], int(m["num"])


# Action categories (`category`, a closed set in the file) to Open Civic Data classes. The
# stage machine reads some of them (pipeline.stage). A category not listed gets no class, so it
# moves no stage: "Signed by Speaker", "Returned to House", "Laid over", the division votes.
_INTRODUCED = ("introduction", "reading-1", "referral-committee")
_CATEGORY: dict[str, tuple[str, ...]] = {
    "Introduced": _INTRODUCED,
    "Introduced (emergency)": _INTRODUCED,
    "Rereferred": ("referral-committee",),
    "Amendment adopted": ("amendment-passage",),
    "Amendment failed": ("amendment-failure",),
    "Amended on floor": ("amendment-introduction",),
    "Passed": ("reading-2", "passage"),
    "Failed": ("reading-2", "failure"),
    "Received from House": ("receipt",),
    "Received from Senate": ("receipt",),
    "Concurred": ("concurrence",),
    "Delivered to Governor": ("executive-receipt",),
    "Governor signed": ("executive-signature",),
    "Governor signed (Item veto)": ("executive-signature", "executive-veto-line-item"),
    "Vetoed by Governor": ("executive-veto",),
    "Veto sustained": ("veto-override-failure",),
    "Filed with Secretary of State": ("became-law",),
}
_COMMITTEE_ACTOR = {"Committee report", "Committee hearing"}
_EXECUTIVE_ACTOR = {
    "Delivered to Governor",
    "Governor signed",
    "Governor signed (Item veto)",
    "Vetoed by Governor",
}


def classify(category: str | None, description: str, *, is_bill: bool) -> tuple[str, ...]:
    """The action's classes. A committee report is favorable or not by its words. A
    concurrent resolution is filed with the Secretary of State too, but it is not a law, so
    only a bill's filing is `became-law`."""
    text = description.lower()
    found = set(_CATEGORY.get(category or "", ()))
    if category == "Committee report" and text.startswith("reported back"):
        found.add("committee-passage")
        if "do not pass" in text:
            found.add("committee-passage-unfavorable")
        elif "do pass" in text:
            found.add("committee-passage-favorable")
    if category == "Reconsider" and text.startswith("reconsidered"):
        found.add("reconsideration")
    if not is_bill:
        found.discard("became-law")
    return tuple(sorted(found))


def actor_of(category: str | None, description: str) -> str:
    if category in _EXECUTIVE_ACTOR:
        return "executive"
    if category == "Filed with Secretary of State":
        return "other"
    if category in _COMMITTEE_ACTOR and description.lower().startswith(("reported", "committee")):
        return "committee"
    return "chamber"


_POSITION = {"yea": "aye", "yes": "aye", "y": "aye", "nay": "nay", "no": "nay", "n": "nay"}


def position_of(vote: str) -> str:
    """Yea maps to aye and Nay to nay (rule 9). North Dakota's 'Absent' is 'absent or excused
    and not voting'."""
    text = vote.strip().lower()
    if text in _POSITION:
        return _POSITION[text]
    if text in ("absent", "excused", "absent and not voting", "a"):
        return "absent"
    raise ShapeChanged(f"roll_call.json: unknown vote choice {vote!r}")


def motion_kind(description: str) -> str:
    text = description.lower()
    if "amendment" in text:
        return "amendment"
    if "veto" in text or "override" in text:
        return "override"
    if "concur" in text:
        return "concurrence"
    if "reconsider" in text:
        return "reconsider"
    if "committee report" in text or "motion" in text:
        return "procedural"
    if "reading" in text or "passage" in text or "adopt" in text:
        return "passage"
    return "other"


def vote_snap(roll: Mapping[str, Any]) -> VoteSnap:
    """One roll call. A cast count that does not match the totals keeps the counts and drops
    the casts, so the vote fails the count check and its alerts wait (section 15)."""
    chamber = chamber_of(roll["chamber"])
    if chamber is None:
        raise ShapeChanged(f"roll_call.json {roll['id']}: unknown chamber {roll['chamber']!r}")
    when = local_time(roll["date"])
    counts = {
        "aye": int(roll["total_yeas"]),
        "nay": int(roll["total_nays"]),
        "absent": int(roll.get("total_absent") or 0),
    }
    casts = tuple(
        CastSnap(
            name_raw=str(m["name"]),
            position=position_of(str(m["vote"])),  # type: ignore[arg-type]
            source_member_id=str(m["member_id"]) if m.get("member_id") is not None else None,
        )
        for m in roll["member_votes"]
    )
    tally = {k: sum(1 for c in casts if c.position == k) for k in counts}
    failed = bool(casts) and tally != counts
    motion = " ".join(str(roll["description"]).split())
    division = roll.get("division")
    if division:
        motion = f"{motion} (division {division})"
    passed = roll.get("passed")
    return VoteSnap(
        source_key=f"{SOURCE}/roll/{roll['id']}",
        chamber_id=chamber,
        voted_on=when.date(),
        voted_at=when if has_time(roll["date"]) else None,
        motion=motion,
        motion_kind=motion_kind(motion),  # type: ignore[arg-type]
        threshold="other",
        result=None if passed is None else ("pass" if passed else "fail"),
        reported_counts=counts,
        casts=() if failed else casts,
        count_failed=failed,
    )


def _committee_key(committee: Mapping[str, Any]) -> str:
    return f"{SOURCE}/committee/{committee['id']}"


def bill_snapshot(
    key: str,
    bill: Mapping[str, Any],
    *,
    assembly: str,
    roll_calls: Mapping[str, Mapping[str, Any]],
    by_bill: Mapping[str, list[str]] | None = None,
) -> BillSnapshot:
    """One bill of `bills.json`, with the roll calls its actions name and the roll calls of
    `roll_call.json` that name the bill."""
    bill_type, number = split_name(str(bill["name"]))
    origin = BILL_TYPES[bill_type]
    actions: list[ActionSnap] = []
    vote_ids: list[str] = []
    for a in bill["actions"]:
        description = " ".join(str(a["description"]).split())
        if not description:
            continue
        when = local_time(a["date"])
        actions.append(
            ActionSnap(
                acted_on=when.date(),
                chamber_id=chamber_of(a.get("chamber")),
                actor=actor_of(a.get("category"), description),  # type: ignore[arg-type]
                description=description,
                classification=classify(  # type: ignore[arg-type]
                    a.get("category"), description, is_bill=bill_type in ("HB", "SB")
                ),
            )
        )
        roll = a.get("roll_call")
        if isinstance(roll, dict) and roll.get("id") is not None:
            vote_ids.append(str(roll["id"]))
    actions = _veto_filing(actions)
    if by_bill is not None:
        vote_ids.extend(by_bill.get(f"{bill_type} {number}", []))
    votes = []
    for rid in dict.fromkeys(vote_ids):
        if rid in roll_calls:
            votes.append(vote_snap(roll_calls[rid]))
    committees: dict[str, CommitteeSnap] = {}
    hearings: list[HearingSnap] = []
    for h in bill["hearings"]:
        committee = h.get("committee") or {}
        ckey = None
        if committee.get("id") is not None and committee.get("name"):
            ckey = _committee_key(committee)
            cname = " ".join(str(committee["name"]).split())
            committees[ckey] = CommitteeSnap(
                source_key=ckey,
                name=cname,
                chamber_id=_committee_chamber(cname),
            )
        if not h.get("date"):
            continue
        kind, item = _HEARING_KINDS.get(str(h.get("type") or ""), ("committee", "other"))
        about = " ".join(str(h.get("description") or "").split()) or None
        hearings.append(
            HearingSnap(
                source_key=f"{SOURCE}/hearing/{h['id']}",
                chamber_id=committees[ckey].chamber_id if ckey else None,
                committee_source_key=ckey,
                committee_name=committees[ckey].name if ckey else None,
                kind=kind,  # type: ignore[arg-type]
                starts_at=local_time(h["date"]),
                location=" ".join(str(h["room"]).split()) if h.get("room") else None,
                items=(HearingItemSnap(item_kind=item, description=about),),  # type: ignore[arg-type]
            )
        )
    sponsors = [
        SponsorSnap(
            name_raw=" ".join(str(s["name"]).split()),
            kind="primary" if s.get("primary") else "cosponsor",
            ordinal=i,
            source_member_id=str(s["id"]) if s.get("type") == "legislator" else None,
            chamber_id=chamber_of(s.get("chamber")),
        )
        for i, s in enumerate(bill["sponsors"], start=1)
    ]
    versions = [
        VersionSnap(
            source_version_key=str(v["lc_number"]),
            version_label=" ".join(str(v.get("description") or v["lc_number"]).split()),
            url=str(v["document_url"]),
            media_type="application/pdf" if str(v["document_url"]).endswith(".pdf") else None,
        )
        for v in bill["versions"]
        if v.get("lc_number") and v.get("document_url")
    ]
    introduced = [x.acted_on for x in actions if "introduction" in x.classification]
    summary = bill.get("summary")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{assembly}/{key}",
        jurisdiction_id=ND,
        session_identifier=assembly,
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=origin,
        title=" ".join(str(bill["title"]).split()),
        short_title=" ".join(str(summary).split()) if summary else None,
        classification=("resolution",) if "R" in bill_type[1:] else ("bill",),
        introduced_on=min(introduced) if introduced else None,
        actions=tuple(actions),
        versions=tuple(versions),
        sponsors=tuple(sponsors),
        votes=tuple(votes),
        hearings=tuple(hearings),
        committees=tuple(committees.values()),
        simple_resolution=bill_type in SIMPLE_RESOLUTIONS,
    )


def _veto_filing(actions: list[ActionSnap]) -> list[ActionSnap]:
    """A vetoed bill is filed with the Secretary of State too (HB 1540 of 2025: vetoed, the veto
    sustained, then filed). Its filing is not a law unless an override passed."""
    vetoed = False
    out = []
    for a in actions:
        c = set(a.classification)
        if "executive-veto" in c:
            vetoed = True
        if "veto-override-passage" in c:
            vetoed = False
        if vetoed and "became-law" in c:
            a = a.model_copy(update={"classification": tuple(sorted(c - {"became-law"}))})
        out.append(a)
    return out


# A hearing's `type`: (HearingSnap.kind, HearingItemSnap.item_kind).
_HEARING_KINDS = {
    "Bill Hearing": ("committee", "public_hearing"),
    "Committee Work": ("work_session", "work_session"),
    "Conference Committee": ("joint_committee", "other"),
}


def _committee_chamber(name: str) -> str | None:
    if name.startswith("House"):
        return "nd-lower"
    if name.startswith("Senate"):
        return "nd-upper"
    return None


def parse_files(
    bills_body: bytes, roll_body: bytes | None, *, keys: Iterable[str] | None = None
) -> tuple[str, list[BillSnapshot]]:
    """Every bill (or only `keys`) of a `bills.json`, with roll calls from `roll_call.json`."""
    data = json.loads(bills_body)
    bills = check_bills(data)
    rolls = check_roll_calls(json.loads(roll_body)) if roll_body else {}
    by_bill = rolls_by_bill(rolls)
    assembly = str(data["assembly"])
    wanted = bills.keys() if keys is None else [k for k in keys if k in bills]
    return assembly, [
        bill_snapshot(k, bills[k], assembly=assembly, roll_calls=rolls, by_bill=by_bill)
        for k in wanted
    ]


def bill_digests(bills_body: bytes, roll_body: bytes | None) -> dict[str, str]:
    """Per source bill key, a digest of the bill's own JSON and the JSON of its roll calls.
    The files have no change feed: a bill whose digest moved between two polls is the change
    list."""
    data = json.loads(bills_body)
    bills = check_bills(data)
    rolls = check_roll_calls(json.loads(roll_body)) if roll_body else {}
    by_bill = rolls_by_bill(rolls)
    out: dict[str, str] = {}
    for key, bill in bills.items():
        ids = [
            str(a["roll_call"]["id"])
            for a in bill["actions"]
            if isinstance(a.get("roll_call"), dict) and a["roll_call"].get("id") is not None
        ]
        ids.extend(by_bill.get(" ".join(str(bill["name"]).split()).upper(), []))
        payload = json.dumps(
            [bill, [rolls.get(i) for i in dict.fromkeys(ids)]],
            sort_keys=True,
            separators=(",", ":"),
        )
        out[key] = hashlib.sha256(payload.encode()).hexdigest()[:20]
    return out


def last_updated(body: bytes) -> date | None:
    """`last_updated` of a `bills.json`, as a local date, or None."""
    value = json.loads(body).get("last_updated")
    return datetime.fromisoformat(value).date() if value else None
