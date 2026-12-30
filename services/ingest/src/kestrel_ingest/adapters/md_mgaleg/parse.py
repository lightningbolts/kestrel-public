"""Maryland bills: the master list record and the bill page, as one `BillSnapshot`.

* **The master list** (`legislation.json`) gives the bill fields: title, synopsis, sponsors,
  subjects, chapter, and the hearing times of each house. `master_digests` reduces it to one
  digest per bill, of the whole record except `StatusCurrentAsOf`: in the recorded 2026 file
  every one of the 2,671 bills carries the same `StatusCurrentAsOf` (the time the file was last
  rebuilt), so that stamp alone would mark every bill changed on every rebuild.
* **The bill page** gives the full history (`history.py`), the bill texts, and the links to the
  roll call PDFs (`votes.py`).

Dates: an action's date is its calendar date, the day it happened. Maryland also prints a
legislative date, which stays on an earlier day while a legislative day runs over several
calendar days (decision 0254 on why the calendar date is the one stored).

The bill key (rule 6): Maryland numbers bills per session, so HB 1 of 2026 and HB 1 of 2027 are
two bills. The session identifier is the Open States one: '2026' for the 2026 regular session,
'2026s1' for its first special session.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.md_mgaleg import endpoints
from kestrel_ingest.adapters.md_mgaleg.fiscal import fiscal_links
from kestrel_ingest.adapters.md_mgaleg.history import Row, ShapeChanged
from kestrel_ingest.adapters.md_mgaleg.votes import Sheet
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

SOURCE = "md-mgaleg"
MD = "ocd-jurisdiction/country:us/state:md/government"
TZ = "America/New_York"
LOWER, UPPER = "md-lower", "md-upper"

# Fields every master list record must have (decision 0149, section 1 rule 9).
REQUIRED = (
    "BillNumber",
    "Title",
    "Synopsis",
    "Sponsors",
    "ChapterNumber",
    "CommitteePrimaryOrigin",
    "CommitteePrimaryOpposite",
    "HearingDateTimePrimaryHouseOfOrigin",
    "HearingDateTimeSecondaryHouseOfOrigin",
    "HearingDateTimePrimaryOppositeHouse",
    "HearingDateTimeSecondaryOppositeHouse",
    "BroadSubjects",
    "NarrowSubjects",
    "StatusCurrentAsOf",
)

_BILL = re.compile(r"^(?P<type>[HS][A-Z])0*(?P<num>[1-9]\d*)$")
_CODE = re.compile(r"^(?P<year>\d{4})(?P<kind>RS|S\d)$", re.IGNORECASE)


# --- sessions ------------------------------------------------------------------------------------


def session_code(today: date) -> str:
    """The regular session the runner follows: the year's own, and from December the next
    year's, whose bills are prefiled then."""
    return f"{today.year + 1 if today.month == 12 else today.year}RS"


def session_identifier(code: str) -> str:
    """'2026RS' -> '2026'; '2026S1' -> '2026s1' (the Open States identifiers)."""
    m = _CODE.match(code)
    if not m:
        raise ValueError(f"not a Maryland session code: {code!r}")
    kind = m["kind"].upper()
    return m["year"] if kind == "RS" else f"{m['year']}{kind.lower()}"


def regular_session_dates(year: int) -> tuple[date, date]:
    """The Constitution's regular session (Article III, section 14): it convenes on the second
    Wednesday of January and runs 90 consecutive days. 2026: January 14 to April 13."""
    first = date(year, 1, 1)
    wednesday = first + timedelta(days=(2 - first.weekday()) % 7)
    start = wednesday + timedelta(days=7)
    return start, start + timedelta(days=89)


# --- bill numbers --------------------------------------------------------------------------------


def bill_parts(number: str) -> tuple[str, int, str]:
    """'HB0001' -> ('HB', 1, 'md-lower'). HB, HJ and HS are House measures; SB, SJ and SR are
    Senate measures."""
    m = _BILL.match(number.strip().upper())
    if not m:
        raise ShapeChanged(f"not a Maryland bill number: {number!r}")
    kind = m["type"]
    return kind, int(m["num"]), LOWER if kind[0] == "H" else UPPER


def bill_number(text: str) -> str | None:
    """'HB 1', 'hb0001', 'HB1' -> 'HB0001', the master list's form; None for anything else."""
    m = re.fullmatch(r"\s*([HS][BJSR])\s*0*([1-9]\d{0,3})\s*", text, re.IGNORECASE)
    return f"{m[1].upper()}{int(m[2]):04d}" if m else None


_IN_TEXT = re.compile(r"\b([HS][BJR]|HS)\s?0*([1-9]\d{0,3})\b")


def bill_numbers_in(text: str) -> list[str]:
    """Every bill number a page names ('HB 1', 'SB0002', 'HJ 5'), once each, in page order. The
    floor proceedings are read only for these (decision 0254)."""
    out: list[str] = []
    for m in _IN_TEXT.finditer(text):
        number = f"{m[1]}{int(m[2]):04d}"
        if number not in out:
            out.append(number)
    return out


# --- the master list -----------------------------------------------------------------------------


def master_records(body: bytes) -> dict[str, dict[str, Any]]:
    """The master list by bill number. Raises ShapeChanged on a list that is not a list of
    records with the fields this adapter reads. A session with no bills yet (the next year's
    list before prefiling) is served as an empty body, and reads as no bills."""
    if not body.strip():
        return {}
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"the master list is not JSON: {e}") from e
    if not isinstance(doc, list):
        raise ShapeChanged("the master list is not a JSON list")
    out: dict[str, dict[str, Any]] = {}
    for record in doc:
        if not isinstance(record, dict):
            raise ShapeChanged("a master list entry is not an object")
        missing = [k for k in REQUIRED if k not in record]
        if missing:
            raise ShapeChanged(f"a master list record lacks {', '.join(missing)}")
        number = str(record["BillNumber"])
        bill_parts(number)
        out[number] = record
    return out


def record_digest(record: Mapping[str, Any]) -> str:
    """A digest of a record without its `StatusCurrentAsOf` stamp."""
    kept = {k: v for k, v in record.items() if k != "StatusCurrentAsOf"}
    text = json.dumps(kept, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def master_digests(records: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    return {number: record_digest(r) for number, r in records.items()}


# --- actions -------------------------------------------------------------------------------------

_COUNT = re.compile(r"\s*\((\d+)-(\d+)\)\s*$")

# (pattern, classes, actor). The first match wins; `{c}` captures a committee name.
_RULES: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...], str], ...] = tuple(
    (re.compile(p, re.IGNORECASE), classes, actor)  # type: ignore[misc]
    for p, classes, actor in (
        (r"^Pre-filed\b", ("filing",), "chamber"),
        (r"^First Reading (?P<c>.+)$", ("reading-1", "referral-committee"), "chamber"),
        (r"^(?:Re-?r|R)eferred (?:to )?(?P<c>.+)$", ("referral-committee",), "chamber"),
        (
            r"^Favorable(?: with Amendments)? Report by (?P<c>.+)$",
            ("committee-passage", "committee-passage-favorable"),
            "committee",
        ),
        (
            r"^Unfavorable Report by (?P<c>.+)$",
            ("committee-passage-unfavorable",),
            "committee",
        ),
        (r"^Withdrawn by Sponsor\b", ("withdrawal",), "chamber"),
        (r"^Third Reading Passed\b", ("reading-3", "passage"), "chamber"),
        (r"^Third Reading Failed\b", ("reading-3", "failure"), "chamber"),
        (r"^(?:Favorable Adopted )?Second Reading Passed\b", ("reading-2",), "chamber"),
        (r"^Favorable with Amendments \{.*Adopted\b", ("amendment-passage",), "chamber"),
        (r"^Floor Amendment\b.*\bAdopted\b", ("amendment-passage",), "chamber"),
        (r"^Floor Amendment\b.*\bRejected\b", ("amendment-failure",), "chamber"),
        (r"^Floor Amendment\b.*\bWithdrawn\b", ("amendment-withdrawal",), "chamber"),
        (r"^(?:House|Senate) Concurs?\b.*\bAmendments\b", ("concurrence",), "chamber"),
        (r"^Overridden\b", ("veto-override-passage",), "chamber"),
        (r"^Approved by the Governor\b", ("executive-signature",), "executive"),
        (r"^Vetoed by the Governor\b", ("executive-veto",), "executive"),
        (r"^Gubernatorial Veto Override\b", ("became-law",), "other"),
        (r"^Enacted under\b", ("became-law",), "other"),
    )
)


def classify(text: str) -> tuple[tuple[ActionClass, ...], str, str | None]:
    """(classes, actor, committee name) for one history action."""
    for pattern, classes, actor in _RULES:
        m = pattern.match(text)
        if m:
            committee = m.groupdict().get("c")
            return classes, actor, _COUNT.sub("", committee).strip() if committee else None
    return (), "chamber", None


def _chamber(name: str) -> str | None:
    return {"House": LOWER, "Senate": UPPER}.get(name)


def actions(rows: list[Row], origin: str) -> tuple[ActionSnap, ...]:
    """Every dated history row as an action. A 'Post Passage' row (the Governor, a chapter) has
    no chamber. The first reading in the origin chamber is the introduction."""
    out: list[ActionSnap] = []
    for row in rows:
        if not row.chamber:
            continue
        if row.calendar_on is None:
            raise ShapeChanged(f"a history action with no calendar date: {row.action!r}")
        chamber = _chamber(row.chamber)
        classes, actor, committee = classify(row.action)
        if chamber is None and actor == "chamber":
            actor = "other"
        if chamber == origin and "reading-1" in classes:
            classes = ("introduction", *classes)
        out.append(
            ActionSnap(
                acted_on=row.calendar_on,
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=row.action,
                classification=classes,
                committee_ref=committee if actor in ("chamber", "committee") else None,
            )
        )
    return tuple(out)


# --- versions ------------------------------------------------------------------------------------

_TEXT = re.compile(r"^Text - (?P<label>[^-]+?) - ")


def versions(rows: list[Row]) -> tuple[VersionSnap, ...]:
    out: list[VersionSnap] = []
    seen: set[str] = set()
    for row in rows:
        m = _TEXT.match(row.action)
        if row.chamber or not m:
            continue
        for link in row.links:
            if not link.href.lower().endswith(".pdf"):
                continue
            key = link.href.rsplit("/", 1)[-1][:-4].lower()  # 'hb0001f'
            if key in seen:
                continue
            seen.add(key)
            out.append(
                VersionSnap(
                    source_version_key=key,
                    version_label=m["label"].strip(),
                    url=endpoints.absolute(link.href),
                    media_type="application/pdf",
                )
            )
    return tuple(out)


# --- votes ---------------------------------------------------------------------------------------

FINAL_ACTIONS = {
    "FAV": "Favorable",
    "FWA": "Favorable with Amendments",
    "UNF": "Unfavorable",
    "WDR": "Withdrawn by Sponsor",
    "NM": "No Motion",
}
_COMMITTEE_VOTE = re.compile(r"^Vote - (?P<chamber>House|Senate) - Committee - (?P<c>.+)$")
_PASS = re.compile(r"\b(?:Passed|Adopted|Overridden)\b")
_FAIL = re.compile(r"\b(?:Rejected|Failed)\b")


def vote_key(href: str) -> str:
    """'/2026RS/votes/house/0062.pdf' -> '2026RS/votes/house/0062'."""
    return href.lstrip("/").rsplit(".", 1)[0]


def _floor_kind(classes: tuple[str, ...], text: str) -> str:
    if "passage" in classes or "failure" in classes:
        return "passage"
    if any(c.startswith("amendment-") for c in classes):
        return "amendment"
    if "veto-override-passage" in classes or "notwithstanding" in text.lower():
        return "override"
    if "concurrence" in classes:
        return "concurrence"
    if text.lower().startswith("motion"):
        return "procedural"
    return "other"


_THRESHOLDS = {
    # Article III, section 28: a bill passes by a majority of the whole number elected.
    "passage": "majority_elected",
    # Article II, section 17: three-fifths of the members elected override a veto.
    "override": "three_fifths_elected",
}


def _casts(sheet: Sheet) -> tuple[CastSnap, ...]:
    return tuple(CastSnap(name_raw=c.name, position=c.position) for c in sheet.casts)  # type: ignore[arg-type]


def floor_vote(href: str, row: Row, sheet: Sheet) -> VoteSnap:
    motion = _COUNT.sub("", row.action).strip()
    classes, _, _ = classify(row.action)
    kind = _floor_kind(classes, motion)
    chamber = LOWER if sheet.chamber == "house" else UPPER
    result = "pass" if _PASS.search(motion) else "fail" if _FAIL.search(motion) else None
    return VoteSnap(
        source_key=vote_key(href),
        chamber_id=chamber,
        voted_on=sheet.voted_on,
        voted_at=sheet.voted_at,
        day_seq=sheet.sequence,
        motion=motion,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=_THRESHOLDS.get(kind, "majority_voting"),  # type: ignore[arg-type]
        result=result,  # type: ignore[arg-type]
        reported_counts=dict(sheet.counts),
        casts=_casts(sheet),
        count_failed=sheet.count_failed,
    )


def committee_vote(href: str, row: Row, sheet: Sheet) -> VoteSnap:
    m = _COMMITTEE_VOTE.match(row.action)
    if m is None:
        raise ShapeChanged(f"a committee vote link with no committee: {row.action!r}")
    final = FINAL_ACTIONS.get(sheet.final_action or "", sheet.final_action or "vote")
    ayes, nays = sheet.counts.get("aye", 0), sheet.counts.get("nay", 0)
    return VoteSnap(
        source_key=vote_key(href),
        chamber_id=LOWER if m["chamber"] == "House" else UPPER,
        voted_on=sheet.voted_on,
        motion=f"{m['c']}: {final}",
        motion_kind="committee",
        threshold="majority_committee",
        result="pass" if ayes > nays else "fail",
        reported_counts=dict(sheet.counts),
        casts=_casts(sheet),
        count_failed=sheet.count_failed,
    )


def votes(rows: list[Row], sheets: Mapping[str, Sheet]) -> tuple[VoteSnap, ...]:
    """One vote per roll call PDF the history links, from the first row that links it."""
    out: dict[str, VoteSnap] = {}
    for row in rows:
        for link in row.links:
            sheet = sheets.get(link.href)
            if sheet is None or vote_key(link.href) in out:
                continue
            if "/votes_comm/" in link.href.lower():
                out[vote_key(link.href)] = committee_vote(link.href, row, sheet)
            else:
                out[vote_key(link.href)] = floor_vote(link.href, row, sheet)
    return tuple(out.values())


# --- the bill ------------------------------------------------------------------------------------

_HEARINGS = (
    ("HearingDateTimePrimaryHouseOfOrigin", "CommitteePrimaryOrigin", True),
    ("HearingDateTimeSecondaryHouseOfOrigin", "CommitteeSecondaryOrigin", True),
    ("HearingDateTimePrimaryOppositeHouse", "CommitteePrimaryOpposite", False),
    ("HearingDateTimeSecondaryOppositeHouse", "CommitteeSecondaryOpposite", False),
)


def hearings(record: Mapping[str, Any], key: str, origin: str) -> tuple[HearingSnap, ...]:
    out: list[HearingSnap] = []
    other = UPPER if origin == LOWER else LOWER
    for field, committee_field, in_origin in _HEARINGS:
        stamp = record.get(field)
        if not stamp:
            continue
        try:
            starts = datetime.fromisoformat(str(stamp)).replace(tzinfo=ZoneInfo(TZ))
        except ValueError as e:
            raise ShapeChanged(f"{field} is not a time: {stamp!r}") from e
        committee = str(record.get(committee_field) or "").strip() or None
        out.append(
            HearingSnap(
                source_key=f"{key}/{field}",
                chamber_id=origin if in_origin else other,
                committee_name=committee,
                starts_at=starts,
            )
        )
    return tuple(out)


def sponsors(record: Mapping[str, Any], origin: str) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    names = [str(s.get("Name") or "").strip() for s in record.get("Sponsors") or []]
    primary = str(record.get("SponsorPrimary") or "").strip()
    seen: set[str] = set()
    for name in [primary, *names]:
        if not name or name in seen:
            continue
        seen.add(name)
        chamber = (
            LOWER if name.startswith("Delegate") else UPPER if name.startswith("Senator") else None
        )
        out.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if not out else "cosponsor",
                ordinal=len(out) + 1,
                chamber_id=chamber,
            )
        )
    return tuple(out)


def _classification(kind: str) -> tuple[str, ...]:
    if kind[1] == "B":
        return ("bill",)
    if kind[1] == "J":
        return ("joint resolution",)
    return ("resolution",)


def snapshot(
    code: str,
    record: Mapping[str, Any],
    rows: list[Row],
    sheets: Mapping[str, Sheet],
    today: date,
    page: bytes | None = None,
) -> BillSnapshot:
    """The bill as of its master record and its page's history. `page`, the bill page itself,
    gives the fiscal note it names (decision 0517)."""
    number = str(record["BillNumber"])
    kind, base, origin = bill_parts(number)
    key = f"{code}/{number}"
    acts = actions(rows, origin)
    subjects = {
        str(s.get("Name") or "").strip()
        for field in ("BroadSubjects", "NarrowSubjects")
        for s in record.get(field) or []
    } - {""}
    chapter = str(record.get("ChapterNumber") or "").strip()
    m = re.fullmatch(r"CH0*(\d+)", chapter)
    year = int(code[:4])
    _, sine_die = regular_session_dates(year)
    return BillSnapshot(
        source=SOURCE,
        source_key=key,
        jurisdiction_id=MD,
        session_identifier=session_identifier(code),
        bill_type=kind,
        base_number=base,
        identifier=f"{kind} {base}",
        origin_chamber_id=origin,
        title=" ".join(str(record.get("Title") or "").split()),
        description=" ".join(str(record.get("Synopsis") or "").split()) or None,
        classification=_classification(kind),
        subjects=tuple(sorted(subjects)),
        introduced_on=min((a.acted_on for a in acts), default=None),
        session_law_cite=f"Chapter {int(m[1])}" if m else None,
        actions=acts,
        versions=versions(rows),
        sponsors=sponsors(record, origin),
        votes=votes(rows, sheets),
        hearings=hearings(record, key, origin),
        fiscal_links=() if page is None else fiscal_links(page, code),
        simple_resolution=kind in ("HS", "SR"),
        # Maryland's sessions are annual: a bill short of final passage at sine die dies. A
        # special session's bills are kept open; it has no fixed length.
        session_ended=code.upper().endswith("RS") and today > sine_die,
    )
