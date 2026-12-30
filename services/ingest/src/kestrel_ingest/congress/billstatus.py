"""govinfo BILLSTATUS bulk XML -> BillSnapshots (spec sections 5 and 8, decisions 0005, 0008).

Each payload is one zip per Congress and measure type, holding one BILLSTATUS XML file per
bill. `parse_bill` returns the shared `kestrel_ingest.snapshot.BillSnapshot`: the bill fields,
its actions, sponsors, and the committees its actions name. The shared normalizer
(`kestrel_ingest.pipeline.commit`) writes it and derives the stage, executive action, and
enactment date with the shared stage machine. Roll call votes are left for the House and Senate
vote runner (K-07).

Text versions: each `textVersions` item names a govinfo BILLS package (BILLS-118hr1ih). The
version is that package's printed PDF on govinfo, which carries the margin line numbers the
text job needs (spec section 16); BILLSTATUS itself links only the XML. Public-law packages
(PLAW-) are not bill versions and are left out.

Actions: BILLSTATUS lists them newest first and records most steps twice, once from the
chamber's system and once as a Library of Congress summary. Two actions from different
systems, or from one system under two action codes, with the same date, chamber, and
normalized text are one action, and their classifications merge. A repeat with the same
system and code is a second occurrence (the committer numbers occurrences).
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from kestrel_ingest.backfill.seed import US, congress_dates
from kestrel_ingest.congress.actions import classify
from kestrel_ingest.congress.identity import parse_congress_bill_id, source_key
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    CommitteeSnap,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "govinfo"
FISCAL = re.compile(r"appropriations|budget|ways and means|finance", re.I)
CHAMBER_NAMES = {"House": "us-lower", "Senate": "us-upper", "Joint": None}


def clean(text: str | None) -> str:
    return " ".join((text or "").split())


def committee_kind(name: str) -> str:
    if FISCAL.search(name):
        return "fiscal"
    if re.search(r"\brules\b", name, re.I):
        return "rules"
    return "policy" if name else "other"


def committee_source_key(code: str) -> str:
    return f"govinfo/{code}"


def _t(el: ET.Element | None, path: str) -> str | None:
    if el is None:
        return None
    found = el.find(path)
    value = clean(found.text) if found is not None else ""
    return value or None


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def _passed_by(kind: str) -> str | None:
    """The chamber whose passage a short title type names, or None. "From RFS (Referred to
    Senate) bill text" is the text the House passed; "from RFH" the text the Senate passed."""
    if "passed house" in kind or "engrossed amendment house" in kind or "from rfs " in kind:
        return "us-lower"
    if "passed senate" in kind or "engrossed amendment senate" in kind or "from rfh " in kind:
        return "us-upper"
    return None


def short_title_rank(title_type: str, origin: str | None) -> int | None:
    """Where a BILLSTATUS title type stands among the bill's own short titles, lowest first
    (decision 0400), or None when it is not one: not a short title, or a short title for a
    portion of the bill ("Short Titles as Enacted for portions of this bill", "Other Short
    Titles for portions of a bill"). As enacted, then from the enrolled text, then as passed
    by the later chamber, then as passed by the chamber of origin, then as reported (or placed
    on the Senate calendar), then as introduced, then any other short title."""
    kind = clean(title_type).lower()
    if "short title" not in kind or "portion" in kind:
        return None
    if "as enacted" in kind:
        return 0
    if "from enr " in kind:
        return 1
    chamber = _passed_by(kind)
    if chamber is not None:
        return 3 if chamber == origin else 2
    if "as reported" in kind or "from pcs " in kind:
        return 4
    if "as introduced" in kind:
        return 5
    return 6


def _short_title(bill: ET.Element, origin: str | None) -> str | None:
    """The bill's own short title: the best ranked type, the first listed within a type. At
    one rank an "as ..." type ("as Passed House") wins over a type named for a printed text
    ("from RFS (Referred to Senate) bill text"): both name the same titles, and a type lists
    a bill's acronym and its spelled-out name in no fixed order."""
    best: tuple[tuple[int, bool], str] | None = None
    for item in bill.findall("titles/item"):
        title = _t(item, "title")
        kind = _t(item, "titleType") or ""
        rank = short_title_rank(kind, origin)
        if not title or rank is None:
            continue
        key = (rank, "bill text" in kind.lower())
        if best is None or key < best[0]:
            best = (key, title)
    return best[1] if best else None


def _code_chamber(code: str) -> str | None:
    return {"h": "us-lower", "s": "us-upper"}.get(code[:1])


def _committee(
    code: str, name: str, chamber: str | None, classification: str, parent: str | None
) -> CommitteeSnap:
    if chamber is None and classification != "joint":
        chamber = _code_chamber(code)
    return CommitteeSnap(
        source_key=committee_source_key(code),
        name=name,
        chamber_id=chamber,
        kind=committee_kind(name),  # type: ignore[arg-type]
        classification=classification,  # type: ignore[arg-type]
        parent_source_key=committee_source_key(parent) if parent else None,
    )


def _committees(bill: ET.Element) -> dict[str, CommitteeSnap]:
    out: dict[str, CommitteeSnap] = {}
    for item in bill.findall("committees/item"):
        code, name = _t(item, "systemCode"), _t(item, "name")
        if not code or not name:
            continue
        chamber_name = _t(item, "chamber") or ""
        chamber = CHAMBER_NAMES.get(chamber_name)
        ctype = (_t(item, "type") or "").lower()
        classification = (
            "joint"
            if chamber_name == "Joint"
            else "select"
            if ctype in ("select", "special")
            else "committee"
        )
        out[code] = _committee(code, name, chamber, classification, None)
        for sub in item.findall("subcommittees/item"):
            scode, sname = _t(sub, "systemCode"), _t(sub, "name")
            if scode and sname:
                out[scode] = _committee(scode, sname, chamber, "subcommittee", code)
    return out


@dataclass
class _Action:
    """One action while the duplicates from two systems are merged."""

    acted_on: date
    chamber_id: str | None
    actor: str
    description: str
    classification: list[str]
    committee_code: str | None
    committee_name: str | None
    sources: list[str] = field(default_factory=list)


def _actions(bill: ET.Element, origin: str | None) -> list[_Action]:
    items = bill.findall("actions/item")
    # Newest first in the file; the index breaks ties so that the source's order within a day
    # is kept, oldest first.
    keyed = []
    for i, item in enumerate(items):
        acted_on = _d(_t(item, "actionDate"))
        text = _t(item, "text")
        if acted_on is None or text is None:
            continue
        keyed.append((acted_on, _t(item, "actionTime") or "", -i, item, text))
    keyed.sort(key=lambda k: k[:3])
    out: list[_Action] = []
    slots: dict[tuple[date, str | None, str], list[_Action]] = {}
    for acted_on, _, _, item, text in keyed:
        src = _t(item, "sourceSystem/name")
        classes, chamber, actor = classify(
            _t(item, "actionCode"), src, text, _t(item, "type"), origin
        )
        ccode = _t(item, "committees/item/systemCode")
        cname = _t(item, "committees/item/name")
        key = (acted_on, chamber, text.lower())
        source = f"{src or ''}|{_t(item, 'actionCode') or ''}"
        same = slots.setdefault(key, [])
        target = next((a for a in same if source not in a.sources), None)
        if target is not None:
            target.sources.append(source)
            target.classification = sorted(set(target.classification) | set(classes))
            if target.committee_code is None and ccode:
                target.committee_code, target.committee_name = ccode, cname
            if target.actor == "chamber" and actor == "committee":
                target.actor = actor
            continue
        action = _Action(
            acted_on=acted_on,
            chamber_id=chamber,
            actor=actor,
            description=text,
            classification=sorted(set(classes)),
            committee_code=ccode,
            committee_name=cname,
            sources=[source],
        )
        same.append(action)
        out.append(action)
    return out


def _sponsors(bill: ET.Element, people: Mapping[str, str]) -> list[SponsorSnap]:
    """Primary sponsor, then cosponsors in order. A cosponsor who withdrew and joined again
    appears twice in the file; the later entry stands."""
    entries: list[tuple[str, str | None, str, date | None, date | None]] = []
    for kind, path in (("primary", "sponsors/item"), ("cosponsor", "cosponsors/item")):
        for item in bill.findall(path):
            name = _t(item, "fullName")
            if not name:
                continue
            entries.append(
                (
                    kind,
                    people.get(_t(item, "bioguideId") or ""),
                    name,
                    _d(_t(item, "sponsorshipDate")),
                    _d(_t(item, "sponsorshipWithdrawnDate")),
                )
            )
    latest: dict[tuple[str, str], int] = {}
    for i, (kind, person, name, _, _) in enumerate(entries):
        latest[(person or f"name:{name}", kind)] = i
    out: list[SponsorSnap] = []
    for i, (kind, person, name, added_on, removed_on) in enumerate(entries):
        if latest[(person or f"name:{name}", kind)] != i:
            continue
        out.append(
            SponsorSnap(
                name_raw=name,
                kind=kind,  # type: ignore[arg-type]
                ordinal=i + 1,
                person_id=person,
                added_on=added_on,
                removed_on=removed_on,
            )
        )
    return out


def _law_cite(bill: ET.Element) -> str | None:
    law = bill.find("laws/item")
    if law is not None and _t(law, "number"):
        return f"{_t(law, 'type') or 'Public Law'} {_t(law, 'number')}"
    return None


_PACKAGE = re.compile(r"/pkg/(BILLS-[0-9]+[a-z]+[0-9]+[a-z]+)/")
# Congress sits in Washington, D.C.; BILLSTATUS gives a version's date as a UTC timestamp.
_TIMEZONE = "America/New_York"


def pdf_url(package: str) -> str:
    return f"https://www.govinfo.gov/content/pkg/{package}/pdf/{package}.pdf"


def _versions(bill: ET.Element) -> list[VersionSnap]:
    """Each text version with a BILLS package, oldest first. A version with no date (an
    enrolled bill often has none) sorts after the dated ones, in the order listed."""
    found: dict[str, VersionSnap] = {}
    for item in bill.findall("textVersions/item"):
        package = next(
            (
                m[1]
                for u in item.findall("formats/item/url")
                if u.text and (m := _PACKAGE.search(u.text))
            ),
            None,
        )
        if package is None or package in found:
            continue
        stamp = _t(item, "date")
        when = (
            legislative_date(datetime.fromisoformat(stamp.replace("Z", "+00:00")), _TIMEZONE)
            if stamp
            else None
        )
        found[package] = VersionSnap(
            source_version_key=package,
            version_label=_t(item, "type") or package,
            version_date=when,
            url=pdf_url(package),
            media_type="application/pdf",
        )
    # BILLSTATUS lists versions newest first; reversed() keeps that order among equal dates.
    listed = list(reversed(found.values()))
    return sorted(listed, key=lambda v: (v.version_date is None, v.version_date or date.min))


def parse_bill(xml: bytes, today: date, people: Mapping[str, str] | None = None) -> BillSnapshot:
    """One BILLSTATUS file as a snapshot. `people` maps bioguide ids to core.people ids; a
    sponsor's matched person is part of the snapshot, so a sponsor matched later changes the
    content hash and the bill is rewritten (spec section 5, step 3)."""
    root = ET.fromstring(xml)
    bill = root.find("bill")
    if bill is None:
        raise ValueError("no <bill> element")
    congress = int(_t(bill, "congress") or 0)
    # Older files (some reserved numbers in the 117th) use billType and billNumber.
    bill_type = _t(bill, "type") or _t(bill, "billType")
    number = _t(bill, "number") or _t(bill, "billNumber")
    bill_id = parse_congress_bill_id(f"{bill_type}{number}")
    origin = {"H": "us-lower", "S": "us-upper"}.get(_t(bill, "originChamberCode") or "")
    origin = origin or bill_id.chamber_id
    actions = _actions(bill, origin)
    committees = _committees(bill)
    for a in actions:
        code = a.committee_code
        if code and code not in committees and a.committee_name:
            parent = None if code.endswith("00") else code[:-2] + "00"
            classification = "subcommittee" if parent else "committee"
            committees[code] = _committee(code, a.committee_name, None, classification, parent)
    subjects = {_t(i, "name") for i in bill.findall("subjects/legislativeSubjects/item")}
    policy = _t(bill, "policyArea/name")
    if policy:
        subjects.add(policy)
    _, congress_end = congress_dates(congress)
    return BillSnapshot(
        source=SOURCE,
        source_key=source_key(congress, bill_id),
        jurisdiction_id=US,
        session_identifier=str(congress),
        bill_type=bill_id.bill_type,
        base_number=bill_id.base_number,
        identifier=bill_id.identifier,
        origin_chamber_id=origin,
        title=_t(bill, "title") or bill_id.identifier,
        short_title=_short_title(bill, origin),
        classification=(bill_id.classification,),
        subjects=tuple(sorted(s for s in subjects if s)),
        introduced_on=_d(_t(bill, "introducedDate")),
        session_law_cite=_law_cite(bill),
        actions=tuple(
            ActionSnap(
                acted_on=a.acted_on,
                chamber_id=a.chamber_id,
                actor=a.actor,  # type: ignore[arg-type]
                description=a.description,
                classification=tuple(a.classification),  # type: ignore[arg-type]
                committee_source_key=committee_source_key(a.committee_code)
                if a.committee_code and a.committee_code in committees
                else None,
            )
            for a in actions
        ),
        sponsors=tuple(_sponsors(bill, people or {})),
        versions=tuple(_versions(bill)),
        committees=tuple(committees[c] for c in sorted(committees)),
        simple_resolution=bill_id.is_simple_resolution,
        # Decision 0005: a measure still short of final passage dies with its Congress.
        session_ended=today >= congress_end,
    )


def read_zip(payload: bytes) -> Iterator[tuple[str, bytes]]:
    z = zipfile.ZipFile(io.BytesIO(payload))
    for name in sorted(z.namelist()):
        if name.endswith(".xml"):
            yield name, z.read(name)
