"""Parse the South Dakota Legislature's JSON API into bill snapshots (K-142, decision 0149).

The API is the one the Legislature's own website (sdlegislature.gov, a single-page app) reads.
It needs no key and robots.txt allows `/api/`, but it is not documented, so its shape may change
without notice (decision 0149, section 1, rule 9). Every payload is checked here first, and a
payload that is not the shape this parser knows stops with `ShapeError` instead of writing bad
rows.

* `GET /api/Sessions`: every session; `CurrentSession` marks the one the site shows.
* `GET /api/Bills/BillStatus/{SessionId}`: every bill of a session with its whole action log,
  each roll call as a `Vote` {VoteId, Yeas, Nays, ...} inside its action. About 3.7 MB.
* `GET /api/Bills/{BillId}`: the bill's sponsors and keywords.
* `GET /api/Bills/Versions/{BillId}`: the bill's printed versions.
* `GET /api/Votes/{VoteId}`: the roll call by member. Its own counts are the ones to keep: the
  copy inside BillStatus reports 0 excused even when members were excused (vote 83468 of 2026:
  65 yeas and 5 excused here, 65 and 0 in BillStatus).

Bills match the ones Open States already stored (rule 6): the session identifier is the API's
`Year` ('2026', '2025s'), the same identifier the Open States scraper gives each session, and
the bill is its type and number ('HB 1001'). An action's text and chamber follow the Open States
scraper, so the action hash (rule 8) of one action is the same from both sources and the
committer stores it once: the text is `StatusText`, else `Description`; the chamber is the
acting body ('H' or 'S'), carried from the previous action when the body is a joint or
conference committee; and "Signed by the Governor" has no chamber.

An action's date is the legislative day in Pierre's time zone (rule 7). `ActionDate` is the
time a meeting started, not the time the action was posted.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "sd-legislature"
SD = jurisdiction_id(BY_ABBR["sd"])
TZ = "America/Chicago"  # Pierre; the few Mountain counties do not move the Capitol's clock
_ZONE = ZoneInfo(TZ)
HOST = "https://sdlegislature.gov"
DOCS = "https://mylrc.sdlegislature.gov"

LOWER, UPPER = "sd-lower", "sd-upper"
_BODY = {"H": LOWER, "S": UPPER}
# House or Senate commemorations and simple resolutions stay in their own chamber.
_ONE_CHAMBER = {"HC", "SC", "HR", "SR"}
_CLASSIFICATION = {
    "HB": "bill",
    "SB": "bill",
    "HC": "commemoration",
    "SC": "commemoration",
    "HJR": "joint resolution",
    "SJR": "joint resolution",
    "HCR": "concurrent resolution",
    "SCR": "concurrent resolution",
    "HR": "resolution",
    "SR": "resolution",
}
_GOVERNOR_SIGNED = re.compile(r"Signed by (?:the\s)*Governor", re.I)  # the scraper's own test
_TAG = re.compile(r"<[^>]+>")


class ShapeError(ValueError):
    """The API answered with a shape this parser does not know (rule 9 of decision 0149)."""


def sessions_url() -> str:
    return f"{HOST}/api/Sessions"


def bill_status_url(session_id: int) -> str:
    return f"{HOST}/api/Bills/BillStatus/{session_id}"


def bill_url(bill_id: int) -> str:
    return f"{HOST}/api/Bills/{bill_id}"


def versions_url(bill_id: int) -> str:
    return f"{HOST}/api/Bills/Versions/{bill_id}"


def vote_url(vote_id: int) -> str:
    return f"{HOST}/api/Votes/{vote_id}"


def document_url(document_id: int) -> str:
    return f"{DOCS}/api/Documents/{document_id}.pdf"


def local_date(stamp: str) -> date:
    return datetime.fromisoformat(stamp).astimezone(_ZONE).date()


# --- shape checks ---------------------------------------------------------------------------------


def _load(body: bytes, what: str) -> Any:
    try:
        return json.loads(body)
    except ValueError as e:
        raise ShapeError(f"{what}: not JSON ({e})") from e


def _need(obj: Any, what: str, fields: Mapping[str, type | tuple[type, ...]]) -> None:
    if not isinstance(obj, dict):
        raise ShapeError(f"{what}: expected an object, got {type(obj).__name__}")
    for name, kind in fields.items():
        if name not in obj:
            raise ShapeError(f"{what}: no {name!r}")
        if not isinstance(obj[name], kind):
            raise ShapeError(f"{what}: {name!r} is {type(obj[name]).__name__}")


_NULL = type(None)
_Fields = Mapping[str, type | tuple[type, ...]]
_BILL_FIELDS: dict[str, type | tuple[type, ...]] = {
    "BillId": int,
    "BillType": str,
    "BillNumberOnly": int,
    "Title": (str, _NULL),
}
_ACTION_FIELDS: _Fields = {
    "ActionDate": str,
    "StatusText": (str, _NULL),
    "Description": (str, _NULL),
    "Result": (str, _NULL),
    "DocumentId": (int, _NULL),
    "ActionCommittee": (dict, _NULL),
    "AssignedCommittee": (dict, _NULL),
    "Vote": (dict, _NULL),
}


@dataclass(frozen=True)
class SdSession:
    session_id: int
    identifier: str  # the API's Year: '2026', '2025s'; Open States uses the same
    name: str
    special: bool
    current: bool
    start_on: date | None


def parse_sessions(body: bytes) -> list[SdSession]:
    data = _load(body, "Sessions")
    if not isinstance(data, list) or not data:
        raise ShapeError("Sessions: expected a non-empty list")
    out = []
    for s in data:
        _need(
            s,
            "Sessions",
            {"SessionId": int, "Year": str, "CurrentSession": bool, "SpecialSession": bool},
        )
        start = s.get("StartDate")
        out.append(
            SdSession(
                s["SessionId"],
                s["Year"],
                str(s.get("YearString") or s["Year"]),
                s["SpecialSession"],
                s["CurrentSession"],
                local_date(start) if isinstance(start, str) else None,
            )
        )
    return out


def current_session(sessions: Sequence[SdSession]) -> SdSession:
    current = [s for s in sessions if s.current]
    if len(current) != 1:
        raise ShapeError(f"Sessions: {len(current)} sessions marked current")
    return current[0]


_EMPTY_SESSION: dict[str, list[Any]] = {"Bills": [], "ActionLogs": []}


def parse_bill_status(body: bytes) -> list[dict[str, Any]]:
    """Every bill of the BillStatus payload, checked.

    A session with bills answers a list. A session with none yet (2027 on 2026-12-01, once the
    site marked it current) answers the object `{"Bills":[],"ActionLogs":[]}`: that exact form
    is zero bills (K-362, decision 0433). No populated object form has been seen, so any other
    object, including one with bills in it, is a shape this parser does not know."""
    data = _load(body, "BillStatus")
    if isinstance(data, dict) and data == _EMPTY_SESSION:
        return []
    if not isinstance(data, list):
        raise ShapeError("BillStatus: expected a list")
    for bill in data:
        _need(bill, "BillStatus bill", {**_BILL_FIELDS, "ActionLogs": list})
        for action in bill["ActionLogs"]:
            _need(action, f"BillStatus {bill['BillType']} {bill['BillNumberOnly']}", _ACTION_FIELDS)
            vote = action["Vote"]
            if vote is not None:
                _need(vote, "BillStatus vote", {"VoteId": int})
    return data


def bill_key(bill: Mapping[str, Any]) -> str:
    """The cursor's key for a bill: 'HB 1001'."""
    return f"{bill['BillType']} {bill['BillNumberOnly']}"


def bill_digest(bill: Mapping[str, Any]) -> str:
    """A digest of one bill's BillStatus entry: when it moves, the bill changed."""
    text = json.dumps(bill, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def vote_ids(bill: Mapping[str, Any]) -> list[int]:
    return sorted({int(a["Vote"]["VoteId"]) for a in bill["ActionLogs"] if a["Vote"]})


def parse_detail(body: bytes) -> dict[str, Any]:
    data = _load(body, "Bill")
    _need(data, "Bill", {"BillId": int, "BillSponsor": list})
    for s in data["BillSponsor"]:
        _need(s, "Bill sponsor", {"SponsorType": str, "MemberType": (str, _NULL), "Member": dict})
    out: dict[str, Any] = data
    return out


def parse_versions(body: bytes) -> list[dict[str, Any]]:
    data = _load(body, "Versions")
    if not isinstance(data, list):
        raise ShapeError("Versions: expected a list")
    for v in data:
        _need(v, "Version", {"DocumentId": int, "BillVersion": str, "DocumentDate": (str, _NULL)})
    return data


def parse_vote(body: bytes) -> dict[str, Any]:
    data = _load(body, "Vote")
    _need(
        data,
        "Vote",
        {"VoteId": int, "RollCalls": list, "Yeas": int, "Nays": int, "Excused": int, "Absent": int},
    )
    for r in data["RollCalls"]:
        _need(r, "Roll call", {"UniqueName": str, "Vote1": str})
    out: dict[str, Any] = data
    return out


# --- actions -------------------------------------------------------------------------------------


def _text(action: Mapping[str, Any]) -> str:
    return " ".join(str(action["StatusText"] or action["Description"] or "").split())


def _passed(action: Mapping[str, Any]) -> bool:
    return bool(action["Result"] == "P")


def _failed(action: Mapping[str, Any]) -> bool:
    return action["Result"] in ("F", "D")


def classify(action: Mapping[str, Any], in_origin: bool) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one action, from its text, its body, and its result."""
    text = _text(action).lower()
    committee = action["ActionCommittee"]
    floor = bool(committee and committee.get("FullBody"))
    passed, failed = _passed(action), _failed(action)
    out: list[ActionClass] = []
    if text.startswith("first read in") or text.startswith("first reading"):
        out += ["introduction", "reading-1"] if in_origin else ["receipt", "reading-1"]
        if "referred to" in text:
            out.append("referral-committee")
    elif text.startswith("referred to") or text.startswith("referred as amended to"):
        out.append("referral-committee")
    elif text in ("do pass", "do pass amended"):
        if floor:
            out += ["reading-3", "passage"] if passed else ["failure"] if failed else []
        else:
            out += (
                ["committee-passage-favorable"]
                if passed
                else ["committee-failure"]
                if failed
                else []
            )
    elif text.startswith("report out of committee without recommendation"):
        out += ["committee-passage"] if passed else []
    elif text.startswith("deferred to the 41st legislative day"):
        # The 41st day comes after the session's last day: the bill dies.
        out += ["committee-failure", "failure"] if passed else []
    elif text.startswith(("deferred to another day", "deferred with pending amendment", "tabled")):
        out += ["deferral"] if passed else []
    elif text.startswith(("motion to amend", "amend the amendment", "hoghoused")):
        out += ["amendment-passage"] if passed else ["amendment-failure"] if failed else []
    elif text.startswith("withdrawn"):
        out.append("withdrawal")
    elif text.startswith(("concurred in amendments", "conference committee report adopted")):
        out += ["concurrence"] if passed else []
    elif text.startswith(("adopt resolution", "concurred in resolution")):
        out += ["passage"] if passed else ["failure"] if failed else []
    elif text == "delivered to the governor":
        out.append("executive-receipt")
    elif _GOVERNOR_SIGNED.search(text):
        out.append("executive-signature")
    elif text.startswith("vetoed by the governor"):
        out.append("executive-veto")
    elif text.startswith("veto override"):
        out += ["veto-override-passage"] if passed else ["veto-override-failure"] if failed else []
    elif text == "reconsidered":
        out += ["reconsideration"] if passed else []
    elif text == "" and action["Description"] == "Commemorations":
        out.append("introduction")
    return tuple(out)


def _committee_name(action: Mapping[str, Any]) -> str | None:
    c = action["ActionCommittee"]
    if c and not c.get("FullBody"):
        return str(c.get("Name") or "") or None
    return None


@dataclass
class _Walk:
    """The chamber the Open States scraper gives each action: the acting body, else the one
    before it, starting with the bill's own chamber; None (the executive) for a signature."""

    actor: str | None

    def step(self, action: Mapping[str, Any]) -> str | None:
        c = action["ActionCommittee"]
        if c is not None:
            self.actor = _BODY.get(str(c.get("Body") or ""), self.actor)
        if _GOVERNOR_SIGNED.search(_text(action)):
            self.actor = None
        return self.actor


# --- votes ---------------------------------------------------------------------------------------

_POSITIONS: dict[str, CastPosition] = {
    "yea": "aye",  # rule 9: Aye and Nay
    "aye": "aye",
    "nay": "nay",
    "excused": "excused",
    "absent": "absent",
    "present": "present",
    "not voting": "not_voting",
}


def _motion_kind(text: str, floor: bool) -> str:
    t = text.lower()
    if not floor:
        return "committee"
    if t in ("do pass", "do pass amended") or t.startswith(("adopt resol", "concurred in resol")):
        return "passage"
    if t.startswith(("motion to amend", "amend the amendment", "table amendment")):
        return "amendment"
    if t.startswith(("concurred in amendments", "conference committee report", "failed to concur")):
        return "concurrence"
    if t.startswith("veto override"):
        return "override"
    if t.startswith(("reconsider", "intent to reconsider")):
        return "reconsider"
    return "procedural"


def _vote(
    action: Mapping[str, Any], chamber: str, payload: Mapping[str, Any], voted_on: date
) -> VoteSnap:
    text = _text(action)
    committee = action["ActionCommittee"]
    floor = bool(committee and committee.get("FullBody")) or committee is None
    name = None if floor else str(committee.get("FullName") or committee.get("Name") or "")
    kind = _motion_kind(text, floor)
    casts = []
    for r in payload["RollCalls"]:
        position = _POSITIONS.get(" ".join(r["Vote1"].split()).lower())
        if position is None:
            raise ShapeError(f"Vote {payload['VoteId']}: unknown position {r['Vote1']!r}")
        member = r.get("SessionMemberId")
        casts.append(
            CastSnap(
                name_raw=r["UniqueName"],
                position=position,
                source_member_id=str(member) if member is not None else None,
            )
        )
    counts = {
        "yea": payload["Yeas"],
        "nay": payload["Nays"],
        "excused": payload["Excused"],
        "absent": payload["Absent"],
    }
    for label, key in (("present", "Present"), ("not voting", "NotVoting")):
        if payload.get(key):
            counts[label] = int(payload[key])
    threshold = (
        "majority_committee"
        if kind == "committee"
        else "two_thirds_elected"
        if kind == "override"
        else "majority_elected"
    )
    return VoteSnap(
        source_key=f"{SOURCE}/vote/{payload['VoteId']}",
        day_seq=payload["VoteId"],
        chamber_id=chamber,
        voted_on=voted_on,
        committee_ref=name or None,
        motion=f"{name}: {text}" if name else text,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        result="pass" if _passed(action) else "fail" if _failed(action) else None,
        reported_counts=counts,
        casts=tuple(casts),
    )


# --- the snapshot ------------------------------------------------------------------------------


def _sponsors(detail: Mapping[str, Any]) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    for s in detail["BillSponsor"]:
        member = s["Member"]
        name = str(member.get("UniqueName") or member.get("LastName") or "").strip()
        if not name:
            continue
        member_id = s.get("SessionMemberId")
        out.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if s["SponsorType"] == "P" else "cosponsor",
                ordinal=len(out) + 1,
                source_member_id=str(member_id) if member_id is not None else None,
                chamber_id=_BODY.get(str(s.get("MemberType") or "")),
            )
        )
    if out:
        return tuple(out)
    # A committee's bill: "The Chair of the Committee on <a ...>Agriculture and Natural
    # Resources</a> at the request of the Department of Public Safety".
    raw = str(detail.get("BillCommitteeSponsor") or "")
    linked = re.search(r">(.*?)</a>", raw)
    if linked:
        out.append(SponsorSnap(name_raw=" ".join(linked[1].split()), kind="primary", ordinal=1))
    request = re.search(r"at the request of (.+)$", " ".join(_TAG.sub("", raw).split()))
    if request:
        out.append(
            SponsorSnap(name_raw=request[1].rstrip(". "), kind="requester", ordinal=len(out) + 1)
        )
    return tuple(out)


def _versions(versions: Sequence[Mapping[str, Any]]) -> tuple[VersionSnap, ...]:
    return tuple(
        VersionSnap(
            source_version_key=str(v["DocumentId"]),
            version_label=" ".join(v["BillVersion"].split()),
            version_date=local_date(v["DocumentDate"]) if v["DocumentDate"] else None,
            url=document_url(int(v["DocumentId"])),
            media_type="application/pdf",
        )
        for v in versions
    )


def build_snapshot(
    bill: Mapping[str, Any],
    detail: Mapping[str, Any],
    versions: Sequence[Mapping[str, Any]],
    votes: Mapping[int, Mapping[str, Any]],
    *,
    session_identifier: str,
) -> BillSnapshot:
    """One bill from its BillStatus entry, its detail, its versions, and its roll calls."""
    bill_type = str(bill["BillType"]).upper()
    if bill_type not in _CLASSIFICATION:
        raise ShapeError(f"BillStatus: unknown bill type {bill_type!r}")
    if int(detail["BillId"]) != int(bill["BillId"]):
        raise ShapeError(f"Bill {detail['BillId']} answered for {bill['BillId']}")
    number = int(bill["BillNumberOnly"])
    origin = _BODY[bill_type[0]]
    walk = _Walk(origin)
    actions: list[ActionSnap] = []
    snaps: list[VoteSnap] = []
    hearings: dict[str, HearingSnap] = {}
    for a in bill["ActionLogs"]:
        chamber = walk.step(a)
        acted_on = local_date(a["ActionDate"])
        committee = _committee_name(a)
        text = _text(a)
        governor = _GOVERNOR_SIGNED.search(text) or text.lower().startswith("vetoed by the gov")
        actions.append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber,
                actor="executive" if governor else "committee" if committee else "chamber",
                description=text,
                classification=classify(a, chamber == origin),
                committee_ref=committee if chamber else None,
            )
        )
        if a["Vote"]:
            vote_id = int(a["Vote"]["VoteId"])
            if vote_id not in votes:
                raise ShapeError(f"{bill_key(bill)}: vote {vote_id} was not fetched")
            snaps.append(_vote(a, chamber or origin, votes[vote_id], acted_on))
        if text.lower() == "scheduled for hearing" and a["DocumentId"] and chamber:
            # The meeting's agenda document, shared by every bill on it.
            key = f"{SOURCE}/agenda/{a['DocumentId']}"
            c = a["ActionCommittee"] or {}
            hearings[key] = HearingSnap(
                source_key=key,
                chamber_id=chamber,
                committee_name=str(c.get("FullName") or c.get("Name") or "") or None,
                starts_at=datetime.fromisoformat(a["ActionDate"]),
                agenda_url=document_url(int(a["DocumentId"])),
                items=(HearingItemSnap(item_kind="public_hearing"),),
            )
    keywords = detail.get("Keywords") or []
    subjects = tuple(
        sorted({str(k["Keyword"]) for k in keywords if isinstance(k, dict) and k.get("Keyword")})
    )
    title = " ".join(str(bill["Title"] or detail.get("Title") or "").split())
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session_identifier}/{bill_type} {number}",
        jurisdiction_id=SD,
        session_identifier=session_identifier,
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=origin,
        title=title or f"{bill_type} {number}",
        classification=(_CLASSIFICATION[bill_type],),
        subjects=subjects,
        introduced_on=actions[0].acted_on if actions else None,
        actions=tuple(actions),
        versions=_versions(versions),
        sponsors=_sponsors(detail),
        votes=tuple(snaps),
        hearings=tuple(sorted(hearings.values(), key=lambda h: h.source_key)),
        simple_resolution=bill_type in _ONE_CHAMBER,
    )
