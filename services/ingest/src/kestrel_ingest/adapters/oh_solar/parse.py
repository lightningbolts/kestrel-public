"""Parse SOLAR API payloads (K-114, decision 0231).

A bill is three payloads: its versions (`/legislation/<bill>/`, one row per text version, each
with the sponsors, subjects and enacted dates), its actions (`/legislation/<bill>/actions/`, each
with a timestamp and, for a vote, the `yeas` and `nays` member ids) and its committee meetings
(`/legislation/<bill>/meetings/`). The member ids are mapped to names through `/legislators/`.

The bill key (rule 6) is the general assembly, the chamber, the type and the base number: SOLAR
calls it 'sb120' and Open States 'SB 120' in session '136', so both sources name one bill.
'Sub.' and 'Am.' in a calendar or agenda name ('Am. Sub. H. B. No. 96') describe the version,
not the bill.
"""

from __future__ import annotations

import gzip
import io
import json
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.oh_solar.endpoints import absolute
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.pipeline.adapter import RawObject
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    FiscalLinkSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "oh-solar"
TZ = "America/New_York"
OH = jurisdiction_id(BY_ABBR["oh"])
CHAMBERS = ("house", "senate")
_CHAMBER_IDS = {"house": "oh-lower", "senate": "oh-upper", "h": "oh-lower", "s": "oh-upper"}

# 'hb120', 'scr11', 'hjr2', 'hr349'.
_NUMBER = re.compile(r"^(?P<type>[hs](?:b|r|cr|jr))(?P<num>[1-9]\d*)$")
# 'H. B. No. 96', 'S. C. R. No. 11', 'H. J. R. No. 2', 'H. R. No. 349', in calendars and agendas.
_NAMED = re.compile(r"\b(?P<ch>[HS])\.\s*(?P<kind>(?:[BCJR]\.\s*){1,2})No\.\s*(?P<num>[1-9]\d*)")
_CLASSIFICATION = {
    "b": "bill",
    "r": "resolution",
    "cr": "concurrent resolution",
    "jr": "joint resolution",
}


class ShapeChanged(ValueError):
    """A payload no longer has the fields this parser reads: stop instead of writing bad rows
    (decision 0149, section 1, rule 9)."""


def maybe_gunzip(body: bytes) -> bytes:
    """The legislation list is fetched gzipped and stored as received (rule 3)."""
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


def load_json(body: bytes) -> Any:
    return json.loads(maybe_gunzip(body))


def _rows(body: bytes, what: str) -> list[dict[str, Any]]:
    data = load_json(body)
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise ShapeChanged(f"{what}: expected a JSON list of objects")
    return data


def _need(row: Mapping[str, Any], keys: Iterable[str], what: str) -> None:
    missing = [k for k in keys if k not in row]
    if missing:
        raise ShapeChanged(f"{what}: missing {', '.join(missing)}")


# --- general assemblies ------------------------------------------------------------------------

FIRST_YEAR = 2025  # the 136th General Assembly: 2025-2026
FIRST_NUMBER = 136


def general_assembly(today: date) -> int:
    """The General Assembly sitting on `today`: a new one convenes in January of odd years."""
    start = today.year if today.year % 2 else today.year - 1
    return FIRST_NUMBER + (start - FIRST_YEAR) // 2


def ga_of(listing: list[dict[str, Any]], today: date) -> str:
    """The regular general assembly whose dates cover today ('general_assembly_136'), else the
    newest regular one that has started."""
    regular = [g for g in listing if g.get("type") == "Regular Session"]
    for g in regular:
        if g["start"] <= today.isoformat() <= g["end"]:
            return str(g["id"])
    started = [g for g in regular if g["start"] <= today.isoformat()]
    if not started:
        raise ShapeChanged("no regular general assembly has started")
    return str(max(started, key=lambda g: g["start"])["id"])


def ga_dates(listing: list[dict[str, Any]], ga: str) -> tuple[date, date]:
    for g in listing:
        if g.get("id") == ga:
            return date.fromisoformat(g["start"]), date.fromisoformat(g["end"])
    raise ShapeChanged(f"{ga} is not in the general assembly list")


def session_identifier(ga: str) -> str:
    """'general_assembly_136' -> '136', the Open States identifier of the same session."""
    m = re.fullmatch(r"general_assembly_(\d+)", ga)
    if not m:
        raise ValueError(f"not a regular general assembly: {ga!r}")
    return m[1]


def session_name(ga: str, start: date, end: date) -> str:
    n = int(session_identifier(ga))
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix} General Assembly ({start.year}-{end.year})"


# --- bill numbers --------------------------------------------------------------------------------


def split_number(number: str) -> tuple[str, int]:
    """'sb120' -> ('SB', 120)."""
    m = _NUMBER.match(number)
    if not m:
        raise ValueError(f"not an Ohio bill number: {number!r}")
    return m["type"].upper(), int(m["num"])


def is_number(number: str) -> bool:
    return _NUMBER.match(number) is not None


def named_numbers(text: str) -> list[str]:
    """Bill numbers named in calendar or agenda text, in order, without repeats."""
    flat = " ".join(text.split())
    out: list[str] = []
    for m in _NAMED.finditer(flat):
        kind = re.sub(r"[.\s]", "", m["kind"]).lower()
        number = f"{m['ch'].lower()}{kind}{m['num']}"
        if is_number(number) and number not in out:
            out.append(number)
    return out


def listing_revnos(body: bytes) -> dict[str, int]:
    """The legislation list: per bill number, the `revno` of the row the list shows."""
    out: dict[str, int] = {}
    for row in _rows(body, "legislation list"):
        _need(row, ("number", "revno"), "legislation list")
        number = str(row["number"])
        if is_number(number):
            out[number] = int(row["revno"])
    return out


def last_action_on(body: bytes) -> str | None:
    """A bill's actions payload: the Eastern date of its newest action ('2026-11-18'), or None
    when it has none. The live runner keeps it per bill to tell an active bill from an idle one
    (decision 0361)."""
    dates = [
        _local(str(a["occurred"])).date().isoformat()
        for a in _rows(body, "actions")
        if a.get("occurred")
    ]
    return max(dates) if dates else None


def adopted_resolutions(body: bytes) -> set[str]:
    """Simple resolutions (H.R., S.R.) the list shows as adopted: one chamber's vote was their
    last step, so the sweep skips them (a change still moves their list `revno`)."""
    out: set[str] = set()
    for row in _rows(body, "legislation list"):
        number = str(row.get("number", ""))
        if re.fullmatch(r"[hs]r\d+", number) and str(row.get("version", "")).startswith(
            "As Adopted"
        ):
            out.add(number)
    return out


def calendar_docs(body: bytes, day: date) -> list[tuple[str, str]]:
    """A chamber's calendar list: (calendar id, revno) of each calendar dated `day`."""
    out: list[tuple[str, str]] = []
    for row in _rows(body, "calendar list"):
        _need(row, ("date", "revno", "download"), "calendar list")
        if row["date"] == day.isoformat():
            out.append((str(row["download"]), str(row["revno"])))
    return out


def calendar_numbers(pdf: bytes) -> list[str]:
    """The bills a floor calendar PDF names."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf))
    return named_numbers("\n".join(page.extract_text() or "" for page in reader.pages))


def agenda_meetings(body: bytes, day: date) -> list[tuple[str, str, list[str]]]:
    """A chamber's pending committee meetings: (meeting id, revno, bills on the agenda) for
    each meeting on `day` that is not cancelled. The list's own `agenda_summary` names the
    bills, so no agenda needs a request of its own."""
    out: list[tuple[str, str, list[str]]] = []
    for row in _rows(body, "committee meetings"):
        _need(row, ("meeting_id", "meeting_date", "canceled", "agenda_summary"), "meetings")
        if row["meeting_date"] != day.isoformat() or row["canceled"]:
            continue
        bills = named_numbers(str(row.get("agenda_summary") or ""))
        out.append((str(row["meeting_id"]), str(row.get("revno", "")), bills))
    return out


def member_names(body: bytes) -> dict[str, str]:
    """`/legislators/`: member id ('rep_king_angela_1') -> display name."""
    out: dict[str, str] = {}
    for row in _rows(body, "legislators"):
        _need(row, ("lpid", "displayname"), "legislators")
        out[str(row["lpid"])] = str(row["displayname"])
    return out


# --- one bill ------------------------------------------------------------------------------------

_VERSION_KEYS = ("number", "formatted_version", "version_id", "version", "sponsors", "cosponsors")
_ACTION_KEYS = ("apn", "chamber", "occurred", "action_code", "action")


def _local(ts: str) -> datetime:
    return datetime.fromisoformat(ts).astimezone(ZoneInfo(TZ))


def _chamber(name: Any) -> str | None:
    return _CHAMBER_IDS.get(str(name or "").strip().lower())


def _committee_key(lpid: str) -> str:
    return f"{SOURCE}/{lpid}"


def _committee_kind(lpid: str) -> str:
    if "rules" in lpid:
        return "rules"
    if "finance" in lpid or "approp" in lpid:
        return "fiscal"
    return "policy"


def _cmte(lpid: Any) -> str | None:
    text = str(lpid or "").strip()
    return text if text.startswith("cmte_") else None


def classify(action: Mapping[str, Any]) -> tuple[ActionClass, ...]:
    """Open Civic Data classes from the action code family ('pass' of 'pass_300') and the
    result. The families seen in the 136th General Assembly: intro, refer, crpt, pass, concur,
    msg, confer, govern."""
    family = str(action["action_code"]).rsplit("_", 1)[0]
    text = str(action["action"]).lower()
    result = str(action.get("result") or "").lower()
    failed = "fail" in result or "not " in result
    if family == "intro":
        if "adopted" in text:
            return ("introduction", "passage")
        return ("introduction",)
    if family == "refer":
        if "introduced" in text:
            return ("introduction", "referral-committee")
        if "offered" in text:
            return ("introduction",)
        return ("referral-committee",)
    if family == "crpt":
        if "re-referred" in text or "re-referred" in result:
            return ("referral-committee",)
        return ("committee-failure",) if failed else ("committee-passage",)
    if family == "pass":
        return ("failure",) if failed else ("passage",)
    if family in ("concur", "msg"):
        if text.startswith("concurred"):
            return () if failed else ("concurrence",)
        return ()
    if family == "confer":
        if "agreed" in text:
            return ("failure",) if failed else ("passage",)
        return ()
    if family == "govern":
        if "notwithstanding" in text:
            return ("veto-override-failure",) if failed else ("veto-override-passage",)
        if "line item veto" in text:
            return ("executive-veto-line-item",)
        if "veto" in text:
            return ("executive-veto",)
    return ()


def _description(action: Mapping[str, Any]) -> str:
    text = " ".join(str(action["action"]).split())
    committee = str(action.get("committee") or "").strip()
    family = str(action["action_code"]).rsplit("_", 1)[0]
    if family == "refer" and committee and committee.lower() not in text.lower():
        return f"{text}: {committee}"
    return text


def _motion_kind(family: str) -> str:
    return {
        "crpt": "committee",
        "pass": "passage",
        "intro": "passage",
        "concur": "concurrence",
        "msg": "concurrence",
        "confer": "passage",
        "govern": "override",
    }.get(family, "other")


def _threshold(kind: str) -> str:
    # Ohio Constitution, Article II: a bill passes by a majority of the members elected to each
    # house (section 15) and an override takes three-fifths of them (section 16).
    return {
        "committee": "majority_committee",
        "override": "three_fifths_elected",
    }.get(kind, "majority_elected")


def _vote(action: Mapping[str, Any], names: Mapping[str, str], chamber_id: str) -> VoteSnap | None:
    yeas = [str(m) for m in action.get("yeas") or []]
    nays = [str(m) for m in action.get("nays") or []]
    if not yeas and not nays:
        return None
    occurred = _local(str(action["occurred"]))
    family = str(action["action_code"]).rsplit("_", 1)[0]
    kind = _motion_kind(family)
    result_text = str(action.get("result") or "").lower()
    result: Any = None
    if result_text:
        result = "fail" if ("fail" in result_text or "not " in result_text) else "pass"
    committee = _cmte(action.get("cmte_lpid")) if kind == "committee" else None
    casts = tuple(
        [CastSnap(name_raw=names.get(m, m), position="aye", source_member_id=m) for m in yeas]
        + [CastSnap(name_raw=names.get(m, m), position="nay", source_member_id=m) for m in nays]
    )
    return VoteSnap(
        source_key=str(action["apn"]),
        chamber_id=chamber_id,
        committee_source_key=_committee_key(committee) if committee else None,
        voted_on=occurred.date(),
        voted_at=occurred,
        motion=_description(action),
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=_threshold(kind),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=result,
        reported_counts={"aye": len(yeas), "nay": len(nays)},
        casts=casts,
    )


def _hearing(row: Mapping[str, Any]) -> HearingSnap | None:
    try:
        day = date.fromisoformat(str(row["meeting_date"]))
        hh, mm = str(row.get("meeting_time") or "00:00").split(":")[:2]
    except (KeyError, ValueError):
        return None
    starts = datetime(day.year, day.month, day.day, int(hh), int(mm), tzinfo=ZoneInfo(TZ))
    lpid = _cmte(row.get("committee_lpid"))
    return HearingSnap(
        source_key=str(row["meeting_id"]),
        chamber_id=_chamber(row.get("chamber")),
        committee_source_key=_committee_key(lpid) if lpid else None,
        committee_name=str(row.get("committee") or "") or None,
        starts_at=starts,
        location=str(row.get("location") or "") or None,
        status="cancelled" if row.get("canceled") else "scheduled",
    )


def _sponsors(version: Mapping[str, Any]) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    for kind, field in (("primary", "sponsors"), ("cosponsor", "cosponsors")):
        for person in version.get(field) or []:
            out.append(
                SponsorSnap(
                    name_raw=str(person.get("full_name") or person.get("member_lpid")),
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out) + 1,
                    source_member_id=str(person.get("member_lpid") or "") or None,
                    chamber_id=_chamber(person.get("chamber")),
                )
            )
    return tuple(out)


def _subjects(version: Mapping[str, Any]) -> tuple[str, ...]:
    seen: list[str] = []
    for s in version.get("subjects") or []:
        for name in (s.get("primary"), s.get("secondary")):
            text = str(name or "").strip()
            if text and text not in seen:
                seen.append(text)
    return tuple(seen)


def parse_bill(
    raw: RawObject,
    *,
    ga: str,
    names: Mapping[str, str],
    today: date,
    session_end: date | None = None,
) -> BillSnapshot:
    """One bill from its `versions`, `actions` and `meetings` parts, and its `documents` page
    (K-478) when read."""
    versions = _rows(raw.part("versions").body, "versions")
    actions = _rows(raw.part("actions").body, "actions")
    meetings = _rows(raw.part("meetings").body, "meetings")
    if not versions:
        raise ShapeChanged(f"{raw.ref.key}: no versions")
    for v in versions:
        _need(v, _VERSION_KEYS, "versions")
    for a in actions:
        _need(a, _ACTION_KEYS, "actions")
    number = str(versions[0]["number"])
    bill_type, base = split_number(number)
    kind = bill_type[1:].lower()
    origin = _CHAMBER_IDS[bill_type[0].lower()]
    ordered = sorted(versions, key=lambda v: str(v["formatted_version"]))
    newest = ordered[-1]
    first = ordered[0]

    committees: dict[str, CommitteeSnap] = {}

    def committee(lpid: str | None, name: str, chamber_id: str | None) -> str | None:
        if lpid is None:
            return None
        key = _committee_key(lpid)
        if key not in committees and name:
            committees[key] = CommitteeSnap(
                source_key=key,
                name=name,
                chamber_id=None if lpid.startswith("cmte_j") else chamber_id,
                kind=_committee_kind(lpid),  # type: ignore[arg-type]
            )
        return key if key in committees else None

    action_snaps: list[ActionSnap] = []
    vote_snaps: list[VoteSnap] = []
    for a in sorted(actions, key=lambda a: (str(a["occurred"]), str(a["apn"]))):
        chamber_id = _chamber(a["chamber"])
        family = str(a["action_code"]).rsplit("_", 1)[0]
        lpid = _cmte(a.get("cmte_lpid")) if family in ("refer", "crpt") else None
        name = str(a.get("committee") or "").strip()
        key = committee(lpid, name, chamber_id)
        action_snaps.append(
            ActionSnap(
                acted_on=_local(str(a["occurred"])).date(),
                chamber_id=chamber_id,
                actor="committee" if family == "crpt" else "chamber",
                description=_description(a),
                classification=classify(a),
                committee_source_key=key,
            )
        )
        if chamber_id is not None:
            vote = _vote(a, names, chamber_id)
            if vote is not None:
                if vote.committee_source_key is not None and key is None:
                    vote = vote.model_copy(update={"committee_source_key": None})
                vote_snaps.append(vote)
    signed = newest.get("governor_signed_date")
    if signed:
        action_snaps.append(
            ActionSnap(
                acted_on=date.fromisoformat(str(signed)[:10]),
                chamber_id=None,
                actor="executive",
                description="Signed by the Governor",
                classification=("executive-signature",),
            )
        )

    hearings = []
    for row in meetings:
        h = _hearing(row)
        if h is None:
            continue
        if h.committee_source_key is not None:
            lpid = h.committee_source_key.split("/", 1)[1]
            if committee(lpid, h.committee_name or "", h.chamber_id) is None:
                h = h.model_copy(update={"committee_source_key": None})
        hearings.append(h)

    version_snaps = tuple(
        VersionSnap(
            source_version_key=f"{number}/{v['formatted_version']}_{v['version_id']}",
            version_label=str(v["version"]),
            url=absolute(str(v.get("download") or v.get("link") or "")),
            media_type="application/pdf" if v.get("download") else None,
        )
        for v in ordered
    )
    introduced = [
        s.acted_on
        for s in action_snaps
        if "introduction" in s.classification and s.chamber_id == origin
    ]
    effective = newest.get("effective_date")
    short = str(newest.get("short_title") or "").strip() or None
    long_title = " ".join(str(newest.get("long_title") or "").split()) or None
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{ga}/{number}",
        jurisdiction_id=OH,
        session_identifier=session_identifier(ga),
        bill_type=bill_type,
        base_number=base,
        identifier=f"{bill_type} {base}",
        origin_chamber_id=origin,
        title=short or long_title or f"{bill_type} {base}",
        short_title=short,
        description=long_title,
        classification=(_CLASSIFICATION[kind],),
        subjects=_subjects(newest),
        introduced_on=min(introduced) if introduced else None,
        effective_on=date.fromisoformat(str(effective)[:10]) if effective else None,
        actions=tuple(action_snaps),
        versions=version_snaps,
        sponsors=_sponsors(first if not newest.get("sponsors") else newest),
        votes=tuple(vote_snaps),
        hearings=tuple(sorted(hearings, key=lambda h: (h.starts_at, h.source_key))),
        committees=tuple(sorted(committees.values(), key=lambda c: c.source_key)),
        simple_resolution=kind == "r",
        session_ended=session_end is not None and today > session_end,
        fiscal_links=_fiscal(raw, ga, number),
    )


def _fiscal(raw: RawObject, ga: str, number: str) -> tuple[FiscalLinkSnap, ...]:
    """The LSC's fiscal notes the bill's documents page lists (K-478), when it was read."""
    if not any(p.name == "documents" for p in raw.parts):
        return ()
    from kestrel_ingest.adapters.oh_solar.fiscal import fiscal_links  # it imports this module

    return fiscal_links(raw.part("documents").body, ga, number)
