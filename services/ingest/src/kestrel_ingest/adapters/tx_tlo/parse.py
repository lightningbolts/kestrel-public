"""Texas Legislature Online bill history XML (K-110, decision 0230).

The Texas Legislative Council publishes each bill's history on its anonymous FTP site,
`ftp.legis.state.tx.us`, the channel it asks data firms to use instead of the website:

* `/bills/<session>/billhistory/history_periodic.xml`: the bills whose history changed today,
  one `<bill id path timestamp>` per hourly batch (a bill changed twice appears twice).
* `/bills/<session>/billhistory/history.xml`: the same list for the whole previous day, rewritten
  at 2:00 AM Central.
* `/bills/<session>/billhistory/<type>/<group>/<id>.xml`: one bill's history, for example
  `house_bills/HB01200_HB01299/HB 1208.xml`.

The session code is the folder name and Open States's session identifier: `89R` (regular),
`891` (first called session). Each session numbers its own bills (rule 6).

Action text is the source's own description, without its comment, exactly as Open States stores
it from the same file: the two sources then give one action the same hash (rule 8), so the fast
adapter takes over Open States's rows instead of writing them twice (decision 0014). The
comment (a record vote number, an amendment's author) is left out for the same reason.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from kestrel_ingest.backfill.seed import ordinal
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "tx-tlo"
TX = JURISDICTIONS["tx"].id
TZ = "America/Chicago"
HOST = "ftp.legis.state.tx.us"
LOWER, UPPER = "tx-lower", "tx-upper"

# Bill type -> its folder under billhistory/.
FOLDERS = {
    "HB": "house_bills",
    "HCR": "house_concurrent_resolutions",
    "HJR": "house_joint_resolutions",
    "HR": "house_resolutions",
    "SB": "senate_bills",
    "SCR": "senate_concurrent_resolutions",
    "SJR": "senate_joint_resolutions",
    "SR": "senate_resolutions",
}
# The Open Civic Data classification Open States gives each type.
KINDS = {"B": "bill", "R": "resolution", "CR": "concurrent resolution", "JR": "joint resolution"}

SESSION = re.compile(r"^\d{2}[R1-9]$")
BILL_ID = re.compile(r"^(HB|HCR|HJR|HR|SB|SCR|SJR|SR) ([1-9]\d{0,4})$")
_PATH = re.compile(
    r"^/bills/(?P<session>\d{2}[R1-9])/billhistory/(?P<folder>[a-z_]+)/"
    r"(?P<type>[A-Z]{2,3})\d{5}_(?P=type)\d{5}/(?P<id>(?P=type) [1-9]\d{0,4})\.xml$"
)


class NotABill(ValueError):
    pass


def session_order(code: str) -> tuple[int, int]:
    """Sessions in the order they meet: 89R, 891, 892, 90R."""
    return int(code[:2]), 0 if code[2] == "R" else int(code[2])


def session_row(code: str) -> tuple[str, str, date | None, date | None]:
    """(name, kind, start, end) of a session the FTP site lists, named as Open States names it
    ('89th Legislature (2025)', '89th Legislature, 1st Called Session (2025)'). A regular session
    convenes on the second Tuesday of January of an odd year (Government Code 301.001) and lasts
    140 days (Texas Constitution, article III, section 24): 90R runs January 12 to May 31,
    2027. A called session's year and dates are not in the folder name, so they stay empty
    until Open States fills its row."""
    if not SESSION.match(code):
        raise ValueError(f"not a Texas session code: {code!r}")
    legislature = int(code[:2])
    if code[2] != "R":
        return (
            f"{ordinal(legislature)} Legislature, {ordinal(int(code[2]))} Called Session",
            ("special"),
            None,
            None,
        )
    year = 1847 + 2 * legislature  # the 89th met in 2025
    first = date(year, 1, 1)
    start = first + timedelta(days=(1 - first.weekday()) % 7 + 7)  # the second Tuesday
    return (
        f"{ordinal(legislature)} Legislature ({year})",
        "regular",
        start,
        start + timedelta(days=139),
    )


@dataclass(frozen=True)
class Listed:
    """One line of a change list."""

    bill_id: str  # 'HB 164'
    path: str  # '/bills/891/billhistory/house_bills/HB00100_HB00199/HB 164.xml'
    stamp: datetime  # the batch time, Central, naive


def list_url(session: str, daily: bool) -> str:
    name = "history.xml" if daily else "history_periodic.xml"
    return f"ftp://{HOST}/bills/{session}/billhistory/{name}"


def bill_path(session: str, bill_id: str) -> str:
    """The history file of one bill: 'HB 1208' -> .../house_bills/HB01200_HB01299/HB 1208.xml.
    The first group of a type starts at 1 (HB00001_HB00099)."""
    m = BILL_ID.match(bill_id)
    if m is None or not SESSION.match(session):
        raise NotABill(f"{session} {bill_id}")
    kind, number = m[1], int(m[2])
    low = number // 100 * 100
    group = f"{kind}{max(low, 1):05d}_{kind}{low + 99:05d}"
    return f"/bills/{session}/billhistory/{FOLDERS[kind]}/{group}/{bill_id}.xml"


def check_path(path: str, session: str) -> str | None:
    """The bill id of a change list path inside this session's billhistory folder, or None.
    Only such paths are fetched, so a list can never send the runner elsewhere."""
    m = _PATH.match(path)
    if m is None or m["session"] != session or bill_path(session, m["id"]) != path:
        return None  # the runner fetches by bill_path, so the two must agree
    return m["id"]


def _stamp(text: str) -> datetime:
    return datetime.strptime(text.strip(), "%m/%d/%Y %I:%M %p")


def parse_change_list(body: bytes) -> list[Listed]:
    """Every line of history.xml or history_periodic.xml. An interim day is `<bills />`."""
    root = ET.fromstring(body)
    if root.tag != "bills":
        raise ValueError(f"not a TLO change list: <{root.tag}>")
    out = []
    for el in root.findall("bill"):
        bill_id, path, stamp = (el.get(k, "").strip() for k in ("id", "path", "timestamp"))
        if not (bill_id and path and stamp):
            raise ValueError(f"change list line without id, path, or timestamp: {el.attrib}")
        out.append(Listed(bill_id, path, _stamp(stamp)))
    return out


def _date(text: str) -> date:
    return datetime.strptime(text.strip(), "%m/%d/%Y").date()


def _names(text: str | None) -> list[str]:
    return [n.strip() for n in (text or "").split("|") if n.strip()]


# --- actions -----------------------------------------------------------------------------------

# (pattern on the lower-cased description, its classes). The first match wins. Written for this
# source from the descriptions in the recorded files; Open States's own action rules (GPL) are
# not used (rule 22).
_PATTERNS: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^filed$", ("filing", "introduction")),
    (r"^read first time$", ("reading-1",)),
    (r"^(referred|recommended to be sent) to ", ("referral-committee",)),
    (r"^received from the (house|senate)$", ("receipt",)),
    (r"^reported (from s/c )?favorabl", ("committee-passage-favorable",)),
    (r"^reported (from s/c )?unfavorabl", ("committee-passage-unfavorable",)),
    (r"^read 2nd time", ("reading-2",)),
    (r"^read 3rd time$", ("reading-3",)),
    (r"^passed( as (amended|substituted))?$", ("passage",)),
    (r"^(read (and|&) )?adopted( as (amended|substituted))?$", ("passage",)),
    (r"^(failed to pass|failed of adoption|failed to adopt)", ("failure",)),
    (r"^(house|senate) concurs in (house|senate) amendment\(s\)$", ("concurrence",)),
    (r"^sent to the governor$", ("executive-receipt",)),
    (r"^signed by the governor$", ("executive-signature",)),
    (r"^vetoed by the governor$", ("executive-veto",)),
    (r"^filed without the governor's signature$", ("became-law",)),
    (r"^amendment\(s\) offered$", ("amendment-introduction",)),
    (r"^(amended|amendment adopted|amendment adopted as amended)$", ("amendment-passage",)),
    (r"^(amendment tabled|amendment fails|amendment failed)", ("amendment-failure",)),
    (r"^amendment withdrawn$", ("amendment-withdrawal",)),
    (r"^vote reconsidered$", ("reconsideration",)),
)
_RULES = tuple((re.compile(p), c) for p, c in _PATTERNS)
_REFERRAL = re.compile(r"^(?:Referred to|Recommended to be sent to)\s+(.+)$")


def classify(description: str) -> tuple[ActionClass, ...]:
    text = " ".join(description.split()).lower()
    for pattern, classes in _RULES:
        if pattern.search(text):
            return classes
    return ()


def _action(el: ET.Element) -> ActionSnap:
    number = (el.findtext("actionNumber") or "").strip()
    description = (el.findtext("description") or "").strip()
    if not number or not description:
        raise NotABill(f"action without a number or description: {ET.tostring(el)[:200]!r}")
    where = number[0]
    chamber = {"H": LOWER, "S": UPPER}.get(where)
    classes = classify(description)
    ref = None
    if "referral-committee" in classes:
        m = _REFERRAL.match(" ".join(description.split()))
        ref = m[1] if m else None
    return ActionSnap(
        acted_on=_date(el.findtext("date") or ""),
        chamber_id=chamber,
        actor="executive" if where == "E" else "chamber" if chamber else "other",
        description=description,
        classification=classes,
        committee_ref=ref,
    )


# --- versions and sponsors ---------------------------------------------------------------------


def _versions(root: ET.Element) -> tuple[VersionSnap, ...]:
    """Each bill text version, keyed as Open States keys it from the same file (its description,
    and no date: 'Introduced|'), so the fast adapter takes over the stored version row and its
    text instead of adding a second one (decision 0057). The PDF link first, as there."""
    picked: dict[tuple[str, str], str | None] = {}
    for v in root.iterfind("billtext/docTypes/bill/versions/version"):
        note = " ".join((v.findtext("versionDescription") or "").split())
        pdf = (v.findtext("WebPDFURL") or "").strip()
        html = (v.findtext("WebHTMLURL") or "").strip()
        url, media = (pdf, "application/pdf") if pdf else (html, "text/html")
        if url:
            picked.setdefault((note, url), media)
    first: dict[str, str] = {}
    for note, url in sorted(picked):
        first.setdefault(note, url)
    return tuple(
        VersionSnap(
            source_version_key=f"{note}|" + ("" if first[note] == url else f"|{url}"),
            version_label=note or "Version",
            url=url,
            media_type=media,
        )
        for (note, url), media in picked.items()
    )


def _sponsors(root: ET.Element, origin: str) -> tuple[SponsorSnap, ...]:
    """Authors and coauthors sit in the origin chamber; sponsors and cosponsors carry the bill
    in the other one. A name is the source's short form ('Bell, Cecil')."""
    other = UPPER if origin == LOWER else LOWER
    out: list[SponsorSnap] = []
    roles: tuple[tuple[str, Literal["primary", "cosponsor"], str], ...] = (
        ("authors", "primary", origin),
        ("coauthors", "cosponsor", origin),
        ("sponsors", "primary", other),
        ("cosponsors", "cosponsor", other),
    )
    for tag, kind, chamber in roles:
        for name in _names(root.findtext(tag)):
            out.append(
                SponsorSnap(name_raw=name, kind=kind, ordinal=len(out) + 1, chamber_id=chamber)
            )
    return tuple(out)


# --- the bill ----------------------------------------------------------------------------------


def parse_bill(body: bytes, session: str) -> BillSnapshot:
    """One bill history file as a snapshot. NotABill when the file says the bill does not exist
    or names another session."""
    root = ET.fromstring(body)
    if root.tag != "billhistory":
        raise NotABill(f"not a bill history file: <{root.tag}>")
    label = root.get("bill", "")  # '90(R) HB 1208', '89(1) HB 164'
    m = re.match(r"^(\d{2})\((R|\d)\) (.+)$", label.strip())
    if m is None or f"{m[1]}{m[2]}" != session:
        raise NotABill(f"{label!r} is not a bill of {session}")
    bill_id = m[3]
    idm = BILL_ID.match(bill_id)
    if idm is None:
        raise NotABill(f"unknown bill id {bill_id!r}")
    title = " ".join((root.findtext("caption") or "").split())
    if not title or "Bill does not exist" in title:
        raise NotABill(f"{session} {bill_id}: no caption")
    bill_type, number = idm[1], int(idm[2])
    origin = LOWER if bill_type[0] == "H" else UPPER
    actions = tuple(_action(a) for a in root.findall("actions/action"))
    filed = [a.acted_on for a in actions if "filing" in a.classification]
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{bill_id}",
        jurisdiction_id=TX,
        session_identifier=session,
        bill_type=bill_type,
        base_number=number,
        identifier=bill_id,
        origin_chamber_id=origin,
        title=title,
        classification=(KINDS[bill_type[1:]],),
        subjects=tuple(
            sorted({" ".join(s.text.split()) for s in root.iterfind("subjects/subject") if s.text})
        ),
        introduced_on=min(filed) if filed else (actions[0].acted_on if actions else None),
        actions=actions,
        versions=_versions(root),
        sponsors=_sponsors(root, origin),
        simple_resolution=bill_type in ("HR", "SR"),
    )
