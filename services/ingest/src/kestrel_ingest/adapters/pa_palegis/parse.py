"""Parse the Pennsylvania General Assembly's own feeds on palegis.us (K-108, decision 0225).

Three sources, all keyless, on one host (`www.palegis.us`, whose robots.txt has no rule for a
generic agent):

* **Bill History XML** (`/data/file?documentType=BillHistoryData&session=2025_0`): one zip with
  one XML file, every bill of the session with its sponsors, printer's numbers, and actions. The
  legislature rewrites it hourly on weekdays. Each `<bill>` carries `lastUpdate`, so a run diffs
  the file by bill and commits only the bills whose date moved.
* **Votes RSS** (`/house/rss/session/votes`, `/senate/rss/session/votes`): one item per roll
  call within minutes of the vote, linking the roll call summary page, which lists every member's
  vote.
* **Daily Session Update RSS** (`/house/rss/session/reports`): one item per House session day,
  posted at adjournment, linking the Parliamentarian's report. Its floor results (final passage,
  concurrence, resolutions adopted) become early hints; the report says it "is not an official
  record", so the Bill History XML settles them.

Rule 7: an action's date is the legislative day its text names ("Referred to EDUCATION, Jan. 8,
2025"). The XML's `<date>` is the day the clerk entered the line, often a day later.
"""

from __future__ import annotations

import html
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.pa_palegis.fiscal import fiscal_links
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "pa-palegis"  # the bills, from the Bill History XML
VOTES_SOURCE = "pa-palegis-votes"  # the roll calls and the session update hints
HINT_SOURCE = "pa-house-session"  # core.early_actions.source of a Daily Session Update line
HINT_LABEL = "PA House Daily Session Update"
PA = "ocd-jurisdiction/country:us/state:pa/government"
TZ = "America/New_York"
HOST = "https://www.palegis.us"
LOWER, UPPER = "pa-lower", "pa-upper"
CHAMBERS = {"H": LOWER, "S": UPPER}
# A majority of the members elected to each House (Pa. Const. art. III, secs. 4 and 5): 203
# representatives and 50 senators.
ELECTED_MAJORITY = {LOWER: 102, UPPER: 26}

VOTES_RSS = {"H": f"{HOST}/house/rss/session/votes", "S": f"{HOST}/senate/rss/session/votes"}
REPORTS_RSS = f"{HOST}/house/rss/session/reports"


class ShapeChanged(ValueError):
    """The source's file no longer has the shape this parser reads (decision 0149, section 1)."""


# --- sessions ------------------------------------------------------------------------------------


def session_code(today: date) -> str:
    """The regular session of the two-year General Assembly that covers today: '2025_0'."""
    start = today.year if today.year % 2 else today.year - 1
    return f"{start}_0"


def session_identifier(code: str) -> str:
    """core.sessions.identifier, as Open States names Pennsylvania's sessions: '2025-2026'."""
    year = int(code.split("_")[0])
    return f"{year}-{year + 1}"


def history_url(code: str) -> str:
    return f"{HOST}/data/file?documentType=BillHistoryData&session={code}"


def roll_call_url(chamber: str, code: str, number: int) -> str:
    year, ind = code.split("_")
    house = "house" if chamber == "H" else "senate"
    return f"{HOST}/{house}/roll-calls/summary?sessYr={year}&sessInd={ind}&rcNum={number}"


def zip_stamp(disposition: str | None) -> str | None:
    """The export time in the zip's file name: 'Attachment;filename=PA-Bill-History-2025-
    RegularSession-202611261932.zip' gives '202611261932'."""
    m = re.search(r"-(\d{12})\.zip", disposition or "")
    return m[1] if m else None


# --- the Bill History XML -----------------------------------------------------------------------

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5, "jun": 6,
    "june": 6, "jul": 7, "july": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11,
    "dec": 12,
}  # fmt: skip
_TEXT_DATE = re.compile(
    r"\b(Jan|Feb|March|April|May|June|July|Aug|Sept|Oct|Nov|Dec)\.? (\d{1,2}), (\d{4})\b"
)
_BILL_TYPES = {("H", "B"): "HB", ("S", "B"): "SB", ("H", "R"): "HR", ("S", "R"): "SR"}
_CLASSIFICATION = {
    "B": "bill",
    "A": "bill",  # an appropriation bill
    "J": "joint resolution",  # a proposed constitutional amendment, numbered as a bill
    "R": "resolution",
    "C": "concurrent resolution",
}


@dataclass(frozen=True)
class HistoryBill:
    """One `<bill>` of the export, unparsed: its id ('20250HB0017'), `lastUpdate`, and XML."""

    bill_id: str
    updated: str
    xml: bytes


def unzip_history(body: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".xml")]
        if len(names) != 1:
            raise ShapeChanged(f"bill history zip holds {len(names)} XML files")
        return z.read(names[0])


def history_bills(xml: bytes) -> list[HistoryBill]:
    root = ET.fromstring(xml)
    if root.tag != "historyExport" or root.find("session") is None:
        raise ShapeChanged(f"bill history root is <{root.tag}>, not <historyExport>")
    out = []
    for el in root.iter("bill"):
        bill_id, updated = el.get("id"), el.get("lastUpdate")
        if not bill_id or updated is None:
            raise ShapeChanged("a <bill> has no id or lastUpdate")
        out.append(HistoryBill(bill_id, updated, ET.tostring(el, encoding="utf-8")))
    total = root.get("totalDocuments")
    if total is not None and total.isdigit() and int(total) != len(out):
        raise ShapeChanged(f"totalDocuments says {total}, the file has {len(out)} bills")
    return out


def _text(el: ET.Element, tag: str) -> str:
    return " ".join((el.findtext(tag) or "").split())


def text_date(text: str) -> date | None:
    m = _TEXT_DATE.search(text)
    if m is None:
        return None
    return date(int(m[3]), _MONTHS[m[1].lower()], int(m[2]))


def entry_date(raw: str) -> date:
    return datetime.strptime(raw.strip(), "%m/%d/%y").date()


def classify(verb: str) -> tuple[tuple[ActionClass, ...], Literal["chamber", "committee"]]:
    """Open Civic Data classes for a Bill History verb ('Third consideration and final passage,'),
    and whether a committee or the chamber acted."""
    v = " ".join(verb.lower().split()).rstrip(",")
    if v.startswith(("referred to", "re-referred to", "re-committed to")):
        return ("referral-committee",), "chamber"
    if v.startswith(("reported", "re-reported")):
        if "request to re-refer" in v:
            return ("committee-passage",), "committee"
        return ("committee-passage-favorable",), "committee"
    if v.startswith("amended in house committee") or v.startswith("amended in senate committee"):
        return ("amendment-passage",), "committee"
    if v.startswith("first consideration"):
        return ("reading-1",), "chamber"
    if v.startswith("second consideration"):
        if "with amendments" in v:
            return ("reading-2", "amendment-passage"), "chamber"
        return ("reading-2",), "chamber"
    if v.startswith("third consideration and defeated on final passage"):
        return ("reading-3", "failure"), "chamber"
    if v.startswith("third consideration and final passage"):
        return ("reading-3", "passage"), "chamber"
    if v.startswith("third consideration"):
        return ("reading-3",), "chamber"
    if v.startswith("final passage"):
        return ("passage",), "chamber"
    if v.startswith(("amended on third consideration", "amended on second consideration")):
        return ("amendment-passage",), "chamber"
    if v.startswith("introduced and adopted"):
        return ("introduction", "passage"), "chamber"
    if v.startswith("adopted"):
        return ("passage",), "chamber"
    if v.startswith(("introduced", "introduced as noncontroversial")):
        return ("introduction",), "chamber"
    if v.startswith(("house concurred in senate amendments", "senate concurred in house")):
        return ("concurrence",), "chamber"
    if v.startswith(("in the senate", "in the house")):
        return ("receipt",), "chamber"
    if v.startswith("vote") and "reconsidered" in v:
        return ("reconsideration",), "chamber"
    return (), "chamber"


def _executive(verb: str) -> tuple[ActionClass, ...]:
    v = verb.lower()
    if v.startswith("presented to the governor"):
        return ("executive-receipt",)
    if v.startswith("approved by the governor"):
        return ("executive-signature",)
    if v.startswith("vetoed"):
        return ("executive-veto",)
    if v.startswith("act no"):
        return ("became-law",)
    if "without the governor" in v or "without his signature" in v:
        return ("became-law",)
    return ()


def _committee_ref(name: str) -> str | None:
    """'CONSUMER PROTECTION, TECHNOLOGY AND UTILITIES' as the committer matches a name."""
    return name.title() if name else None


def actions(bill: ET.Element) -> tuple[ActionSnap, ...]:
    out = []
    for el in bill.findall("actionHistory/action"):
        verb = _text(el, "verb")
        full = _text(el, "fullAction") or verb
        if verb.startswith("(Remarks see"):
            # A pointer to the journal page of the floor remarks, entered when the journal
            # posts (often weeks later). It is not a step of the bill (decision 0225).
            continue
        on = text_date(full) or entry_date(el.findtext("date") or "")
        chamber = el.get("actionChamber") or ""
        if chamber == "E":
            out.append(
                ActionSnap(
                    acted_on=on,
                    chamber_id=None,
                    actor="executive",
                    description=full,
                    classification=_executive(verb),
                )
            )
            continue
        if chamber not in CHAMBERS:
            raise ShapeChanged(f"an action's chamber is {chamber!r}")
        classes, actor = classify(verb)
        out.append(
            ActionSnap(
                acted_on=on,
                chamber_id=CHAMBERS[chamber],
                actor=actor,
                description=full,
                classification=classes,
                committee_ref=_committee_ref(_text(el, "committee")),
            )
        )
    return tuple(out)


def versions(bill: ET.Element, acts: list[tuple[str, date]]) -> tuple[VersionSnap, ...]:
    """One version per printer's number. A version's date is the first action on it."""
    first: dict[str, date] = {}
    for pn, on in acts:
        first[pn] = min(on, first.get(pn, on))
    out = []
    for el in bill.findall("printersNumberHistory/number"):
        pn = (el.text or "").strip()
        url = el.get("billTextPdfUrl") or ""
        if not pn or not url:
            continue
        out.append(
            VersionSnap(
                source_version_key=f"PN {pn}",
                version_label=f"PN {int(pn)}",
                version_date=first.get(pn),
                url=url,
                media_type="application/pdf",
            )
        )
    # The export lists the newest printer's number first; the committer orders by position.
    return tuple(reversed(out))


def sponsors(bill: ET.Element) -> tuple[SponsorSnap, ...]:
    out = []
    for i, el in enumerate(bill.findall("sponsors/sponsor"), start=1):
        name = " ".join((el.text or "").split())
        if not name:
            continue
        out.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if i == 1 else "cosponsor",
                ordinal=i,
                chamber_id=CHAMBERS.get(el.get("body") or ""),
            )
        )
    return tuple(out)


def bill_snapshot(item: HistoryBill) -> BillSnapshot:
    el = ET.fromstring(item.xml)
    body, kind, sub = _text(el, "body"), _text(el, "type"), _text(el, "subType")
    bill_type = _BILL_TYPES.get((body, kind))
    number = _text(el, "number")
    year, ind = _text(el, "sessionYear"), _text(el, "session")
    if bill_type is None or not number.isdigit() or not year.isdigit():
        raise ShapeChanged(f"{item.bill_id}: body {body!r}, type {kind!r}, number {number!r}")
    base = int(number)
    acts = actions(el)
    raw_acts = [
        (
            (a.findtext("printersNumber") or "").strip(),
            text_date(_text(a, "fullAction")) or entry_date(a.findtext("date") or ""),
        )
        for a in el.findall("actionHistory/action")
    ]
    identifier = f"{bill_type} {base}"
    session = session_identifier(f"{year}_{ind}")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{identifier}",
        jurisdiction_id=PA,
        session_identifier=session,
        bill_type=bill_type,
        base_number=base,
        identifier=identifier,
        origin_chamber_id=CHAMBERS[body],
        title=_text(el, "shortTitle") or identifier,
        classification=(_CLASSIFICATION.get(sub, "bill"),),
        introduced_on=min((a.acted_on for a in acts), default=None),
        actions=acts,
        versions=versions(el, raw_acts),
        sponsors=sponsors(el),
        simple_resolution=kind == "R" and sub == "R",
        fiscal_links=fiscal_links(el, session),
    )


# --- RSS -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RssItem:
    title: str
    link: str
    description: str
    published: datetime | None
    guid: str


def rss_items(xml: bytes) -> list[RssItem]:
    root = ET.fromstring(xml)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise ShapeChanged(f"feed root is <{root.tag}>, not an RSS channel")
    out = []
    for el in channel.findall("item"):
        raw = (el.findtext("pubDate") or "").strip()
        out.append(
            RssItem(
                title=" ".join((el.findtext("title") or "").split()),
                link=(el.findtext("link") or "").strip(),
                description=" ".join((el.findtext("description") or "").split()),
                published=parsedate_to_datetime(raw) if raw else None,
                guid=(el.findtext("guid") or "").strip(),
            )
        )
    return out


_MEASURE = re.compile(r"^(HB|SB|HR|SR) (\d+)(?: PN (\d+))?(?:,\s*(.*))?$")


@dataclass(frozen=True)
class VoteItem:
    """One votes RSS item: the roll call's chamber ('H', 'S'), session code, number, and the
    measure and motion its title names."""

    chamber: str
    code: str
    number: int
    url: str
    bill_type: str | None
    base_number: int | None
    motion: str
    published: datetime | None

    @property
    def key(self) -> str:
        return f"{self.code}/{self.chamber}/{self.number}"


def vote_items(xml: bytes, chamber: str) -> list[VoteItem]:
    """Every roll call in a chamber's votes feed. A title is 'Tuesday, November 17, 2026 -
    SB 481 PN 2020, Concur in House Amendments'; a roll call on no measure (the master roll
    call, a journal, a recess motion) has bill_type None."""
    out = []
    for item in rss_items(xml):
        q = parse_qs(urlsplit(item.link).query)
        try:
            number = int(q["rcNum"][0])
            code = f"{int(q['sessYr'][0])}_{int(q['sessInd'][0])}"
        except (KeyError, ValueError) as e:
            raise ShapeChanged(f"a votes item links {item.link!r}") from e
        what = item.title.split(" - ", 1)[1].strip() if " - " in item.title else ""
        m = _MEASURE.match(what)
        out.append(
            VoteItem(
                chamber=chamber,
                code=code,
                number=number,
                url=roll_call_url(chamber, code, number),
                bill_type=m[1] if m else None,
                base_number=int(m[2]) if m else None,
                motion=(m[4] or "").strip() if m else what,
                published=item.published,
            )
        )
    return out


# --- the roll call summary page -----------------------------------------------------------------

_POSITIONS = {"Yea": "aye", "Nay": "nay", "No Vote": "not_voting", "Leave": "excused"}
_COUNT_LABELS = {"Yea": "yea", "Nay": "nay", "No Vote": "not voting", "Leave": "excused"}
_BIO = re.compile(r"<a href='/(?:house|senate)/members/bio/(\d+)/[^']*'[^>]*>([^<]+)</a>")
_CAST = re.compile(r'title="(Yea|Nay|No Vote|Leave)" data-bs-toggle="tooltip"')
_RCS = re.compile(r"Details for RCS No\. (\d+)")
_DISTRICT = re.compile(r"(?:House|Senate) District&nbsp;(\d+)")


@dataclass(frozen=True)
class RollCall:
    number: int
    voted_at: datetime
    bill_type: str | None
    base_number: int | None
    printers_number: str | None
    action: str
    counts: dict[str, int]
    casts: tuple[tuple[str, str, str, str | None], ...]  # (name, member id, position, district)


def _plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _field(page: str, label: str) -> str:
    m = re.search(
        rf'<div class="h6 mb-1 px-2 py-1 bg-light fw-bold">{label}</div>(.*?)</div>'
        r'\s*(?:</div>|<div class="col)',
        page,
        re.S,
    )
    return _plain(m[1]) if m else ""


_BILL_NAMES = {
    "House Bill": "HB",
    "Senate Bill": "SB",
    "House Resolution": "HR",
    "Senate Resolution": "SR",
}


def parse_roll_call(body: bytes) -> RollCall:
    page = body.decode("utf-8", "replace")
    first = _RCS.search(page)
    if first is None:
        raise ShapeChanged("the roll call page has no 'Details for RCS No.'")
    # The page repeats the details block above the member list; read the first one.
    second = _RCS.search(page, first.end())
    head = page[first.start() : second.start() if second else len(page)]
    when = re.search(r"(\w+ \d{1,2}, \d{4})</a>\s*(\d{1,2}:\d{2} [AP]M)", head)
    if when is None:
        raise ShapeChanged("the roll call page has no vote date and time")
    voted_at = datetime.strptime(f"{when[1]} {when[2]}", "%b %d, %Y %I:%M %p").replace(
        tzinfo=ZoneInfo(TZ)
    )
    bill = _field(head, "Bill")
    m = re.match(r"^(House Bill|Senate Bill|House Resolution|Senate Resolution) (\d+)", bill)
    pn = re.search(r"\bPN (\d+)", bill)
    summary = re.search(r'<div id="voteSummary".*?(?=<div class="card shadow|$)', page, re.S)
    if summary is None:
        raise ShapeChanged("the roll call page has no vote summary")
    counts = {
        _COUNT_LABELS[label]: int(n)
        for label, n in re.findall(r"\b(Yea|Nay|No Vote|Leave)\s+(\d+)\b", _plain(summary[0]))
    }
    if "yea" not in counts or "nay" not in counts:
        raise ShapeChanged("the roll call summary has no Yea and Nay counts")
    # Members: each bio link is followed by the member's vote badge. The prime sponsor's block
    # carries a bio link and no vote, and is skipped.
    links = list(_BIO.finditer(page, second.end() if second else first.end()))
    casts = []
    for i, link in enumerate(links):
        end = links[i + 1].start() if i + 1 < len(links) else len(page)
        vote = _CAST.search(page, link.end(), end)
        if vote is None:
            continue
        name = re.sub(r"^(?:Rep|Sen)\. ", "", " ".join(html.unescape(link[2]).split()))
        district = _DISTRICT.search(page, link.end(), vote.start())
        casts.append((name, link[1], _POSITIONS[vote[1]], district[1] if district else None))
    return RollCall(
        number=int(first[1]),
        voted_at=voted_at,
        bill_type=_BILL_NAMES[m[1]] if m else None,
        base_number=int(m[2]) if m else None,
        printers_number=pn[1] if pn else None,
        action=_field(head, "Action"),
        counts=counts,
        casts=tuple(casts),
    )


def motion_kind(motion: str) -> str:
    m = motion.lower()
    if "reconsider" in m:
        return "reconsider"
    if "concur" in m:
        return "concurrence"
    if "override" in m or "veto" in m:
        return "override"
    if m.startswith("motion") or "table" in m or "re-referred" in m or "second consideration" in m:
        return "procedural"
    if "amendment" in m or re.match(r"^\d{4} a-?\w+", m):
        return "amendment"
    if "final passage" in m or m.startswith("adopt") or not m:
        return "passage"
    return "other"


def vote_snap(item: VoteItem, roll: RollCall, people: dict[str, str | None]) -> VoteSnap:
    """A roll call as a VoteSnap. A title that names only the measure is the vote on the
    measure itself: final passage of a bill, adoption of a resolution (decision 0225)."""
    if roll.number != item.number:
        raise ShapeChanged(f"{item.url} shows roll call {roll.number}")
    motion = item.motion or roll.action
    if not motion:
        motion = "Adoption" if (item.bill_type or "").endswith("R") else "Final passage"
    kind = motion_kind(motion)
    two_thirds = "2/3" in motion
    if two_thirds:
        threshold = "two_thirds_elected"
    elif kind in ("passage", "concurrence") and not (item.bill_type or "").endswith("R"):
        # PA Const. art. III, sec. 4: a bill needs a majority of the members elected.
        threshold = "majority_elected"
    else:
        threshold = "majority_voting"
    chamber_id = CHAMBERS[item.chamber]
    return VoteSnap(
        source_key=f"{VOTES_SOURCE}:{item.key}",
        chamber_id=chamber_id,
        voted_on=roll.voted_at.date(),
        voted_at=roll.voted_at,
        motion=motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        record_kind="roll_call",
        reported_counts=dict(roll.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, person_id=people.get(key), source_member_id=key)  # type: ignore[arg-type]
            for name, key, pos, _ in roll.casts
        ),
    )


# --- the House Daily Session Update ------------------------------------------------------------


class _Lines(HTMLParser):
    """The report's text, one line per paragraph or table cell."""

    BLOCKS = frozenset({"p", "div", "br", "tr", "td", "li", "h1", "h2", "h3", "h4", "table"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._buf: list[str] = []
        self._skip = 0

    def _flush(self) -> None:
        line = " ".join("".join(self._buf).split())
        if line:
            self.lines.append(line)
        self._buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        if tag in self.BLOCKS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag in self.BLOCKS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)


@dataclass(frozen=True)
class FloorResult:
    """One floor result in the Daily Session Update: the measure, the kind of vote
    (`pipeline.early` families), the outcome, and the tally."""

    bill_type: str
    base_number: int
    family: str  # 'final' or 'concur'
    prevailed: bool
    yeas: int | None
    nays: int | None
    line: str


@dataclass(frozen=True)
class SessionReport:
    day: date
    results: tuple[FloorResult, ...]


# The report's headings that carry floor results, and the family each one is.
_SECTIONS: tuple[tuple[re.Pattern[str], str | None], ...] = (
    (re.compile(r"^concurrence in senate amendments", re.I), "concur"),
    (re.compile(r"^bills on third consideration", re.I), "final"),
    (re.compile(r"^house resolutions adopted", re.I), "final"),
    (re.compile(r"^concurrent resolutions adopted", re.I), "final"),
    # Every other heading ends a results section.
    (
        re.compile(
            r"^(bills on second consideration|bills signed|bills referred|bills recommitted|"
            r"bills rereferred|bills re-referred|bills reported|bi ?lls removed|"
            r"communications received|voting schedule|this is not an official record|"
            r"the house of representatives adjourned)",
            re.I,
        ),
        None,
    ),
)
_REPORT_MEASURE = re.compile(r"^(HB|SB|HR|SR) (\d+)\b")
_REPORT_TALLY = re.compile(r"\b(\d{1,3})-(\d{1,3})$")
_REPORT_DAY = re.compile(
    r"^(January|February|March|April|May|June|July|August|September|October|November|December)"
    r" (\d{1,2}), (\d{4})$"
)
_DEFEATED = re.compile(r"\b(defeated|failed|not adopted|not concurred)\b", re.I)


def parse_session_report(body: bytes) -> SessionReport:
    """The floor results of one House Daily Session Update (a Word page in windows-1252)."""
    parser = _Lines()
    parser.feed(body.decode("cp1252", "replace"))
    parser.close()
    lines = parser.lines
    try:
        start = lines.index("Daily Session Update")
    except ValueError as e:
        raise ShapeChanged("the session report has no 'Daily Session Update' heading") from e
    day = None
    for line in lines[start : start + 6]:
        m = _REPORT_DAY.match(line)
        if m:
            day = datetime.strptime(m[0], "%B %d, %Y").date()
            break
    if day is None:
        raise ShapeChanged("the session report names no day")
    results: list[FloorResult] = []
    family: str | None = None
    current: list[str] = []

    def close() -> None:
        if family is None or not current:
            return
        m = _REPORT_MEASURE.match(current[0])
        if m is None:
            return
        # The measure's own result is its first tally line. Lines after it are notes ("Sent to
        # Senate for Concurrence") or votes on amendments and motions ("A04670 (VEROBISH)
        # (Failed) 100-103"), which are not the measure's result.
        at = next((i for i, line in enumerate(current) if _REPORT_TALLY.search(line)), None)
        tally = _REPORT_TALLY.search(current[at]) if at is not None else None
        yeas, nays = (int(tally[1]), int(tally[2])) if tally else (None, None)
        bill_type = m[1]
        own = current[: (at + 1) if at is not None else len(current)]
        prevailed = not any(_DEFEATED.search(line) for line in own)
        if prevailed and yeas is not None and bill_type in ("HB", "SB"):
            # A bill passes, and the House concurs, only with a majority of the members elected.
            prevailed = yeas >= ELECTED_MAJORITY[LOWER]
        elif prevailed and yeas is not None and nays is not None:
            prevailed = yeas > nays
        results.append(
            FloorResult(bill_type, int(m[2]), family, prevailed, yeas, nays, " ".join(own))
        )

    for line in lines[start:]:
        heading = next((f for pattern, f in _SECTIONS if pattern.match(line)), "")
        if heading != "":
            close()
            current = []
            family = heading
            continue
        if family is None:
            continue
        if _REPORT_MEASURE.match(line):
            close()
            current = [line]
        elif current:
            current.append(line)
    close()
    return SessionReport(day, tuple(results))


def report_day(item: RssItem) -> date | None:
    """The day a Daily Session Update item reports, from its link ('reportName=20261110.htm')."""
    q = parse_qs(urlsplit(item.link).query)
    name = (q.get("reportName") or [""])[0]
    m = re.match(r"^(\d{8})\.htm$", name)
    return datetime.strptime(m[1], "%Y%m%d").date() if m else None
