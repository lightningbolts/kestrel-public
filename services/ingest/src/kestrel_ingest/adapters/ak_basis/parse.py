"""BASIS payloads to BillSnapshots (K-136, decision 0240).

A bill payload (`basis.bill_query`) holds one bill with its actions, roll calls, sponsors, and
versions. What each part becomes:

* **Bill.** `BillNumber` is fixed width with the number right-aligned ('HB   1', 'HB1001',
  'HSCR 1'); the key is the type and the number (rule 6) in the Legislature's numbering session
  ('34' for the 34th Legislature, 2025 to 2026, as Open States names it). The title is the
  short title; the full "An Act ..." title is the description.
* **Actions.** One per action line, dated by its journal date (`JrnDate`, the date the source
  gives; Alaska's journal is the record of each floor day). They are in journal order: by date,
  then the source's own sequence (`Seq`), which stays out of the action hash (rule 8). The class
  comes from the action code (`CLASSES`); a code not listed there gets no class.
* **Roll calls.** BASIS lists one cast per member per vote (`VoteNum` 'H0235'). The House is 40
  members and the Senate 20. Casts are Y, N, E (excused), and A (absent). The counts are the
  tally the matching action line prints ("PASSED Y23 N17", "N36 E4"; '-' is zero): the line on
  the vote's day, in its chamber, whose tally the casts add up to. A roll call no line matches
  (a veto override is one joint-session line for two chamber roll calls) keeps no counts and no
  result.
* **Sponsors.** Prime sponsors are primary, the rest cosponsors; a committee sponsors by name.
* **Versions.** One per version letter, linked to the bill text page
  (`/basis/Bill/Text/<session>?Hsid=HB0010A`). The API's own PDF links sit under `/PDF/`, which
  the site's robots.txt disallows, so they are not used.

Member codes ('ALR') are kept as the source's member id on casts and sponsors, so a later roster
load can link them (decision 0102).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ak_basis.basis import ShapeChanged, bills_of, decode
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ak-basis"
AK = jurisdiction_id(BY_ABBR["ak"])
TZ = "America/Juneau"
LOWER, UPPER = "ak-lower", "ak-upper"
CHAMBERS = {"H": LOWER, "S": UPPER}
TEXT_PAGE = "https://www.akleg.gov/basis/Bill/Text/{session}?Hsid={hsid}"
FIRST_LEGISLATURE_YEAR = 1957  # the 34th Legislature convened in 2025: (2025 - 1957) / 2


def legislature(today: date) -> int:
    """The Legislature sitting on a day: the 34th for 2025 and 2026, the 35th from 2027."""
    start = today.year if today.year % 2 else today.year - 1
    return (start - FIRST_LEGISLATURE_YEAR) // 2


# --- bill numbers --------------------------------------------------------------------------

# HB, SB, HJR, SJR, HCR, SCR, HR, SR, and the special concurrent resolutions HSCR and SSCR.
_NUMBER = re.compile(r"^(?P<type>[HS][A-Z]{0,3})\s*(?P<num>[1-9]\d*)$")
SIMPLE_RESOLUTIONS = {"HR", "SR"}


def bill_parts(raw: str) -> tuple[str, int]:
    """('HB', 10) from 'HB  10' or 'HB10'."""
    m = _NUMBER.match(raw.strip())
    if not m:
        raise ShapeChanged(f"not an Alaska bill number: {raw!r}")
    return m["type"], int(m["num"])


def display(raw: str) -> str:
    bill_type, number = bill_parts(raw)
    return f"{bill_type} {number}"


# --- actions -------------------------------------------------------------------------------

_REFERRAL: tuple[ActionClass, ...] = ("referral-committee",)
# Action codes (the source's `Code`) and their Open Civic Data classes. Read from every action
# of the 34th Legislature on 2026-11-26; the texts in the comments are typical.
CLASSES: dict[str, tuple[ActionClass, ...]] = {
    "121": ("filing",),  # PREFILE RELEASED 1/10/25
    "001": ("introduction", "reading-1"),  # READ THE FIRST TIME - REFERRALS
    "091": _REFERRAL,  # STA, FIN
    "003": _REFERRAL,  # REFERRED TO FINANCE
    "006": _REFERRAL,  # FIN REPLACES HSS REFERRAL
    "002": ("committee-passage",),  # STA RPT 3DP 3NR
    "008": ("reading-2",),  # READ THE SECOND TIME
    "009": ("substitution",),  # FIN CS ADOPTED UC
    "122": ("substitution",),  # FIN HCS ADOPTED Y30 N10
    "052": ("substitution",),  # SPONSOR SUBSTITUTE INTRODUCED
    "011": ("amendment-passage",),  # AM NO 1 ADOPTED UC
    "012": ("amendment-passage",),  # AM NO 1 ADOPTED Y23 N17
    "013": ("amendment-failure",),  # AM NO 2 FAILED Y19 N21
    "057": ("amendment-amendment",),  # AM 1 TO AM 1 ADOPTED UC
    "132": ("amendment-deferral",),  # AM NO 28 TABLED Y22 N17 A1
    "016": ("reading-3",),  # READ THE THIRD TIME CSHB 1(STA)
    "020": ("passage",),  # PASSED Y20 N-
    "024": ("passage",),  # PASSED ON RECONSIDERATION Y35 N5
    "026": ("concurrence",),  # CONCUR AM OF (S) Y34 N6
    "033": ("executive-receipt",),  # 3:10 P.M. 6/15/26 TRANSMITTED TO GOVERNOR
    "034": ("executive-signature",),  # SIGNED INTO LAW 4/29 CHAPTER 2 SLA 26
    "035": ("executive-veto-line-item",),  # LINE ITEM VETO AND REDUCTIONS
    "036": ("became-law",),  # LAW W/O GOVERNOR SIGNATURE 5/29 CHAPTER 6 SLA 26
    "038": ("executive-veto",),  # VETOED BY GOVERNOR 6/18/26
    "039": ("veto-override-failure",),  # GOVERNOR VETO SUSTAINED Y33 N27
    "040": ("veto-override-passage",),  # GOVERNOR VETO OVERRIDDEN Y45 N14 E1
    "129": ("became-law",),  # ASSIGNED CHAPTER 5 SLA 25 (after an override)
    "053": ("withdrawal",),  # WITHDRAWN BY SPONSOR
    # Not classed: '060' FAILED PASSAGE. The vote can be rescinded or reconsidered the same day
    # ("RESCIND ACTION Y13 N7", then "PASSED Y13 N7": HB 110 of the 34th Legislature), and a
    # 'failure' class would mark the bill dead (pipeline.stage). A bill that stays failed dies
    # when its Legislature ends (`session_ended`).
}
EXECUTIVE = {"033", "034", "035", "036", "038", "129"}
# "FIN REFERRAL ADDED" is a referral; "FIN REFERRAL REMOVED" and "... WAIVED" are not.
_REFERRAL_ADDED = re.compile(r"\bREFERRAL ADDED\b")
_REPORT = re.compile(r"^(?P<committee>[A-Z&]{2,4}) RPT\b")
_REFERRED = re.compile(r"^REFERRED TO (?P<committee>[A-Z&,' ]+?)\s*$")
_TALLY = re.compile(r"(?<![A-Z0-9])([YNEA])(\d+|-)(?![A-Z0-9])")
_CHAPTER = re.compile(r"\bCHAPTER (\d+) (F?S*SLA \d{2})\b")
_EFFECTIVE = re.compile(r"^EFFECTIVE DATE\(S\) OF LAW (\d{1,2})/(\d{1,2})/(\d{2})\b")
_COUNT_LABELS = {"Y": "yea", "N": "nay", "E": "excused", "A": "absent"}


def classify(code: str, text: str) -> tuple[ActionClass, ...]:
    if code == "004":
        return _REFERRAL if _REFERRAL_ADDED.search(text) else ()
    return CLASSES.get(code, ())


def committee_ref(code: str, text: str) -> str | None:
    """The committee an action's own text names: 'L&C' in 'L&C RPT 6DP', 'FINANCE' in
    'REFERRED TO FINANCE', and the one committee of a one-committee referral list ('FIN')."""
    if code == "002" and (m := _REPORT.match(text)):
        return m["committee"]
    if code == "003" and (m := _REFERRED.match(text)):
        return m["committee"].strip()
    if code == "091" and re.fullmatch(r"[A-Z&]{2,4}", text.strip()):
        return text.strip()
    return None


def tally(text: str) -> dict[str, int] | None:
    """The counts an action line prints: 'PASSED Y23 N17' -> yea 23, nay 17, excused 0,
    absent 0. None when the line prints no aye or nay count."""
    found = {k: (0 if n == "-" else int(n)) for k, n in _TALLY.findall(text)}
    if "Y" not in found and "N" not in found:
        return None
    return {label: found.get(k, 0) for k, label in _COUNT_LABELS.items()}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _date(value: Any, what: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError as e:
        raise ShapeChanged(f"{what}: not a date: {value!r}") from e


def _actions(raw: list[dict[str, Any]]) -> list[tuple[ActionSnap, dict[str, Any]]]:
    rows = []
    for a in raw:
        if not isinstance(a, dict) or "JrnDate" not in a or "Code" not in a:
            raise ShapeChanged("an action has no JrnDate or Code")
        chamber = CHAMBERS.get(str(a.get("Chamber", "")).strip())
        if chamber is None:
            raise ShapeChanged(f"an action has chamber {a.get('Chamber')!r}")
        rows.append((_date(a["JrnDate"], "JrnDate"), int(str(a.get("Seq") or 0) or 0), chamber, a))
    rows.sort(key=lambda r: (r[0], r[1]))
    out = []
    for acted_on, _, chamber, a in rows:
        code = str(a["Code"]).strip()
        text = _text(a.get("Text"))
        out.append(
            (
                ActionSnap(
                    acted_on=acted_on,
                    chamber_id=chamber,
                    actor="executive" if code in EXECUTIVE else "chamber",
                    description=text,
                    classification=classify(code, text),
                    committee_ref=committee_ref(code, text),
                ),
                a,
            )
        )
    return out


# --- roll calls ----------------------------------------------------------------------------

_POSITIONS = {"Y": "aye", "N": "nay", "E": "excused", "A": "absent"}


def _motion(title: str) -> str:
    """'HB 10\\r\\nSecond Reading\\r\\nAmendment No. 1\\r\\n' -> 'Second Reading: Amendment
    No. 1'. The first line names the bill version; a Senate joint-session vote starts with
    'SENATE' instead, and a House one ends with 'HOUSE'."""
    lines = [_text(x) for x in title.replace("\r", "\n").split("\n")]
    lines = [x for x in lines if x and x not in {"HOUSE", "SENATE"}]
    return ": ".join(lines[1:]) or (lines[0] if lines else "Roll call")


def _motion_kind(motion: str) -> str:
    m = motion.lower()
    if "override" in m:
        return "override"
    if "reconsideration" in m:
        return "reconsider"
    if "concur" in m:
        return "concurrence"
    if "amendment" in m:
        return "amendment"
    if "final passage" in m:
        # The Senate's 'Third Reading - Final Passage: Effective Date(s)' is one vote on both.
        return "passage"
    return "other"


def _threshold(kind: str, motion: str) -> str:
    """Passage and concurrence need a majority of the members (Alaska Constitution art. II,
    sec. 14); an effective date clause needs two thirds of them (sec. 18). Anything else is
    left as 'other'."""
    m = motion.lower()
    if "effective date" in m and "final passage" not in m:
        return "two_thirds_elected"
    if kind in {"passage", "concurrence"}:
        return "majority_elected"
    return "other"


def _votes(
    session: int, raw: list[dict[str, Any]], actions: list[tuple[ActionSnap, dict[str, Any]]]
) -> tuple[VoteSnap, ...]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for v in raw:
        if not isinstance(v, dict) or not v.get("VoteNum") or not v.get("VoteDate"):
            raise ShapeChanged("a vote cast has no VoteNum or VoteDate")
        groups.setdefault(str(v["VoteNum"]).strip(), []).append(v)
    # Tally lines by (day, chamber), each used by at most one roll call.
    lines: dict[tuple[date, str], list[tuple[dict[str, int], str]]] = {}
    for snap, _ in actions:
        counts = tally(snap.description)
        if counts is not None and snap.chamber_id is not None:
            lines.setdefault((snap.acted_on, snap.chamber_id), []).append(
                (counts, snap.description)
            )
    out = []
    for num in sorted(groups, key=lambda n: (n[:1], int(re.sub(r"\D", "", n) or 0))):
        casts_raw = groups[num]
        chamber = CHAMBERS.get(num[:1])
        if chamber is None:
            raise ShapeChanged(f"vote {num}: unknown chamber")
        voted_on = _date(casts_raw[0]["VoteDate"], f"vote {num}")
        casts = []
        for c in casts_raw:
            code = str(c.get("Vote", "")).strip()
            if code not in _POSITIONS:
                raise ShapeChanged(f"vote {num}: unknown position {c.get('Vote')!r}")
            member = str(c.get("Member") or "").strip() or None
            casts.append(
                CastSnap(
                    name_raw=_text(c.get("MemberName")) or member or "",
                    position=_POSITIONS[code],  # type: ignore[arg-type]
                    source_member_id=member,
                )
            )
        by_position: Counter[str] = Counter(c.position for c in casts)
        found: tuple[dict[str, int], str] | None = None
        candidates = lines.get((voted_on, chamber), [])
        for i, (counts, _) in enumerate(candidates):
            if all(
                by_position.get(_POSITIONS[k], 0) == counts[n] for k, n in _COUNT_LABELS.items()
            ):
                found = candidates.pop(i)
                break
        motion = _motion(str(casts_raw[0].get("Title") or ""))
        kind = _motion_kind(motion)
        result = None
        if found is not None:
            failed = re.search(r"\bFAILED\b|\bNOT TABLED\b|\bSUSTAINED\b", found[1])
            result = "fail" if failed else "pass"
        out.append(
            VoteSnap(
                source_key=f"{session}/{num}",
                day_seq=int(re.sub(r"\D", "", num)),
                chamber_id=chamber,
                voted_on=voted_on,
                motion=motion,
                motion_kind=kind,  # type: ignore[arg-type]
                threshold=_threshold(kind, motion),  # type: ignore[arg-type]
                result=result,  # type: ignore[arg-type]
                reported_counts=found[0] if found else {},
                casts=tuple(casts),
            )
        )
    return tuple(out)


# --- sponsors and versions -----------------------------------------------------------------


def _sponsors(raw: list[dict[str, Any]]) -> tuple[SponsorSnap, ...]:
    out = []
    for i, s in enumerate(raw, start=1):
        if not isinstance(s, dict):
            raise ShapeChanged("a sponsor is not an object")
        member = s.get("SponsoringMember") or {}
        committee = s.get("SponsoringCommittee") or {}
        if member:
            name = _text(member.get("ShortName")) or _text(member.get("LastName"))
            code = str(member.get("Code") or "").strip() or None
        else:
            name = _text(committee.get("Name")) or _text(s.get("Name"))
            code = None
        if not name:
            continue
        ordinal = int(str(s.get("SponsorSeq") or i).strip() or i)
        out.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if s.get("isPrime") else "cosponsor",
                ordinal=ordinal,
                source_member_id=code,
                chamber_id=CHAMBERS.get(str(s.get("Chamber") or "").strip()),
            )
        )
    return tuple(out)


def _versions(
    session: int, bill_type: str, number: int, raw: list[dict[str, Any]]
) -> tuple[VersionSnap, ...]:
    out = []
    for v in raw:
        letter = str(v.get("VersionLetter") or "").strip()
        if not letter:
            continue
        hsid = f"{bill_type}{number:04d}{letter}"
        intro = v.get("IntroDate")
        out.append(
            VersionSnap(
                source_version_key=f"{session}/{hsid}",
                version_label=_text(v.get("Name")) or f"{bill_type} {number}",
                version_date=_date(intro, "IntroDate") if intro else None,
                url=TEXT_PAGE.format(session=session, hsid=hsid),
                media_type="text/html",
            )
        )
    return tuple(out)


# --- the bill ------------------------------------------------------------------------------


def _list(bill: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = bill.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ShapeChanged(f"{key} is not a list")
    return value


def _effective(actions: Iterable[ActionSnap]) -> date | None:
    for a in actions:
        if m := _EFFECTIVE.match(a.description):
            return date(2000 + int(m[3]), int(m[1]), int(m[2]))
    return None


def _chapter(bill: dict[str, Any], actions: Iterable[ActionSnap]) -> str | None:
    for text in (_text(bill.get("StatusText")), *(a.description for a in actions)):
        if m := _CHAPTER.search(text):
            return f"Chapter {m[1]} {m[2]}"
    return None


def parse_bill(body: bytes, session: int, *, session_ended: bool = False) -> BillSnapshot:
    """The one bill of a bill payload."""
    bills = bills_of(body)
    if len(bills) != 1:
        raise ShapeChanged(f"a bill payload holds {len(bills)} bills")
    return snapshot(bills[0], session, session_ended=session_ended)


def snapshot(bill: dict[str, Any], session: int, *, session_ended: bool = False) -> BillSnapshot:
    raw_number = str(bill["BillNumber"])
    bill_type, number = bill_parts(raw_number)
    if "Actions" not in bill or "Votes" not in bill:
        raise ShapeChanged(f"{raw_number}: the payload has no Actions or Votes list")
    actions = _actions(_list(bill, "Actions"))
    snaps = [a for a, _ in actions]
    title = _text(bill.get("ShortTitle")) or f"{bill_type} {number}"
    full = _text(bill.get("FullTitle")).strip('"').strip() or None
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{bill_type} {number}",
        jurisdiction_id=AK,
        session_identifier=str(session),
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=CHAMBERS[bill_type[0]],
        title=title,
        description=full,
        introduced_on=min((a.acted_on for a in snaps), default=None),
        effective_on=_effective(snaps),
        session_law_cite=_chapter(bill, snaps),
        actions=tuple(snaps),
        versions=_versions(session, bill_type, number, _list(bill, "Versions")),
        sponsors=_sponsors(_list(bill, "Sponsors")),
        votes=_votes(session, _list(bill, "Votes"), actions),
        simple_resolution=bill_type in SIMPLE_RESOLUTIONS,
        session_ended=session_ended,
    )


# --- the change list -----------------------------------------------------------------------


def change_digests(body: bytes) -> dict[str, list[str]]:
    """Per bill ('HB 10'), one digest per action line in a change list payload. The second of
    two identical lines gets its own digest, so a repeat entered later is still new."""
    out: dict[str, list[str]] = {}
    for bill in bills_of(body):
        key = display(str(bill["BillNumber"]))
        seen: Counter[str] = Counter()
        for a in _list(bill, "Actions"):
            line = "\x1f".join(
                str(a.get(k, "")).strip() for k in ("Chamber", "JrnDate", "Code", "Text")
            )
            seen[line] += 1
            digest = hashlib.sha256(f"{line}\x1f{seen[line]}".encode()).hexdigest()[:16]
            out.setdefault(key, []).append(digest)
    return out


def listing(body: bytes) -> list[str]:
    """Every bill ('HB 10') of a bills listing, in the source's order."""
    return [display(str(b["BillNumber"])) for b in bills_of(body)]


# --- session dates -------------------------------------------------------------------------

_MS = re.compile(r"^/Date\((-?\d+)\)/$")


def session_dates(body: bytes) -> list[tuple[str, date, date]]:
    """(title, first day, last day) of each session of a Legislature, from the sessions
    resource. The times are midnight in Juneau ('/Date(1737450000000)/' is 2025-01-21)."""
    basis = decode(body)
    session = basis.get("Session")
    if not isinstance(session, dict) or not isinstance(session.get("SessionDates"), list):
        raise ShapeChanged("no Session.SessionDates")
    out = []
    for d in session["SessionDates"]:
        days = []
        for key in ("StartDate", "EndDate"):
            m = _MS.match(str(d.get(key, "")))
            if not m:
                raise ShapeChanged(f"session date {d.get(key)!r}")
            moment = datetime.fromtimestamp(int(m[1]) / 1000, ZoneInfo(TZ))
            days.append(moment.date())
        out.append((_text(d.get("Title")), days[0], days[1]))
    return out
