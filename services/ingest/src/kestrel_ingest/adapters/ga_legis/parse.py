"""Georgia API payloads to snapshots (K-115, decision 0309).

Three answers of the General Assembly's own API (`api.py`) are read here:

* a **search page** (`Legislation/Search`), 250 measures of a session with their current
  status. Each row gives the change marker the live runner keeps (`marker`);
* a **bill detail** (`Legislation/detail/<id>`): title, sponsors, versions, committees and the
  whole status history, newest first. It becomes one `BillSnapshot`;
* a **vote list** (`Vote/list/<chamber>/<session>`) and a **vote detail** (`Vote/detail/<id>`):
  one roll call, every member's vote, and the measures it was on. It becomes one `VoteSnap` for
  each measure.

Identity (rule 6, `identity.py`): Georgia numbers each type per two-year session, so the key is
the session, the type (HB, HR, SB, SR: the chamber and `documentType`), and the number. The
session comes from the API's `library` ('20252026' is Open States' '2025_26', '2026EX' its
'2026_ss'). The site's `suffix` is always empty in the 2025-2026 session and is not part of the
key.

Dates (rule 7): the API prints Georgia local times with no zone ('2026-04-03T00:53:00'). An
action's date is the date as printed; a roll call's time is read in America/New_York.

Votes (rule 9): `memberVoted` is the site's own code (0 Yea, 1 Nay, 2 Excused, 3 Not Voting, from
its public JavaScript; every recorded roll call's codes add up to its printed totals). Yea is
stored as aye.

The API is undocumented. A payload without a field the parser reads raises `ShapeChanged`, and
nothing is written from it (decision 0149, section 1).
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

from kestrel_ingest.adapters.ga_legis.api import SOURCE, TZ, ShapeChanged
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

GA = "ocd-jurisdiction/country:us/state:ga/government"
VOTES_SOURCE = "ga-legis-votes"  # the roll calls' raw source and vote key prefix (decision 0309)
LOWER, UPPER = "ga-lower", "ga-upper"
CHAMBER = {1: LOWER, 2: UPPER}  # the site's ChamberType
PREFIX = {"House": LOWER, "Senate": UPPER}
TYPE = {(1, 1): "HB", (1, 2): "SB", (2, 1): "HR", (2, 2): "SR"}  # (documentType, chamber)
# The site's own document URL form, as Open States stores it, so the fast adapter takes over the
# version rows Open States wrote first (decision 0230).
DOCUMENT = "http://www.legis.ga.gov/Legislation/{library}/{id}.pdf"
VOTED: dict[int, CastPosition] = {0: "aye", 1: "nay", 2: "excused", 3: "not_voting"}


def _need(value: Mapping[str, Any], key: str, where: str) -> Any:
    if not isinstance(value, Mapping) or key not in value:
        raise ShapeChanged(f"{where}: no {key!r}")
    return value[key]


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _local(value: Any, where: str) -> datetime:
    """A local time as the API prints it ('2025-01-15T10:15:29'), with no zone."""
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as e:
        raise ShapeChanged(f"{where}: {value!r} is not a time") from e


# --- sessions ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class GaSession:
    id: int  # the API's session id: 1033
    library: str  # '20252026', '2026EX'
    name: str  # '2025-2026 Regular Session'
    current: bool

    @property
    def identifier(self) -> str | None:
        return session_identifier(self.library)

    @property
    def kind(self) -> str:
        return "special" if self.library.endswith("EX") else "biennium"


_BIENNIUM = re.compile(r"^(\d{4})(\d{4})$")
_SPECIAL = re.compile(r"^(\d{4})EX$")


def session_identifier(library: str) -> str | None:
    """The core.sessions identifier Open States gives a session: '20252026' -> '2025_26',
    '2026EX' -> '2026_ss'. None for a library of another form (a second special session)."""
    if m := _BIENNIUM.match(library):
        return f"{m[1]}_{m[2][2:]}"
    if m := _SPECIAL.match(library):
        return f"{m[1]}_ss"
    return None


def parse_sessions(body: bytes) -> list[GaSession]:
    rows = json.loads(body)
    if not isinstance(rows, list):
        raise ShapeChanged("sessions: not a list")
    return [
        GaSession(
            int(_need(r, "id", "sessions")),
            str(_need(r, "library", "sessions")),
            _text(_need(r, "description", "sessions")),
            bool(_need(r, "isCurrent", "sessions")),
        )
        for r in rows
    ]


# --- search pages ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    legislation_id: int
    marker: str  # a digest of what the row shows; a new one means the bill changed
    status_on: date | None


_MARKED = ("status", "statusDate", "caption", "actVetoNumber", "number", "suffix")


def parse_search(body: bytes) -> list[Row]:
    """One search page's rows. An empty body is the site's 204: past the last page."""
    if not body.strip():
        return []
    page = json.loads(body)
    rows = _need(page, "results", "search")
    if not isinstance(rows, list):
        raise ShapeChanged("search: results is not a list")
    return [_row(r) for r in rows]


def _row(r: Mapping[str, Any]) -> Row:
    lid = int(_need(r, "legislationId", "search"))
    marked: dict[str, Any] = {k: _text(_need(r, k, "search")) for k in _MARKED}
    marked["sponsors"] = [
        (s.get("memberId"), _text(s.get("name")), s.get("sequence"))
        for s in _need(r, "sponsors", "search") or []
    ]
    for key in ("houseCommittee", "senateCommittee"):
        c = _need(r, key, "search")
        marked[key] = None if c is None else c.get("id")
    digest = hashlib.sha256(json.dumps(marked, sort_keys=True).encode()).hexdigest()[:16]
    when = str(r.get("statusDate") or "")
    try:
        status_on = datetime.strptime(when, "%m/%d/%Y").date() if when else None
    except ValueError as e:
        raise ShapeChanged(f"search: statusDate {when!r}") from e
    return Row(lid, digest, status_on)


# --- bills -------------------------------------------------------------------------------------


def classify(rest: str) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one status line, after its House or Senate prefix. The same
    classes Open States gives these lines, with three corrections (decision 0309): 'Engrossed'
    is not a passage, agreeing to the other chamber's version is a concurrence, and a vote to
    reconsider is a reconsideration."""
    low = rest.lower()
    out: list[ActionClass] = []
    if low == "hopper":
        out.append("introduction")
    elif low == "first readers":
        out.append("reading-1")
    elif low in ("second readers", "read second time"):
        out.append("reading-2")
    elif low in ("third readers", "third read"):
        out.append("reading-3")
    elif low in ("third reading lost", "lost"):
        out += ["failure", "reading-3"]
    elif low in ("read and adopted",) or low.startswith("passed/adopted"):
        out.append("passage")
    elif low == "read and referred":
        out.append("referral-committee")
    elif low.startswith("committee favorably reported"):
        out.append("committee-passage-favorable")
    elif low in ("withdrawn, recommitted", "withdrawn & recommitted"):
        out += ["referral-committee", "withdrawal"]
    elif low == "recommitted":
        out.append("referral-committee")
    elif low == "sent to governor":
        out.append("executive-receipt")
    elif low == "date signed by governor":
        out.append("executive-signature")
    elif low == "date vetoed by governor":
        out.append("executive-veto")
    elif re.match(r"^agreed (house|senate) amend or sub", low):
        out.append("concurrence")
    elif low.startswith("reconsidered"):
        out.append("reconsideration")
    return tuple(out)


_ACT = re.compile(r"^Act (\d+)$")
_VETO = re.compile(r"^Veto V\d+$")


@dataclass(frozen=True)
class Detail:
    snapshot: BillSnapshot
    library: str


def bill_type(document_type: Any, chamber: Any) -> str:
    try:
        return TYPE[(int(document_type), int(chamber))]
    except (KeyError, TypeError, ValueError) as e:
        raise ShapeChanged(f"detail: documentType {document_type!r}, chamber {chamber!r}") from e


def source_key(library: str, bill_type: str, number: int) -> str:
    return f"{library}/{bill_type} {number}"


def _actions(
    history: Sequence[Mapping[str, Any]], committees: Mapping[str, str]
) -> tuple[list[ActionSnap], date | None, str | None]:
    """The status history, oldest first; and the effective date and act number it gives. The
    API lists the newest first; lines at one time keep the site's order, reversed."""
    rows = []
    for n, h in enumerate(history):
        when = _local(_need(h, "date", "statusHistory"), "statusHistory")
        name = _text(_need(h, "name", "statusHistory"))
        if name:
            rows.append((when, -n, name))
    rows.sort()
    out: list[ActionSnap] = []
    effective: date | None = None
    act: str | None = None
    referred: set[str] = set()
    for when, _, name in rows:
        if name == "Effective Date":  # the day the act takes effect, often still ahead
            effective = when.date()
            continue
        head, _, rest = name.partition(" ")
        chamber = PREFIX.get(head)
        classes: tuple[ActionClass, ...]
        if chamber is not None:
            actor = "chamber"
            classes = classify(rest)
        elif m := _ACT.match(name):
            chamber, actor, classes = None, "executive", ("became-law",)
            act = m[1]
        elif _VETO.match(name):  # the veto's number; 'Date Vetoed by Governor' is the veto
            chamber, actor, classes = None, "executive", ()
        else:
            chamber, actor, classes = None, "other", ()
        ref = None
        if chamber is not None and chamber not in referred and "referral-committee" in classes:
            ref = committees.get(chamber)
            referred.add(chamber)
        elif chamber == LOWER and chamber not in referred and rest.lower() == "first readers":
            # The House refers a bill at its first reading; the line does not say so.
            ref = committees.get(chamber)
            referred.add(chamber)
        out.append(
            ActionSnap(
                acted_on=when.date(),
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=name,
                classification=classes,
                committee_ref=ref,
            )
        )
    return out, effective, act


def _sponsor_name(raw: str) -> str:
    """'Au, Michelle ' -> 'Michelle Au'."""
    family, _, given = _text(raw).partition(",")
    return f"{given.strip()} {family.strip()}".strip()


def _sponsors(rows: Sequence[Mapping[str, Any]]) -> list[SponsorSnap]:
    found = sorted(
        (int(_need(s, "sequence", "sponsors")), s) for s in rows if isinstance(s, Mapping)
    )
    out = []
    for i, (_, s) in enumerate(found, start=1):
        member = _need(s, "memberId", "sponsors")
        out.append(
            SponsorSnap(
                name_raw=_sponsor_name(_need(s, "name", "sponsors")),
                kind="primary" if i == 1 else "cosponsor",
                ordinal=i,
                source_member_id=str(member) if member else None,
                chamber_id=CHAMBER.get(int(s.get("chamber") or 0)),
            )
        )
    return out


def _versions(rows: Sequence[Mapping[str, Any]], library: str) -> list[VersionSnap]:
    found = sorted(
        (int(_need(v, "versionNumber", "versions")), int(_need(v, "id", "versions")), v)
        for v in rows
    )
    return [
        VersionSnap(
            source_version_key=str(vid),
            version_label=_text(_need(v, "name", "versions")),
            url=DOCUMENT.format(library=library, id=vid),
            media_type="application/pdf",
        )
        for _, vid, v in found
    ]


def parse_detail(body: bytes) -> Detail:
    d = json.loads(body)
    if not isinstance(d, Mapping):
        raise ShapeChanged("detail: not an object")
    session = _need(d, "session", "detail")
    library = str(_need(session, "library", "detail.session"))
    identifier = session_identifier(library)
    if identifier is None:
        raise ShapeChanged(f"detail: session library {library!r}")
    doc_type = int(_need(d, "documentType", "detail"))
    btype = bill_type(doc_type, _need(d, "chamber", "detail"))
    try:
        number = int(str(_need(d, "number", "detail")).strip())
    except ValueError as e:
        raise ShapeChanged(f"detail: number {d.get('number')!r}") from e
    title = _text(_need(d, "title", "detail"))
    if not title:
        raise ShapeChanged(f"detail: no title for {btype} {number}")
    committees: dict[str, str] = {}
    for c in _need(d, "committees", "detail") or []:
        chamber = CHAMBER.get(int(_need(c, "chamber", "committees") or 0))
        if chamber is not None:
            committees.setdefault(chamber, _text(_need(c, "name", "committees")))
    history = _need(d, "statusHistory", "detail") or []
    actions, effective, act = _actions(history, committees)
    origin = CHAMBER[int(d["chamber"])]
    other = UPPER if origin == LOWER else LOWER
    resolution = doc_type == 2
    introduced = next((a.acted_on for a in actions if "introduction" in a.classification), None)
    return Detail(
        BillSnapshot(
            source=SOURCE,
            source_key=source_key(library, btype, number),
            jurisdiction_id=GA,
            session_identifier=identifier,
            bill_type=btype,
            base_number=number,
            identifier=f"{btype} {number}",
            origin_chamber_id=origin,
            title=title,
            description=_text(_need(d, "firstReader", "detail")) or None,
            classification=("resolution",) if resolution else ("bill",),
            introduced_on=introduced or (actions[0].acted_on if actions else None),
            effective_on=effective,
            session_law_cite=f"Act {act}" if act else None,
            actions=tuple(actions),
            versions=tuple(_versions(_need(d, "versions", "detail") or [], library)),
            sponsors=tuple(_sponsors(_need(d, "sponsors", "detail") or [])),
            # A resolution the other chamber never acted on is one chamber's measure: its
            # adoption is final (decision 0309).
            simple_resolution=resolution and not any(a.chamber_id == other for a in actions),
        ),
        library,
    )


# --- roll calls --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListedVote:
    id: int
    caption: str
    voted_at: datetime  # Georgia time
    counts: dict[str, int]


def parse_vote_list(body: bytes) -> list[ListedVote]:
    rows = json.loads(body)
    if not isinstance(rows, list):
        raise ShapeChanged("vote list: not a list")
    tz = ZoneInfo(TZ)
    out = []
    for r in rows:
        out.append(
            ListedVote(
                id=int(_need(r, "id", "vote list")),
                caption=_text(_need(r, "caption", "vote list")),
                voted_at=_local(_need(r, "date", "vote list"), "vote list").replace(tzinfo=tz),
                counts={
                    "aye": int(_need(r, "yea", "vote list")),
                    "nay": int(_need(r, "nay", "vote list")),
                    "not_voting": int(_need(r, "notVoting", "vote list")),
                    "excused": int(_need(r, "excused", "vote list")),
                },
            )
        )
    return out


@dataclass(frozen=True)
class Measure:
    library: str
    bill_type: str
    number: int


@dataclass(frozen=True)
class RollCall:
    measures: list[Measure]
    casts: list[tuple[str, CastPosition, str | None]]  # printed name, position, member id


# A special session's roll call prints its measure with the session's suffix ('SR 1EX' in
# library '2026EX'). The suffix names the session, not the bill: the bill is SR 1 of 2026_ss
# (rule 6, K-296). It is read only on a special session's own library.
_MEASURE = re.compile(r"^(HB|HR|SB|SR)\s*0*(\d+)(EX)?$")


def parse_vote_detail(body: bytes) -> RollCall:
    d = json.loads(body)
    if not isinstance(d, Mapping):
        raise ShapeChanged("vote: not an object")
    measures = []
    for item in _need(d, "legislation", "vote") or []:
        m = _MEASURE.match(_text(_need(item, "description", "vote.legislation")))
        library = str(_need(item, "library", "vote.legislation"))
        if m is None or (m[3] is not None and _SPECIAL.match(library) is None):
            raise ShapeChanged(f"vote: measure {item.get('description')!r}")
        measures.append(Measure(library, m[1], int(m[2])))
    casts: list[tuple[str, CastPosition, str | None]] = []
    for v in _need(d, "votes", "vote") or []:
        member = _need(v, "member", "vote.votes")
        code = _need(v, "memberVoted", "vote.votes")
        if code not in VOTED:
            raise ShapeChanged(f"vote: memberVoted {code!r}")
        mid = member.get("id")
        casts.append(
            (_text(_need(member, "name", "vote.member")), VOTED[code], str(mid) if mid else None)
        )
    return RollCall(measures, casts)


def vote_key(library: str, vote_id: int, measure: Measure) -> str:
    """One roll call on one measure: a local calendar is one roll call on many bills."""
    return f"{VOTES_SOURCE}:{library}:{vote_id}:{measure.bill_type}{measure.number}"


def motion_kind(caption: str) -> str:
    low = caption.lower()
    if re.match(r"^(agree|disagree|recede|insist)\b", low) or "conference committee" in low:
        return "concurrence"
    if re.search(r"\bccr\b", low):
        return "concurrence"
    if "override" in low:
        return "override"
    if re.search(r"\brecon(sider|sideration)?\b", low):
        return "reconsider"
    if re.match(r"^adoption of (the )?amend", low):
        return "amendment"
    if re.match(r"^(passage|adopt|adoption)\b", low) or re.search(
        r"\b(local|consent) (consent )?calendar\b", low
    ):
        return "passage"
    if re.match(r"^(motion|table|immediately transmit|shall the ruling|dispense|remove from)", low):
        return "procedural"
    return "other"


_ORDINAL = re.compile(r"^(\d+)(ST|ND|RD|TH)$", re.IGNORECASE)


def cast_name(printed: str) -> tuple[str, str | None]:
    """'ADESANYA, 43RD' -> ('ADESANYA', '43'): the family name and the district."""
    head, _, tail = printed.rpartition(",")
    m = _ORDINAL.match(tail.strip())
    if not head or m is None:
        return printed, None
    return head.strip(), m[1]


def vote_snap(
    listed: ListedVote,
    chamber_id: str,
    library: str,
    measure: Measure,
    casts: Sequence[tuple[str, CastPosition, str | None, str | None]],
) -> VoteSnap:
    """One roll call on one measure. `casts` are (printed name, position, member id, core
    person id or None)."""
    kind = motion_kind(listed.caption)
    return VoteSnap(
        source_key=vote_key(library, listed.id, measure),
        chamber_id=chamber_id,
        voted_on=listed.voted_at.date(),
        voted_at=listed.voted_at,
        motion=listed.caption[:500] or "Roll call",
        motion_kind=kind,  # type: ignore[arg-type]
        direction=1 if kind in ("passage", "concurrence") else None,
        # The list does not say what a vote needed, or whether it carried.
        threshold="other",
        record_kind="roll_call",
        reported_counts=dict(listed.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, source_member_id=member, person_id=person)
            for name, pos, member, person in casts
        ),
    )
