"""Massachusetts bills and their actions from the General Court's keyless API (K-121, decision
0237). The roll call reader in `parse.py` and `live.py` is separate and unchanged.

Sources, all on malegislature.gov with no key:

* `/api/GeneralCourts/<court>/Documents`: every bill and docket of the court in one list (about
  12,000 entries and 12.6 MB): number, docket number, title and sponsors, with no change date.
* `/api/GeneralCourts/<court>/Documents/<key>`: one document. It carries the same fields as the
  list entry (and its text, which Kestrel does not read here).
* `/api/GeneralCourts/<court>/Documents/<key>/DocumentHistoryActions`: the bill history, each
  line with a local time, a branch (House, Senate, Joint, Executive) and the action text.
* `/ClerksOffice/House/Calendar` and `/ClerksOffice/Senate/Calendar`: the clerks' calendars for
  the next sitting (HTML), naming each bill as `[H. 2465]` or `(House, No. 2465)`.
* `/api/Hearings` and `/api/Hearings/<id>`: every hearing's id, then one hearing's date and
  agenda.
* `/api/GeneralCourts/<court>/Sessions`: the House and Senate sittings, with their dates.

A snapshot is built from the document fields and the history only, so a snapshot built from the
list entry (the backfill) and one built from the document page (a live read) are the same, and
the same history gives the same content hash (rule 4).

Action text matches what the bill page's history table shows, which is what the Open States
scraper stores: the API's text with its markup removed, its entities decoded and its spaces
collapsed. The rule 8 hash therefore matches the Open States copy, and the primary takes over
those rows without a second alert (decision 0014). Dates are the legislature's own local dates
(rule 7).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ma_malegislature.parse import BASE, TZ
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.pipeline.normalize import action_hash, clean
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "ma-malegislature-bills"  # ingest.runs.adapter, ingest.raw_objects.source, bill source
MA = jurisdiction_id(BY_ABBR["ma"])
API = f"{BASE}/api"
HEARINGS_URL = f"{API}/Hearings"
CHAMBERS = ("House", "Senate")
CALENDAR_URL = {c: f"{BASE}/ClerksOffice/{c}/Calendar" for c in CHAMBERS}
# Bill types Kestrel stores: numbered House and Senate bills, and dockets not yet numbered.
ORIGIN = {"H": "ma-lower", "HD": "ma-lower", "S": "ma-upper", "SD": "ma-upper"}
_KEY = re.compile(r"^(HD|SD|H|S)(\d{1,5})$")
# Branch -> (chamber, actor). Joint is the joint committees and the two branches together; Open
# States files it under the legislature, which Kestrel stores as ma-joint.
Actor = Literal["chamber", "committee", "executive", "other"]
BRANCH: dict[str, tuple[str | None, Actor]] = {
    "House": ("ma-lower", "chamber"),
    "Senate": ("ma-upper", "chamber"),
    "Joint": ("ma-joint", "other"),
    "Executive": (None, "executive"),
}


def documents_url(court: int) -> str:
    return f"{API}/GeneralCourts/{court}/Documents"


def document_url(court: int, key: str) -> str:
    return f"{API}/GeneralCourts/{court}/Documents/{key}"


def history_url(court: int, key: str) -> str:
    return f"{API}/GeneralCourts/{court}/Documents/{key}/DocumentHistoryActions"


def hearing_url(event_id: int) -> str:
    return f"{API}/Hearings/{event_id}"


def sessions_url(court: int) -> str:
    return f"{API}/GeneralCourts/{court}/Sessions"


def pdf_url(court: int, key: str) -> str:
    """The bill text the bill page offers as 'Download PDF', the URL Open States stores too."""
    return f"{BASE}/Bills/{court}/{key}.pdf"


def split_key(key: str) -> tuple[str, int] | None:
    """('H', 4038) for 'H4038'; None for a type Kestrel does not store."""
    m = _KEY.match(key.strip().upper())
    return (m[1], int(m[2])) if m else None


class ShapeChanged(ValueError):
    """The API answered in a shape this parser does not know (decision 0149, section 1.9)."""


def _json(body: bytes, kind: type) -> Any:
    try:
        value = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    if not isinstance(value, kind):
        raise ShapeChanged(f"expected a {kind.__name__}, got {type(value).__name__}")
    return value


# --- documents ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    """The fields a snapshot reads, from a list entry or a document page."""

    key: str  # 'H4038', or the docket 'HD903' when the document has no number yet
    title: str
    sponsors: tuple[SponsorSnap, ...]

    @property
    def bill_type(self) -> str:
        parts = split_key(self.key)
        assert parts is not None
        return parts[0]

    @property
    def number(self) -> int:
        parts = split_key(self.key)
        assert parts is not None
        return parts[1]


def _day(value: Any) -> date | None:
    return date.fromisoformat(value[:10]) if isinstance(value, str) and len(value) >= 10 else None


def _sponsors(entry: dict[str, Any]) -> tuple[SponsorSnap, ...]:
    """The primary sponsor, then the cosponsors and the joint sponsor by the day each signed on
    and then by name: the list and the document page give the cosponsors in different orders,
    so the source's order means nothing. The list repeats the primary sponsor among the
    cosponsors; that copy is dropped. Each legislator carries the member code (decision 0102);
    the committer matches the person."""
    found: list[tuple[str, str, str | None, date | None]] = []  # kind, name, code, signed on
    seen: set[str] = set()

    def add(raw: Any, kind: str) -> None:
        if not isinstance(raw, dict) or not clean(str(raw.get("Name") or "")):
            return
        name = clean(str(raw["Name"]))
        code = str(raw["Id"]) if raw.get("Type") == 1 and raw.get("Id") else None
        mark = (code or name).upper()
        if mark not in seen:
            seen.add(mark)
            found.append((kind, name, code, _day(raw.get("ResponseDate"))))

    add(entry.get("PrimarySponsor"), "primary")
    for c in entry.get("Cosponsors") or []:
        add(c, "cosponsor")
    add(entry.get("JointSponsor"), "cosponsor")
    primary = [f for f in found if f[0] == "primary"]
    others = sorted((f for f in found if f[0] != "primary"), key=lambda f: (f[3] or date.max, f[1]))
    return tuple(
        SponsorSnap(
            name_raw=name,
            kind="primary" if kind == "primary" else "cosponsor",
            ordinal=i,
            source_member_id=code,
            added_on=on,
        )
        for i, (kind, name, code, on) in enumerate([*primary, *others], start=1)
    )


def document_key(entry: dict[str, Any]) -> str | None:
    key = entry.get("BillNumber") or entry.get("DocketNumber")
    return str(key).strip().upper() if key else None


def document_of(entry: dict[str, Any]) -> Document | None:
    """A list entry or a document page as a Document; None for one Kestrel does not store: a
    type outside H, S, HD and SD, or a docket the clerk lists only in the docket book (it has
    no document page and no history)."""
    key = document_key(entry)
    if key is None or split_key(key) is None:
        return None
    if entry.get("IsDocketBookOnly") is True and not entry.get("BillNumber"):
        return None
    return Document(key, clean(str(entry.get("Title") or "")), _sponsors(entry))


def parse_documents(body: bytes) -> dict[str, dict[str, Any]]:
    """The Documents list by key. A key that appears twice keeps its first entry."""
    out: dict[str, dict[str, Any]] = {}
    for entry in _json(body, list):
        if not isinstance(entry, dict) or "Title" not in entry:
            raise ShapeChanged("a Documents entry has no Title")
        key = document_key(entry)
        if key is not None and document_of(entry) is not None:
            out.setdefault(key, entry)
    return out


def parse_document(body: bytes) -> dict[str, Any]:
    entry: dict[str, Any] = _json(body, dict)
    if "Title" not in entry or not ("BillNumber" in entry or "DocketNumber" in entry):
        raise ShapeChanged("the document has no Title or number")
    return entry


def entry_digest(entry: dict[str, Any]) -> str:
    """What the daily list compares: the fields a snapshot reads."""
    doc = document_of(entry)
    text = (
        ""
        if doc is None
        else json.dumps([doc.title, [s.model_dump(mode="json") for s in doc.sponsors]])
    )
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# --- history -----------------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]*>")


def action_text(raw: str) -> str:
    """The API's action text as the bill page shows it: no markup, entities decoded, spaces
    collapsed. 'in A-1 and Virtual<br> <span ...>Hearing updated</span>' -> 'in A-1 and Virtual
    Hearing updated'."""
    return clean(html.unescape(_TAG.sub("", raw)))


# Kestrel's own reading of the General Court's action phrases (Open Civic Data classes). The
# stage machine (pipeline.stage) reads them with the action's chamber.
_PHRASES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^signed by the governor", ("executive-signature",)),
    (
        r"\bline items? (?:vetoed|veto)|\bvetoed .*\bline items?|^governor .*line item",
        ("executive-veto-line-item",),
    ),
    (r"^vetoed by the governor|^governor vetoed|^the governor vetoed", ("executive-veto",)),
    (
        r"veto (?:was )?overridden|^passed over the governor'?s veto|over the veto",
        ("veto-override-passage",),
    ),
    (
        r"became law without (?:the governor'?s )?signature|^law without signature",
        ("became-law",),
    ),
    (r"laid before the governor", ("executive-receipt",)),
    (r"passed to be engrossed", ("passage",)),
    (r"^read third\b", ("reading-3",)),
    (r"^read second\b", ("reading-2",)),
    (r"^read(?:;|\s+and\b)|^received\b", ("reading-1",)),
    (
        r"reported favorably|reported, in part, favorably|ought to pass",
        ("committee-passage-favorable",),
    ),
    (r"reported adversely|ought not to pass", ("committee-passage-unfavorable",)),
    (
        r"^referred to the (?:joint )?committee on|^referred to the committee",
        ("referral-committee",),
    ),
    (r"^amendment.*\badopted\b", ("amendment-passage",)),
    (r"^amendment.*\brejected\b", ("amendment-failure",)),
    (r"^amendment.*\bwithdrawn\b", ("amendment-withdrawal",)),
)
_CLASSES = tuple((re.compile(p, re.IGNORECASE), c) for p, c in _PHRASES)


def classify(description: str) -> tuple[ActionClass, ...]:
    """Every class whose phrase the action holds, in a fixed order. 'Bill reported favorably by
    committee and referred to the committee on Ways and Means' is a committee passage and a
    referral."""
    found: list[ActionClass] = []
    for pattern, classes in _CLASSES:
        if pattern.search(description):
            found.extend(c for c in classes if c not in found)
    if "committee-passage-favorable" in found and re.search(
        r"\band referred to the committee", description, re.IGNORECASE
    ):
        found.append("referral-committee")
    return tuple(found)


def parse_history(body: bytes) -> tuple[ActionSnap, ...]:
    """The history lines as actions, in the source's order."""
    out: list[ActionSnap] = []
    for line in _json(body, list):
        if not isinstance(line, dict) or not {"Date", "Branch", "Action"} <= set(line):
            raise ShapeChanged("a history line lacks Date, Branch or Action")
        branch = str(line["Branch"] or "").strip()
        if branch not in BRANCH:
            raise ShapeChanged(f"unknown branch {branch!r}")
        chamber, actor = BRANCH[branch]
        text = action_text(str(line["Action"] or ""))
        acted = _day(line["Date"])
        if not text or acted is None:
            continue
        out.append(
            ActionSnap(
                acted_on=acted,
                chamber_id=chamber,
                actor=actor,
                description=text,
                # A joint committee's own lines (hearings, extensions) move no stage: its reports
                # are filed under the branch that receives them.
                classification=() if branch == "Joint" else classify(text),
            )
        )
    return tuple(out)


def keyed(actions: Sequence[ActionSnap]) -> Counter[tuple[bytes, int]]:
    """(action hash, occurrence) of each action, as the committer keys them: stably sorted by
    date, the second identical action on a day being occurrence 2 (rule 8)."""
    seen: Counter[bytes] = Counter()
    out: Counter[tuple[bytes, int]] = Counter()
    for a in sorted(actions, key=lambda a: a.acted_on):
        h = action_hash(a.acted_on, a.chamber_id, a.description)
        seen[h] += 1
        out[(h, seen[h])] += 1
    return out


def snapshot(
    court: int,
    session_identifier: str,
    doc: Document,
    actions: Iterable[ActionSnap],
    *,
    hearings: Mapping[int, Hearing] | None = None,
) -> BillSnapshot:
    acts = tuple(actions)
    versions: tuple[VersionSnap, ...] = ()
    if doc.bill_type in ("H", "S"):
        versions = (
            VersionSnap(
                source_version_key=doc.key,
                version_label="Bill Text",
                url=pdf_url(court, doc.key),
                media_type="application/pdf",
            ),
        )
    found = [
        snap
        for h in (hearings or {}).values()
        if doc.key in h.bills and (snap := hearing_snap(h)) is not None
    ]
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{court}/{doc.key}",
        jurisdiction_id=MA,
        session_identifier=session_identifier,
        bill_type=doc.bill_type,
        base_number=doc.number,
        identifier=f"{doc.bill_type} {doc.number}",
        origin_chamber_id=ORIGIN[doc.bill_type],
        title=doc.title,
        introduced_on=min((a.acted_on for a in acts), default=None),
        actions=acts,
        versions=versions,
        sponsors=doc.sponsors,
        hearings=tuple(sorted(found, key=lambda h: (h.starts_at, h.source_key))),
    )


# --- calendars, hearings and sittings ----------------------------------------------------------

_WEEKDAY = r"(?:MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)"
_CAL_DAY = re.compile(rf"{_WEEKDAY},\s+([A-Z]+)\s+(\d{{1,2}}),\s+(\d{{4}})", re.IGNORECASE)
_BRACKET = re.compile(r"\[\s*([HS])\.\s*(\d{1,5})\s*\]")
_NUMBERED = re.compile(r"\((House|Senate),\s*No\.\s*(\d{1,5})\)")


def page_text(body: bytes) -> str:
    text = body.decode("utf-8", "replace")
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.S | re.I)
    return clean(html.unescape(_TAG.sub(" ", text)))


@dataclass(frozen=True)
class Calendar:
    on: date | None  # the sitting the calendar is for; None when its heading did not parse
    bills: frozenset[str]


def parse_calendar(body: bytes) -> Calendar:
    """A clerk's calendar: the day it is for, and every bill it names."""
    text = page_text(body)
    at = text.upper().find("CALENDAR", text.upper().find("DOWNLOAD OFFICIAL"))
    m = _CAL_DAY.search(text, max(at, 0))
    on = None
    if m:
        try:
            on = datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%B %d %Y").date()
        except ValueError:
            on = None
    bills = {f"{t}{int(n)}" for t, n in _BRACKET.findall(text)}
    bills |= {f"{c[0]}{int(n)}" for c, n in _NUMBERED.findall(text)}
    return Calendar(on, frozenset(bills))


def parse_hearing_ids(body: bytes) -> list[int]:
    out = []
    for h in _json(body, list):
        if not isinstance(h, dict) or not isinstance(h.get("EventId"), int):
            raise ShapeChanged("a hearing has no EventId")
        out.append(int(h["EventId"]))
    return out


@dataclass(frozen=True)
class Hearing:
    event_id: int
    on: date | None
    status: str
    bills: frozenset[str]  # agenda documents of this court
    starts_at: datetime | None = None
    committee: str | None = None
    committee_code: str | None = None
    chamber_id: str | None = None
    location: str | None = None
    description: str | None = None


def _local(value: Any) -> datetime | None:
    """A hearing's wall time as an aware Eastern datetime."""
    if not isinstance(value, str) or not value:
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=ZoneInfo(TZ))


def hearing_chamber(name: str | None) -> str | None:
    """The chamber a Massachusetts committee's printed name starts with. A special commission
    names no chamber."""
    n = (name or "").strip().lower()
    if n.startswith("joint"):
        return "ma-joint"
    if n.startswith("senate"):
        return "ma-upper"
    if n.startswith("house"):
        return "ma-lower"
    return None


def parse_hearing(body: bytes, court: int) -> Hearing:
    h = _json(body, dict)
    if not isinstance(h.get("EventId"), int) or "HearingAgendas" not in h:
        raise ShapeChanged("the hearing has no EventId or HearingAgendas")
    bills = set()
    for agenda in h.get("HearingAgendas") or []:
        for d in (agenda or {}).get("DocumentsInAgenda") or []:
            key = document_key(d or {})
            if key and split_key(key) and int(d.get("GeneralCourtNumber") or court) == court:
                bills.add(key)
    host = h.get("HearingHost") or {}
    name = clean(str(h.get("Name") or "")) or None
    location = clean(str((h.get("Location") or {}).get("LocationName") or "")) or None
    description = clean(str(h.get("Description") or "")) or None
    starts_at = _local(h.get("StartTime") or h.get("EventDate"))
    return Hearing(
        int(h["EventId"]),
        _day(h.get("EventDate")),
        str(h.get("Status") or ""),
        frozenset(bills),
        starts_at=starts_at,
        committee=name,
        committee_code=str(host.get("CommitteeCode") or "").strip() or None,
        chamber_id=hearing_chamber(name),
        location=location,
        description=description,
    )


def hearing_status(h: Hearing) -> Literal["scheduled", "changed", "cancelled", "held"]:
    s = h.status.lower()
    if s.startswith("cancel"):
        return "cancelled"
    if s.startswith("resched") or "change" in s:
        return "changed"
    return "scheduled"


def hearing_snap(h: Hearing) -> HearingSnap | None:
    """One parsed hearing as the snapshot item the committer stores. A hearing with no time to
    store (the API always has one) is dropped."""
    if h.starts_at is None:
        return None
    joint = h.chamber_id == "ma-joint"
    return HearingSnap(
        source_key=f"{SOURCE}:hearing:{h.event_id}",
        chamber_id=h.chamber_id,
        committee_source_key=(
            f"{SOURCE}/committee/{h.committee_code}" if h.committee_code else None
        ),
        committee_name=h.committee,
        kind="joint_committee" if joint else "committee",
        starts_at=h.starts_at,
        location=h.location,
        status=hearing_status(h),
        items=(HearingItemSnap(item_kind="public_hearing", description=h.description),),
    )


def parse_sittings(body: bytes) -> dict[str, list[str]]:
    """The days each branch sits (ISO dates, sorted), cancelled sittings left out."""
    out: dict[str, set[str]] = {c: set() for c in CHAMBERS}
    for s in _json(body, list):
        if not isinstance(s, dict) or "EventDate" not in s:
            raise ShapeChanged("a session has no EventDate")
        if str(s.get("Status") or "").lower().startswith("cancel"):
            continue
        where = f"{s.get('LocationName') or ''} {s.get('Name') or ''}"
        day = _day(s.get("EventDate"))
        for chamber in CHAMBERS:
            if day is not None and chamber in where:
                out[chamber].add(day.isoformat())
    return {c: sorted(v) for c, v in out.items()}
