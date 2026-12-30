"""New Mexico measure pages and roll calls to BillSnapshots (K-147, decision 0382, rules 6 to 9).

A measure page (`/Legislation/Legislation?chamber=H&legType=B&legNo=9&year=26`) holds:

* the id, title, the sponsors who carry the measure, and its location ('Chaptered', 'Vetoed');
* the text panel: the introduced text, committee substitutes, the amendments in context and
  the final version, each with the day it was posted;
* the tabs: every sponsor (with their `SponCode`), the vote PDFs, committee reports, floor
  amendments, the Governor's messages, and the actions.

**Actions** print 'Legislative Day: 3', 'Calendar Day: 01/30/2026' and the action in words. The
calendar day is a Mountain date (rule 7). Some actions carry no calendar day (decision 0382):

* the prefile referral ('Sent to HPREF') before the first dated action takes the day the
  introduced text was posted;
* 'Signed by Governor - Chapter 5 - Feb. 5' takes the day it names, in the session's year;
* 'Vetoed by Governor' takes the day of the Governor's message, when one is posted;
* any other ('Pocket Veto', 'Action Postponed Indefinitely', the presiding officers' signatures
  on a measure the Governor does not sign) takes the latest day the page shows before it: the
  earliest day it can have happened.

**The key** is the session year, the type and the number (rule 6): New Mexico numbers each
session's measures afresh, and Open States names its regular sessions by year ('2026'). A
committee substitute keeps the measure's number, and the star the listing prints before an id
('*HB 1') marks an emergency clause, so neither is part of the key.

**Committees** are named on the page only by their codes ('HJC', 'SFC'), so a committee is kept
by its code, the chamber its first letter names.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote

from kestrel_ingest.adapters.nm_nmlegis import endpoints
from kestrel_ingest.adapters.nm_nmlegis.fiscal import fiscal_links
from kestrel_ingest.adapters.nm_nmlegis.listing import (
    NM,
    SOURCE,
    TZ,
    ShapeChanged,
    clean,
    split_id,
)
from kestrel_ingest.adapters.nm_nmlegis.votes import RollCall, parse_roll_call
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

__all__ = ["NM", "SOURCE", "TZ", "ShapeChanged", "page_digest", "parse_bill"]

CHAMBERS = {"H": "nm-lower", "S": "nm-upper"}
KINDS = {
    "B": "bill",
    "JR": "joint resolution",
    "CR": "concurrent resolution",
    "R": "resolution",
    "JM": "joint memorial",
    "M": "memorial",
}
_PREFILE = {"HPREF", "SPREF"}
_FISCAL = {"HAFC", "SFC", "HTRC", "STBTC"}
_RULES = {"HRC", "SRC"}
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}

_PAGE_START = b'id="MainContent_formViewLegislation"'
_PAGE_END = b'<div class="footer'


def page_digest(body: bytes) -> str:
    """SHA-256 of what the parser reads: the page's view state and script links change on every
    request, so they are left out."""
    start = body.find(_PAGE_START)
    end = body.find(_PAGE_END, start + 1)
    if start < 0 or end < 0:
        raise ShapeChanged("measure page: the content's bounds were not found")
    return hashlib.sha256(body[start:end]).hexdigest()


def us_date(text: str) -> date:
    """'1/13/26' or '01/30/2026' -> a date."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})", text.strip())
    if not m:
        raise ShapeChanged(f"unknown date {text!r}")
    year = int(m[3])
    return date(year + 2000 if year < 100 else year, int(m[1]), int(m[2]))


# --- the page ----------------------------------------------------------------------------------


def _span(page: str, ident: str) -> str | None:
    m = re.search(rf'id="{re.escape(ident)}"[^>]*>(.*?)</(?:span|a)>', page, re.S)
    return clean(m[1]) if m else None


@dataclass(frozen=True)
class Link:
    path: str  # relative to the session folder: 'bills/house/HB0009.pdf'
    label: str
    posted: date | None


def _links(fragment: str) -> list[Link]:
    out = []
    for m in re.finditer(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', fragment, re.S):
        href = html.unescape(m[1])
        found = re.search(r"/Sessions/[^/]+/(.+)$", unquote(href))
        if not found:
            continue
        badge = re.search(r'<span[^>]*class="badge"[^>]*>(.*?)</span>', m[2], re.S)
        label = clean(m[2][: badge.start()] if badge else m[2])
        posted = us_date(clean(badge[1])) if badge and clean(badge[1]) else None
        out.append(Link(found[1], label, posted))
    return out


def _between(page: str, start: str, end: str) -> str:
    i = page.find(start)
    if i < 0:
        return ""
    j = page.find(end, i + len(start))
    return page[i : j if j > 0 else len(page)]


@dataclass(frozen=True)
class Action:
    day: date | None
    text: str


def _actions(page: str) -> list[Action]:
    table = _between(
        page, 'id="MainContent_tabContainerLegislation_tabPanelActions_dataListActions"', "</table>"
    )
    if not table:
        raise ShapeChanged("measure page: no action list")
    out = []
    for m in re.finditer(r'_lblAction_\d+"[^>]*>(.*?)</span>', table, re.S):
        raw = m[1]
        day = re.search(r"Calendar Day:\s*(\d{1,2}/\d{1,2}/\d{4})", raw)
        words = re.search(r"<(strong|b)>(.*?)</\1>", raw, re.S)
        text = clean(
            words[2] if words else re.sub(r"Legislative Day:.*?</br>", "", raw, flags=re.S)
        )
        if not text:
            continue
        out.append(Action(us_date(day[1]) if day else None, text))
    return out


# --- actions -----------------------------------------------------------------------------------

_SENT = re.compile(r"^Sent to (?P<code>[HS][A-Z]+)\b")
_REPORTED = re.compile(r"^(?P<code>[HS][A-Z]+): Reported by committee")
_SIGNED = re.compile(
    r"^Signed by Governor - Chapter (?P<ch>\d+)(?: - (?P<mon>[A-Z][a-z]{2})\.? (?P<day>\d{1,2}))?"
)
_CLASSES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple(
    (re.compile(p, re.IGNORECASE), c)
    for p, c in (
        (
            r"Do Not Pass but with a Do Pass recommendation on Committee Substitution",
            ("committee-passage", "committee-passage-favorable", "substitution"),
        ),
        (
            r"Reported by committee with Do Pass",
            ("committee-passage", "committee-passage-favorable"),
        ),
        (
            r"Reported by committee with Do Not Pass",
            ("committee-passage", "committee-passage-unfavorable"),
        ),
        (r"Reported by committee without recommendation", ("committee-passage",)),
        (r"^Passed in the (House|Senate)", ("passage",)),
        (r"^Failed to Pass", ("failure",)),
        (r"has concurred with", ("concurrence",)),
        (r"Floor Amendment$", ("amendment-passage",)),
        (r"^Signed by Governor", ("executive-signature",)),
        (r"^Vetoed by Governor|^Pocket Veto", ("executive-veto",)),
        (r"veto overrid", ("veto-override-passage",)),
        (r"Postponed Indefinitely", ("deferral", "failure")),
        (r"^Withdrawn", ("withdrawal",)),
        (r"^Tabled", ("deferral",)),
    )
)


def classify(text: str) -> tuple[str, ...]:
    for pattern, classes in _CLASSES:
        if pattern.search(text):
            return classes
    return ()


def _chamber_named(text: str) -> str | None:
    """The chamber an action's words name first."""
    m = re.search(r"\b(House|Senate)\b", text)
    if not m:
        return None
    return CHAMBERS["H" if m[1] == "House" else "S"]


def _committee(code: str) -> CommitteeSnap:
    kind = "fiscal" if code in _FISCAL else "rules" if code in _RULES else "policy"
    return CommitteeSnap(
        source_key=f"{SOURCE}:{code}",
        name=code,
        chamber_id=CHAMBERS[code[0]],
        kind=kind,  # type: ignore[arg-type]
    )


def _date_actions(
    actions: Sequence[Action], year: int, introduced: date | None, veto_message: date | None
) -> list[date | None]:
    """Each action's day, by the rules in the module docstring. None: no day can be given."""
    days: list[date | None] = []
    latest: date | None = None
    first_dated = next((a.day for a in actions if a.day), None)
    for a in actions:
        day = a.day
        if day is None:
            signed = _SIGNED.match(a.text)
            if signed and signed["mon"] in _MONTHS:
                day = date(year, _MONTHS[signed["mon"]], int(signed["day"]))
            elif a.text.startswith("Vetoed by Governor") and veto_message:
                day = veto_message
            elif latest is None:
                day = introduced or first_dated
            else:
                day = latest
        if day is not None and (latest is None or day > latest):
            latest = day
        days.append(day)
    return days


def _action_snaps(
    actions: Sequence[Action],
    days: Sequence[date | None],
    origin: str,
    committees: dict[str, CommitteeSnap],
) -> tuple[ActionSnap, ...]:
    out = []
    introduced = False
    for a, day in zip(actions, days, strict=True):
        if day is None:
            continue
        text = a.text
        classes = classify(text)
        chamber: str | None
        actor = "chamber"
        committee_key = None
        sent = _SENT.match(text)
        reported = _REPORTED.match(text)
        if sent:
            code = sent["code"]
            chamber = CHAMBERS[code[0]]
            if code in _PREFILE:
                classes = ("filing",)
            else:
                committees.setdefault(code, _committee(code))
                committee_key = committees[code].source_key
                classes = ("referral-committee",)
                if not introduced and chamber == origin:
                    classes = ("introduction", "referral-committee")
                    introduced = True
        elif reported:
            code = reported["code"]
            chamber = CHAMBERS[code[0]]
            actor = "committee"
            committees.setdefault(code, _committee(code))
            committee_key = committees[code].source_key
        elif text == "Not Printed":
            chamber = origin
            if not introduced:
                classes = ("introduction",)
                introduced = True
        elif re.match(r"^(Signed by Governor|Vetoed by Governor|Pocket Veto)", text):
            chamber, actor = None, "executive"
        elif re.search(r"Postponed Indefinitely|^Signed by one or both houses", text):
            chamber, actor = None, "other"
        else:
            chamber = _chamber_named(text)
            if re.match(r"^Bill recalled from the (House|Senate)", text):
                # 'recalled from the House for further consideration by the Senate'
                chamber = _chamber_named(text.split(" by the ", 1)[-1]) or chamber
            if chamber is None:
                actor = "other"
        out.append(
            ActionSnap(
                acted_on=day,
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=text,
                classification=classes,  # type: ignore[arg-type]
                committee_source_key=committee_key,
            )
        )
    return tuple(out)


def action_days(page: str, year: int) -> tuple[list[Action], list[date | None]]:
    """The page's actions, and the day each one is given (the module docstring's rules)."""
    introduced = next(
        (v.version_date for v in _versions(page, year) if v.version_label.startswith("Introduced")),
        None,
    )
    vetoes = _links(
        _between(page, 'id="MainContent_tabContainerLegislation_tabPanelVetoes"', "</table>")
    )
    veto_message = next((v.posted for v in vetoes if v.posted), None)
    actions = _actions(page)
    return actions, _date_actions(actions, year, introduced, veto_message)


# --- versions and sponsors ---------------------------------------------------------------------


def _versions(page: str, year: int) -> tuple[VersionSnap, ...]:
    panel = _between(page, 'id="MainContent_panelLegislationInformation"', "<hr")
    out = []
    seen = set()
    for link in _links(panel):
        if not link.path.lower().endswith(".pdf") or link.path in seen:
            continue
        seen.add(link.path)
        label = re.sub(r"\s*\(PDF\)$", "", link.label) or link.path.rsplit("/", 1)[-1]
        folder, _, name = link.path.rpartition("/")
        out.append(
            VersionSnap(
                source_version_key=link.path,
                version_label=label,
                version_date=link.posted,
                url=endpoints.file(year, folder, name),
                media_type="application/pdf",
            )
        )
    return tuple(out)


def _sponsors(page: str) -> tuple[SponsorSnap, ...]:
    top = re.findall(
        r'id="MainContent_formViewLegislation_linkSponsor\d*"[^>]*SponCode=([A-Z]+)[^>]*>(.*?)</a>',
        page,
        re.S,
    )
    tab = re.findall(
        r'dataListSponsors_linkSponsor_\d+"[^>]*SponCode=([A-Z]+)[^>]*>.*?'
        r'lblSponsorName_\d+">(.*?)</span>',
        page,
        re.S,
    )
    out: list[SponsorSnap] = []
    seen: set[str] = set()
    for rows, kind in ((top, "primary"), (tab, "cosponsor")):
        for code, name in rows:
            if code in seen or not clean(name):
                continue
            seen.add(code)
            out.append(
                SponsorSnap(
                    name_raw=clean(name),
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out) + 1,
                    source_member_id=code,
                    chamber_id=CHAMBERS.get(code[0]),
                )
            )
    return tuple(out)


# --- votes -------------------------------------------------------------------------------------


def _motion(rc: RollCall, file_name: str) -> tuple[str, str]:
    """The motion's words and its kind. A Senate file 'FS<n>' is a floor amendment's roll call,
    even when the PDF prints only the measure (HB0009FS1.PDF)."""
    amend = re.search(r"FS(\d+)\.PDF$", file_name, re.I)
    text = rc.motion
    upper = text.upper()
    if amend and "AMENDMENT" not in upper:
        text = f"Senate floor amendment {amend[1]}: {text}"
    upper = text.upper()
    if "AMENDMENT" in upper:
        return text, "amendment"
    if "CONCUR" in upper:
        return text, "concurrence"
    if "VETO" in upper or "OVERRIDE" in upper:
        return text, "override"
    if "RECONSIDER" in upper:
        return text, "reconsider"
    if rc.chamber == "S" or "FINAL PASSAGE" in upper:
        return text, "passage"  # a Senate roll call that prints only the measure: its passage
    return text, "other"


def vote_snap(rc: RollCall, file_name: str, year: int) -> VoteSnap:
    motion, kind = _motion(rc, file_name)
    return VoteSnap(
        source_key=rc.source_key(SOURCE, year),
        day_seq=rc.sequence,
        chamber_id=rc.chamber_id,
        voted_on=rc.voted_on,
        voted_at=rc.voted_at,
        motion=motion,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold="other",
        result=rc.result,  # type: ignore[arg-type]
        reported_counts=dict(rc.counts),
        casts=tuple(CastSnap(name_raw=c.name, position=c.position) for c in rc.casts),  # type: ignore[arg-type]
        count_failed=rc.count_failed,
    )


def roll_calls_for(
    files: Iterable[tuple[str, bytes]], bill_type: str, number: int, year: int
) -> tuple[VoteSnap, ...]:
    """The roll calls among `files` that are this measure's: a PDF that names another measure
    (the House files HB 2's roll call as HB0003HVOTE.PDF too) is that measure's. One roll call
    filed under two names is kept once."""
    votes: dict[str, VoteSnap] = {}
    for name, body in sorted(files):
        rc = parse_roll_call(body)
        if rc.measure is not None and rc.measure != (bill_type, number):
            continue
        snap = vote_snap(rc, name, year)
        votes.setdefault(snap.source_key, snap)
    return tuple(sorted(votes.values(), key=lambda v: (v.voted_on, v.source_key)))


# --- the measure -------------------------------------------------------------------------------


def parse_bill(
    body: bytes, year: int, bill_type: str, number: int, votes: Iterable[tuple[str, bytes]] = ()
) -> BillSnapshot:
    """One measure page and its roll call PDFs (file name, bytes). Raises ShapeChanged on a
    page of an unknown shape."""
    page = body.decode("utf-8", "replace")
    page_digest(body)  # the bounds check
    shown = _span(page, "MainContent_formViewLegislation_lblBillID")
    if shown is None or split_id(shown) != (bill_type, number):
        raise ShapeChanged(f"{bill_type} {number}: the page is for {shown!r}")
    title = _span(page, "MainContent_formViewLegislation_lblTitle") or f"{bill_type} {number}"
    origin = CHAMBERS[bill_type[0]]
    versions = _versions(page, year)
    introduced = next(
        (v.version_date for v in versions if v.version_label.startswith("Introduced")), None
    )
    actions, days = action_days(page, year)
    committees: dict[str, CommitteeSnap] = {}
    snaps = _action_snaps(actions, days, origin, committees)
    chapter = next((m["ch"] for a in actions if (m := _SIGNED.match(a.text))), None)
    first = next((a.acted_on for a in snaps if "introduction" in a.classification), None)
    kind = KINDS.get(bill_type[1:], "bill")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{year}/{bill_type}{number}",
        jurisdiction_id=NM,
        session_identifier=str(year),
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=origin,
        title=title,
        classification=(kind,),
        introduced_on=first or introduced,
        session_law_cite=f"{year} N.M. Laws, ch. {int(chapter)}" if chapter else None,
        actions=snaps,
        versions=versions,
        sponsors=_sponsors(page),
        votes=roll_calls_for(votes, bill_type, number, year),
        committees=tuple(committees[k] for k in sorted(committees)),
        fiscal_links=fiscal_links(body),
        simple_resolution=bill_type[1:] in ("M", "R"),
    )
