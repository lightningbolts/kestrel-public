"""Michigan Legislature payloads to bill snapshots (K-111, decision 0161).

Three official, keyless sources on legislature.mi.gov, whose Automated Data Collection Policy
allows automated reads at up to one request per second (the host has no robots.txt):

* `billupdate.xml`, an RSS feed rebuilt every 5 minutes in session with the bills that changed
  in that window. Each item links to the bill page, `Bills/Bill?ObjectName=2026-SB-1218`.
* The LITWebServices API (`litwebservices.asmx`, HTTP GET). Four calls give one bill:
  GetBillGeneralInfo (title), GetHistoryActionsForBill (actions), GetDocumentsForBill
  (versions), and GetAllSponsorsForBill (sponsors). Each answers one `<string>` element whose
  text is a second XML document; an unknown bill answers an empty string.
* The bill page, `Bills/Bill?ObjectName=2025-HB-4135`, read with the four calls for the fiscal
  agencies' analyses it lists (K-478, decision 0530, `fiscal`).
* The directory listing of each chamber's introduced bills, `documents/<biennium>/
  billintroduced/<House|Senate>/pdf/`, one file per bill (`2025-HIB-4961.pdf`): the full bill
  list of the biennium, for the first run and the daily check for new bills.

Michigan numbers bills per two-year session (HB 4001 up in the House, SB 1 up in the Senate), so
the bill key is the biennium, the type, and the number (rule 6). The ObjectName's year is the
year the bill was introduced and is kept only to name the bill to the API. Only bills (HB, SB)
are read; resolutions and the lettered joint resolutions stay with Open States.

The API changes shape without notice as any site can, so every payload is checked: a payload
that does not have the expected elements raises `ShapeChanged`, the bill fails and is retried,
and nothing is written from it (decision 0149, section 1).
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "mi-legislature"
MI = "ocd-jurisdiction/country:us/state:mi/government"
TZ = "America/Detroit"
HOST = "https://legislature.mi.gov"
FEED_URL = f"{HOST}/documents/publications/RssFeeds/billupdate.xml"
SERVICE = f"{HOST}/litwebservices/litwebservices.asmx"
LOWER, UPPER = "mi-lower", "mi-upper"
ORIGIN = {"HB": LOWER, "SB": UPPER}
# The four calls that make one bill, by raw part name.
OPS = {
    "general": "GetBillGeneralInfo",
    "history": "GetHistoryActionsForBill",
    "documents": "GetDocumentsForBill",
    "sponsors": "GetAllSponsorsForBill",
}
LISTING_CHAMBERS = ("House", "Senate")
_NS = "{http://www.legislature.mi.gov/LITWebServices/}"
_OBJECT = re.compile(r"\b(\d{4})-(HB|SB)-0*([1-9]\d*)\b")
_LISTED = re.compile(r">(\d{4})-([HS])IB-0*([1-9]\d*)\.pdf<", re.IGNORECASE)


class ShapeChanged(ValueError):
    """A payload without the elements the parser reads: the source changed its format."""


class NotABill(ValueError):
    """The API knows no such bill (an empty answer): counted and skipped, not an error."""


@dataclass(frozen=True, order=True)
class BillName:
    year: int  # the year of introduction, as the ObjectName gives it
    bill_type: str  # 'HB' or 'SB'
    number: int

    @property
    def object_name(self) -> str:
        return f"{self.year}-{self.bill_type}-{self.number}"

    @property
    def biennium(self) -> str:
        return biennium_of(self.year)

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"

    @classmethod
    def parse(cls, text: str) -> BillName | None:
        m = _OBJECT.search(text or "")
        return cls(int(m[1]), m[2], int(m[3])) if m else None


def biennium_of(year: int) -> str:
    """'2025-2026' for 2025 and 2026: a Legislature sits from January of an odd year."""
    start = year if year % 2 else year - 1
    return f"{start}-{start + 1}"


def service_url(op: str, name: BillName) -> str:
    return f"{SERVICE}/{op}?BillYear={name.year}&BillType={name.bill_type}&BillNumber={name.number}"


def listing_url(biennium: str, chamber: str) -> str:
    return f"{HOST}/documents/{biennium}/billintroduced/{chamber}/pdf/"


def clean(text: str | None) -> str:
    """The API escapes its text twice ('&amp;amp;', '&#39;'): unescape what is left after the
    XML parse, and collapse runs of spaces."""
    return " ".join(html.unescape(text or "").split())


# --- the change feed and the bill list --------------------------------------------------------


@dataclass(frozen=True)
class Feed:
    built: str  # lastBuildDate, as the feed prints it
    items: dict[BillName, str]  # each bill and its item text (title and Last Action)
    skipped: int  # items that name no bill (a resolution)


def parse_feed(body: bytes) -> Feed:
    root = ET.fromstring(body)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise ShapeChanged("billupdate.xml: no rss channel")
    items: dict[BillName, str] = {}
    skipped = 0
    for item in channel.findall("item"):
        link = item.findtext("link") or item.findtext("guid") or ""
        name = BillName.parse(link)
        if name is None:
            skipped += 1
            continue
        items[name] = clean(f"{item.findtext('title')} {item.findtext('description')}")
    return Feed((channel.findtext("lastBuildDate") or "").strip(), items, skipped)


def parse_listing(body: bytes) -> set[BillName]:
    """Every bill in one chamber's introduced-bill directory listing."""
    text = body.decode("utf-8", "replace")
    if "billintroduced" not in text.lower():
        raise ShapeChanged("introduced-bill listing: not a directory listing")
    return {BillName(int(m[1]), f"{m[2].upper()}B", int(m[3])) for m in _LISTED.finditer(text)}


# --- one bill ---------------------------------------------------------------------------------


def inner(body: bytes, part: str) -> list[ET.Element]:
    """The XML inside the API's `<string>` answer: one `<root>` document, or (for sponsors)
    several `<root>` documents one after another. An empty answer gives none."""
    outer = ET.fromstring(body)
    if outer.tag != f"{_NS}string":
        raise ShapeChanged(f"{part}: answer is <{outer.tag}>, not <string>")
    text = (outer.text or "").strip()
    if not text:
        return []
    docs = list(ET.fromstring(f"<answer>{text}</answer>"))
    for doc in docs:
        if doc.tag != "root":
            raise ShapeChanged(f"{part}: document is <{doc.tag}>, not <root>")
    return docs


def _rows(body: bytes, part: str, tag: str) -> list[ET.Element]:
    return [row for doc in inner(body, part) for row in doc.findall(tag)]


def _need(el: ET.Element, tag: str, part: str) -> str:
    value = el.findtext(tag)
    if value is None:
        raise ShapeChanged(f"{part}: <{el.tag}> has no <{tag}>")
    return value


# Who acts. The governor's lines are the executive, with no chamber, as Open States stores them;
# the Secretary of State's filing and the public act number are 'other'.
_EXECUTIVE = re.compile(r"\b(by|to) (the )?governor\b", re.I)
_OTHER = re.compile(r"^(filed with (the )?secretary of state|assigned pa\b)", re.I)
_PUBLIC_ACT = re.compile(r"^assigned PA (\d+)'(\d{2})\b", re.I)
_REFERRAL = re.compile(r"\breferred to committee on (?P<name>.+?)(?: with .*)?$", re.I)
_WHOLE = re.compile(r"committee of the whole", re.I)
# A chamber's message that the other chamber passed the bill opens its part of the history.
_RECEIPT = re.compile(
    r"^(passed by (the )?(house|senate)\b|received (in|from) (the )?(house|senate)\b"
    r"|returned from (the )?(house|senate)\b)",
    re.I,
)
_REPORTED = re.compile(
    r"^reported (favorably|with recommendation|without recommendation)\b"
    r"|^reported by committee on .* (favorably|with recommendation)",
    re.I,
)


def classify(text: str, first: bool) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one history line. House lines are in lower case and Senate
    lines in capitals, so every rule ignores case. `first` marks the bill's first line in its
    origin chamber, the introduction."""
    c: list[ActionClass] = []
    low = text.lower()
    if low.startswith("introduced by") and first:
        c.append("introduction")
    if low.startswith("read a first time"):
        c.append("reading-1")
    if _REFERRAL.search(text) and not _WHOLE.search(text):
        c.append("referral-committee")
    if _REPORTED.search(text) and not _WHOLE.search(text):
        c.append("committee-passage")
    if low.startswith("read a second time"):
        c.append("reading-2")
    if low.startswith("read a third time"):
        c.append("reading-3")
    if re.match(r"^(passed|adopted)\b", low) and not _RECEIPT.match(text):
        c.append("passage")
    if _RECEIPT.match(text):
        c.append("receipt")
    if re.match(r"^(house|senate) (substitute|amendment)", low) and "concurred in" in low:
        c.append("concurrence")
    if re.match(r"^substitute \([hs]-\d+\) adopted|^substitute \([hs]-\d+\) concurred in", low):
        c.append("substitution")
    if re.match(r"^(floor )?amendments?(\(s\))? adopted", low):
        c.append("amendment-passage")
    if low.startswith("amendment(s) defeated"):
        c.append("amendment-failure")
    if re.match(r"^presented to (the )?governor", low):
        c.append("executive-receipt")
    if re.match(r"^approved by (the )?governor", low):
        c.append("executive-signature")
    if re.match(r"^vetoed by (the )?governor", low):
        c.append("executive-veto")
    if re.match(r"^vote reconsidered", low):
        c.append("reconsideration")
    if low.startswith("filed with secretary of state"):
        c.append("filing")
    return tuple(dict.fromkeys(c))


def _actions(body: bytes, origin: str) -> list[ActionSnap]:
    rows = []
    for el in _rows(body, "history", "history"):
        when = _need(el, "HistoryDate", "history")
        text = clean(_need(el, "Action", "history"))
        seq = _need(el, "sequenceNo", "history")
        if not text:
            continue
        try:
            acted_on = datetime.fromisoformat(when).date()  # Michigan time, as the site prints it
            order = int(seq)
        except ValueError as e:
            raise ShapeChanged(f"history: {e}") from e
        journal = (el.findtext("JournalChamber") or "").strip().upper()
        rows.append((order, acted_on, journal, text))
    rows.sort(key=lambda r: r[0])  # the official order; a line's time can run backwards
    out: list[ActionSnap] = []
    introduced = False
    for _, acted_on, journal, text in rows:
        chamber = {"HJ": LOWER, "SJ": UPPER}.get(journal)
        actor = "chamber"
        if _EXECUTIVE.search(text):
            chamber, actor = None, "executive"
        elif _OTHER.match(text):
            chamber, actor = None, "other"
        classes = classify(text, not introduced and chamber == origin)
        introduced = introduced or "introduction" in classes
        m = _REFERRAL.search(text)
        ref = m["name"].strip() if m and chamber and not _WHOLE.search(text) else None
        out.append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=text,
                classification=classes,
                committee_ref=ref,
            )
        )
    return out


def _versions(body: bytes) -> list[VersionSnap]:
    rows = []
    for el in _rows(body, "documents", "documentversions"):
        url = clean(_need(el, "documenturl", "documents")).replace(" ", "%20")
        key = clean(_need(el, "ObjectName", "documents"))
        label = clean(_need(el, "Version", "documents"))
        order = int(el.findtext("BillVersionValue") or 0)
        when = (el.findtext("ActionDate") or "").strip()
        version_date = None
        if when and not when.endswith("/1900"):  # 1/1/1900 means no date
            month, day, year = when.split("/")
            version_date = date(int(year), int(month), int(day))
        if url.startswith("http://"):
            url = "https://" + url[len("http://") :]  # the site serves HTTPS only (HSTS)
        media = "application/pdf" if url.lower().endswith(".pdf") else "text/html"
        rows.append(
            (
                order,
                key,
                VersionSnap(
                    source_version_key=key,
                    version_label=label,
                    version_date=version_date,
                    url=url,
                    media_type=media,
                ),
            )
        )
    rows.sort(key=lambda r: (r[0], r[1]))
    # The API can list one document twice, row for row (HB 6376 of 2026, K-253). Its ObjectName
    # is the version's key, unique per bill in core.bill_versions, so the first row of each key
    # is the version.
    seen: set[str] = set()
    out: list[VersionSnap] = []
    for _, key, version in rows:
        if key not in seen:
            seen.add(key)
            out.append(version)
    return out


_SPONSOR = re.compile(r"^(?P<title>Rep|Sen)\.\s+(?P<name>.+?)\s*(?:\((?P<district>\d+)\))?$")


def _sponsors(body: bytes) -> list[SponsorSnap]:
    """'Rep. A.  Bollin (49)' -> 'A. Bollin' in the House, matched to a member by initial and
    family name (decision 0102). The first in the source's order is the primary sponsor."""
    rows = []
    for el in _rows(body, "sponsors", "sponsors"):
        raw = clean(_need(el, "UniqueName", "sponsors"))
        m = _SPONSOR.match(raw)
        name = m["name"] if m else raw
        chamber = (LOWER if m["title"] == "Rep" else UPPER) if m else None
        rows.append((int(el.findtext("SequenceNo") or 0), name, chamber))
    rows.sort(key=lambda r: r[0])
    return [
        SponsorSnap(
            name_raw=name,
            kind="primary" if i == 1 else "cosponsor",
            ordinal=i,
            chamber_id=chamber,
        )
        for i, (_, name, chamber) in enumerate(rows, start=1)
    ]


def parse_bill(parts: Mapping[str, bytes], name: BillName) -> BillSnapshot:
    general = _rows(parts["general"], "general", "bill")
    if not general:
        raise NotABill(f"no such bill: {name.object_name}")
    info = general[0]
    # The API pads a number under 1000 to four digits ('2025-SB-0001' for SB 1, K-253): the
    # answer must name the requested bill, compared as a bill name, never as text. The stored
    # key stays the one unpadded form `name.object_name` (rule 6).
    if BillName.parse(clean(info.findtext("ObjectName"))) != name:
        raise ShapeChanged(f"general: {info.findtext('ObjectName')!r} for {name.object_name}")
    title = clean(_need(info, "digesttitle", "general"))
    if not title:
        raise ShapeChanged(f"general: no title for {name.object_name}")
    origin = ORIGIN[name.bill_type]
    actions = _actions(parts["history"], origin)
    introduced = next((a.acted_on for a in actions if "introduction" in a.classification), None)
    cite = None
    for a in actions:
        if m := _PUBLIC_ACT.match(a.description):
            cite = f"PA {int(m[1])} of 20{m[2]}"
    return BillSnapshot(
        source=SOURCE,
        source_key=name.object_name,
        jurisdiction_id=MI,
        session_identifier=name.biennium,
        bill_type=name.bill_type,
        base_number=name.number,
        identifier=name.identifier,
        origin_chamber_id=origin,
        title=title,
        classification=("bill",),
        introduced_on=introduced or (actions[0].acted_on if actions else None),
        session_law_cite=cite,
        actions=tuple(actions),
        versions=tuple(_versions(parts["documents"])),
        sponsors=tuple(_sponsors(parts["sponsors"])),
        fiscal_links=_fiscal(parts, name),
    )


def _fiscal(parts: Mapping[str, bytes], name: BillName) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal agencies' analyses the bill page lists (K-478), when the page was read."""
    if "page" not in parts:
        return ()
    from kestrel_ingest.adapters.mi_legislature.fiscal import fiscal_links  # it imports us

    return fiscal_links(parts["page"], name)
