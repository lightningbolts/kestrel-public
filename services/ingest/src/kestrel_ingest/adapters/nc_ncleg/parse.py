"""North Carolina General Assembly feeds and pages (ncleg.gov, K-112, decision 0159).

Every source here is the General Assembly's own, keyless, and documented on
`www.ncleg.gov/About/Webservices`:

* **Chamber actions by day**, `www.ncleg.gov/Legislation/Bills/ChamberActionsByDay/<year>/<H|S>/
  <MM-DD-YYYY>/<MM-DD-YYYY>/RSS`: every action one chamber took in a date range, one item per
  action. The item title carries a .NET type name where the bill title should be (`HB 34 -
  <>f__AnonymousDelegate0...`), so the bill comes from the title's leading identifier and the
  link (`/BillLookup/2025/H34`), and the guid (`H34_155775`) is the action's own id. Items carry
  a date only (a midnight pubDate).
* **Last action by year**, `.../LastActionByYear/<year>/All/RSS`: every bill of the session, one
  item each. The backfill's bill list.
* **Bill history**, `webservices.ncleg.gov/BillHistory/<year>/<H34>/RSS`: the bill's title (in
  the channel title) and every action, oldest first, each titled `House Chamber: <action>`.
* **Bill page**, `www.ncleg.gov/BillLookUp/<year>/<H34>`: sponsors, editions (the versions),
  and the bill's roll calls with their counts and transcript links.
* **Roll call transcript**, `www.ncleg.gov/Legislation/Votes/RollCallVoteTranscript/<year>/<H|S>/
  <n>`: the motion, time, counts, and each member's name under the position they took.

The session key is the biennium's first year ('2025' for 2025-2026), as in Open States. The
House numbers all its measures from one sequence (H1 is HR 1, H2 is HB 2), and so does the
Senate, so the link's letter and number name the bill and the identifier gives its type.

Positions say Aye and Nay (rule 9): Ayes are aye and Noes are nay. An excused absence is
absent and an excused vote is excused, as Open States maps them. Dates and times are Eastern
(rule 7). The pages are HTML without a published schema: a page that no longer has the
expected shape raises `ShapeChanged` instead of storing a partial bill.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Literal
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nc_ncleg.fiscal import fiscal_links
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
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

SOURCE = "nc-ncleg"
NC = jurisdiction_id(BY_ABBR["nc"])
TZ = "America/New_York"
WWW = "https://www.ncleg.gov"
WS = "https://webservices.ncleg.gov"
CHAMBERS = {"H": "nc-lower", "S": "nc-upper"}

# The measure types and the words the history feed's title uses for them.
BILL_TYPES = {
    "House Bill": "HB",
    "House Joint Resolution": "HJR",
    "House Resolution": "HR",
    "Senate Bill": "SB",
    "Senate Joint Resolution": "SJR",
    "Senate Resolution": "SR",
}
SIMPLE_RESOLUTIONS = {"HR", "SR"}  # one chamber's own measure: final once that chamber adopts it


class ShapeChanged(ValueError):
    """A feed or page no longer has the shape this parser reads."""


class NotABill(ValueError):
    """A measure type this adapter does not store."""


@dataclass(frozen=True, order=True)
class BillRef:
    letter: str  # 'H' or 'S': the chamber that numbers it
    number: int

    @property
    def code(self) -> str:  # the site's own id: 'H34'
        return f"{self.letter}{self.number}"

    @property
    def chamber_id(self) -> str:
        return CHAMBERS[self.letter]


_CODE = re.compile(r"/BillLookUp/(?P<year>\d{4})/(?P<letter>[HS])(?P<num>[1-9]\d*)\b", re.I)


def bill_ref(text: str) -> BillRef | None:
    m = _CODE.search(text)
    return BillRef(m["letter"].upper(), int(m["num"])) if m else None


# --- URLs ----------------------------------------------------------------------------------------


def _day(d: date) -> str:
    return f"{d:%m-%d-%Y}"


def chamber_actions_url(year: int, letter: str, begin: date, end: date) -> str:
    return (
        f"{WWW}/Legislation/Bills/ChamberActionsByDay/{year}/{letter}/{_day(begin)}/{_day(end)}/RSS"
    )


def listing_url(year: int) -> str:
    return f"{WWW}/Legislation/Bills/LastActionByYear/{year}/All/RSS"


def history_url(year: int, bill: BillRef) -> str:
    return f"{WS}/BillHistory/{year}/{bill.code}/RSS"


def page_url(year: int, bill: BillRef) -> str:
    return f"{WWW}/BillLookUp/{year}/{bill.code}"


def roll_call_url(year: int, letter: str, number: int) -> str:
    return f"{WWW}/Legislation/Votes/RollCallVoteTranscript/{year}/{letter}/{number}"


def session_year(today: date) -> int:
    """The biennium's first year: the General Assembly convenes in January of odd years."""
    return today.year if today.year % 2 else today.year - 1


# --- feeds ---------------------------------------------------------------------------------------


def _local_date(pub: str) -> date:
    moment = parsedate_to_datetime(pub.strip())
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(TZ))
    return moment.astimezone(ZoneInfo(TZ)).date()


def _items(xml: bytes, what: str) -> list[ET.Element]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ShapeChanged(f"{what}: not XML ({e})") from e
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise ShapeChanged(f"{what}: not an RSS channel")
    return channel.findall("item")


@dataclass(frozen=True)
class FeedAction:
    bill: BillRef
    action_id: str  # the guid: 'H34_155775'
    acted_on: date
    description: str


_IDENT = re.compile(r"^\s*(?P<type>[A-Z]{2,3}) (?P<num>[1-9]\d*)\b")


def chamber_actions(xml: bytes) -> list[FeedAction]:
    """The actions in a ChamberActionsByDay feed."""
    out = []
    for item in _items(xml, "chamber actions"):
        link = item.findtext("link") or ""
        guid = (item.findtext("guid") or "").strip()
        bill = bill_ref(link)
        if bill is None or not guid.startswith(f"{bill.code}_"):
            raise ShapeChanged(f"chamber actions: item {guid!r} {link!r}")
        out.append(
            FeedAction(
                bill,
                guid,
                _local_date(item.findtext("pubDate") or ""),
                " ".join((item.findtext("description") or "").split()),
            )
        )
    return out


def listing(xml: bytes) -> list[BillRef]:
    """Every bill in a LastActionByYear feed."""
    bills = set()
    for item in _items(xml, "listing"):
        bill = bill_ref(item.findtext("link") or "")
        if bill is None:
            raise ShapeChanged(f"listing: item {item.findtext('link')!r}")
        bills.add(bill)
    return sorted(bills)


@dataclass(frozen=True)
class History:
    bill_type: str
    number: int
    title: str
    actions: tuple[tuple[date, str | None, str], ...]  # date, chamber id, description


_CHANNEL = re.compile(
    r"^(?P<kind>[A-Za-z ]+?) (?P<num>[1-9]\d*) - (?P<title>.*?)\s*\(\d{4}-\d{4}\)$"
)
_ACTOR = re.compile(r"^(?P<actor>[^:]+?):\s*(?P<desc>.+)$", re.S)


def history(xml: bytes) -> History:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ShapeChanged(f"history: not XML ({e})") from e
    channel = root.find("channel")
    if channel is None:
        raise ShapeChanged("history: no channel")
    head = " ".join((channel.findtext("title") or "").split())
    m = _CHANNEL.match(head)
    if not m:
        raise ShapeChanged(f"history: channel title {head!r}")
    kind = BILL_TYPES.get(m["kind"])
    if kind is None:
        raise NotABill(f"{m['kind']} {m['num']}")
    actions = []
    for item in channel.findall("item"):
        title = " ".join((item.findtext("title") or "").split())
        a = _ACTOR.match(title)
        if not a:
            raise ShapeChanged(f"history: item title {title!r}")
        actor = a["actor"].lower()
        chamber = (
            "nc-lower"
            if actor.startswith("house")
            else "nc-upper"
            if actor.startswith("senate")
            else None
        )
        actions.append((_local_date(item.findtext("pubDate") or ""), chamber, a["desc"]))
    return History(kind, int(m["num"]), m["title"].strip(), tuple(actions))


# --- actions -------------------------------------------------------------------------------------

# The lower-case start of an action, and its Open Civic Data classes. First match wins.
_CLASSES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    ("filed", ("filing",)),
    ("passed 1st reading", ("reading-1",)),
    ("passed 2nd & 3rd reading", ("reading-2", "reading-3", "passage")),
    ("passed 2nd reading", ("reading-2",)),
    ("passed 3rd reading", ("reading-3", "passage")),
    ("failed 2nd reading", ("failure",)),
    ("failed 3rd reading", ("failure",)),
    ("adopted", ("passage",)),
    ("ref to", ("referral-committee",)),
    ("ref. to", ("referral-committee",)),
    ("re-ref", ("referral-committee",)),
    ("reptd fav", ("committee-passage-favorable",)),
    ("reptd unfav", ("committee-passage-unfavorable",)),
    ("concurred in", ("concurrence",)),
    ("amend adopted", ("amendment-passage",)),
    ("amend failed", ("amendment-failure",)),
    ("pres. to gov", ("executive-receipt",)),
    ("signed by gov", ("executive-signature",)),
    ("vetoed", ("executive-veto",)),
    ("veto overridden", ("veto-override-passage",)),
    ("became law", ("became-law",)),
    ("ch. sl", ("became-law",)),
    ("ch. res", ("became-law",)),
)
_EXECUTIVE = {"executive-receipt", "executive-signature", "executive-veto"}

# The first committee a referral names: 'Ref To Com On Rules, Calendar, and Operations of the
# House', 'Re-ref to Health Care.  If fav, re-ref to Rules and Operations of the Senate'.
_REFERRAL = re.compile(
    r"^(?:re-)?ref(?:\.|erred)?\s+(?:to\s+)?(?:the\s+)?(?:com(?:mittee)?\s+on\s+)?(?P<c>.+?)"
    r"(?:[.,;]?\s+if\s+fav.*)?$",
    re.I | re.S,
)


def classify(description: str) -> tuple[ActionClass, ...]:
    d = description.lower()
    for start, classes in _CLASSES:
        if d.startswith(start):
            return classes
    return ()


def committee_named(description: str) -> str | None:
    if "referral-committee" not in classify(description):
        return None
    m = _REFERRAL.match(" ".join(description.split()))
    name = (m["c"] if m else "").strip(" .,;")
    return name or None


def action_snap(acted_on: date, chamber_id: str | None, description: str) -> ActionSnap:
    classes = classify(description)
    actor: Literal["chamber", "executive", "other"] = (
        "executive" if set(classes) & _EXECUTIVE else "chamber" if chamber_id else "other"
    )
    return ActionSnap(
        acted_on=acted_on,
        chamber_id=chamber_id,
        actor=actor,
        description=description,
        classification=classes,
        committee_ref=committee_named(description),
    )


# --- the bill page -------------------------------------------------------------------------------


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


@dataclass(frozen=True)
class VoteRow:
    """One roll call as the bill page lists it."""

    letter: str  # the chamber: 'H' or 'S'
    number: int  # the chamber's roll call number (RCS)
    when: str  # '6/23/2026 4:25 p.m.'
    subject: str
    counts: tuple[int, int, int, int, int]  # aye, no, not voting, excused absence, excused vote
    result: str  # 'PASS', 'FAIL'

    @property
    def key(self) -> str:
        return f"{self.letter}/{self.number}"


@dataclass(frozen=True)
class Page:
    sponsors: tuple[tuple[str, str | None, bool], ...]  # name, member id ('H/646'), primary
    versions: tuple[tuple[str, str, str], ...]  # key ('H34v1'), label, url
    votes: tuple[VoteRow, ...]


_MEMBER = re.compile(r'<a href="/Members/Biography/(?P<c>[HS])/(?P<id>\d+)">(?P<name>[^<]+)</a>')
_EDITION = re.compile(
    r'<a href="(?P<path>/Sessions/\d{4}/Bills/(?:House|Senate)/PDF/(?P<key>[HS]\d+v\d+)\.pdf)">'
    r"(?P<label>[^<]+)</a>"
)
_FIELD = re.compile(
    r'<div class="col-5[^"]*fw-bold[^"]*">\s*(?P<label>[^<:]+):\s*</div>\s*'
    r'<div class="[^"]*">(?P<value>.*?)</div>',
    re.S,
)
_ROLL = re.compile(r"/Legislation/Votes/RollCallVoteTranscript/\d{4}/(?P<c>[HS])/(?P<n>\d+)")
_RCS = re.compile(r"^\[(?P<c>[HS])\]-(?P<n>\d+)$")


def _section(page: str, label: str, end: str) -> str:
    i = page.find(f">{label}</div>")
    if i < 0:
        return ""
    j = page.find(f">{end}</div>", i)
    return page[i : j if j > 0 else len(page)]


def bill_page(body: bytes) -> Page:
    page = body.decode("utf-8", errors="replace")
    if "Bill Lookup" not in page or "misc-info-label" not in page:
        raise ShapeChanged("bill page: no bill details")
    sponsors: list[tuple[str, str | None, bool]] = []
    block = _section(page, "Sponsors:", "Attributes:")
    if not block:
        raise ShapeChanged("bill page: no sponsors row")
    # Primary sponsors come first and end with '(Primary)'; the next group are cosponsors.
    marker = block.find("(Primary)")
    for m in _MEMBER.finditer(block):
        primary = marker >= 0 and m.start() < marker
        sponsors.append((html.unescape(m["name"]).strip(), f"{m['c']}/{m['id']}", primary))
    # The heading links the latest edition under the bill's title; the editions card names each
    # one ('Filed', 'Edition 1'), and its label wins.
    editions: dict[str, tuple[str, str, str]] = {}
    for m in _EDITION.finditer(page):
        editions[m["key"]] = (m["key"], _text(m["label"]), WWW + m["path"])
    versions = sorted(editions.values(), key=lambda v: int(v[0].rsplit("v", 1)[1]))
    votes: dict[str, VoteRow] = {}
    fields: dict[str, str] = {}
    for m in _FIELD.finditer(page):
        label = _text(m["label"])
        if label == "Date":
            fields = {}
        fields[label] = m["value"]
        if label != "Result":
            continue
        roll = _ROLL.search(fields["Result"])
        rcs = _RCS.match(_text(fields.get("RCS#", "")))
        if roll is None or rcs is None:
            continue  # a history row's Votes cell, not a roll call row
        try:
            counts = tuple(
                int(_text(fields[k])) for k in ("Aye", "No", "N/V", "Exc.Abs.", "Exc.Vote")
            )
        except (KeyError, ValueError) as e:
            raise ShapeChanged(f"bill page: roll call {rcs[0]} counts") from e
        row = VoteRow(
            roll["c"],
            int(roll["n"]),
            _text(fields.get("Date", "")),
            _text(fields.get("Subject", "")),
            counts,  # type: ignore[arg-type]
            _text(fields["Result"]).upper(),
        )
        votes[row.key] = row
    linked = {f"{m['c']}/{m['n']}" for m in _ROLL.finditer(page)}
    if linked - set(votes):
        raise ShapeChanged(f"bill page: roll calls {sorted(linked - set(votes))} have no row")
    return Page(tuple(sponsors), tuple(versions), tuple(votes.values()))


# --- roll call transcripts -----------------------------------------------------------------------

_POSITIONS: dict[str, CastPosition] = {
    "ayes": "aye",
    "noes": "nay",
    "not voting": "not_voting",
    "excused absence": "absent",
    "excused vote": "excused",
}
_GROUP = re.compile(
    r'<div class="col-12"><span class="fw-bold">(?P<head>[^<(]+?)\s*\((?P<party>[^)]*)\)</span>'
    r"</div>\s*<div class=\"col-12\">(?P<names>[^<]*)</div>"
)
_STAT = re.compile(r'<span class="fw-bold">(?P<label>[^<]+?):</span>(?P<value>[^<]*)<')
_TIME = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{2}) ([ap])\.m\.$")


def local_time(text: str) -> datetime:
    m = _TIME.match(" ".join(text.split()).lower())
    if not m:
        raise ShapeChanged(f"time {text!r}")
    month, day, year, hour, minute = (int(m[i]) for i in range(1, 6))
    hour = hour % 12 + (12 if m[6] == "p" else 0)
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(TZ))


@dataclass(frozen=True)
class Transcript:
    motion: str
    outcome: str
    when: str
    counts: dict[str, int]  # by position
    casts: tuple[tuple[str, CastPosition], ...]


def transcript(body: bytes) -> Transcript:
    page = body.decode("utf-8", errors="replace")
    if "Roll Call Vote Transcript" not in page:
        raise ShapeChanged("roll call: not a transcript page")
    stats = {_text(m["label"]): _text(m["value"]) for m in _STAT.finditer(page)}
    try:
        counts = {
            "aye": int(stats["Ayes"]),
            "nay": int(stats["Noes"]),
            "not_voting": int(stats["Not Voting"]),
            "absent": int(stats["Excused Absence"]),
            "excused": int(stats["Excused Vote"]),
        }
    except (KeyError, ValueError) as e:
        raise ShapeChanged(f"roll call: counts {stats}") from e
    casts: list[tuple[str, CastPosition]] = []
    for m in _GROUP.finditer(page):
        position = _POSITIONS.get(_text(m["head"]).lower())
        if position is None:
            raise ShapeChanged(f"roll call: position {m['head']!r}")
        names = " ".join(html.unescape(m["names"]).split())
        if names == "None":  # an empty group
            continue
        for name in names.split(";"):
            if name.strip():
                casts.append((name.strip(), position))
    return Transcript(
        stats.get("Vote", ""),
        stats.get("Outcome", ""),
        stats.get("Time", ""),
        counts,
        tuple(casts),
    )


def motion_kind(subject: str) -> str:
    """The kind of motion a roll call subject names: 'Second Reading', 'Amendment 3', 'A1 Warren
    Second Reading' (an amendment), 'M11 Concur', 'Amendment 4 Motion 1 To Table', 'R2 Ruled
    Mat'l C RPT Adoption M4 Previous Question', 'Conference Rpt Third Reading'."""
    s = subject.lower()
    if "reconsider" in s:
        return "reconsider"
    if re.search(r"\b(?:to table|previous question|adjourn|recess|suspend|re-?refer|recommit)", s):
        return "procedural"
    if "veto" in s or "override" in s:
        return "override"
    if re.search(r"\bconcur", s):
        return "concurrence"
    if re.match(r"^a\d+\b", s) or "amend" in s:
        return "amendment"
    if re.search(r"\b(?:conf|c rpt|reading|adopt|pass)", s):
        return "passage"
    return "other"


def vote_snap(year: int, row: VoteRow, body: bytes | None) -> VoteSnap:
    """A roll call from its bill page row, with the transcript's casts. A transcript whose
    names do not add up to its counts keeps the counts, leaves the casts out, and is marked, so
    its alerts wait for review (spec section 15)."""
    kind = motion_kind(row.subject)
    aye, no, nv, absent, excused = row.counts
    counts = {"aye": aye, "nay": no, "not_voting": nv, "absent": absent, "excused": excused}
    casts: tuple[CastSnap, ...] = ()
    failed = False
    when = local_time(row.when)
    if body is not None:
        t = transcript(body)
        if t.counts != counts:
            raise ShapeChanged(f"roll call {row.key}: page counts {counts}, transcript {t.counts}")
        tally: dict[str, int] = {}
        for _, position in t.casts:
            tally[position] = tally.get(position, 0) + 1
        if all(tally.get(p, 0) == n for p, n in counts.items()):
            casts = tuple(CastSnap(name_raw=n, position=p) for n, p in t.casts)
        else:
            failed = True
    return VoteSnap(
        source_key=f"{SOURCE}/{year}/{row.key}",
        chamber_id=CHAMBERS[row.letter],
        voted_on=when.date(),
        voted_at=when,
        motion=row.subject,
        motion_kind=kind,  # type: ignore[arg-type]
        direction=1 if kind in ("passage", "concurrence", "override") else None,
        # A veto override needs three fifths of those present and voting (N.C. Const. art. II,
        # sec. 22), which has no closed value of its own.
        threshold="other" if kind == "override" else "majority_voting",
        result="pass" if row.result == "PASS" else "fail" if row.result == "FAIL" else None,
        reported_counts=counts,
        casts=casts,
        count_failed=failed,
    )


# --- the snapshot --------------------------------------------------------------------------------


def snapshot(
    year: int,
    bill: BillRef,
    history_xml: bytes,
    page_html: bytes,
    transcripts: dict[str, bytes],
) -> BillSnapshot:
    """One bill from its history feed, its page, and its roll call transcripts by URL."""
    h = history(history_xml)
    if h.number != bill.number or h.bill_type[0] != bill.letter:
        raise ShapeChanged(f"history of {bill.code} is {h.bill_type} {h.number}")
    page = bill_page(page_html)
    actions = tuple(action_snap(d, c, desc) for d, c, desc in h.actions)
    filed = next((a.acted_on for a in actions if "filing" in a.classification), None)
    sponsors = []
    primary_n = cosponsor_n = 0
    for name, member, primary in page.sponsors:
        if primary:
            primary_n += 1
        else:
            cosponsor_n += 1
        sponsors.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if primary else "cosponsor",
                ordinal=primary_n if primary else cosponsor_n,
                source_member_id=member,
                chamber_id=CHAMBERS[member[0]] if member else None,
            )
        )
    versions = tuple(
        VersionSnap(
            source_version_key=key, version_label=label, url=url, media_type="application/pdf"
        )
        for key, label, url in page.versions
    )
    votes = tuple(
        vote_snap(year, row, transcripts.get(roll_call_url(year, row.letter, row.number)))
        for row in page.votes
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{year}/{bill.code}",
        jurisdiction_id=NC,
        session_identifier=str(year),
        bill_type=h.bill_type,
        base_number=bill.number,
        identifier=f"{h.bill_type} {bill.number}",
        origin_chamber_id=bill.chamber_id,
        title=h.title,
        introduced_on=filed or (actions[0].acted_on if actions else None),
        actions=actions,
        versions=versions,
        sponsors=tuple(sponsors),
        votes=votes,
        simple_resolution=h.bill_type in SIMPLE_RESOLUTIONS,
        fiscal_links=fiscal_links(page_html),  # decision 0529
    )
