"""Parse Missouri's Senate pages and House XML (K-126).

Bill identity (rule 6, decision 0144): the key is the session year, the chamber, the bill type
and its number. A substitute ('SS SB 914', 'HCS HB 1') is a version, not a bill: the Senate
names a bill by its own number ('SB 835'), and the House by `BillNumber` ('HB1740'), never by the
current bill string. So the adapter keys every bill exactly as the Open States path does after
decision 0144, and the two sources meet on one row.

Action identity (rule 8) is the date, the chamber and the text. Open States reads the same two
sources, so the adapter builds each action's text and chamber the way that path stores them, and
the action hashes match (decision 0014: the fast adapter takes over those rows without a second
alert):

* Senate actions: the text as printed. The chamber is the House when the text names `H` or
  `House` before any `S`, the Senate otherwise; an action that ends "Governor" and names neither
  is the Governor's (no chamber).
* House actions: `Description`, then ` - <Comments>` when there are comments, then
  ` - AYES: n NOES: n PRESENT: n` for a roll call. The chamber is the Senate when the text
  carries `(S)`, the House when it carries `(H)` or nothing else; one that ends "Governor"
  with neither mark is the Governor's. A "(G)" action ('Approved by Governor (G)') carries no
  chamber mark, so it stays on the House, as Open States files it; its actor is the executive.

No roll calls are written. The House XML gives totals only, and the Senate pages none; Open
States reads the member names from the journals, and a secondary source adds only the roll calls
the primary lacks (decision 0014), so a count-only roll call here would hide the named one.

The HTML is read with patterns, so each parser checks the page's own counts ("39 Bills",
"3 Actions") and its markers, and raises `ShapeChanged` instead of writing a partial bill.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from kestrel_ingest.adapters.mo_legislature.endpoints import LOWER, MO, SOURCE, UPPER
from kestrel_ingest.adapters.mo_legislature.fiscal import fiscal_links
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    SponsorSnap,
    VersionSnap,
)


class ShapeChanged(ValueError):
    """A page no longer looks the way the parser expects: stop, write nothing."""


class NotFound(LookupError):
    """The House host answers a missing file with its error page and a 200."""


BILL_TYPES = ("SB", "SJR", "SCR", "SR", "SRM", "HB", "HJR", "HCR", "HR")
_CLASS = {
    "B": "bill",
    "JR": "joint resolution",
    "CR": "concurrent resolution",
    "R": "resolution",
    "RM": "resolution",
}


@dataclass(frozen=True)
class BillRef:
    bill_type: str  # 'SB', 'HJR'
    number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"

    @property
    def base_number(self) -> int:
        return self.number

    @property
    def chamber_id(self) -> str:
        return UPPER if self.bill_type.startswith("S") else LOWER

    @property
    def senate(self) -> bool:
        return self.bill_type.startswith("S")


def bill_ref(text: str) -> BillRef:
    m = re.fullmatch(r"\s*([A-Z]+)\s*0*([1-9]\d*)\s*", text)
    if not m or m[1] not in BILL_TYPES:
        raise ShapeChanged(f"not a Missouri bill: {text!r}")
    return BillRef(m[1], int(m[2]))


def source_key(year: int, ref: BillRef) -> str:
    return f"{year}/{ref.identifier}"


# --- text helpers --------------------------------------------------------------------------------


def _text(fragment: str) -> str:
    """Tags out, entities decoded, white space collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _decode(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def person_name(raw: str) -> str:
    """'Crawford, Sandy' -> 'Sandy Crawford'; a district in parentheses is dropped."""
    name = re.sub(r"\s*\(\d+\)", "", " ".join(raw.split()))
    if "," in name:
        last, first = name.split(",", 1)
        name = f"{first.strip()} {last.strip()}"
    return name.strip()


# --- classification ------------------------------------------------------------------------------

# Open Civic Data classes by the words of the action, checked in this order (passage before a
# plain third reading). The same words as the Open States path, plus the Governor's receipt.
_FLAGS: tuple[tuple[str, ActionClass], ...] = (
    ("Prefiled", "filing"),
    ("Introduced", "introduction"),
    ("Offered", "introduction"),
    ("First Read", "reading-1"),
    ("Read Second Time", "reading-2"),
    ("Second Read", "reading-2"),
    ("Third Read and Passed", "passage"),
    ("Reported Do Pass", "committee-passage"),
    ("Voted Do Pass", "committee-passage"),
    ("Third Read", "reading-3"),
    ("Referred", "referral-committee"),
    ("Withdrawn", "withdrawal"),
    ("S adopted", "passage"),
    ("Truly Agreed To and Finally Passed", "passage"),
    ("Delivered to Governor", "executive-receipt"),
    ("Signed by Governor", "executive-signature"),
    ("Approved by Governor", "executive-signature"),
    ("Vetoed in Part by Governor", "executive-veto-line-item"),
    ("Vetoed by Governor", "executive-veto"),
    ("Legislature voted to override Governor's veto", "veto-override-passage"),
)


def classify(description: str) -> tuple[ActionClass, ...]:
    found: list[ActionClass] = []
    for words, cls in _FLAGS:
        if words in description and cls not in found:
            found.append(cls)
    if "passage" in found and "reading-3" in found:
        found.remove("reading-3")
    return tuple(found)


_COMMITTEE_WORDS = re.compile(r"Committee|Referred|Executive Session|Public Hearing|Do Pass")


def _actor(description: str, chamber_id: str | None) -> str:
    """Who acted. The Governor's actions (marked "(G)", or naming the Governor with no chamber)
    are the executive's, even where the chamber stays on the House for the hash."""
    if "(G)" in description or ("Governor" in description and chamber_id is None):
        return "executive"
    if chamber_id is None:
        return "other"
    return "committee" if _COMMITTEE_WORDS.search(description) else "chamber"


def senate_chamber(description: str) -> str | None:
    if "Prefiled" in description:
        return UPPER
    m = re.search(r"(\bH\b|\bS\b|House)", description)
    if m is None:
        return None if description.endswith("Governor") else UPPER
    return UPPER if m[1] == "S" else LOWER


def house_chamber(description: str) -> str | None:
    m = re.search(r"\((\bH\b|\bS\b)\)", description)
    if m is None:
        return None if description.endswith("Governor") else LOWER
    return UPPER if m[1] == "S" else LOWER


def _action(acted_on: date, description: str, chamber_id: str | None) -> ActionSnap:
    actor = _actor(description, chamber_id)
    return ActionSnap(
        acted_on=acted_on,
        chamber_id=chamber_id,
        actor=actor,  # type: ignore[arg-type]
        description=description,
        classification=classify(description),
    )


def _bill_classes(ref: BillRef) -> tuple[tuple[str, ...], bool]:
    kind = _CLASS[ref.bill_type[1:]]
    return (kind,), ref.bill_type in ("SR", "SRM", "HR")


# --- the Senate day list (the change list) -------------------------------------------------------


@dataclass(frozen=True)
class Card:
    """One bill on a day's Senate action list."""

    ref: BillRef
    senate_id: int | None  # the Senate's bill id, for a Senate bill's pages
    actions: tuple[str, ...]


_HEADER = re.compile(r"<h1>\s*Senate Action - (\d{4})\s*</h1>")
_DAY_COUNT = re.compile(r'chip--header-overlay">(\d+) Bills?</span>')
_CARD = re.compile(r'<div class="card card--with-footer[^"]*" id="card-(\d+)-(\d+)">')
_CARD_LINK = re.compile(r'<a href="([^"]+)"[^>]*class="bill-card-header-link">\s*([^<]+?)\s*</a>')
_CARD_COUNT = re.compile(r'chip--header-overlay">(\d+) Actions?</span>')
_TD = re.compile(r"<td>(.*?)</td>", re.S)
_SENATE_ID = re.compile(r"BillInformation\?year=\d{4}&(?:amp;)?billid=(\d+)", re.I)


class DailyCards(list[Card]):
    """The cards of one day's Senate action list, with the number of unnumbered cards left out."""

    unnumbered: int = 0


_NO_NUMBER = re.compile(r"[A-Z]+")


def parse_daily(body: bytes) -> DailyCards:
    """Every bill on one day's Senate action list, with the text of each action that day. A day
    with no actions has no detail panel and gives an empty list.

    A prefiled bill the Senate has not numbered yet has card number 0 and a link that names its
    type alone (`SB`): it cannot be keyed (AGENTS.md rule 6), so it is left out and counted in
    `unnumbered` (K-399, decision 0458). The day's bill count still counts it."""
    cards = DailyCards()
    page = _decode(body)
    if not _HEADER.search(page):
        raise ShapeChanged("no 'Senate Action - <year>' heading")
    panel = page.find('id="detailPanel"')
    if panel < 0:
        return cards
    page = page[panel:]
    count = _DAY_COUNT.search(page)
    starts = [m for m in _CARD.finditer(page)]
    if count is None or int(count[1]) != len(starts):
        raise ShapeChanged(f"day count {count and count[1]} != {len(starts)} cards")
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(page)
        block = page[m.start() : end]
        link = _CARD_LINK.search(block)
        n_actions = _CARD_COUNT.search(block)
        if link is None or n_actions is None:
            raise ShapeChanged(f"card {m[1]}-{m[2]} has no bill link or action count")
        if int(m[2]) == 0 and _NO_NUMBER.fullmatch(link[2]):
            if link[2] not in BILL_TYPES:
                raise ShapeChanged(f"card {m[1]}-{m[2]} names {link[2]!r}")
            cards.unnumbered += 1
            continue
        ref = bill_ref(link[2])
        if ref.number != int(m[2]):
            raise ShapeChanged(f"card {m[1]}-{m[2]} names {link[2]}")
        body_at = block.find('class="card__body"')
        foot_at = block.find('class="card__footer', body_at)
        table = block[body_at : foot_at if foot_at >= 0 else len(block)] if body_at >= 0 else ""
        actions = tuple(_text(t) for t in _TD.findall(table))
        if len(actions) != int(n_actions[1]):
            raise ShapeChanged(
                f"{ref.identifier}: {len(actions)} actions, page says {n_actions[1]}"
            )
        sid = _SENATE_ID.search(html.unescape(link[1])) if ref.senate else None
        if ref.senate and sid is None:
            raise ShapeChanged(f"{ref.identifier}: no Senate bill id")
        cards.append(Card(ref, int(sid[1]) if sid else None, actions))
    return cards


# --- the Senate bill list (the backfill) ---------------------------------------------------------

_LIST_ITEM = re.compile(
    r'<div class="bill-number">\s*<a href="[^"]*?billid=(\d+)"[^>]*>\s*([A-Z]+ \d+)\s*</a>', re.I
)


_LIST_UNLINKED = re.compile(
    r'<div class="bill-number">\s*<span class="fs-6">\s*[A-Z]+ \d+\s*</span>', re.I
)


def parse_senate_list(body: bytes) -> list[tuple[BillRef, int]]:
    page = _decode(body)
    found = [(bill_ref(m[2]), int(m[1])) for m in _LIST_ITEM.finditer(page)]
    # A few entries have no page (no link, the number alone in a span), and are left out.
    unlinked = len(_LIST_UNLINKED.findall(page))
    if page.count('class="bill-number"') != len(found) + unlinked:
        raise ShapeChanged("a Senate list entry with neither a bill link nor a bare number")
    if not found:
        raise ShapeChanged("an empty Senate bill list")
    return found


# --- a Senate bill -------------------------------------------------------------------------------

_TITLE_HEAD = re.compile(r'<div class="main-header-text"[^>]*>([^<]+)</div>')
_TITLE_DESC = re.compile(r'<div class="main-header-description"[^>]*>(.*?)</div>', re.S)
_DETAIL = re.compile(
    r'<span class="detail-grid__label"[^>]*>([^<]+)</span>\s*'
    r'<div class="detail-grid__value"[^>]*>(.*?)</div>',
    re.S,
)
_ACTION_ROW = re.compile(
    r'<td class="col--date"[^>]*>\s*(\d\d/\d\d/\d{4})\s*</td>\s*'
    r'<td class="col--action"[^>]*>(.*?)</td>',
    re.S,
)
_VERSION = re.compile(
    r'<a href="([^"]+)"[^>]*class="link-card-item"[^>]*title="([^"]*)"[^>]*>(.*?)</a>', re.S
)


def _effective(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%B %d, %Y").date()
    except ValueError:
        return None


def senate_actions(body: bytes) -> list[ActionSnap]:
    page = _decode(body)
    if "actions-container" not in page:
        raise ShapeChanged("no actions container")
    rows = _ACTION_ROW.findall(page)
    if page.count('class="col--date"') - 1 != len(rows):  # one is the header cell
        raise ShapeChanged("an action row without a date or text")
    out = []
    for raw_date, raw_text in reversed(rows):  # the page lists the newest first
        acted_on = datetime.strptime(raw_date, "%m/%d/%Y").date()
        description = _text(raw_text)
        out.append(_action(acted_on, description, senate_chamber(description)))
    return out


def senate_versions(body: bytes) -> list[VersionSnap]:
    page = _decode(body)
    if "bill-text-container" not in page:
        raise ShapeChanged("no bill text container")
    out = []
    for href, title, label in _VERSION.findall(page):
        lr = html.unescape(title).rpartition(" - ")[2].strip()
        text = _text(label)
        name = text.partition(" - ")[2] or text
        url = html.unescape(href)
        out.append(
            VersionSnap(
                source_version_key=lr or url,
                version_label=name,
                note=lr or None,
                url=url,
                media_type="application/pdf" if url.lower().endswith(".pdf") else None,
            )
        )
    return out


def parse_senate_bill(
    year: int, ref: BillRef, page_body: bytes, actions_body: bytes, text_body: bytes
) -> BillSnapshot:
    page = _decode(page_body)
    head = _TITLE_HEAD.search(page)
    desc = _TITLE_DESC.search(page)
    if head is None or desc is None:
        raise ShapeChanged(f"{ref.identifier}: no bill heading")
    shown = bill_ref(_text(head[1]).partition(" - ")[0])
    if shown != ref:
        raise ShapeChanged(f"asked for {ref.identifier}, the page is {shown.identifier}")
    details = {_text(k): v for k, v in _DETAIL.findall(page)}
    if "Sponsor" not in details or "LR Number" not in details:
        raise ShapeChanged(f"{ref.identifier}: no sponsor or LR number")
    sponsors = []
    primary = _text(details["Sponsor"])
    if primary and primary != "N/A":
        sponsors.append(
            SponsorSnap(name_raw=person_name(primary), kind="primary", ordinal=0, chamber_id=UPPER)
        )
    for raw in re.findall(r"<span[^>]*>([^<]+)</span>", details.get("Co-Sponsors", "")):
        if _text(raw) and _text(raw) != "N/A":
            sponsors.append(
                SponsorSnap(
                    name_raw=person_name(_text(raw)),
                    kind="cosponsor",
                    ordinal=len(sponsors),
                    chamber_id=UPPER,
                )
            )
    actions = senate_actions(actions_body)
    classes, simple = _bill_classes(ref)
    title = _text(desc[1]) or _text(details.get("Title", "")) or ref.identifier
    return BillSnapshot(
        source=SOURCE,
        source_key=source_key(year, ref),
        jurisdiction_id=MO,
        session_identifier=str(year),
        bill_type=ref.bill_type,
        base_number=ref.number,
        identifier=ref.identifier,
        origin_chamber_id=ref.chamber_id,
        title=title,
        classification=classes,
        introduced_on=actions[0].acted_on if actions else None,
        effective_on=_effective(_text(details.get("Effective Date", ""))),
        actions=tuple(actions),
        versions=tuple(senate_versions(text_body)),
        sponsors=tuple(sponsors),
        simple_resolution=simple,
    )


# --- the House XML -------------------------------------------------------------------------------


def _xml(body: bytes) -> ET.Element:
    head = body[:400].lstrip().lower()
    if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
        raise NotFound("the House error page")
    try:
        return ET.fromstring(body)
    except ET.ParseError as e:
        raise ShapeChanged(f"not XML: {e}") from e


def parse_house_list(body: bytes) -> tuple[list[BillRef], list[str]]:
    """The regular session's House bills, and the entries of a type that is not a bill (the
    2026 list holds one `HC 1`), which are counted and left out, never guessed."""
    root = _xml(body)
    out: list[BillRef] = []
    other: list[str] = []
    for item in root.iter("BillXML"):
        if (item.findtext("SessionCode") or "").strip() != "R":
            continue
        raw = f"{_t(item, 'BillType')}{_t(item, 'BillNumber')}"
        try:
            out.append(bill_ref(raw))
        except ShapeChanged:
            other.append(raw)
    if not out:
        raise ShapeChanged("an empty House bill list")
    return out, other


def parse_calendar(body: bytes) -> list[BillRef]:
    """The bills on the House's current daily calendar, in its order, each once."""
    root = _xml(body)
    if root.tag != "ROOT":
        raise ShapeChanged(f"calendar root {root.tag}")
    out: list[BillRef] = []
    for info in root.iter("BillInfo"):
        ref = bill_ref(f"{info.findtext('BillType')}{info.findtext('BillNumber')}")
        if ref not in out:
            out.append(ref)
    return out


def parse_hearings(body: bytes, days: set[date]) -> list[BillRef]:
    """The bills of the House hearings held on `days`, each once."""
    root = _xml(body)
    if root.tag != "ROOT":
        raise ShapeChanged(f"hearing list root {root.tag}")
    out: list[BillRef] = []
    for hearing in root.iter("HearingInfo"):
        raw = (hearing.findtext("HearingDate") or "").strip()
        try:
            held = datetime.strptime(raw, "%m/%d/%Y").date()
        except ValueError as e:
            raise ShapeChanged(f"hearing date {raw!r}") from e
        if held not in days:
            continue
        for bill in hearing.iter("HearingBill"):
            ref = bill_ref(f"{bill.findtext('BillType')}{bill.findtext('BillNumber')}")
            if ref not in out:
                out.append(ref)
    return out


def _t(el: ET.Element, path: str) -> str:
    return " ".join((el.findtext(path) or "").split())


def house_actions(info: ET.Element) -> list[ActionSnap]:
    out = []
    for a in info.findall("Action"):
        description = _t(a, "Description")
        if not description:
            raise ShapeChanged("a House action with no description")
        comments = _t(a, "Comments")
        if a.find("Comments") is not None and a.findtext("Comments") is not None:
            description = f"{description} - {comments}"
        chamber_id = house_chamber(description)
        roll = a.find("RollCall")
        if roll is not None:
            description = (
                f"{description} - AYES: {_t(roll, 'TotalYes')} NOES: {_t(roll, 'TotalNo')}"
                f" PRESENT: {_t(roll, 'TotalPresent')}"
            )
        acted_on = date.fromisoformat(_t(a, "PubDate"))
        out.append(_action(acted_on, description, chamber_id))
    return out


_HOUSE_SPONSOR: dict[str, Literal["primary", "cosponsor"]] = {
    "Sponsor": "primary",
    "Co-Sponsor": "cosponsor",
    "Handler": "cosponsor",  # the Senate member who carries a House bill
}


def parse_house_bill(year: int, ref: BillRef, body: bytes) -> BillSnapshot:
    root = _xml(body)
    info = root.find("BillInformation")
    if info is None:
        raise ShapeChanged("no BillInformation")
    shown = bill_ref(_t(info, "BillNumber"))
    if shown != ref:
        raise ShapeChanged(f"asked for {ref.identifier}, the file is {shown.identifier}")
    sponsors: list[SponsorSnap] = []
    for s in info.findall("Sponsor"):
        kind = _HOUSE_SPONSOR.get(_t(s, "SponsorType"))
        name = _t(s, "FullName")
        if kind is None or not name:
            continue  # conferees negotiate a bill; they do not sponsor it
        chamber = UPPER if _t(s, "SponsorType") == "Handler" else LOWER
        sponsors.append(
            SponsorSnap(
                name_raw=name,
                kind=kind,
                ordinal=len(sponsors),
                chamber_id=chamber,
            )
        )
    versions = []
    for t in info.findall("BillText"):
        url = _t(t, "BillTextLink")
        if not url:
            continue  # some rows are broken links, not versions
        lr = _t(t, "LRNumber")
        versions.append(
            VersionSnap(
                source_version_key=lr or url,
                version_label=_t(t, "DocumentName") or _t(t, "WebName") or lr,
                note=lr or None,
                url=url,
                media_type="application/pdf" if url.lower().endswith(".pdf") else "text/html",
            )
        )
    actions = house_actions(info)
    classes, simple = _bill_classes(ref)
    long_title = _t(info, "Title/LongTitle")
    short = _t(info, "Title/ShortTitle") or None
    return BillSnapshot(
        source=SOURCE,
        source_key=source_key(year, ref),
        jurisdiction_id=MO,
        session_identifier=str(year),
        bill_type=ref.bill_type,
        base_number=ref.number,
        identifier=ref.identifier,
        origin_chamber_id=ref.chamber_id,
        title=long_title or short or ref.identifier,
        short_title=short,
        classification=classes,
        subjects=tuple(
            dict.fromkeys(
                _t(s, "SubjectName") for s in info.findall("SubjectIndex") if _t(s, "SubjectName")
            )
        ),
        introduced_on=actions[0].acted_on if actions else None,
        actions=tuple(actions),
        versions=tuple(versions),
        sponsors=tuple(sponsors),
        fiscal_links=fiscal_links(info, year),
        simple_resolution=simple,
    )
