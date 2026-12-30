"""Parse the Rhode Island General Assembly's vote and text pages (K-153, decision 0187).

* **Session days.** `votes.rilegislature.gov/Votes/<House|Senate>` lists the current session
  year's session days as links, `/Votes/House/Session/20260611`.
* **A day's roll calls.** Each day page shows one card per roll call: a header (the calendar
  and the item, `CALENDAR` / `ITEM 1 2026-H 7373 SUB A`), the bill's short title and the motion
  (`PASSAGE`, `PASSAGE OF AMENDMENT`, `AS AMENDED`, `IN CONCURRENCE`), and the tallies, with a
  link to the roll call report (`/Votes/House/Report/22991`). Attendance roll calls and the
  consent calendar as a whole name no bill.
* **A roll call report.** The report gives the date and the time to the second (Eastern), the
  tallies, and each member's vote: `Y`, `N`, `NV` (not voting) or `R` (recused). Members are
  printed by surname, and the presiding officer by title (`Mr. Speaker`, `Madam President`).
  The report says it is not the official record, which is the chamber's journal; Kestrel stores
  it as the legislature's own roll call, and the journal-based Open States copy stays as the
  backstop (decision 0187).
* **Text indexes.** `webserver.rilegislature.gov/BillText26/HouseText26/HouseText26.html` and
  the Senate's list every bill text the year has, one row a document: `H7008` (as introduced),
  `H7008A` (Sub A), `H7008aa` (as amended), `H7008Aaa` (Sub A as amended), `H7008B` and so on,
  each with a PDF and an HTML link. The index gives no dates.

Positions say aye and nay (rule 9): Y is aye, N is nay, NV is not voting, and R (recused) is
present: the member is there and does not vote. Dates are Rhode Island's own (rule 7).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nj_njleg.parse import fold
from kestrel_ingest.adapters.ri_rilegislature.urls import CHAMBER_ID, text_base
from kestrel_ingest.snapshot import CastPosition, CastSnap, VersionSnap, VoteSnap

SOURCE = "ri-rilegislature"  # ingest.raw_objects.source, ingest.runs.adapter, vote key prefix
TZ = "America/New_York"

POSITIONS: dict[str, CastPosition] = {"Y": "aye", "N": "nay", "NV": "not_voting", "R": "present"}
# The printed tally labels, as core.votes.reported_counts keys (commit.counts_match reads them).
TALLIES = {"YEAS": "aye", "NAYS": "nay", "NOT VOTING": "not_voting", "RECUSED": "present"}

_DAY_LINK = re.compile(r'href="/Votes/(House|Senate)/Session/(\d{8})"')
_REPORT_LINK = re.compile(r'href="/Votes/(House|Senate)/Report/(\d+)"')
_TALLY = re.compile(r"(YEAS|NAYS|NOT VOTING|RECUSED)\s*-\s*(\d+)")
# 'ITEM 16 2026-S 2906 SUB A'. A long reference loses its year and chamber on the page
# ('ITEM 14 2525 SUB A as amended'); that roll call names no bill Kestrel can be sure of.
_ITEM = re.compile(r"^(?:ITEM\s+\d+\s+)?(?P<year>\d{4})-(?P<ch>[HS])\s*0*(?P<num>[1-9]\d*)\b")
_MOTION_WORDS = re.compile(
    r"\b(PASSAGE|AMENDMENT|AS AMENDED|CONCURRENCE|MOTION|RECONSIDER|VETO|OVERRIDE|ADOPT\w*|"
    r"TABLE|RECOMMIT|SUSPEN\w*|CONFIRM\w*|APPROV\w*|RETURN\w*)\b",
    re.I,
)
_STAMP = re.compile(r"([A-Z]+DAY),\s+([A-Z]+ \d{1,2}, \d{4})\s+(\d{1,2}:\d{2}:\d{2} [AP]M)", re.I)
_CAST = re.compile(
    r'inline-block;">\s*([A-Z]+)\s*</span>\s*<span>(?:&nbsp;|\s)*([^<]+?)\s*</span>', re.S
)
_TEXT_ROW = re.compile(
    r'<td class="bill_col1">\s*([HS])0*(\d+)([A-Za-z]*)\s*</td>\s*<td class="bill_col2">'
    r'\s*<a href="([^"]+)"',
    re.S,
)


class ShapeChanged(ValueError):
    """The page no longer has the shape this parser knows: stop, write nothing (decision 0149,
    section 1, rule 9)."""


def _lines(fragment: str) -> list[str]:
    """A card's or report's text, one entry per <br>, &nbsp; runs reduced to one space."""
    parts = re.split(r"<br\s*/?>", fragment)
    out = []
    for p in parts:
        text = html.unescape(re.sub(r"<[^>]+>", " ", p)).replace("\xa0", " ")
        out.append(" ".join(text.split()))
    return out


# --- session days ------------------------------------------------------------------------------


def parse_days(body: bytes) -> dict[str, list[date]]:
    """Each chamber's listed session days, oldest first."""
    text = body.decode("utf-8", "replace")
    if "Session Days" not in text:
        raise ShapeChanged("the session day list has no 'Session Days' heading")
    out: dict[str, set[date]] = {}
    for house, raw in _DAY_LINK.findall(text):
        out.setdefault(house, set()).add(date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])))
    return {h: sorted(d) for h, d in out.items()}


# --- a day's cards -----------------------------------------------------------------------------


@dataclass(frozen=True)
class BillRef:
    year: int  # the session year, core.sessions.identifier
    chamber: str  # 'H' or 'S': the first letter of every bill type of that chamber
    number: int


@dataclass(frozen=True)
class Card:
    house: str  # 'House' or 'Senate'
    report_id: int
    calendar: str  # 'CALENDAR', 'CONSENT CALENDAR', 'ROLL CALL'
    item: str  # 'ITEM 1 2026-H 7373 SUB A', or '' for a roll call on no item
    bill: BillRef | None
    title: str  # the bill's short title, as the card prints it
    motion: str  # 'PASSAGE IN CONCURRENCE'; '' when the card names none

    @property
    def chamber_id(self) -> str:
        return CHAMBER_ID[self.house]


def bill_ref(item: str) -> BillRef | None:
    m = _ITEM.match(item)
    return None if m is None else BillRef(int(m["year"]), m["ch"], int(m["num"]))


def _title_and_motion(lines: list[str]) -> tuple[str, str]:
    lines = [ln for ln in lines if ln]
    for i, ln in enumerate(lines):
        if i > 0 and _MOTION_WORDS.search(ln):
            return " ".join(lines[:i]), " ".join(lines[i:])
    if lines and _MOTION_WORDS.search(lines[0]) and len(lines) == 1:
        return "", lines[0]
    return " ".join(lines), ""


def parse_day(body: bytes, house: str) -> list[Card]:
    """The day's roll call cards, in page order."""
    text = body.decode("utf-8", "replace")
    if "Floor Votes" not in text:
        raise ShapeChanged(f"the {house} day page has no 'Floor Votes' heading")
    cards = []
    for chunk in text.split('class="card text-center')[1:]:
        header = re.search(r'class="card-header[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        titles = re.findall(r'class="card-title"[^>]*>(.*?)</div>', chunk, re.S)
        link = _REPORT_LINK.search(chunk)
        if header is None or link is None or not titles:
            raise ShapeChanged(f"a {house} card lacks its header, title or report link")
        if link[1] != house:
            raise ShapeChanged(f"a {house} card links to a {link[1]} report")
        head = [ln for ln in _lines(header[1]) if ln]
        calendar = head[0] if head else ""
        item = head[1] if len(head) > 1 else ""
        title, motion = _title_and_motion(_lines(titles[0]))
        cards.append(Card(house, int(link[2]), calendar, item, bill_ref(item), title, motion))
    return cards


# --- a roll call report ------------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    house: str
    report_id: int
    sequence: int
    voted_at: datetime  # aware, Eastern
    tallies: dict[str, int]  # reported_counts: {'aye': 67, 'nay': 0, ...}
    casts: tuple[tuple[str, str], ...]  # (name as printed, code)

    @property
    def voted_on(self) -> date:
        return self.voted_at.date()


def parse_report(body: bytes, house: str, report_id: int) -> Report:
    text = body.decode("utf-8", "replace")
    chamber = "HOUSE OF REPRESENTATIVES" if house == "House" else "SENATE"
    plain = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).replace("\xa0", " ").split())
    if f"RHODE ISLAND {chamber}" not in plain:
        raise ShapeChanged(f"report {report_id} is not a {house} roll call report")
    seq = re.search(r"SEQUENCE NO\.\s*(\d+)", plain)
    stamp = _STAMP.search(plain)
    if seq is None or stamp is None:
        raise ShapeChanged(f"report {report_id} has no sequence number or time")
    when = datetime.strptime(f"{stamp[2]} {stamp[3]}", "%B %d, %Y %I:%M:%S %p")
    tallies: dict[str, int] = {}
    for label, n in _TALLY.findall(plain):
        tallies.setdefault(TALLIES[label], int(n))
    if not {"aye", "nay", "not_voting"} <= set(tallies):
        raise ShapeChanged(f"report {report_id} lacks a tally")
    casts = tuple((html.unescape(name).strip(), code) for code, name in _CAST.findall(text))
    for name, code in casts:
        if code not in POSITIONS:
            raise ShapeChanged(f"report {report_id}: vote code {code!r} for {name}")
    names = [n for n, _ in casts]
    if len(set(names)) != len(names):
        raise ShapeChanged(f"report {report_id} lists a member twice")
    return Report(
        house,
        report_id,
        int(seq[1]),
        when.replace(tzinfo=ZoneInfo(TZ)),
        tallies,
        casts,
    )


# --- the vote ----------------------------------------------------------------------------------


def motion_kind(motion: str) -> str:
    """'IN CONCURRENCE' is the chamber passing a bill the other chamber passed (or agreeing to
    its amendments): the vote decides the bill, so it is passage, as Open States reads it."""
    m = motion.upper()
    if "VETO" in m or "OVERRIDE" in m:
        return "override"
    if "RECONSIDER" in m:
        return "reconsider"
    if "AMENDMENT" in m:
        return "amendment"
    if re.search(r"\b(TABLE|RECOMMIT|SUSPEN\w*|MOTION)\b", m):
        return "procedural"
    if "PASSAGE" in m or "AS AMENDED" in m or "CONCURRENCE" in m or "ADOPT" in m:
        return "passage"
    return "other"


def source_key(house: str, report_id: int) -> str:
    return f"{SOURCE}:{house[0]}:{report_id}"


def vote_snap(card: Card, report: Report, person: dict[str, str | None]) -> VoteSnap:
    """One roll call. The site prints no outcome and the threshold rules are the chambers' own,
    so the threshold is 'other' and the result is left empty (decision 0187)."""
    kind = motion_kind(card.motion)
    casts = tuple(
        CastSnap(
            name_raw=name,
            position=POSITIONS[code],
            person_id=person.get(name),
            source_member_id=name,
        )
        for name, code in report.casts
    )
    motion = " ".join(p for p in (card.motion or card.calendar, card.item) if p)
    return VoteSnap(
        source_key=source_key(card.house, card.report_id),
        chamber_id=card.chamber_id,
        voted_on=report.voted_on,
        voted_at=report.voted_at,
        motion=motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=1 if kind in ("passage", "override") else None,
        threshold="other",
        record_kind="roll_call",
        result=None,
        reported_counts=dict(report.tallies),
        casts=casts,
    )


_SUFFIX = re.compile(r",?\s*\b(jr|sr|ii|iii|iv)\b\.?", re.I)


def surname(raw: str) -> str:
    """A printed name for matching: 'Appollonio, Jr.' -> 'appollonio', "O'Brien" -> 'obrien',
    'ShallcrossSmith' -> 'shallcrosssmith'."""
    return fold(_SUFFIX.sub("", raw))


PRESIDING = {"mr. speaker", "madam speaker", "mr. president", "madam president"}


# --- text indexes ------------------------------------------------------------------------------


@dataclass(frozen=True)
class TextDoc:
    chamber: str  # 'H' or 'S'
    number: int
    suffix: str  # '', 'A', 'aa', 'Aaa', 'B', 'Baa'
    url: str  # the PDF

    @property
    def stem(self) -> str:  # 'H7008Aaa', the site's own name for the document
        return f"{self.chamber}{self.number}{self.suffix}"


def version_label(suffix: str) -> str:
    """'' -> 'Introduced', 'A' -> 'Sub A', 'aa' -> 'As Amended', 'Baa' -> 'Sub B As Amended'."""
    m = re.fullmatch(r"([A-Z]?)((?:aa)?)", suffix)
    if m is None:
        raise ShapeChanged(f"text suffix {suffix!r}")
    sub, amended = m[1], m[2]
    if not sub and not amended:
        return "Introduced"
    parts = ([f"Sub {sub}"] if sub else []) + (["As Amended"] if amended else [])
    return " ".join(parts)


def parse_text_index(body: bytes, house: str, year: int) -> list[TextDoc]:
    text = body.decode("latin-1")
    want = "House Bill" if house == "House" else "Senate Bill"
    if want not in text or 'class="bill_data"' not in text:
        raise ShapeChanged(f"the {house} text index has no '{want}' table")
    base = text_base(house, year)
    docs = []
    for ch, num, suffix, href in _TEXT_ROW.findall(text):
        if ch != house[0]:
            raise ShapeChanged(f"the {house} text index lists {ch}{num}")
        version_label(suffix)  # raises on a suffix the parser does not know
        url = href if href.startswith("http") else f"{base}/{href}"
        docs.append(TextDoc(ch, int(num), suffix, url))
    if not docs:
        raise ShapeChanged(f"the {house} text index lists no documents")
    return docs


def version_snap(doc: TextDoc) -> VersionSnap:
    return VersionSnap(
        source_version_key=doc.stem,
        version_label=version_label(doc.suffix),
        url=doc.url,
        media_type="application/pdf",
    )
