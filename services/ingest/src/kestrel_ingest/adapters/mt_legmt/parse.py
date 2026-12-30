"""Parse the Montana Legislature's API, `api.legmt.gov` (K-141, decision 0241).

The API sits behind the legislature's LAWS site (`bills.legmt.gov`). It is keyless and
undocumented, so every reader here checks the shape it relies on and raises `ShapeError`
instead of writing a bad row (decision 0149, section 1, rule 9). The shape may change without
notice.

What the adapter reads:

* `POST /bills/v1/bills/search?sort=id,asc&limit=<n>&offset=<page>`: a page of bills (`offset`
  is a page number, not a row offset). Each bill carries its draft and every status
  (`draft.billStatuses[]`) with a timestamp to the second, the status code, the committee, the
  result and the floor vote's id. The full session is the sweep; the same search with
  `latestBillStatusProgressCategoryEffectivePeriod` is the change list: every bill with a status
  in one of the listed progress categories stamped on or after `startDate`.
* `GET /legislators/v1/sessions`, `/legislators/v1/legislators`,
  `/committees/v1/standingCommittees`, `/bills/v1/billTypes` and
  `/bills/v1/billProgressCategories`: reference lists.
* Per bill: `/bills/v1/votes/findByBillId` (floor roll calls with each member's vote),
  `/committees/v1/standingCommitteeMeetingBillHearings/findByBillId` (hearings) and
  `/docs/v1/documents/getBillVersions` (bill text versions).

Times are Montana wall times with no offset (`2025-01-27T15:07:00`); they are read in
America/Denver (rule 7).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from kestrel_ingest.pipeline.adapter import RawObject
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

SOURCE = "mt-legmt"
MT = "ocd-jurisdiction/country:us/state:mt/government"
TZ = "America/Denver"
ZONE = ZoneInfo(TZ)
API = "https://api.legmt.gov"

SESSIONS_URL = f"{API}/legislators/v1/sessions"
LEGISLATORS_URL = f"{API}/legislators/v1/legislators"
COMMITTEES_URL = f"{API}/committees/v1/standingCommittees"
BILL_TYPES_URL = f"{API}/bills/v1/billTypes"
CATEGORIES_URL = f"{API}/bills/v1/billProgressCategories"

CHAMBERS = {"HOUSE": "mt-lower", "SENATE": "mt-upper"}
BILL_TYPES = {"HB", "HR", "HJ", "SB", "SR", "SJ"}
CLASSIFICATION = {
    "HB": "bill",
    "SB": "bill",
    "HJ": "joint resolution",
    "SJ": "joint resolution",
    "HR": "resolution",
    "SR": "resolution",
}
SIMPLE_RESOLUTIONS = {"HR", "SR"}


class ShapeError(ValueError):
    """The API answered in a shape this adapter was not built for. Stop, don't guess."""


def search_url(limit: int, page: int) -> str:
    return f"{API}/bills/v1/bills/search?sort=id,asc&limit={limit}&offset={page}"


def votes_url(bill_id: int) -> str:
    return f"{API}/bills/v1/votes/findByBillId?billId={bill_id}"


def hearings_url(bill_id: int) -> str:
    return f"{API}/committees/v1/standingCommitteeMeetingBillHearings/findByBillId?billId={bill_id}"


def versions_url(legislature: str, session: str, bill_type: str, number: int) -> str:
    query = urlencode(
        {
            "legislatureOrdinal": legislature,
            "sessionOrdinal": session,
            "billType": bill_type,
            "billNumber": number,
        }
    )
    return f"{API}/docs/v1/documents/getBillVersions?{query}"


def sweep_body(session_id: int, bill_type_ids: Iterable[int]) -> bytes:
    """Every introduced bill of the session. Drafts (LC numbers) have no bill type."""
    return json.dumps({"sessionIds": [session_id], "billTypeIds": sorted(bill_type_ids)}).encode()


def change_body(
    session_id: int, bill_type_ids: Iterable[int], category_ids: Iterable[int], since: datetime
) -> bytes:
    """The change list: bills with a status stamped on or after `since` (decision 0241). The
    filter needs the progress categories listed, so the adapter lists every one."""
    return json.dumps(
        {
            "sessionIds": [session_id],
            "billTypeIds": sorted(bill_type_ids),
            "latestBillStatusProgressCategoryEffectivePeriod": {
                "startDate": since.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "progressCategoryIds": sorted(category_ids),
            },
        }
    ).encode()


def _require(cond: bool, what: str) -> None:
    if not cond:
        raise ShapeError(what)


def _load(body: bytes, kind: type, what: str) -> Any:
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeError(f"{what}: not JSON ({e})") from e
    _require(isinstance(doc, kind), f"{what}: expected a JSON {kind.__name__}")
    return doc


def local(stamp: str) -> datetime:
    """A Montana wall time ('2025-01-27T15:07:00', '2025-01-08T09:01:25.362083'), aware."""
    try:
        naive = datetime.fromisoformat(stamp)
    except (TypeError, ValueError) as e:
        raise ShapeError(f"not a timestamp: {stamp!r}") from e
    if naive.tzinfo is not None:
        return naive.astimezone(ZONE)
    return naive.replace(tzinfo=ZONE)


def sig(values: Iterable[Any]) -> str:
    """A short fingerprint of a list, for the cursor."""
    return hashlib.sha256(json.dumps(list(values)).encode()).hexdigest()[:12]


# --- reference lists ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Session:
    id: int
    ordinals: str  # '20251': the year and the session's number in it
    legislature: str  # '69'
    kind: str  # 'REGULAR'
    start: date | None
    sine_die: date | None
    active: bool

    @property
    def identifier(self) -> str:
        """core.sessions.identifier, as Open States names Montana's sessions: '2025'."""
        if self.kind != "REGULAR" or not self.ordinals.endswith("1"):
            raise ShapeError(
                f"session {self.id} ({self.ordinals}, {self.kind}) is not a regular"
                " session; its Open States identifier is not settled (decision 0241)"
            )
        return self.ordinals[:4]

    @property
    def name(self) -> str:
        return f"{self.identifier} Regular Session"


def parse_sessions(body: bytes) -> list[Session]:
    out = []
    for s in _load(body, list, "sessions"):
        _require(isinstance(s, dict) and "id" in s and "ordinals" in s, "sessions: entry shape")
        leg = s.get("legislature") or {}
        _require(bool(leg.get("ordinals")), "sessions: no legislature ordinal")
        out.append(
            Session(
                id=int(s["id"]),
                ordinals=str(s["ordinals"]),
                legislature=str(leg["ordinals"]),
                kind=str(s.get("type") or ""),
                start=local(s["startDate"]).date() if s.get("startDate") else None,
                sine_die=local(s["sineDieDate"]).date() if s.get("sineDieDate") else None,
                active=bool(s.get("active")),
            )
        )
    return out


def parse_bill_types(body: bytes) -> dict[int, str]:
    """Bill type id -> code ('HB'). Every code must be one this adapter knows."""
    out = {}
    for t in _load(body, list, "bill types"):
        _require(isinstance(t, dict) and "id" in t and "code" in t, "bill types: entry shape")
        _require(t["code"] in BILL_TYPES, f"bill types: unknown code {t['code']!r}")
        out[int(t["id"])] = str(t["code"])
    _require(set(out.values()) == BILL_TYPES, "bill types: a known code is missing")
    return out


def parse_categories(body: bytes) -> list[int]:
    out = []
    for c in _load(body, list, "progress categories"):
        _require(isinstance(c, dict) and "id" in c, "progress categories: entry shape")
        out.append(int(c["id"]))
    _require(bool(out), "progress categories: empty list")
    return sorted(out)


@dataclass(frozen=True)
class Legislator:
    id: int
    name: str  # 'Bob Keenan'
    chamber_id: str | None


def parse_legislators(body: bytes) -> dict[int, Legislator]:
    out = {}
    for p in _load(body, list, "legislators"):
        _require(isinstance(p, dict) and "id" in p and "lastName" in p, "legislators: shape")
        name = " ".join(
            str(x).strip() for x in (p.get("firstName"), p.get("lastName")) if x and str(x).strip()
        )
        out[int(p["id"])] = Legislator(int(p["id"]), name, CHAMBERS.get(p.get("chamber") or ""))
    return out


_MARK = re.compile(r"^\(([HSJ]|LC)\)\s*")


def unmarked(name: str) -> str:
    """'(H) 2nd Reading' -> '2nd Reading'. The chamber is in its own field."""
    return _MARK.sub("", name.strip())


@dataclass(frozen=True)
class Committee:
    id: int
    name: str  # 'Business and Labor'
    chamber_id: str | None


def parse_committees(body: bytes) -> dict[int, Committee]:
    out = {}
    for c in _load(body, list, "committees"):
        _require(isinstance(c, dict) and "id" in c, "committees: entry shape")
        code = (c.get("committeeDetails") or {}).get("committeeCode") or {}
        _require(bool(code.get("name")), f"committee {c.get('id')}: no name")
        out[int(c["id"])] = Committee(
            int(c["id"]), unmarked(str(code["name"])), CHAMBERS.get(c.get("chamber") or "")
        )
    return out


@dataclass(frozen=True)
class Reference:
    legislators: Mapping[int, Legislator]
    committees: Mapping[int, Committee]


# --- a page of bills ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    items: tuple[tuple[int, bytes], ...]  # (bill id, the bill's bytes exactly as received)
    last: bool
    total: int


_CONTENT = re.compile(rb'^\{\s*"content"\s*:\s*\[')


def parse_page(body: bytes) -> Page:
    """A search page, with each bill cut byte for byte from the payload, so a bill's raw part
    is exactly what the API sent (rule 3) and its hash moves only when its own bytes do."""
    doc = _load(body, dict, "bill search")
    for key in ("content", "last", "totalElements"):
        _require(key in doc, f"bill search: no {key!r}")
    _require(isinstance(doc["content"], list), "bill search: content is not a list")
    m = _CONTENT.match(body)
    _require(m is not None, "bill search: content is not the first key")
    assert m is not None
    text = body.decode("utf-8")
    pos = len(body[: m.end()].decode("utf-8"))
    decoder = json.JSONDecoder()
    items: list[tuple[int, bytes]] = []
    for expected in doc["content"]:
        while text[pos] in " \t\r\n,":
            pos += 1
        value, end = decoder.raw_decode(text, pos)
        _require(value == expected, "bill search: a cut bill differs from the parsed page")
        _require(isinstance(value, dict) and "id" in value, "bill search: a bill with no id")
        items.append((int(value["id"]), text[pos:end].encode("utf-8")))
        pos = end
    while text[pos] in " \t\r\n":
        pos += 1
    _require(text[pos] == "]", "bill search: content did not end where expected")
    return Page(tuple(items), bool(doc["last"]), int(doc["totalElements"]))


# --- one bill -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class BillHead:
    """What the runner needs from a bill before it decides what to fetch."""

    id: int
    bill_type: str
    number: int
    vote_ids: tuple[int, ...]
    hearing_marks: tuple[int, ...]  # ids of the statuses that schedule or move a hearing
    version_marks: tuple[Any, ...]

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"


# Statuses after which the hearing list may differ: the "Hearing" status is posted when the
# committee schedules the bill (a day or two ahead), and a referral or cancellation moves it.
_HEARING_STATUSES = {
    "Referred to Committee",
    "Rereferred to Committee",
    "Taken from 2nd Reading; Rereferred to Committee",
    "Hearing",
    "Hearing Canceled",
}
# Statuses around which the enrolled text (the `_X` file) appears.
_ENROLLED_STATUSES = {
    "Transmitted to Governor",
    "Filed with Secretary of State",
    "Chapter Number Assigned",
}


def bill_doc(body: bytes) -> dict[str, Any]:
    doc: dict[str, Any] = _load(body, dict, "bill")
    for key in ("id", "billNumber", "billType", "draft", "sponsorId", "versionNumber"):
        _require(key in doc, f"bill: no {key!r}")
    draft = doc["draft"]
    _require(isinstance(draft, dict), "bill: no draft")
    _require(isinstance(draft.get("billStatuses"), list), "bill: no status list")
    for s in draft["billStatuses"]:
        _require(
            isinstance(s, dict)
            and isinstance(s.get("billStatusCode"), dict)
            and bool(s["billStatusCode"].get("name"))
            and bool(s.get("timeStamp"))
            and "id" in s,
            f"bill {doc['id']}: a status without a code, name, id or timestamp",
        )
    return doc


def bill_head(doc: Mapping[str, Any]) -> BillHead | None:
    """None for a draft (an LC number with no bill type yet)."""
    if doc.get("billType") is None or doc.get("billNumber") is None:
        return None
    code = str(doc["billType"].get("code"))
    _require(code in BILL_TYPES, f"bill {doc['id']}: unknown bill type {code!r}")
    statuses = doc["draft"]["billStatuses"]
    return BillHead(
        id=int(doc["id"]),
        bill_type=code,
        number=int(doc["billNumber"]),
        vote_ids=tuple(sorted(int(s["vote"]["id"]) for s in statuses if s.get("vote"))),
        hearing_marks=tuple(
            sorted(
                int(s["id"])
                for s in statuses
                if unmarked(s["billStatusCode"]["name"]) in _HEARING_STATUSES
            )
        ),
        version_marks=(
            doc.get("versionNumber"),
            *sorted(
                int(s["id"])
                for s in statuses
                if unmarked(s["billStatusCode"]["name"]) in _ENROLLED_STATUSES
            ),
        ),
    )


_PASS = {
    "BILL_PASSED",
    "BILL_PASSED_AS_AMENDED",
    "BILL_CONCURRED",
    "BILL_CONCURRED_AS_AMENDED",
    "RESOLUTION_ADOPTED",
    "RESOLUTION_ADOPTED_AS_AMENDED",
    "MOTION_CARRIED",
    "REPORT_ADOPTED",
    "VETO_OVERRIDDEN",
    "BILL_REMOVED_FROM_TABLE",
    "REVOTE_ON_PREVIOUS_ACTION",
}
_FAIL = {
    "BILL_NOT_PASSED",
    "BILL_NOT_PASSED_AS_AMENDED",
    "BILL_NOT_CONCURRED",
    "BILL_NOT_CONCURRED_AS_AMENDED",
    "BILL_TABLED",
    "RESOLUTION_FAILED",
    "MOTION_FAILED",
    "REPORT_REJECTED",
    "VETO_NOT_OVERRIDDEN",
    "NO_REVOTE_ON_PREVIOUS_ACTION",
}


def result_words(result: str) -> str:
    """'BILL_PASSED_AS_AMENDED' -> 'Bill Passed as Amended', as the LAWS site prints it."""
    small = {"AS", "ON", "FROM", "TO", "OF"}
    words = result.split("_")
    return " ".join(w.lower() if i and w in small else w.capitalize() for i, w in enumerate(words))


def outcome(result: str | None) -> str | None:
    if result is None:
        return None
    if result in _PASS:
        return "pass"
    if result in _FAIL:
        return "fail"
    raise ShapeError(f"unknown status result {result!r}")


_EXECUTIVE = {
    "Signed by Governor",
    "Vetoed by Governor",
    "Returned with Governor's Amendments",
    "Returned with Governor's Line-item Veto",
    "Became Law Without Governor's Signature",
}
_OTHER = {
    "Filed with Secretary of State",
    "Delivered to Secretary of State",
    "Chapter Number Assigned",
}
# Statuses a committee itself takes; a referral is the chamber's act.
_COMMITTEE = {
    "Hearing",
    "Hearing Canceled",
    "Committee Executive Action",
    "Committee Report",
    "Adverse Committee Report",
    "Tabled in Committee",
    "Taken from Table in Committee",
}
_FIXED: dict[str, tuple[ActionClass, ...]] = {
    "Introduced": ("introduction",),
    "1st Reading": ("reading-1",),
    "Referred to Committee": ("referral-committee",),
    "Rereferred to Committee": ("referral-committee",),
    "Taken from 2nd Reading; Rereferred to Committee": ("referral-committee",),
    "Adverse Committee Report": ("committee-passage-unfavorable",),
    "Tabled in Committee": ("committee-failure",),
    "2nd Reading Indefinitely Postponed": ("failure",),
    "Reconsidered Previous Action": ("reconsideration",),
    "Transmitted to Governor": ("executive-receipt",),
    "Signed by Governor": ("executive-signature",),
    "Vetoed by Governor": ("executive-veto",),
    "Returned with Governor's Line-item Veto": ("executive-veto-line-item",),
    "Became Law Without Governor's Signature": ("became-law",),
    "Chapter Number Assigned": ("became-law",),
    "Bill Withdrawn": ("withdrawal",),
    "Died in Committee": ("failure",),
    "Died in Process": ("failure",),
}


def classify(name: str, result: str | None) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one status (decision 0241 lists the choices)."""
    if name in _FIXED:
        return _FIXED[name]
    if name.startswith("Missed Deadline for"):
        return ("failure",)  # in 2025 every such bill then "Died in Process"
    won = outcome(result)
    if name == "Committee Executive Action":
        if won == "pass":
            return ("committee-passage-favorable",)
        return ("committee-failure",) if won == "fail" else ()
    if name == "Committee Report":
        return ("committee-passage",) if won == "pass" else ()
    if name == "2nd Reading":
        return ("reading-2",)  # a failed second reading dies by the next status, not here
    if name in ("3rd Reading", "3rd Reading; 2nd Chamber Vote Required"):
        if won == "pass":
            return ("reading-3", "passage")
        return ("reading-3", "failure") if won == "fail" else ("reading-3",)
    if re.fullmatch(r"3rd Reading (Senate|House) Amendments", name):
        return ("concurrence",) if won == "pass" else ()
    if re.fullmatch(r"3rd Reading (Free )?Conference Committee Report", name):
        return ("concurrence",) if won == "pass" else ()
    if name == "Veto Override":
        if won == "pass":
            return ("veto-override-passage",)
        return ("veto-override-failure",) if won == "fail" else ()
    return ()


def _actor(name: str) -> str:
    if name in _EXECUTIVE:
        return "executive"
    if name in _OTHER:
        return "other"
    return "committee" if name in _COMMITTEE else "chamber"


def actions(doc: Mapping[str, Any], ref: Reference) -> list[ActionSnap]:
    out = []
    statuses = sorted(doc["draft"]["billStatuses"], key=lambda s: (s["timeStamp"], s["id"]))
    for s in statuses:
        code = s["billStatusCode"]
        raw_name = str(code["name"])
        if raw_name.startswith("(LC)"):
            continue  # drafting steps in the Legislative Services Division, not the chambers
        name = unmarked(raw_name)
        result = s.get("result")
        outcome(result)  # an unknown result stops the bill
        actor = _actor(name)
        legislative = actor in ("chamber", "committee")
        chamber = CHAMBERS.get(code.get("chamber") or "") if legislative else None
        _require(not legislative or chamber is not None, f"status {s['id']}: no chamber")
        committee_id = s.get("standingCommitteeId")
        committee = ref.committees.get(int(committee_id)) if committee_id else None
        out.append(
            ActionSnap(
                acted_on=local(s["timeStamp"]).date(),
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=f"{name}--{result_words(result)}" if result else name,
                classification=classify(name, result),
                committee_ref=committee.name if committee is not None else None,
            )
        )
    return out


# Floor votes. `YES_EXCUSED` and `NO_EXCUSED` are an excused member's vote cast under the
# chamber's rules; they count as the vote cast (decision 0241).
_FLOOR_VOTES: dict[str, CastPosition] = {
    "YES": "aye",
    "NO": "nay",
    "YES_EXCUSED": "aye",
    "NO_EXCUSED": "nay",
    "EXCUSED": "excused",
    "ABSENT": "absent",
    "NOT_VOTING": "not_voting",
    "PRESENT": "present",
}


def _motion_kind(name: str, amendment: Any) -> str:
    if amendment or "Motion to Amend" in name:
        return "amendment"
    if name.startswith("Veto Override"):
        return "override"
    if "Amendments" in name or "Conference Committee Report" in name:
        return "concurrence"
    if name.startswith("Reconsidered"):
        return "reconsider"
    if name.startswith("3rd Reading"):
        return "passage"
    return "other"  # a second reading's "Do Pass", and floor motions


def votes(body: bytes, ref: Reference) -> list[VoteSnap]:
    out = []
    for v in _load(body, list, "votes"):
        _require(
            isinstance(v, dict) and "id" in v and isinstance(v.get("legislatorVotes"), list),
            "votes: entry shape",
        )
        system = v.get("systemId") or {}
        chamber = CHAMBERS.get(system.get("chamber") or "")
        _require(chamber is not None, f"vote {v['id']}: no chamber")
        assert chamber is not None
        status = v.get("billStatus") or {}
        name = unmarked(str((status.get("billStatusCode") or {}).get("name") or "Floor vote"))
        motion = str(v.get("motion") or "").strip()
        when = local(v["dateTime"])
        casts = []
        for lv in v["legislatorVotes"]:
            vote_type = lv.get("voteType")
            position = _FLOOR_VOTES.get(str(vote_type))
            _require(position is not None, f"vote {v['id']}: unknown vote type {vote_type!r}")
            assert position is not None
            member = ref.legislators.get(int(lv["legislatorId"]))
            _require(member is not None, f"vote {v['id']}: unknown legislator {lv['legislatorId']}")
            assert member is not None
            casts.append(
                CastSnap(name_raw=member.name, position=position, source_member_id=str(member.id))
            )
        casts.sort(key=lambda c: (c.name_raw, c.source_member_id or ""))
        counts: dict[str, int] = {}
        for c in casts:
            counts[c.position] = counts.get(c.position, 0) + 1
        kind = _motion_kind(name, v.get("amendmentNumber"))
        won = outcome(status.get("result"))
        out.append(
            VoteSnap(
                source_key=f"{SOURCE}/vote/{v['id']}",
                chamber_id=chamber,
                voted_on=when.date(),
                voted_at=when,
                motion=f"{name}: {motion}" if motion else name,
                motion_kind=kind,  # type: ignore[arg-type]
                threshold="two_thirds_present" if kind == "override" else "majority_voting",
                result=won,  # type: ignore[arg-type]
                reported_counts=counts,
                casts=tuple(casts),
            )
        )
    out.sort(key=lambda v: (v.voted_at or v.voted_on, v.source_key))
    return out


def hearings(body: bytes) -> list[HearingSnap]:
    out = []
    for h in _load(body, list, "hearings"):
        _require(isinstance(h, dict) and isinstance(h.get("committeeMeeting"), dict), "hearings")
        m = h["committeeMeeting"]
        committee = m.get("standingCommittee") or {}
        code = (committee.get("committeeDetails") or {}).get("committeeCode") or {}
        _require(bool(m.get("meetingTime")), f"hearing {h.get('id')}: no meeting time")
        state = str(h.get("status") or m.get("status") or "").upper()
        status = (
            "cancelled"
            if state.startswith("CANCEL")
            else "changed"
            if m.get("timeLocationChanged")
            else "scheduled"
        )
        out.append(
            HearingSnap(
                source_key=f"{SOURCE}/hearing/{h['id']}",
                chamber_id=CHAMBERS.get(committee.get("chamber") or ""),
                committee_source_key=(
                    f"{SOURCE}/committee/{committee['id']}" if committee.get("id") else None
                ),
                committee_name=unmarked(str(code["name"])) if code.get("name") else None,
                kind="committee",
                starts_at=local(m["meetingTime"]),
                location=(str(m.get("location") or "").strip() or None),
                status=status,  # type: ignore[arg-type]
                items=(HearingItemSnap(item_kind="public_hearing"),),
            )
        )
    out.sort(key=lambda h: (h.starts_at, h.source_key))
    return out


# The version files: `HB0135_1.pdf` (introduced), `_2`, `_3`, ..., and `_X` (enrolled). A
# file with a `(n)` suffix is another document filed under that version and is not listed.
_VERSION_FILE = re.compile(r"^(?P<stem>[A-Z]{2}\d{4}_(?P<v>\d+|X))\.pdf$", re.IGNORECASE)
_VERSION_LABELS = {"1": "Introduced", "2": "Second Reading", "3": "Third Reading", "X": "Enrolled"}


def versions(body: bytes) -> list[VersionSnap]:
    out = []
    for d in _load(body, list, "versions"):
        _require(isinstance(d, dict) and "fileName" in d, "versions: entry shape")
        m = _VERSION_FILE.match(str(d["fileName"]))
        if m is None:
            continue
        link = next(
            (
                a.get("stringValue")
                for a in d.get("attributes") or []
                if a.get("name") == "DocumentLink"
            ),
            None,
        )
        _require(bool(link), f"version {d.get('id')}: no document link")
        v = m["v"].upper()
        when = None
        if d.get("date"):
            try:
                when = datetime.strptime(str(d["date"]), "%Y-%m-%d %H:%M:%S %z").astimezone(ZONE)
            except ValueError as e:
                raise ShapeError(f"version {d.get('id')}: date {d['date']!r}") from e
        out.append(
            VersionSnap(
                source_version_key=m["stem"].upper(),
                version_label=_VERSION_LABELS.get(v, f"Version {v}"),
                version_date=when.date() if when else None,
                url=str(link),
                media_type="application/pdf",
            )
        )
    out.sort(
        key=lambda v: (
            v.source_version_key.endswith("_X"),
            len(v.source_version_key),
            v.source_version_key,
        )
    )
    return out


def snapshot(
    raw: RawObject, session: Session, ref: Reference, *, session_ended: bool
) -> BillSnapshot | None:
    """One bill from its raw parts: `legislation` (the bill as the search page gave it), and
    `votes`, `hearings` and `versions` when the bill has them."""
    doc = bill_doc(raw.part("legislation").body)
    head = bill_head(doc)
    if head is None:
        return None
    _require(int(doc.get("sessionId") or -1) == session.id, f"bill {head.id}: another session")
    names = {p.name for p in raw.parts}
    draft = doc["draft"]
    acts = actions(doc, ref)
    introduced = next((a.acted_on for a in acts if "introduction" in a.classification), None)
    sponsors = []
    if doc.get("sponsorId") is not None:
        member = ref.legislators.get(int(doc["sponsorId"]))
        _require(member is not None, f"bill {head.id}: unknown sponsor {doc['sponsorId']}")
        assert member is not None
        sponsors.append(
            SponsorSnap(
                name_raw=member.name,
                kind="primary",
                ordinal=1,
                source_member_id=str(member.id),
                chamber_id=member.chamber_id,
            )
        )
    subjects: list[str] = []
    for s in draft.get("subjects") or []:
        label = str(((s or {}).get("subjectCode") or {}).get("description") or "").strip()
        if label and label not in subjects:
            subjects.append(label)
    title = str(draft.get("shortTitle") or "").strip()
    _require(bool(title), f"bill {head.id}: no title")
    chapter = doc.get("sessionLawChapterNumber")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session.identifier}/{head.identifier}",
        jurisdiction_id=MT,
        session_identifier=session.identifier,
        bill_type=head.bill_type,
        base_number=head.number,
        identifier=head.identifier,
        origin_chamber_id=CHAMBERS.get(str(doc["billType"].get("chamber"))),
        title=title,
        classification=(CLASSIFICATION[head.bill_type],),
        subjects=tuple(subjects),
        introduced_on=introduced,
        session_law_cite=f"Chapter {chapter}" if chapter else None,
        actions=tuple(acts),
        versions=tuple(versions(raw.part("versions").body)) if "versions" in names else (),
        sponsors=tuple(sponsors),
        votes=tuple(votes(raw.part("votes").body, ref)) if "votes" in names else (),
        hearings=tuple(hearings(raw.part("hearings").body)) if "hearings" in names else (),
        simple_resolution=head.bill_type in SIMPLE_RESOLUTIONS,
        session_ended=session_ended,
    )
