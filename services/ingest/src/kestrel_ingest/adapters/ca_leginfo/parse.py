"""One California bill's pubinfo rows to a BillSnapshot (spec section 5, step 2).

The input is the bill's document from `mirror` and the lookup codes; the output depends on
nothing else, so the same rows always give the same snapshot and the same content hash
(rule 4). Choices this parser makes (decision 0160):

* **Identity** (rule 6). Session `20252026` with session number 0 is the regular session
  '20252026', the identifier Open States uses, so both sources meet on one core bill. Session
  number n is '20252026 Special Session n', and its measures take the type 'ABX1', 'SBX1'
  (Open States' form for the extraordinary sessions).
* **Actions** come from the history in its own order (date, sequence, history id), with the
  chamber from the row's location. The Governor and the Secretary of State are the executive.
* **Versions** are the bill's version rows. The link is the version's leginfo PDF page, the
  form Open States lists; its text is in the zip's `.lob` files, which this adapter does not
  read yet.
* **Sponsors** are the authors of the latest version: the lead author is primary, every
  coauthor a cosponsor.
* **Votes** are the summary rows with their member rows. A committee vote is a real roll call
  in California, not a signed report (rule 9 does not apply). `ABS` (no vote recorded) is
  `not_voting`. A conference committee vote has no chamber and is left out.
* **Hearings** are the hearing rows, at the time the committee's agenda gives for that day. An
  agenda with no clock time ('Upon call of the Chair', 'Upon adjournment of Session') gives no
  start time, and HearingSnap needs one, so that hearing is left out.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ca_leginfo.mirror import Codes, Doc, agenda_key
from kestrel_ingest.identity import CA
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ca-leginfo"
TZ = "America/Los_Angeles"
PACIFIC = ZoneInfo(TZ)
LOWER, UPPER = "ca-lower", "ca-upper"

# Measure type -> (origin chamber, classification, one chamber only).
MEASURES: dict[str, tuple[str, str, bool]] = {
    "AB": (LOWER, "bill", False),
    "ACA": (LOWER, "constitutional amendment", False),
    "ACR": (LOWER, "concurrent resolution", False),
    "AJR": (LOWER, "joint resolution", False),
    "HR": (LOWER, "resolution", True),
    "SB": (UPPER, "bill", False),
    "SCA": (UPPER, "constitutional amendment", False),
    "SCR": (UPPER, "concurrent resolution", False),
    "SJR": (UPPER, "joint resolution", False),
    "SR": (UPPER, "resolution", True),
}
VERSION_URL = (
    "https://leginfo.legislature.ca.gov/faces/billPdf.xhtml?bill_id={bill}&version={version}"
)

_CHAMBERS = {"assembly": LOWER, "senate": UPPER}
_EXECUTIVE = {"governor", "secretary of state"}

# Action text -> classes. Every rule that matches adds its classes. A floor failure is left
# unclassed: a failed vote can be reconsidered, and the "failure" class ends a bill.
_ACTION_RULES: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...]], ...] = tuple(
    (re.compile(p, re.I), cast("tuple[ActionClass, ...]", c))
    for p, c in (
        (r"^introduced\b", ("introduction",)),
        (r"\bread first time\b", ("reading-1",)),
        (r"^(?:re-)?referred to coms?\.", ("referral-committee",)),
        (r"^from committee: (?:do pass|be adopted)", ("committee-passage-favorable",)),
        (r"\bread second time\b", ("reading-2",)),
        (r"\bread third time\b.*\b(?:passed|adopted)\b", ("passage",)),
        (r"^adopted\b", ("passage",)),
        (r"^(?:assembly|senate) amendments concurred in\b", ("concurrence",)),
        (r"^enrolled and presented to the governor\b", ("executive-receipt",)),
        (r"^approved by the governor\b", ("executive-signature",)),
        (r"^vetoed by (?:the )?governor\b", ("executive-veto",)),
        (r"^chaptered by secretary of state\b", ("became-law",)),
    )
)
_SPACES = re.compile(r"\s+")
_CHAPTER = re.compile(r"^\d+$")
_TIME = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(?:([ap])\.?\s*m\b\.?|(noon)\b)", re.I)

_POSITIONS: dict[str, Literal["aye", "nay", "not_voting"]] = {
    "AYE": "aye",
    "NOE": "nay",
    "ABS": "not_voting",
}
_CONTRIBUTION_ORDER = {"LEAD_AUTHOR": 0, "PRINCIPAL_COAUTHOR": 1, "COAUTHOR": 2}


class NotABill(ValueError):
    """A pubinfo row that is not one of the ten measure types ('GRP 1'): counted, not stored."""


def clean(text: str | None) -> str:
    return _SPACES.sub(" ", text or "").strip()


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def session_identifier(session_year: str, session_num: str) -> str:
    """'20252026' for the regular session (number 0), else '20252026 Special Session 1'."""
    return session_year if session_num == "0" else f"{session_year} Special Session {session_num}"


def bill_type(measure_type: str, session_num: str) -> str:
    return measure_type if session_num == "0" else f"{measure_type}X{session_num}"


def chamber_of_location(code: str | None) -> str | None:
    """'AFLOOR' and Assembly committees ('CX13') sit in the Assembly; 'SFLOOR' and Senate
    committees ('CS61') in the Senate. Anything else ('CONFCM') has no one chamber."""
    if not code:
        return None
    if code == "AFLOOR" or code.startswith("CX"):
        return LOWER
    if code == "SFLOOR" or code.startswith("CS"):
        return UPPER
    return None


def classify(description: str) -> tuple[ActionClass, ...]:
    out: list[ActionClass] = []
    for pattern, classes in _ACTION_RULES:
        if pattern.search(description):
            out.extend(c for c in classes if c not in out)
    return tuple(out)


def _location(codes: Codes, session_year: str, code: str | None) -> dict[str, Any] | None:
    found = codes.get("location", {}).get(f"{session_year}/{code}")
    return found if isinstance(found, dict) else None


def _committee_name(codes: Codes, session_year: str, code: str | None) -> str | None:
    loc = _location(codes, session_year, code)
    if loc is None or loc.get("type") != "B":
        return None
    name = clean(loc.get("long_description") or loc.get("description"))
    return name or None


def _actions(doc: Doc, session_year: str, codes: Codes) -> tuple[ActionSnap, ...]:
    out: list[ActionSnap] = []
    for row in doc["history"]:
        acted_on = _day(row.get("action_date"))
        description = clean(row.get("action"))
        if acted_on is None or not description:
            continue
        place = clean(row.get("primary_location")).lower()
        classes = classify(description)
        chamber = _CHAMBERS.get(place)
        ref = None
        if "referral-committee" in classes and row.get("secondary_location") == "Committee":
            ref = _committee_name(codes, session_year, row.get("ternary_location"))
        out.append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber,
                actor="executive" if place in _EXECUTIVE else ("chamber" if chamber else "other"),
                description=description,
                classification=classes,
                committee_ref=ref,
            )
        )
    return tuple(out)


def _versions(doc: Doc, bill_id: str) -> list[dict[str, Any]]:
    """Active versions, oldest first. Version numbers count down: 99 is the introduced text."""
    rows = [v for v in doc["versions"].values() if (v.get("active_flg") or "Y") == "Y"]
    return sorted(
        rows,
        key=lambda v: (
            str(v.get("bill_version_action_date") or ""),
            -int(v.get("version_num") or 0),
        ),
    )


def _version_snaps(versions: list[dict[str, Any]], bill_id: str) -> tuple[VersionSnap, ...]:
    return tuple(
        VersionSnap(
            source_version_key=str(v["bill_version_id"]),
            version_label=clean(v.get("bill_version_action")) or str(v["bill_version_id"]),
            version_date=_day(v.get("bill_version_action_date")),
            url=VERSION_URL.format(bill=bill_id, version=v["bill_version_id"]),
            media_type="application/pdf",
        )
        for v in versions
    )


def _sponsors(doc: Doc, latest: str | None) -> tuple[SponsorSnap, ...]:
    rows = [r for r in doc["authors"].get(latest or "", []) if (r.get("active_flg") or "Y") == "Y"]

    def primary(r: dict[str, Any]) -> bool:
        return r.get("primary_author_flg") == "Y" or r.get("contribution") == "LEAD_AUTHOR"

    rows.sort(
        key=lambda r: (
            not primary(r),
            _CONTRIBUTION_ORDER.get(str(r.get("contribution")), 3),
            str(r.get("house") or ""),
            clean(r.get("name")),
        )
    )
    out: list[SponsorSnap] = []
    for r in rows:
        name = clean(r.get("name"))
        if not name:
            continue
        out.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if primary(r) else "cosponsor",
                ordinal=len(out) + 1,
                chamber_id=_CHAMBERS.get(clean(r.get("house")).lower()),
            )
        )
    return tuple(out)


def _authored(doc: Doc, latest_id: str | None, versions: list[dict[str, Any]]) -> str | None:
    """The latest version that lists authors."""
    if latest_id in doc["authors"]:
        return latest_id
    for v in reversed(versions):
        if v["bill_version_id"] in doc["authors"]:
            return str(v["bill_version_id"])
    return None


def _threshold(versions: list[dict[str, Any]], on: date, committee: bool) -> Any:
    if committee:
        return "majority_committee"
    required = None
    for v in versions:  # the version in print on the day of the vote
        day = _day(v.get("bill_version_action_date"))
        if day is not None and day <= on:
            required = clean(v.get("vote_required")).lower()
    if required is None and versions:
        required = clean(versions[0].get("vote_required")).lower()
    return {"majority": "majority_elected", "two thirds": "two_thirds_elected"}.get(
        required or "", "other"
    )


def motion_kind(motion: str, committee: bool) -> Any:
    m = motion.lower()
    if "reconsider" in m:
        return "reconsider"
    if "veto" in m and "overrid" in m:
        return "override"
    if committee:
        return "committee"
    if "concurrence" in m or "concur" in m or "unfinished business" in m:
        return "concurrence"
    if "amendment" in m and "third reading" not in m and "3rd reading" not in m:
        return "amendment"
    if (
        "third reading" in m
        or "3rd reading" in m
        or "consent" in m
        or "second day" in m
        or "adopt" in m
    ):
        return "passage"
    return "other"


def vote_time(stamp: str) -> datetime | None:
    # Midnight is the source's date-only placeholder.
    if len(stamp) >= 19 and stamp[11:19] != "00:00:00":
        return datetime.fromisoformat(stamp[:19]).replace(tzinfo=PACIFIC)
    return None


def _votes(doc: Doc, bill_id: str, versions: list[dict[str, Any]], codes: Codes) -> list[VoteSnap]:
    motions = codes.get("motion", {})
    out: list[VoteSnap] = []
    for key in sorted(doc["votes"]):
        row = doc["votes"][key]
        location = row.get("location_code")
        chamber = chamber_of_location(location)
        voted_on = _day(row.get("vote_date_time"))
        if chamber is None or voted_on is None:
            continue
        committee = location not in ("AFLOOR", "SFLOOR")
        stamp = str(row.get("vote_date_time") or "")
        voted_at = vote_time(stamp)
        motion = clean(motions.get(str(row.get("motion_id")))) or f"Motion {row.get('motion_id')}"
        counts = {"aye": int(row.get("ayes") or 0), "nay": int(row.get("noes") or 0)}
        # Many committee summaries print 0 in `abstain` while their member rows list members
        # with no vote recorded (decision 0160): a 0 there is read as not reported.
        if int(row.get("abstain") or 0):
            counts["not_voting"] = int(row["abstain"])
        members = doc["casts"].get(key, {})
        casts = tuple(
            CastSnap(name_raw=clean(name), position=_POSITIONS[code])
            for name, (code, _order) in sorted(
                members.items(), key=lambda kv: (int(kv[1][1] or 0), kv[0])
            )
            if code in _POSITIONS
        )
        tally: Counter[str] = Counter(c.position for c in casts)
        count_failed = bool(casts) and any(tally.get(p, 0) != n for p, n in counts.items())
        result = {"(PASS)": "pass", "(FAIL)": "fail"}.get(clean(row.get("vote_result")).upper())
        out.append(
            VoteSnap(
                source_key=f"{SOURCE}:{bill_id}:{key}",
                chamber_id=chamber,
                voted_on=voted_on,
                voted_at=voted_at,
                day_seq=int(row["vote_date_seq"]) if row.get("vote_date_seq") else None,
                motion=motion,
                committee_ref=_committee_name(codes, bill_id[:8], location) if committee else None,
                motion_kind=motion_kind(motion, committee),
                threshold=_threshold(versions, voted_on, committee),
                result=result,  # type: ignore[arg-type]
                reported_counts=counts,
                casts=() if count_failed else casts,
                count_failed=count_failed,
            )
        )
    return out


def agenda_time(text: str | None) -> tuple[int, int] | None:
    """'1:30 p.m.', '9 a.m.', '09:00   AM' -> (hour, minute) on a 24-hour clock."""
    m = _TIME.match(text or "")
    if m is None:
        return None
    hour, minute = int(m[1]) % 12, int(m[2] or 0)
    if m[4] or (m[3] or "").lower() == "p":  # '12 noon' is 12:00
        hour += 12
    return (hour, minute) if hour < 24 and minute < 60 else None


def _hearings(doc: Doc, session_year: str, codes: Codes) -> tuple[HearingSnap, ...]:
    agendas = codes.get("agenda", {})
    out: list[HearingSnap] = []
    for key in sorted(doc["hearings"]):
        row = doc["hearings"][key]
        day = _day(row.get("hearing_date"))
        code = row.get("location_code")
        if day is None:
            continue
        slots = []
        for a in agendas.get(agenda_key(code, row.get("hearing_date")), []):
            t = agenda_time(a.get("time"))
            if t is not None:
                slots.append((t, a))
        if not slots:
            continue  # no time for the hearing: HearingSnap needs one
        (hour, minute), agenda = min(slots, key=lambda s: s[0])
        place = clean(" ".join(str(agenda.get(k) or "") for k in ("building_type", "room_num")))
        out.append(
            HearingSnap(
                source_key=f"{SOURCE}:{key}",
                chamber_id=chamber_of_location(code),
                committee_name=_committee_name(codes, session_year, code),
                starts_at=datetime(day.year, day.month, day.day, hour, minute, tzinfo=PACIFIC),
                location=place.title() if place.isupper() else (place or None),
            )
        )
    return tuple(out)


def parse_bill(bill_id: str, doc: Doc, codes: Codes) -> BillSnapshot:
    bill = doc.get("bill")
    if not bill:
        raise NotABill(f"{bill_id}: no BILL_TBL row")
    measure = str(bill["measure_type"])
    if measure not in MEASURES:
        raise NotABill(f"{bill_id}: measure type {measure!r}")
    origin, classification, one_chamber = MEASURES[measure]
    session_year, session_num = str(bill["session_year"]), str(bill["session_num"])
    kind = bill_type(measure, session_num)
    number = int(str(bill["measure_num"]))
    versions = _versions(doc, bill_id)
    latest_id = bill.get("latest_bill_version_id")
    latest = doc["versions"].get(latest_id or "") or (versions[-1] if versions else None)
    title = clean((latest or {}).get("subject")) or next(
        (clean(v.get("subject")) for v in reversed(versions) if clean(v.get("subject"))),
        f"{kind} {number}",
    )
    actions = _actions(doc, session_year, codes)
    first = min((a.acted_on for a in actions), default=None)
    if first is None and versions:
        first = _day(versions[0].get("bill_version_action_date"))
    chapter = clean(bill.get("chapter_num"))
    cite = None
    if _CHAPTER.match(chapter) and bill.get("chapter_year"):
        cite = f"Chapter {chapter}, Statutes of {bill['chapter_year']}"
    return BillSnapshot(
        source=SOURCE,
        source_key=bill_id,
        jurisdiction_id=CA,
        session_identifier=session_identifier(session_year, session_num),
        bill_type=kind,
        base_number=number,
        identifier=f"{kind} {number}",
        origin_chamber_id=origin,
        title=title,
        classification=(classification,),
        introduced_on=first,
        session_law_cite=cite,
        actions=actions,
        versions=_version_snaps(versions, bill_id),
        sponsors=_sponsors(doc, _authored(doc, latest_id, versions)),
        votes=tuple(_votes(doc, bill_id, versions, codes)),
        hearings=_hearings(doc, session_year, codes),
        simple_resolution=one_chamber,
    )
