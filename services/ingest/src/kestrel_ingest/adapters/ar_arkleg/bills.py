"""Arkansas bills and their actions from arkleg.state.ar.us (K-140, decision 0258). The roll call
reader in `parse.py` and `live.py` (decision 0094) is separate and unchanged.

Two pages, both on the legislature's own site with no key:

* `/Bills/RecentActivities?date=YYYY-MM-DD`: every history line the legislature posted that day,
  across sessions, newest first. Each row links the bill (`/Bills/Detail?id=HB1220&chamber=House
  &ddBienniumSession=2025%2F2025R`) and gives the chamber, the action and its time. It is the
  change list: the whole day in one page, with no paging (626 rows on 2025-04-15).
* `/Bills/Detail?id=HB1220&ddBienniumSession=2025%2F2025R`: the bill page the roll call reader
  already reads. It gives the title, the originating chamber, the sponsors, the bill and act
  PDFs, the amendments, and the Bill Status History table (chamber, time, action, roll call link).

The snapshot follows what the Open States scraper takes from the same page
(`openstates-scrapers/scrapers/ar/bills.py`), so the takeover from Open States (decision 0014)
re-keys rows instead of announcing them again:

* Action text is the history cell with its spaces collapsed; the chamber is House (ar-lower) or
  Senate (ar-upper) from the Chamber column; the date is the Central date of the time printed
  (rule 7). The rule 8 hash is therefore the Open States one.
* Versions use the URLs and notes Open States stores: the bill text under `/assembly/<year>/
  <slug>/Bills/<bill>.pdf` (a special session's under `/Bills/FTPDocument`), each amendment's PDF
  link, and the act PDF link, all on `www.arkleg.state.ar.us`. The version keys come out as the
  Open States loader builds them ("HB 1220|", "Amendment S1|2025-02-06", "Act 102|").
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import parse_qs, quote, unquote, urlsplit
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ar_arkleg.parse import BASE, TZ, member_key_of
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.openstates.identifiers import parse_openstates_identifier
from kestrel_ingest.pipeline.normalize import action_hash, clean
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "ar-arkleg-bills"  # ingest.runs.adapter, ingest.raw_objects.source, the bill source
AR = jurisdiction_id(BY_ABBR["ar"])
WWW = "https://www.arkleg.state.ar.us"  # the host Open States reads, in its version URLs
CHAMBER = {"House": "ar-lower", "Senate": "ar-upper"}
# Simple resolutions: one chamber's own measure, final once that chamber agrees.
SIMPLE = {"HR", "SR", "HMR", "SMR"}


class PageChanged(ValueError):
    """A page no longer has the shape this parser reads: stop, and write nothing from it."""


# --- sessions and URLs -------------------------------------------------------------------------


def session_of(code: str) -> str:
    """The Open States session identifier of a site session code: '2025/2025R' -> '2025',
    '2023/2024F' -> '2024F', '2025/2026S1' -> '2026S1'. The inverse of `parse.session_code`."""
    m = re.fullmatch(r"(\d{4})/(\d{4})([A-Z]\w*)", unquote(code))
    if not m:
        raise PageChanged(f"Arkansas session code {code!r}")
    return m[2] if m[3] == "R" else m[2] + m[3]


def recent_url(day: date) -> str:
    return f"{BASE}/Bills/RecentActivities?date={day.isoformat()}"


def detail_url(bill: str, code: str) -> str:
    return f"{BASE}/Bills/Detail?id={bill}&ddBienniumSession={quote(code, safe='')}"


def text_url(bill: str, session: str) -> str:
    """The bill text URL Open States stores for the bill (its `scrape_bill`)."""
    slug = session if ("S" in session or session.endswith("F")) else f"{session}R"
    if len(session) > 5:  # a special session
        return f"{WWW}/Bills/FTPDocument?path=%2FBills%2F{slug}%2FPublic%2F{bill}.pdf"
    year = int(session[:4])
    if len(session) > 4 and session[-1] != "1":
        year -= 1
    return f"{WWW}/assembly/{year}/{slug}/Bills/{bill}.pdf"


def _text(fragment: str) -> str:
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", fragment)))


def _when(text: str) -> datetime:
    try:
        return datetime.strptime(text, "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=ZoneInfo(TZ))
    except ValueError as e:
        raise PageChanged(f"Arkansas time {text!r}") from e


# --- the change list ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Activity:
    code: str  # the site's session code, '2025/2025R'
    bill: str  # the site's bill id, 'HB1220'
    chamber: str  # 'House' or 'Senate'
    action: str
    acted_at: datetime

    @property
    def ref(self) -> str:  # one bill of one session: '2025/2025R/HB1220'
        return f"{self.code}/{self.bill}"


_ROW = re.compile(
    r'<div class="row tableRow(?:Alt)?"[^>]*role="row">(.*?)(?=<div class="row tableRow|$)', re.S
)
_CELL = re.compile(r'aria-colindex="(\d)" role="gridcell">(.*?)</div>', re.S)
_BILL_HREF = re.compile(r'href="(/Bills/Detail\?[^"]+)"')


def parse_recent(page: bytes) -> list[Activity]:
    """The day's history lines, in the page's order (newest first). A page with no rows (a day
    with no activity) gives none; a page without the filter form is not the change list."""
    text = page.decode("utf-8", "replace")
    if "<h1>Recent Bill Activity for" not in text:
        raise PageChanged("RecentActivities: no 'Recent Bill Activity for' heading")
    if "No bill actions found for this day." in text:
        return []
    total = re.search(r'id="tableDataWrapper" aria-colcount="4" aria-rowcount="(\d+)"', text)
    if total is None:
        raise PageChanged("RecentActivities: no results table")
    out: list[Activity] = []
    for row in _ROW.finditer(text):
        href = _BILL_HREF.search(row[1])
        if href is None:
            continue
        query = parse_qs(urlsplit(html.unescape(href[1])).query)
        bill = (query.get("id") or [""])[0]
        code = (query.get("ddBienniumSession") or [""])[0]
        cells = {int(i): body for i, body in _CELL.findall(row[1])}
        chamber = _text(cells.get(2, ""))
        if not re.fullmatch(r"[A-Z]+\d+", bill) or chamber not in CHAMBER or 4 not in cells:
            raise PageChanged(f"RecentActivities row for {bill!r}")
        when = _text(re.sub(r'<span class="screenreader">.*?</span>', "", cells[4], flags=re.S))
        out.append(Activity(code, bill, chamber, _text(cells.get(3, "")), _when(when)))
    if len(out) != int(total[1]) - 1:  # the row count includes the header
        raise PageChanged(f"RecentActivities: read {len(out)} rows of {int(total[1]) - 1}")
    return out


def changed_refs(activities: Iterable[Activity]) -> dict[str, list[str]]:
    """Each bill on the list (by ref) with its lines, as stable strings to diff a later poll
    against: chamber, time, action."""
    out: dict[str, list[str]] = {}
    for a in activities:
        out.setdefault(a.ref, []).append(f"{a.chamber}|{a.acted_at.isoformat()}|{a.action}")
    return {k: sorted(v) for k, v in out.items()}


# --- the bill page -----------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryLine:
    chamber: str
    acted_at: datetime
    action: str


@dataclass(frozen=True)
class Amendment:
    number: str  # 'S1', 'H2'
    introduced_on: date
    url: str


@dataclass(frozen=True)
class BillPage:
    bill: str
    title: str
    origin: str | None  # 'House' or 'Senate'
    lead: tuple[tuple[str, str | None], ...]  # (name, member key)
    other_primary: tuple[tuple[str, str | None], ...]
    cosponsors: tuple[tuple[str, str | None], ...]
    act: tuple[str, str] | None  # (act number, PDF URL)
    amendments: tuple[Amendment, ...]
    history: tuple[HistoryLine, ...]  # oldest first


_H1 = re.compile(r"<h1[^>]*>\s*([A-Z]+\d+)\s*-\s*(.*?)</h1>", re.S)
_FIELD_ROW = re.compile(
    r'aria-colindex="1" role="gridcell">([^<]*?):\s*</div>\s*<div[^>]*aria-colindex="2"'
    r' role="gridcell">(.*?)(?=<div class="row tableRow|<div id="meetingsEndCap")',
    re.S,
)
_LINK = re.compile(r'<a [^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.S)
_ACT = re.compile(r'<a aria-label="Act[^"]*\.PDF" href="(/Acts/[^"]+)"', re.I)


def _section(text: str, heading: str) -> str:
    """The part of the page under an h3 heading, up to the next h3."""
    start = text.find(f"<h3>{heading}</h3>")
    if start < 0:
        return ""
    end = text.find("<h3>", start + 4)
    return text[start : end if end > 0 else len(text)]


def _people(fragment: str) -> tuple[tuple[str, str | None], ...]:
    out: list[tuple[str, str | None]] = []
    for href, name in _LINK.findall(fragment):
        name = _text(name)
        if name:
            out.append((name, member_key_of(href)))
    return tuple(out)


def parse_detail(page: bytes) -> BillPage:
    text = page.decode("utf-8", "replace")
    head = _H1.search(text)
    if head is None:
        raise PageChanged("bill page: no 'HB1220 - TITLE' heading")
    top = text[head.end() : text.find("<h3>")] if "<h3>" in text else text[head.end() :]
    fields = {clean(label).lower(): body for label, body in _FIELD_ROW.findall(top)}
    if "bill number" not in fields:
        raise PageChanged(f"bill page {head[1]}: no Bill Number field")
    origin = _text(fields.get("originating chamber", "")) or None
    if origin is not None and origin not in CHAMBER:
        raise PageChanged(f"bill page {head[1]}: originating chamber {origin!r}")
    act_number = _text(re.sub(r"<a .*?</a>", "", fields.get("act number", ""), flags=re.S))
    act_link = _ACT.search(fields.get("act number", ""))
    act = (act_number, WWW + html.unescape(act_link[1])) if act_number and act_link else None

    history: list[HistoryLine] = []
    status = _section(text, "Bill Status History")
    if not status:
        raise PageChanged(f"bill page {head[1]}: no Bill Status History")
    for row in _ROW.finditer(status):
        cells = {int(i): body for i, body in _CELL.findall(row[1])}
        if 1 not in cells or 2 not in cells:
            continue
        chamber = _text(cells[1])
        if chamber not in CHAMBER:
            raise PageChanged(f"bill page {head[1]}: history chamber {chamber!r}")
        history.append(HistoryLine(chamber, _when(_text(cells[2])), _text(cells.get(3, ""))))
    history.reverse()  # the page lists newest first

    amendments: list[Amendment] = []
    for row in _ROW.finditer(_section(text, "Amendments")):
        body = row[1]
        number = re.search(r"Amendment Number:</span>\s*([^<\s]+)", body)
        if number is None:
            continue
        cells = {int(i): b for i, b in _CELL.findall(body)}
        doc = re.search(r'aria-colindex="5" role="gridcell">\s*<a [^>]*href="([^"]+)"', body)
        if doc is None:
            continue
        on = _when(_text(cells.get(4, ""))).date()
        href = html.unescape(doc[1].strip())
        amendments.append(Amendment(number[1], on, href if "://" in href else WWW + href))
    return BillPage(
        bill=head[1],
        title=_text(head[2]),
        origin=origin,
        lead=_people(fields.get("lead sponsor", "")),
        other_primary=_people(fields.get("other primary sponsor", "")),
        cosponsors=_people(fields.get("cosponsors", "")),
        act=act,
        amendments=tuple(amendments),
        history=tuple(history),
    )


# --- action classes ----------------------------------------------------------------------------


def classify(action: str) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for an Arkansas history line, from the wording the legislature
    uses ("Read the third time and passed.", "Returned by the Committee Do Pass", "DELIVERED TO
    GOVERNOR.", "Notification that HB1220 is now Act 102"). A line with none of these words gets
    none; "Died ..." needs none (decision 0108)."""
    a = action.lower()
    out: list[ActionClass] = []

    def add(*classes: ActionClass) -> None:
        out.extend(c for c in classes if c not in out)

    if a.startswith("filed"):
        add("introduction")
    if re.search(r"\bnotification that \w+ is now act\b", a):
        add("became-law")
    if "vetoed by the governor" in a or "governor vetoed" in a:
        add("executive-veto")
    if "override" in a and re.search(r"\b(passed|adopted|carried)\b", a):
        add("veto-override-passage")
    elif "governor" in a and re.search(r"\b(delivered|transmitted)\b", a):
        add("executive-receipt")
    of_bill = "amendment" not in a.split("read", 1)[0]  # an amendment's readings are not the bill's
    if of_bill and re.search(r"\bread (the )?first time\b", a):
        add("reading-1")
    if of_bill and re.search(r"\bread (the )?second time\b", a):
        add("reading-2")
    if re.search(r"\breferred to\b", a) or re.search(r"\brerefer", a):
        add("referral-committee")
    if a.startswith("returned by the committee"):
        if "do not pass" in a:
            add("committee-passage-unfavorable")
        elif "do pass" in a:
            add("committee-passage-favorable")
    if re.search(r"\b(received|receipt) from the (house|senate)\b", a):
        add("receipt")
    if re.search(r"\b(expunge the vote|reconsiderat?ion passed|motion to reconsider .*passed)", a):
        add("reconsideration")
    elif re.search(r"\bread the third time and (passed|adopted)\b", a) or re.match(
        r"^read and adopted\b", a
    ):
        add("reading-3" if "third time" in a else "passage", "passage")
    elif "third time and failed" in a:
        add("reading-3", "failure")
    if re.search(r"amendment.*\bconcurred in\b", a) and "not concurred" not in a:
        add("concurrence")
    elif re.search(r"amendment.*\badopted\b", a):
        add("amendment-passage")
    if a.startswith("withdrawn by author"):
        add("withdrawal")
    return tuple(out)


# --- the snapshot ------------------------------------------------------------------------------


def _sponsors(page: BillPage) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    seen: set[tuple[str, str]] = set()
    groups = (("primary", page.lead), ("primary", page.other_primary))
    for kind, people in (*groups, ("cosponsor", page.cosponsors)):
        for name, key in people:
            if (name, kind) in seen:
                continue
            seen.add((name, kind))
            out.append(
                SponsorSnap(
                    name_raw=name,
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out),
                    source_member_id=key,
                )
            )
    return tuple(out)


def _versions(page: BillPage, identifier: str, session: str) -> tuple[VersionSnap, ...]:
    """The keys the Open States loader builds: '<note>|<date>' (`openstates.source`)."""
    out = [
        VersionSnap(
            source_version_key=f"{identifier}|",
            version_label=identifier,
            url=text_url(page.bill, session),
            media_type="application/pdf",
        )
    ]
    for a in page.amendments:
        out.append(
            VersionSnap(
                source_version_key=f"Amendment {a.number}|{a.introduced_on.isoformat()}",
                version_label=f"Amendment {a.number}",
                version_date=a.introduced_on,
                url=a.url,
                media_type="application/pdf",
            )
        )
    if page.act is not None:
        out.append(
            VersionSnap(
                source_version_key=f"Act {page.act[0]}|",
                version_label=f"Act {page.act[0]}",
                url=page.act[1],
                media_type="application/pdf",
            )
        )
    unique = list({v.source_version_key: v for v in reversed(out)}.values())  # the first of a key
    unique.sort(key=lambda v: (v.version_date or date.max, v.source_version_key))
    return tuple(unique)


def snapshot(page: BillPage, code: str) -> BillSnapshot:
    session = session_of(code)
    parsed = parse_openstates_identifier("ar", page.bill, session)
    origin = (
        CHAMBER[page.origin]
        if page.origin
        else CHAMBER.get({"H": "House", "S": "Senate"}.get(parsed.bill_type[:1], ""), None)
    )
    actions = tuple(
        ActionSnap(
            acted_on=line.acted_at.date(),
            chamber_id=CHAMBER[line.chamber],
            description=line.action or "[No text provided]",
            classification=classify(line.action),
        )
        for line in page.history
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{code}/{page.bill}",
        jurisdiction_id=AR,
        session_identifier=session,
        bill_type=parsed.bill_type,
        base_number=parsed.base_number,
        identifier=parsed.identifier,
        origin_chamber_id=origin,
        title=page.title,
        introduced_on=min((a.acted_on for a in actions), default=None),
        actions=actions,
        versions=_versions(page, parsed.identifier, session),
        sponsors=_sponsors(page),
        simple_resolution=parsed.bill_type in SIMPLE,
    )


def keyed(snap: BillSnapshot) -> set[tuple[bytes, int]]:
    """The rule 8 keys of a snapshot's actions, with the occurrence the committer gives them."""
    seen: dict[bytes, int] = {}
    out: set[tuple[bytes, int]] = set()
    for a in snap.actions:
        h = action_hash(a.acted_on, a.chamber_id, a.description)
        seen[h] = seen.get(h, 0) + 1
        out.add((h, seen[h]))
    return out
