"""Delaware General Assembly pages and JSON into BillSnapshots (K-143, decision 0186).

Everything comes from `legis.delaware.gov`, the General Assembly's own site (no robots.txt; it
redirects to the site's 404 page). Its grids are Kendo grids that load JSON by POST, with the
query in the URL; each POST here sends the same empty Kendo form (`KENDO_FORM`).

* Change lists: the eight stage RSS feeds named on `/RSSFeeds` (their links change with each
  General Assembly, so they are read from the page), and the day's Daily Record page, whose
  grids carry their rows inline. Two of its grids list committees only; their bills come from
  `/json/DailyRecords/GetDailyCommitteeReports` and `GetCommitteeAssignmentWorkflow`.
* The full list: `/json/AllLegislation/GetAllLegislation`, 20 rows a page, for the backfill.
* A bill: `/BillDetail?LegislationId=N` (fields, sponsors, text links, and the links between a
  bill and its substitutes), `GetRecentReportsByLegislationId` (the actions),
  `GetVotingReportsByLegislationId` (its roll calls), and `GetRollCallVoteByRollCallId` (each
  member's vote).

A substitute ("HS 1 for HB 356") is the committee's replacement text, so it is a version of the
bill it replaces, as Washington's S prefix is (rule 6): HB 356 and HS 1 for HB 356 are one bill,
keyed HB 356, with both members' actions, votes and texts. An amendment ("HA 1 to SB 233") is
not a bill: a change to it re-reads the bill it amends.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.de_legis.fiscal import fiscal_links, version_of
from kestrel_ingest.backfill.seed import ordinal
from kestrel_ingest.pipeline.adapter import RawObject
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "de-legis"
DE = "ocd-jurisdiction/country:us/state:de/government"
TZ = "America/New_York"
ZONE = ZoneInfo(TZ)
BASE = "https://legis.delaware.gov"
RSS_PAGE = f"{BASE}/RSSFeeds"
ALL_PAGE = f"{BASE}/AllLegislation"
ROLL_URL = f"{BASE}/json/RollCall/GetRollCallVoteByRollCallId"
KENDO_FORM = b"sort=&group=&filter="
FORM_TYPE = "application/x-www-form-urlencoded"
PAGE_SIZE = 20  # GetAllLegislation's own page size; it ignores a larger pageSize
LOWER, UPPER = "de-lower", "de-upper"

# --- URLs ---------------------------------------------------------------------------------------


def daily_url(day: date) -> str:
    return f"{BASE}/DailyRecords/Detail?date={day:%Y%m%d}"


def _report_date(day: date) -> str:
    return quote(f"{day.month}/{day.day}/{day.year} 12:00:00 AM")


def committee_url(kind: str, committee_id: int, day: date) -> str:
    """`kind` is 'report' (bills a committee reported out that day) or 'assignment' (bills
    assigned to it)."""
    action = "GetDailyCommitteeReports" if kind == "report" else "GetCommitteeAssignmentWorkflow"
    return (
        f"{BASE}/json/DailyRecords/{action}?committeeId={committee_id}"
        f"&reportDate={_report_date(day)}"
    )


def all_legislation_url(ga: int, page: int) -> str:
    return (
        f"{BASE}/json/AllLegislation/GetAllLegislation?page={page}&pageSize={PAGE_SIZE}"
        f"&selectedGA%5B0%5D={ga}&coSponsorCheck=false"
    )


def bill_url(legislation_id: int) -> str:
    return f"{BASE}/BillDetail?LegislationId={legislation_id}"


def actions_url(legislation_id: int) -> str:
    return f"{BASE}/json/BillDetail/GetRecentReportsByLegislationId?legislationId={legislation_id}"


def votes_url(legislation_id: int) -> str:
    return f"{BASE}/json/BillDetail/GetVotingReportsByLegislationId?legislationId={legislation_id}"


def roll_url(roll_call_id: int) -> str:
    return f"{ROLL_URL}?rollCallId={roll_call_id}"


# --- General Assembly ---------------------------------------------------------------------------


def ga_years(ga: int) -> tuple[int, int]:
    """The 153rd General Assembly is 2025-2026; each one is two years."""
    first = 2 * ga + 1719
    return first, first + 1


def ga_name(ga: int) -> str:
    first, second = ga_years(ga)
    return f"{ordinal(ga)} General Assembly ({first}-{second})"


def ga_dates(ga: int) -> tuple[date, date]:
    """The regular sessions run from the second Tuesday of January of the first year to June 30
    of the second (Delaware Constitution, art. II, s. 4). The interim between the two years is
    inside these dates; a special session after June 30 is not."""
    first, second = ga_years(ga)
    jan1 = date(first, 1, 1)
    first_tuesday = 1 + (1 - jan1.weekday()) % 7
    return date(first, 1, first_tuesday + 7), date(second, 6, 30)


def current_ga(page: bytes) -> int:
    """The General Assembly the All Legislation page selects by default: the current one."""
    m = re.search(rb'id="SelectedGeneralAssemblyId"[^>]*value="(\d+)"', page)
    if not m:
        raise ValueError("no SelectedGeneralAssemblyId on the All Legislation page")
    return int(m[1])


# --- Bill codes ---------------------------------------------------------------------------------

# A bill's own code: HB, SB, HCR, SCR, HJR, SJR, HR, SR and a number.
_BASE_CODE = re.compile(r"\b([HS](?:B|CR|JR|R)) (\d+)$")


@dataclass(frozen=True)
class BillCode:
    bill_type: str
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"

    @property
    def chamber_id(self) -> str:
        return LOWER if self.bill_type.startswith("H") else UPPER


def base_code(display: str) -> BillCode | None:
    """The bill a display text belongs to: 'SB 27 w/ SA 2 + HA 1' -> SB 27, 'HS 1 for HB 356'
    -> HB 356, 'HA 1 to HS 1 for HB 404' -> HB 404. None for anything else (a nomination)."""
    text = " ".join(display.split()).split(" w/ ")[0]
    m = _BASE_CODE.search(text)
    return BillCode(m[1], int(m[2])) if m else None


def family_key(ga: int, code: BillCode) -> str:
    """The snapshot's source_key, and the cursor's key for a bill and its substitutes."""
    return f"{ga}/{code.identifier}"


# --- Change lists -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """One row of a change list: a legislation id, the text the list shows for it, and a
    signature that moves when the row does."""

    key: str  # the cursor key: '<list>:<legislation id>'
    legislation_id: int
    display: str
    signature: str


def _sig(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def feed_links(page: bytes) -> list[str]:
    """The stage feeds the RSS page links to, as absolute URLs, in page order."""
    found: list[str] = []
    for m in re.finditer(rb'href="(/RSSFeeds/[A-Za-z]+)"', page):
        url = BASE + m[1].decode()
        if url not in found:
            found.append(url)
    return found


_ITEM = re.compile(rb"<item\b.*?</item>", re.S)
_ITEM_ID = re.compile(rb"(?i)legislationid=(\d+)|/BillDetail/(\d+)")
_ITEM_TITLE = re.compile(rb"<title>(.*?)</title>", re.S)


def feed_changes(feed_url: str, body: bytes) -> list[Change]:
    """Each feed item that links to a bill. The feeds are empty between two General Assemblies,
    so the item shape is read loosely: any link to a bill detail page names the bill."""
    name = feed_url.rsplit("/", 1)[-1]
    out: list[Change] = []
    for item in _ITEM.findall(body):
        m = _ITEM_ID.search(item)
        if not m:
            continue
        legislation_id = int(m[1] or m[2])
        t = _ITEM_TITLE.search(item)
        title = html.unescape(t[1].decode("utf-8", "replace")).strip() if t else ""
        out.append(
            Change(
                f"rss-{name}:{legislation_id}",
                legislation_id,
                title,
                _sig(item.decode("utf-8", "replace")),
            )
        )
    return out


_GRID = re.compile(r'jQuery\("#(\w+)"\)\.kendoGrid\(')


def _grids(page: str) -> dict[str, list[dict[str, Any]]]:
    """Each grid's inline rows, by grid id. A grid without inline rows is left out."""
    decoder = json.JSONDecoder()
    out: dict[str, list[dict[str, Any]]] = {}
    starts = [(m.group(1), m.end()) for m in _GRID.finditer(page)]
    for i, (name, start) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(page)
        at = page.find('"data":{"Data":', start, end)
        if at < 0:
            continue
        data, _ = decoder.raw_decode(page, at + len('"data":'))
        out[name] = list(data["Data"])
    return out


@dataclass(frozen=True)
class DailyRecord:
    changes: list[Change]
    reports: list[int]  # committees that reported bills that day
    assignments: list[int]  # committees bills were assigned to that day


def _row_change(prefix: str, row: dict[str, Any]) -> Change | None:
    legislation_id = row.get("LegislationId") or row.get("LegislationID")
    if not legislation_id:
        return None
    display = row.get("LegislationDisplayText") or row.get("LegislationDisplayCode") or ""
    status = row.get("CurrentStatus") or row.get("LegislationStatusName") or ""
    return Change(
        f"{prefix}:{legislation_id}",
        int(legislation_id),
        display,
        _sig(display, status, row.get("StepStartedDateTime"), row.get("StepEndedDateTime")),
    )


def daily_record(body: bytes) -> DailyRecord:
    page = body.decode("utf-8", "replace")
    changes: list[Change] = []
    reports: list[int] = []
    assignments: list[int] = []
    for name, rows in _grids(page).items():
        grid = name.removeprefix("DailyRecordGrid")
        if grid.endswith("CommitteeReport"):
            reports += [int(r["CommitteeId"]) for r in rows if r.get("CommitteeId")]
        elif grid.endswith("Assignments"):
            assignments += [int(r["CommitteeId"]) for r in rows if r.get("CommitteeId")]
        else:
            changes += [c for r in rows if (c := _row_change(f"daily-{grid}", r)) is not None]
    return DailyRecord(changes, sorted(set(reports)), sorted(set(assignments)))


def committee_changes(kind: str, committee_id: int, body: bytes) -> list[Change]:
    rows = _rows(body)
    prefix = f"{kind}-{committee_id}"
    return [c for r in rows if (c := _row_change(prefix, r)) is not None]


@dataclass(frozen=True)
class ListedBill:
    legislation_id: int
    display: str
    code: BillCode


def all_legislation(body: bytes) -> tuple[int, list[ListedBill]]:
    """The list's total row count, and the page's bills. A substitute is listed too, but its
    bill is the one it replaces, so only rows without a substitute parent are kept.

    A bill with amendments shows them in its display text ('HB 472 w/ HA 1'); its number
    ('HB 472') is the bill. Until K-493 the row was kept only when the whole display text was
    the code, which dropped every amended bill from the backfill (decision 0543)."""
    doc = json.loads(body)
    bills: list[ListedBill] = []
    for r in doc.get("Data") or []:
        if r.get("SubstituteParentLegislationDisplayCode") or r.get(
            "AmendmentParentLegislationDisplayCode"
        ):
            continue
        display = r.get("LegislationDisplayCode") or ""
        number = " ".join((r.get("LegislationNumber") or display.split(" w/ ")[0]).split())
        code = base_code(number)
        if code is not None and number == code.identifier:
            bills.append(ListedBill(int(r["LegislationId"]), display, code))
    return int(doc.get("Total") or 0), bills


# --- Bill detail page ---------------------------------------------------------------------------


def _text(fragment: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", fragment)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in s.split("\n")]
    return "\n".join(line for line in lines if line).strip()


@dataclass(frozen=True)
class Sponsor:
    name: str
    kind: str  # 'primary' or 'cosponsor'
    chamber_id: str | None
    member_id: str | None  # the site's personId, when the link carries one


@dataclass(frozen=True)
class TextLink:
    key: str
    label: str
    url: str


@dataclass(frozen=True)
class BillPage:
    legislation_id: int
    heading: str  # 'House Substitute 1 for House Bill 356'
    ga: int
    status: str
    ga_ended: bool
    is_amendment: bool
    introduced_on: date | None
    parent_ids: tuple[int, ...]
    substitute_ids: tuple[int, ...]
    sponsors: tuple[Sponsor, ...]
    long_title: str | None
    synopsis: str | None
    volume_chapter: str | None
    texts: tuple[TextLink, ...] = field(default_factory=tuple)


def parse_us_date(text: str) -> date:
    """'1/3/25' or '1/3/2025'."""
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{2,4})", text)
    if not m:
        raise ValueError(f"not a date: {text!r}")
    year = int(m[3])
    return date(year + 2000 if year < 100 else year, int(m[1]), int(m[2]))


def _groups(page: str) -> dict[str, str]:
    """The page's label and value pairs ('Introduced on' -> '<div ...>1/3/25</div>')."""
    out: dict[str, str] = {}
    for chunk in page.split('<div class="info-group">')[1:]:
        m = re.search(r'<label class="info-label">(.*?)</label>(.*)', chunk, re.S)
        if m:
            label = _text(re.sub(r"<span class=\"bi .*?</span>", "", m[1], flags=re.S))
            out.setdefault(label.rstrip(":").strip(), m[2])
    return out


_CHAMBER_LINK = (
    (re.compile(r"senate(?:dems|gop)\.delaware\.gov"), UPPER),
    (re.compile(r"house(?:dems|gop)\.delaware\.gov"), LOWER),
)


def _sponsors(fragment: str, kind: str, default_chamber: str | None) -> list[Sponsor]:
    """Names and links in page order. 'Reps.' and 'Sen.' mark the chamber of the names after
    them; a caucus site's link marks it too."""
    out: list[Sponsor] = []
    chamber = default_chamber
    for m in re.finditer(
        r"<span>\s*(Reps?\.|Sens?\.)\s*</span>|<a href=\"([^\"]*)\"[^>]*>(.*?)</a>", fragment, re.S
    ):
        if m[1]:
            chamber = LOWER if m[1].startswith("Rep") else UPPER
            continue
        href, name = m[2], _text(m[3])
        if not name:
            continue
        own = next((c for rx, c in _CHAMBER_LINK if rx.search(href)), None)
        pid = re.search(r"personId=(\d+)", href)
        out.append(Sponsor(name, kind, own or chamber, pid[1] if pid else None))
    return out


def parse_bill_page(legislation_id: int, body: bytes) -> BillPage:
    page = body.decode("utf-8", "replace")
    h2 = re.search(r"<h2>(.*?)</h2>\s*<h5>(.*?)</h5>", page, re.S)
    if not h2:
        raise ValueError(f"no bill heading on BillDetail {legislation_id}")
    heading, ga_text = _text(h2[1]), _text(h2[2])
    ga = re.match(r"(\d+)", ga_text)
    if not ga:
        raise ValueError(f"no General Assembly on BillDetail {legislation_id}: {ga_text!r}")
    g = _groups(page)

    def value(label: str) -> str | None:
        v = g.get(label)
        if v is None:
            return None
        v = v.split('<div class="popupWarning">')[0]
        return _text(v) or None

    def links(label: str) -> tuple[int, ...]:
        v = g.get(label, "")
        v = v.split("</div>")[0]
        return tuple(int(x) for x in re.findall(r'href="/BillDetail/(\d+)"', v))

    introduced = value("Introduced on")
    status = value("Status") or ""
    origin = (
        LOWER if heading.startswith("House") else UPPER if heading.startswith("Senate") else None
    )
    sponsors: list[Sponsor] = []
    for label, kind in (
        ("Primary Sponsor", "primary"),
        ("Additional Sponsor(s)", "cosponsor"),
        ("Co-Sponsor(s)", "cosponsor"),
    ):
        fragment = g.get(label, "").split('<div class="info-group">')[0]
        sponsors += _sponsors(fragment, kind, origin if kind == "primary" else None)
    texts: list[TextLink] = []
    for m in re.finditer(
        r'href="(/json/BillDetail/GenerateHtmlDocument(?:Engrossment)?\?[^"]+)"', page
    ):
        url = BASE + html.unescape(m[1])
        q = dict(re.findall(r"(\w+)=([^&]*)", html.unescape(m[1]).split("?", 1)[1]))
        if "engrossmentId" in q:
            texts.append(TextLink(f"engrossment/{q['engrossmentId']}", "Engrossed", url))
        else:
            texts.append(
                TextLink(
                    f"doc/{q.get('legislationId')}/{q.get('docTypeId')}",
                    q.get("legislationName") or heading,
                    url,
                )
            )
    return BillPage(
        legislation_id=legislation_id,
        heading=heading,
        ga=int(ga[1]),
        status=status,
        ga_ended="The General Assembly has ended" in page,
        is_amendment=bool(re.search(r"\bAmendment \d+ to\b", heading)),
        introduced_on=parse_us_date(introduced) if introduced else None,
        parent_ids=links("View Parent Bill"),
        substitute_ids=links("View Substitute"),
        sponsors=tuple(sponsors),
        long_title=value("Long Title"),
        synopsis=value("Original Synopsis"),
        volume_chapter=value("Volume:Chapter"),
        texts=tuple(dict.fromkeys(texts)),
    )


# --- Actions ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Action:
    action_id: int
    acted_on: date
    description: str


def _rows(body: bytes) -> list[dict[str, Any]]:
    """A grid's rows. The site answers an empty body, not an empty grid, for a bill with no
    roll calls."""
    if not body.strip():
        return []
    return list(json.loads(body).get("Data") or [])


def parse_actions(body: bytes) -> list[Action]:
    rows = _rows(body)
    return [
        Action(
            int(r["LegislationActionLogId"]),
            parse_us_date(r["OccuredAtDateTime"]),
            " ".join(str(r["ActionDescription"]).split()),
        )
        for r in rows
    ]


_ACTION_CHAMBER = re.compile(r"\b(?:in|by|from|to) (?:the )?(House|Senate)\b", re.I)
_AMENDMENT = re.compile(r"^Amendment ([HS])A \d+\b")
_ASSIGNED = re.compile(r"Assigned to (.+?) Committee in (?:House|Senate)")
_REPORTED = re.compile(r"Reported Out of Committee \((.+?)\)")


def action_chamber(description: str) -> str | None:
    """The chamber the description names: 'in Senate', 'By House', 'Passed In House'. An
    amendment's own action belongs to its chamber (an SA is the Senate's). The Governor's
    actions have none."""
    m = _ACTION_CHAMBER.search(description)
    if m:
        return LOWER if m[1].lower() == "house" else UPPER
    a = _AMENDMENT.match(description)
    if a:
        return LOWER if a[1] == "H" else UPPER
    return None


# The bill's own history repeats each action of its substitute with the substitute's name in
# front: 'HS 2 for HB 151 - Passed By House. Votes: 28 YES 13 NO'.
_SUBSTITUTE_PREFIX = re.compile(r"^[HS]S \d+ for [HS](?:B|CR|JR|R) \d+ - ")


def classify(description: str) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one action, from the site's fixed phrases."""
    d = _SUBSTITUTE_PREFIX.sub("", description).lower()
    if d.startswith("amendment "):
        tail = d.split(" - ", 1)[-1]
        if "introduced" in tail:
            return ("amendment-introduction",)
        if tail.startswith("passed") or "adopted" in tail:
            return ("amendment-passage",)
        if "stricken" in tail or "withdrawn" in tail:
            return ("amendment-withdrawal",)
        if "defeated" in tail or "failed" in tail:
            return ("amendment-failure",)
        if "tabled" in tail or "laid on table" in tail:
            return ("amendment-deferral",)
        return ()
    c: list[ActionClass] = []
    if d.startswith("substituted in") or "in lieu of" in d:
        c.append("substitution")
    if d.startswith("introduced"):
        c.append("introduction")
    if "assigned to" in d and "committee" in d:
        c.append("referral-committee")
    if d.startswith("reported out of committee"):
        c.append("committee-passage")
    if d.startswith("passed by") or d.startswith("passed in"):
        c.append("passage")
    if d.startswith("defeated") or d.startswith("failed"):
        c.append("failure")
    if d.startswith("stricken"):
        c.append("withdrawal")
    if "signed by governor" in d:
        c.append("executive-signature")
    elif "vetoed by governor" in d or d.startswith("veto"):
        c.append("executive-veto")
    elif "without signature" in d or "became law" in d:
        c.append("became-law")
    return tuple(c)


def action_snaps(actions: list[Action]) -> list[ActionSnap]:
    """The actions in date order. A passage in a chamber that already passed the bill is its
    agreement to the other chamber's amendments: concurrence, not a second passage."""
    out: list[ActionSnap] = []
    passed: set[str] = set()
    for a in sorted(actions, key=lambda a: (a.acted_on, a.action_id)):
        chamber = action_chamber(a.description)
        kinds = list(classify(a.description))
        if "passage" in kinds and chamber is not None:
            if chamber in passed:
                kinds[kinds.index("passage")] = "concurrence"
            passed.add(chamber)
        actor = "chamber"
        ref = None
        if "executive-signature" in kinds or "executive-veto" in kinds or "became-law" in kinds:
            actor, chamber = "executive", None
        elif (m := _REPORTED.search(a.description)) is not None:
            actor, ref = "committee", m[1]
        elif (m := _ASSIGNED.search(a.description)) is not None:
            ref = m[1]
        elif chamber is None:
            actor = "other"
        out.append(
            ActionSnap(
                acted_on=a.acted_on,
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=a.description,
                classification=tuple(kinds),
                committee_ref=ref,
            )
        )
    return out


# --- Votes --------------------------------------------------------------------------------------

_MS_DATE = re.compile(r"/Date\((-?\d+)\)/")


def ms_time(value: str) -> datetime:
    m = _MS_DATE.match(value)
    if not m:
        raise ValueError(f"not a /Date()/ time: {value!r}")
    return datetime.fromtimestamp(int(m[1]) / 1000, UTC)


@dataclass(frozen=True)
class RollCall:
    roll_call_id: int
    taken_at: datetime
    chamber_id: str
    result: str  # 'Passed', 'Defeated'
    requirement: str  # 'SM'
    counts: dict[str, int] | None  # None for a voice vote: the site prints no totals


_TOTALS = ("YesTotal", "NoTotal", "NotVotingTotal", "AbsentTotal", "ConflictTotal")


def parse_votes(body: bytes) -> list[RollCall]:
    rows = _rows(body)
    out: list[RollCall] = []
    for r in rows:
        if not r.get("RollCallId") or r.get("LegislationId") is None:
            continue
        out.append(
            RollCall(
                roll_call_id=int(r["RollCallId"]),
                taken_at=ms_time(r["TakenAtDateTime"]),
                chamber_id=LOWER if r.get("ChamberName") == "House" else UPPER,
                result=str(r.get("RollCallResultTypeName") or ""),
                requirement=str(r.get("VoteRequirementCode") or ""),
                counts=None
                if all(r.get(k) is None for k in _TOTALS)
                else {
                    "yes": int(r.get("YesTotal") or 0),
                    "no": int(r.get("NoTotal") or 0),
                    # The site counts a declared conflict as not voting too (roll call 57775:
                    # 33 yes, 7 no, 1 conflict, 1 not voting, 41 members).
                    "not_voting": int(r.get("NotVotingTotal") or 0),
                    "absent": int(r.get("AbsentTotal") or 0),
                },
            )
        )
    return out


# Each member's vote, by the site's code (option number in brackets): Y (1) yes, N (2) no, X (3)
# not voting, C (4) conflict, A (5) absent, V vacant. Yes maps to aye and No to nay (rule 9). A
# declared conflict is not a vote, and the site counts it as not voting; a vacant seat has no
# member and no cast.
_CASTS: dict[str, CastPosition | None] = {
    "Y": "aye",
    "N": "nay",
    "X": "not_voting",
    "C": "not_voting",
    "A": "absent",
    "V": None,
}

# The site's vote requirement codes: SM is a simple majority of the members elected (Delaware
# Constitution, art. II, s. 10); 2/3 and 3/5 are of the members elected too.
THRESHOLDS = {
    "SM": "majority_elected",
    "2/3": "two_thirds_elected",
    "3/5": "three_fifths_elected",
}


def parse_roll(body: bytes) -> list[tuple[str, CastPosition]]:
    """Each member's short name and position. Raises on a vote code this table lacks, so a new
    code is read by a person before it is stored."""
    model = json.loads(body).get("Model") or {}
    out: list[tuple[str, CastPosition]] = []
    for m in model.get("AssemblyMemberVotes") or []:
        code = str(m.get("SelectVoteTypeCode") or "")
        if code not in _CASTS:
            raise ValueError(f"unknown Delaware vote code {code!r}")
        position = _CASTS[code]
        if position is not None:
            out.append((" ".join(str(m["ShortName"]).split()), position))
    return out


def vote_snap(
    roll: RollCall,
    casts: list[tuple[str, CastPosition]],
    actions: list[ActionSnap],
    identifier: str,
) -> VoteSnap:
    """The motion is the action of the same day and chamber that printed the count ('Passed By
    Senate. Votes: 21 YES'), else the bill's passage."""
    voted_on = roll.taken_at.astimezone(ZONE).date()
    match = next(
        (
            a
            for a in actions
            if a.acted_on == voted_on
            and a.chamber_id == roll.chamber_id
            and "Votes:" in a.description
            and not a.description.startswith("Amendment ")
        ),
        None,
    )
    motion = match.description.split(". Votes:")[0] if match else f"{identifier} passage"
    kind = "concurrence" if match and "concurrence" in match.classification else "passage"
    result = {"passed": "pass", "defeated": "fail", "failed": "fail"}.get(roll.result.lower())
    return VoteSnap(
        source_key=f"{SOURCE}/rollcall/{roll.roll_call_id}",
        chamber_id=roll.chamber_id,
        voted_on=voted_on,
        voted_at=roll.taken_at,
        motion=motion,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=THRESHOLDS.get(roll.requirement, "other"),  # type: ignore[arg-type]
        result=result,  # type: ignore[arg-type]
        record_kind="roll_call" if roll.counts is not None or casts else "voice",
        reported_counts={k: v for k, v in (roll.counts or {}).items() if v},
        casts=tuple(CastSnap(name_raw=n, position=p) for n, p in casts),
    )


# --- The snapshot -------------------------------------------------------------------------------


def _part(raw: RawObject, name: str) -> bytes | None:
    for p in raw.parts:
        if p.name == name:
            return p.body
    return None


def _classification(bill_type: str) -> tuple[str, ...]:
    if bill_type.endswith("CR"):
        return ("concurrent resolution",)
    if bill_type.endswith("JR"):
        return ("joint resolution",)
    if bill_type.endswith("R"):
        return ("resolution",)
    return ("bill",)


def _law_cite(volume_chapter: str | None) -> str | None:
    m = re.match(r"\s*(\d+):(\d+)", volume_chapter or "")
    return f"{m[1]} Del. Laws c. {m[2]}" if m else None


def family_members(raw: RawObject) -> list[BillPage]:
    """The bill and its substitutes, bill first, then by introduction. Amendment pages read on
    the way up are left out."""
    pages = [
        parse_bill_page(int(p.name.split("/", 1)[1]), p.body)
        for p in raw.parts
        if p.name.startswith("page/")
    ]
    members = [pg for pg in pages if not pg.is_amendment]
    members.sort(
        key=lambda pg: (bool(pg.parent_ids), pg.introduced_on or date.max, pg.legislation_id)
    )
    return members


def family_snapshot(raw: RawObject) -> BillSnapshot | None:
    """One bill from a family's parts: `page/<id>` for each page read, and `actions/<id>`,
    `votes/<id>` and `roll/<id>` for each member (the bill and its substitutes). The latest
    member gives the title, synopsis, sponsors and status; the actions, votes and texts are every
    member's. None when the family has no bill page (only amendments were read)."""
    members = family_members(raw)
    if not members:
        return None
    base = members[0]
    code = _heading_code(base.heading)
    latest = members[-1]
    actions: list[Action] = []
    rolls: list[RollCall] = []
    body = _part(raw, f"actions/{base.legislation_id}")
    if body is None:
        raise ValueError(f"the actions of {base.heading} were not read")
    actions += parse_actions(body)
    for pg in members:
        body = _part(raw, f"votes/{pg.legislation_id}")
        if body is not None:
            rolls += parse_votes(body)
    snaps = action_snaps(list({a.action_id: a for a in actions}.values()))
    votes = []
    for roll in sorted({r.roll_call_id: r for r in rolls}.values(), key=lambda r: r.taken_at):
        body = _part(raw, f"roll/{roll.roll_call_id}")
        if body is None:
            raise ValueError(f"roll call {roll.roll_call_id} was not read")
        votes.append(vote_snap(roll, parse_roll(body), snaps, code.identifier))
    versions: list[VersionSnap] = []
    for pg in members:
        for t in pg.texts:
            versions.append(
                VersionSnap(
                    source_version_key=t.key,
                    version_label=t.label,
                    version_date=pg.introduced_on if t.key.startswith("doc/") else None,
                    url=t.url,
                    media_type="text/html",
                )
            )
    fiscal: dict[str, FiscalLinkSnap] = {}
    for pg in members:  # the bill's statements, then each substitute's (K-468)
        page = _part(raw, f"page/{pg.legislation_id}")
        for link in fiscal_links(page or b"", pg.ga, version_of(pg.heading)):
            fiscal.setdefault(link.source_key, link)
    sponsors = [
        SponsorSnap(
            name_raw=s.name,
            kind=s.kind,  # type: ignore[arg-type]
            ordinal=i + 1,
            chamber_id=s.chamber_id,
            source_member_id=s.member_id,
        )
        for i, s in enumerate(latest.sponsors)
    ]
    resolution = code.bill_type in ("HR", "SR")
    return BillSnapshot(
        source=SOURCE,
        source_key=family_key(base.ga, code),
        jurisdiction_id=DE,
        session_identifier=str(base.ga),
        bill_type=code.bill_type,
        base_number=code.base_number,
        identifier=code.identifier,
        origin_chamber_id=code.chamber_id,
        title=latest.long_title or base.long_title or latest.heading,
        description=latest.synopsis,
        classification=_classification(code.bill_type),
        introduced_on=base.introduced_on,
        session_law_cite=_law_cite(latest.volume_chapter),
        actions=tuple(snaps),
        versions=tuple(versions),
        sponsors=tuple(sponsors),
        votes=tuple(votes),
        simple_resolution=resolution,
        session_ended=latest.ga_ended,
        fiscal_links=tuple(fiscal.values()),
    )


_HEADING_TYPES = {
    "House Bill": "HB",
    "Senate Bill": "SB",
    "House Concurrent Resolution": "HCR",
    "Senate Concurrent Resolution": "SCR",
    "House Joint Resolution": "HJR",
    "Senate Joint Resolution": "SJR",
    "House Resolution": "HR",
    "Senate Resolution": "SR",
}
_HEADING = re.compile(r"(" + "|".join(sorted(_HEADING_TYPES, key=len, reverse=True)) + r") (\d+)$")


def _heading_code(heading: str) -> BillCode:
    """'House Substitute 1 for House Bill 356' -> HB 356."""
    m = _HEADING.search(" ".join(heading.split()))
    if not m:
        raise ValueError(f"not a Delaware bill heading: {heading!r}")
    return BillCode(_HEADING_TYPES[m[1]], int(m[2]))


def session_row(ga: int) -> tuple[str, str, date, date]:
    """core.sessions identifier, name, start and end for a General Assembly."""
    start, end = ga_dates(ga)
    return str(ga), ga_name(ga), start, end
