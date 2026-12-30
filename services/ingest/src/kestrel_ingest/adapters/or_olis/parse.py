"""Oregon OData payloads to bill snapshots (K-119, spec section 5 step 2).

One batch is two JSON payloads: `measures` (each measure with its sponsors, documents, history
actions and the floor votes on them) and `agenda` (the committee agenda items of the same bills
with their committee votes, meeting and committee). `parse_batch` returns one snapshot per
measure.

The bill matches the one the Open States backstop writes (decision 0014): the session is the
OLIS session key ('2026R1', which is also the Open States identifier), the type is the measure
prefix, and each action is the history row's text, its date in Pacific time, and its chamber
('S' is the Senate, 'H' the House). So the action hash (rule 8) of a row both sources publish
is the same, and the committer writes it once.

* Sponsors and roll call voters are named by their OLIS member code with the title taken off
  ('Rep Grayber' is Grayber of the House, 'Sen President Wagner' is Wagner of the Senate); the
  committer links them to people by family name in the chamber and session (decision 0102).
  A 'Chief' sponsor is primary and a 'Regular' one a cosponsor. A committee bill's sponsor row
  names a committee code ('HRULES'): it is stored as a primary sponsor under the committee's
  name ('House Committee On Rules'), which the sponsor row's expanded `Committee` gives (a
  payload stored before K-359 has none: the batch's agenda items name it, else the code
  stands), and the committer classes it as a committee (decisions 0111, 0306). The measure's
  `AtTheRequestOf` ('(at the request of Senate Interim Committee on ...)', the only name a
  presession-filed bill carries) is stored as `requester` rows after the sponsors (K-359,
  decision 0430).
* Floor votes are the MeasureVotes rows of a history action. The action's VoteText ('Ayes, 50;
  Nays, 3--Gamba, ...; Excused, 5--...') gives the reported counts, and often arrives an hour
  before the member rows: the vote is stored from the text first, and its casts follow.
  "Excused for Business of the House" counts as excused.
* Committee votes are the CommitteeVotes rows of an agenda item. Joint Ways and Means lists each
  vote twice under two report ids with the same members and votes; a repeated (member, vote)
  pair is kept once (the Open States scraper does the same). A joint committee's vote is
  credited to the chamber that held the bill on the meeting day.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from kestrel_ingest.pipeline.normalize import clean
from kestrel_ingest.snapshot import (
    ActionClass,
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

SOURCE = "or-olis"
OR = "ocd-jurisdiction/country:us/state:or/government"
TZ = "America/Los_Angeles"
_ZONE = ZoneInfo(TZ)

CHAMBERS = {"H": "or-lower", "S": "or-upper"}
# The measure prefix after its chamber letter: HB is a House bill, SJR a Senate joint resolution.
CLASSIFICATION = {
    "B": "bill",
    "M": "memorial",
    "R": "resolution",
    "JM": "joint memorial",
    "JR": "joint resolution",
    "CR": "concurrent resolution",
}
# '2026R1', '2025S1'. The interim ('2025I1') has no bills.
SESSION_KEY = re.compile(r"^\d{4}[RS]\d$")

# Floor and committee vote values to cast positions (rule 9: Aye and Nay).
POSITIONS = {
    "Aye": "aye",
    "Nay": "nay",
    "Excused": "excused",
    "Excused for Business": "excused",
    "Absent": "absent",
}
# VoteText labels to the same positions.
_COUNT_LABELS = {
    "ayes": "aye",
    "nays": "nay",
    "excused": "excused",
    "excused for business of the house": "excused",
    "excused for business of the senate": "excused",
    "absent": "absent",
}
_COUNT = re.compile(r"(?:^|;)\s*([A-Za-z ]+?),\s*(\d+)")
_TITLES = re.compile(
    r"^(?:Rep(?:resentative)?|Sen(?:ator)?)\.?\s+(?:(?:President|Speaker)(?:\s+Pro\s+Tem(?:pore)?)?\s+)?"
)
_SPEAKER = re.compile(r"^Speaker\s+")

# (pattern, classes), tried in order on the action text; every match adds its classes.
_CLASSIFIERS: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...]], ...] = tuple(
    (re.compile(p, re.IGNORECASE), c)  # type: ignore[misc]
    for p, c in (
        (r"^Presession (?:Released to the Public|filed)", ("filing",)),
        (r"^(?:Introduction and first reading|First reading)\b", ("introduction", "reading-1")),
        (r"^Second reading\b", ("reading-2",)),
        (r"\bReferred to (?!(?:the )?(?:President|Speaker)'s desk)", ("referral-committee",)),
        (r"^Assigned to Subcommittee\b", ("referral-committee",)),
        (r"^Recommendation: (?:Do pass|Be adopted|Do adopt)\b", ("committee-passage-favorable",)),
        (r"^Recommendation: Do not pass\b", ("committee-passage-unfavorable",)),
        (r"^Recommendation: Without recommendation\b", ("committee-passage",)),
        (r"\bThird reading\b", ("reading-3",)),
        (r"\bThird reading\b.*\bPassed\b", ("passage",)),
        (r"^Passed\.", ("passage",)),
        (r"\bRead (?:third|final) time\b.*\b(?:Passed|Adopted)\b", ("passage",)),
        (r"^(?:Final reading|Read)\b.*\bAdopted\b", ("passage",)),
        (r"\bconcurred in (?:House|Senate) amendments\b", ("concurrence",)),
        (r"^Governor signed\b", ("executive-signature",)),
        (r"^Governor vetoed\b|^Vetoed by (?:the )?Governor\b", ("executive-veto",)),
        (r"\bline[- ]item vet", ("executive-veto-line-item",)),
        (r"\bwithout (?:the )?Governor's signature\b", ("became-law",)),
        # Sine die: 'In committee upon adjournment.', 'At Desk upon adjournment.'
        (r"\bupon adjournment\.?$", ("failure",)),
    )
)


class NotABill(ValueError):
    """A measure the adapter does not store (an unknown prefix): counted as skipped."""


def classify(text: str) -> tuple[ActionClass, ...]:
    out: list[ActionClass] = []
    for pattern, classes in _CLASSIFIERS:
        if pattern.search(text):
            out.extend(c for c in classes if c not in out)
    return tuple(out)


def local(value: str) -> datetime:
    """A source datetime ('2026-03-06T14:54:01', Pacific, no offset; sometimes with fractions)."""
    return datetime.fromisoformat(value).replace(tzinfo=_ZONE)


def local_day(value: str) -> date:
    return datetime.fromisoformat(value).date()


def member_name(code: str) -> tuple[str, str | None]:
    """'Sen President Wagner' -> ('Wagner', 'or-upper'); 'Rep Levy B' -> ('Levy B', 'or-lower');
    'Speaker Fahey' -> ('Fahey', 'or-lower')."""
    text = clean(code)
    chamber = None
    if text.startswith("Rep"):
        chamber = "or-lower"
    elif text.startswith("Sen"):
        chamber = "or-upper"
    if _SPEAKER.match(text):
        return _SPEAKER.sub("", text), "or-lower"
    return _TITLES.sub("", text), chamber


def reported_counts(vote_text: str | None) -> dict[str, int]:
    """'Ayes, 50; Nays, 3--Gamba, Grayber, Walters; Excused, 5--...' -> {'aye': 50, 'nay': 3,
    'excused': 5}. The names after '--' are dropped; an unknown label leaves the counts empty,
    so the casts give them."""
    if not vote_text:
        return {}
    text = re.sub(r"--[^;]*", "", clean(vote_text)).rstrip(".")
    counts: Counter[str] = Counter()
    for label, n in _COUNT.findall(text):
        position = _COUNT_LABELS.get(clean(label).lower())
        if position is None:
            return {}
        counts[position] += int(n)
    return dict(counts)


def _motion(text: str, classes: Sequence[str]) -> tuple[str, int | None, str]:
    """motion_kind, direction, threshold of a floor vote. Oregon's constitution needs a majority
    of the members elected to pass a bill (Article IV, section 25)."""
    lower = text.lower()
    if "veto" in lower and "override" in lower:
        return "override", 1, "two_thirds_elected"
    if "concurred" in lower or "repassed" in lower:
        return "concurrence", 1, "majority_elected"
    if "reconsider" in lower:
        return "reconsider", None, "majority_voting"
    if lower.startswith("motion") or "motion to" in lower:
        return "procedural", None, "majority_voting"
    if "passage" in classes or "reading-3" in classes or re.search(r"\b(passed|failed)\b", lower):
        return "passage", 1, "majority_elected"
    return "other", None, "other"


def _result(text: str, counts: dict[str, int]) -> str | None:
    if re.search(r"\bfailed\b", text, re.IGNORECASE):
        return "fail"
    if re.search(r"\b(passed|adopted|carried|repassed|concurred)\b", text, re.IGNORECASE):
        return "pass"
    if not counts:
        return None
    return "pass" if counts.get("aye", 0) > counts.get("nay", 0) else "fail"


def _casts(rows: Iterable[dict[str, Any]], field: str) -> tuple[CastSnap, ...]:
    seen: set[tuple[str, str]] = set()
    casts = []
    for row in rows:
        key = (row["VoteName"], row[field])
        if key in seen:
            continue
        seen.add(key)
        position = POSITIONS.get(row[field])
        if position is None:
            raise ValueError(f"unknown vote value {row[field]!r}")
        name, _ = member_name(row["VoteName"])
        casts.append(CastSnap(name_raw=name, position=position))  # type: ignore[arg-type]
    return tuple(casts)


def _tally(casts: Iterable[CastSnap]) -> dict[str, int]:
    return dict(Counter(c.position for c in casts))


def _url_fix(url: str) -> str:
    """A document URL with its unsafe characters quoted ('Enrolled Version' -> '%20')."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, quote(p.path, safe="/%+$!*'(),"), p.query, p.fragment))


def _committee(c: dict[str, Any]) -> CommitteeSnap:
    house = c.get("HouseOfAction")
    name = clean(c.get("CommitteeName") or c["CommitteeCode"])
    lower = name.lower()
    kind = "fiscal" if "ways and means" in lower else "rules" if lower == "rules" else "policy"
    parent = c.get("ParentCommitteeCode")
    joint = house not in CHAMBERS
    return CommitteeSnap(
        source_key=f"{SOURCE}:{c['CommitteeCode']}",
        name=name,
        chamber_id=CHAMBERS.get(house or ""),
        kind=kind,  # type: ignore[arg-type]
        classification="subcommittee" if parent else "joint" if joint else "committee",
        parent_source_key=f"{SOURCE}:{parent}" if parent else None,
    )


_ITEM_KINDS = (
    ("public hearing", "public_hearing"),
    ("work session", "work_session"),
)
_MEETING_STATUS = {"Scheduled": "scheduled", "Cancelled": "cancelled", "Canceled": "cancelled"}


def _chamber_on(actions: Sequence[ActionSnap], day: date, origin: str) -> str:
    """The chamber of the bill's last action on or before `day`: where a joint committee's
    vote happened."""
    chamber = origin
    for a in actions:
        if a.acted_on > day:
            break
        chamber = a.chamber_id or chamber
    return chamber


_CHAMBER_WORDS = {"H": "House", "S": "Senate", "J": "Joint"}
# '(at the request of X)': one requester, or several joined by 'for' or 'and' where the next
# one is a member ('... on Revenue for Representative Nancy Nathanson'). A committee's own 'and'
# or 'for' ('Ways and Means') is not followed by a member's title, so it does not split.
_AT_THE_REQUEST = re.compile(r"^\(?\s*at the request of\s+(.*?)\s*\)?\s*$", re.I | re.S)
_MEMBER_TITLE = r"(?:Representatives?|Senators?|Rep\.|Sen\.)"
_REQUEST_SPLIT = re.compile(rf"\s+(?:for|and)\s+(?={_MEMBER_TITLE}\s)", re.I)
_REQUEST_MEMBER = re.compile(rf"^({_MEMBER_TITLE})\s+(.+)$", re.I)


def requesters(text: str | None) -> list[tuple[str, str | None]]:
    """The names an `AtTheRequestOf` line gives, each with the chamber a member's title names
    ('Representative Nathan Sosa' -> ('Nathan Sosa', 'or-lower')); a body has no chamber."""
    m = _AT_THE_REQUEST.match(clean(text or ""))
    if m is None or not m[1]:
        return []
    out: list[tuple[str, str | None]] = []
    for part in _REQUEST_SPLIT.split(m[1]):
        name = part.strip(" ,.")
        member = _REQUEST_MEMBER.match(name)
        if member:
            chamber = "or-lower" if member[1].lower().startswith("rep") else "or-upper"
            out.append((member[2].strip(), chamber))
        elif name:
            out.append((name, None))
    return out


def committee_sponsor_name(code: str, names: dict[str, str]) -> str:
    """'HRULES' -> 'House Committee On Rules', as OLIS prints a committee sponsor, from the
    committee names the batch knows; the code itself when the batch does not name it."""
    word = _CHAMBER_WORDS.get(code[:1], "")
    name = names.get(code)
    if name:
        return f"{word} Committee On {name}".strip()
    return f"{word} Committee {code}".strip()


def measure_sponsors(
    measure: dict[str, Any], committee_names: dict[str, str] | None = None
) -> tuple[SponsorSnap, ...]:
    """The measure's sponsors in print order, then its requesters (module docstring)."""
    names = committee_names or {}
    out: list[SponsorSnap] = []
    for s in sorted(
        measure.get("MeasureSponsors") or [],
        key=lambda s: (float(s.get("PrintOrder") or 0), str(s["MeasureSponsorId"])),
    ):
        code = s.get("LegislatoreCode")  # sic: the API's own spelling
        committee = s.get("CommitteeCode")
        if s.get("SponsorType") == "Member" and code:
            name, chamber = member_name(code)
            kind = "primary" if s.get("SponsorLevel") == "Chief" else "cosponsor"
        elif s.get("SponsorType") == "Committee" and committee:
            own = s.get("Committee") or {}  # the expanded committee (endpoints.MEASURE_EXPAND)
            known = (
                {committee: clean(str(own["CommitteeName"]))} if own.get("CommitteeName") else {}
            )
            name = committee_sponsor_name(clean(committee), {**names, **known})
            chamber, kind = CHAMBERS.get(committee[:1]), "primary"
        else:
            continue  # 'Presession' names nobody
        out.append(
            SponsorSnap(name_raw=name, kind=kind, ordinal=len(out) + 1, chamber_id=chamber)  # type: ignore[arg-type]
        )
    for name, chamber in requesters(measure.get("AtTheRequestOf")):
        out.append(
            SponsorSnap(name_raw=name, kind="requester", ordinal=len(out) + 1, chamber_id=chamber)
        )
    return tuple(out)


def committee_names(items: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Committee code -> name, from agenda items' expanded committees."""
    out: dict[str, str] = {}
    for item in items:
        c = (item.get("CommitteeMeeting") or {}).get("Committee") or {}
        if c.get("CommitteeCode") and c.get("CommitteeName"):
            out[str(c["CommitteeCode"])] = clean(str(c["CommitteeName"]))
    return out


def parse_measure(
    measure: dict[str, Any],
    items: Sequence[dict[str, Any]],
    committees_by_code: dict[str, str] | None = None,
) -> BillSnapshot:
    """One measure and its agenda items. A meeting keeps the status the source gives it
    (scheduled or cancelled), so a snapshot never changes only because a day passed.
    `committees_by_code` names the committees the whole batch knows (a committee sponsor)."""
    session = measure["SessionKey"]
    prefix = measure["MeasurePrefix"]
    number = int(measure["MeasureNumber"])
    origin = CHAMBERS.get(prefix[:1])
    kind = CLASSIFICATION.get(prefix[1:])
    if origin is None or kind is None:
        raise NotABill(f"not a measure Kestrel stores: {session} {prefix} {number}")

    history = sorted(
        measure.get("MeasureHistoryActions") or [],
        key=lambda h: (h["ActionDate"], h["MeasureHistoryId"]),
    )
    actions: list[ActionSnap] = []
    votes: list[VoteSnap] = []
    for h in history:
        text = clean(h["ActionText"] or "")
        if not text:
            continue
        chamber = CHAMBERS.get(h.get("Chamber") or "")
        classes = classify(text)
        actor = "executive" if text.lower().startswith("governor") else "chamber"
        actions.append(
            ActionSnap(
                acted_on=local_day(h["ActionDate"]),
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=text,
                classification=classes,
            )
        )
        casts = _casts(h.get("MeasureVotes") or [], "Vote")
        counts = reported_counts(h.get("VoteText")) or _tally(casts)
        if (casts or counts) and chamber is not None:
            motion_kind, direction, threshold = _motion(text, classes)
            votes.append(
                VoteSnap(
                    source_key=f"{SOURCE}:{session}:floor:{h['MeasureHistoryId']}",
                    chamber_id=chamber,
                    voted_on=local_day(h["ActionDate"]),
                    voted_at=local(h["ActionDate"]),
                    motion=text,
                    motion_kind=motion_kind,  # type: ignore[arg-type]
                    direction=direction,  # type: ignore[arg-type]
                    threshold=threshold,  # type: ignore[arg-type]
                    record_kind="roll_call",
                    result=_result(text, counts),  # type: ignore[arg-type]
                    reported_counts=counts,
                    casts=casts,
                )
            )

    committees: dict[str, CommitteeSnap] = {}
    hearings: dict[str, HearingSnap] = {}
    for item in sorted(items, key=lambda i: (i["MeetingDate"], i["CommitteeAgendaItemId"])):
        meeting = item.get("CommitteeMeeting") or {}
        code = item.get("CommitteCode") or meeting.get("CommitteeCode")
        if not code:
            continue
        committee_row = meeting.get("Committee") or {"CommitteeCode": code}
        committee = _committee(committee_row)
        committees[committee.source_key] = committee
        if committee.parent_source_key and committee.parent_source_key not in committees:
            parent_code = committee.parent_source_key.split(":", 1)[1]
            committees[committee.parent_source_key] = _committee(
                {"CommitteeCode": parent_code, "HouseOfAction": committee_row.get("HouseOfAction")}
            )
        starts = local(item["MeetingDate"])
        key = f"{SOURCE}:{session}:{code}:{starts:%Y-%m-%dT%H:%M}"
        meeting_type = clean(item.get("MeetingType") or "").lower()
        status = _MEETING_STATUS.get(meeting.get("MeetingStatus") or "", "scheduled")
        outcome = clean(item.get("Action") or "") or None
        hearing_items = tuple(
            HearingItemSnap(item_kind=k, description=outcome)  # type: ignore[arg-type]
            for label, k in _ITEM_KINDS
            if label in meeting_type
        ) or (HearingItemSnap(item_kind="other", description=clean(item.get("MeetingType") or "")),)
        prior = hearings.get(key)
        hearings[key] = HearingSnap(
            source_key=key,
            chamber_id=committee.chamber_id,
            committee_source_key=committee.source_key,
            committee_name=committee.name,
            kind="committee" if committee.chamber_id else "joint_committee",
            starts_at=starts,
            location=clean(meeting.get("Location") or "") or None,
            status=status,  # type: ignore[arg-type]
            agenda_url=meeting.get("AgendaUrl") or None,
            items=(prior.items if prior else ()) + hearing_items,
        )
        casts = _casts(item.get("CommitteeVotes") or [], "Meaning")
        if not casts:
            continue
        if len({c.name_raw for c in casts}) != len(casts):
            raise ValueError(f"{key}: a member has two different committee votes")
        motion = clean(item.get("Action") or item.get("Comments") or "Committee vote")
        counts = _tally(casts)
        votes.append(
            VoteSnap(
                source_key=f"{SOURCE}:{session}:committee:{item['CommitteeAgendaItemId']}",
                chamber_id=committee.chamber_id or _chamber_on(actions, starts.date(), origin),
                committee_source_key=committee.source_key,
                voted_on=starts.date(),
                voted_at=starts,
                motion=motion,
                motion_kind="committee",
                direction=1,
                threshold="majority_committee",
                record_kind="roll_call",
                result="pass" if counts.get("aye", 0) > counts.get("nay", 0) else "fail",
                reported_counts=counts,
                casts=casts,
            )
        )

    names = {**committee_names(items), **(committees_by_code or {})}
    sponsors = measure_sponsors(measure, names)

    versions = tuple(
        VersionSnap(
            source_version_key=clean(d["VersionDescription"]),
            version_label=clean(d["VersionDescription"]),
            version_date=local_day(d["CreatedDate"]) if d.get("CreatedDate") else None,
            url=_url_fix(d["DocumentUrl"]),
            media_type="application/pdf",
        )
        for d in measure.get("MeasureDocuments") or []
        if d.get("DocumentUrl")
    )

    chapter = clean(measure.get("ChapterNumber") or "")
    effective = measure.get("EffectiveDate")
    title = clean(measure.get("RelatingTo") or measure.get("CatchLine") or f"{prefix} {number}")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{prefix} {number}",
        jurisdiction_id=OR,
        session_identifier=session,
        bill_type=prefix,
        base_number=number,
        identifier=f"{prefix} {number}",
        origin_chamber_id=origin,
        title=title,
        description=clean(measure.get("CatchLine") or "") or None,
        classification=(kind,),
        introduced_on=actions[0].acted_on if actions else None,
        effective_on=local_day(effective) if effective else None,
        session_law_cite=f"Oregon Laws {session[:4]}, chapter {chapter}" if chapter else None,
        actions=tuple(actions),
        versions=versions,
        sponsors=sponsors,
        votes=tuple(votes),
        hearings=tuple(hearings.values()),
        committees=tuple(committees.values()),
        simple_resolution=prefix[1:] == "R",
    )


def parse_batch(measures: bytes, agenda: bytes) -> tuple[list[BillSnapshot], list[str]]:
    """Every measure of one batch, and the keys of measures it does not store."""
    rows = json.loads(measures)["value"]
    items: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    every = json.loads(agenda)["value"]
    names = committee_names(every)
    for item in every:
        if item.get("MeasurePrefix") and item.get("MeasureNumber") is not None:
            key = (item["SessionKey"], item["MeasurePrefix"], int(item["MeasureNumber"]))
            items.setdefault(key, []).append(item)
    snaps: list[BillSnapshot] = []
    skipped: list[str] = []
    for m in rows:
        key = (m["SessionKey"], m["MeasurePrefix"], int(m["MeasureNumber"]))
        try:
            snaps.append(parse_measure(m, items.get(key, []), names))
        except NotABill:
            skipped.append(f"{key[0]}/{key[1]} {key[2]}")
    return snaps, skipped
