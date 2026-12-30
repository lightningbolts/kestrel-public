"""South Carolina Legislative Services Agency pages (scstatehouse.gov, K-133, decision 0170).

Two pages, both the LSA's own, keyless, and allowed by robots.txt (which disallows only
`/dashboard/`, `/query`, `/votehistory` and a few image folders):

* **Status activity report**, `www.scstatehouse.gov/statusact.php?op=statusactivitysearch&
  action=search&session=<n>&datetype=0&begindate=<MM/DD/YYYY>&end_date=<MM/DD/YYYY>&
  statustype=<H|S>&summary=T`: every House (`H`) or Senate (`S`) measure with an action dated in
  the range, each with its type, sponsors, title, and its **whole** dated action history (a
  `billactions` table of date, body, and action). It is the change list and the source of the
  actions: no per-bill request is needed for them. The page's own form sends the same fields by
  POST; a GET with them in the query string returns the same report. The site numbers the
  biennium (126 is 2025-2026).
* **Bill page**, `www.scstatehouse.gov/sess<n>_<yyyy>-<yyyy>/bills/<number>.htm`: the current
  text, the short summary ("Summary: Watercraft Liability Insurance"), and the list of earlier
  printed versions (`prever/<number>_<YYYYMMDD>.htm`). The adapter reads only the summary and
  the version list from it.

The report's `H` and `S` types select by the measure's own chamber (where it was introduced), so
each measure is in exactly one of the two reports, with its actions in either chamber and the
Governor's. The `HC` and `SC` types (activity in a chamber) would miss a day whose only action is
the Governor's.

Roll call totals are in the action text ("Roll call Ayes-24 Nays-19"); member positions are on
`votehistory.php`, which robots.txt disallows, so this adapter writes no roll calls (decision
0170). Actions carry a date only, in Eastern time (rule 7). A journal page reference at the end
of an action ("(Senate Journal-page 9)") is left out of its description, as Open States does, so
the two sources' copies of one action hash the same.

The pages are HTML without a published schema: a page that no longer has the expected shape
raises `ShapeChanged` instead of storing a partial bill (decision 0149, section 1, rule 9).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Literal
from urllib.parse import urlencode, urljoin

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "sc-statehouse"
SC = jurisdiction_id(BY_ABBR["sc"])
TZ = "America/New_York"
WWW = "https://www.scstatehouse.gov"
CHAMBERS = {"H": "sc-lower", "S": "sc-upper"}
BODIES = {"House": "sc-lower", "Senate": "sc-upper"}

# The report's measure types, as Open States classifies them.
CLASSIFICATIONS = {
    "General Bill": "bill",
    "Joint Resolution": "joint resolution",
    "Concurrent Resolution": "concurrent resolution",
    "Resolution": "resolution",
}


class ShapeChanged(ValueError):
    """A page no longer has the shape this parser reads."""


@dataclass(frozen=True, order=True)
class BillRef:
    letter: str  # 'H' or 'S': the chamber the measure was introduced in
    number: int

    @property
    def code(self) -> str:  # 'H3021', 'S26'
        return f"{self.letter}{self.number}"

    @property
    def identifier(self) -> str:  # Open States' form: 'H 3021', 'S 26'
        return f"{self.letter} {self.number}"

    @property
    def chamber_id(self) -> str:
        return CHAMBERS[self.letter]

    @property
    def bill_type(self) -> str:
        return self.letter

    @property
    def base_number(self) -> int:
        return self.number


_CODE = re.compile(r"^([HS])([1-9]\d*)$")


def bill_ref(code: str) -> BillRef:
    m = _CODE.match(code)
    if m is None:
        raise ValueError(f"not a South Carolina bill code: {code!r}")
    return BillRef(m[1], int(m[2]))


# --- sessions and URLs ---------------------------------------------------------------------------

FIRST_YEAR = 2025  # the 126th General Assembly: 2025-2026
FIRST_NUMBER = 126


def session_year(today: date) -> int:
    """The biennium's first year: a General Assembly convenes in January of odd years."""
    return today.year if today.year % 2 else today.year - 1


def session_number(year: int) -> int:
    """The site's number for the biennium that starts in `year` (126 for 2025)."""
    if year % 2 == 0:
        raise ValueError(f"a South Carolina biennium starts in an odd year, not {year}")
    return FIRST_NUMBER + (year - FIRST_YEAR) // 2


def session_identifier(year: int) -> str:
    """core.sessions.identifier, as Open States names it: '2025-2026'."""
    return f"{year}-{year + 1}"


def report_url(year: int, letter: str, begin: date, end: date) -> str:
    query = urlencode(
        {
            "op": "statusactivitysearch",
            "action": "search",
            "session": session_number(year),
            "datetype": 0,
            "begindate": f"{begin:%m/%d/%Y}",
            "end_date": f"{end:%m/%d/%Y}",
            "statustype": letter,
            "summary": "T",
        }
    )
    return f"{WWW}/statusact.php?{query}"


def page_url(year: int, bill: BillRef) -> str:
    return f"{WWW}/sess{session_number(year)}_{year}-{year + 1}/bills/{bill.number}.htm"


# --- text helpers --------------------------------------------------------------------------------


def decode(body: bytes) -> str:
    """The site serves ISO-8859-1 pages that are really Windows-1252 (curly quotes)."""
    return body.decode("cp1252", errors="replace")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


# --- the status activity report ------------------------------------------------------------------


@dataclass(frozen=True)
class ReportAction:
    acted_on: date
    body: str  # 'House', 'Senate', or '' (the Governor, or the Legislative Council)
    description: str


@dataclass(frozen=True)
class ReportSponsor:
    name: str
    member_code: str | None  # member.php?code=...
    chamber_id: str | None
    committee: bool


@dataclass(frozen=True)
class ReportBill:
    bill: BillRef
    kind: str  # 'General Bill', 'Joint Resolution', 'Concurrent Resolution', 'Resolution'
    title: str
    sponsors: tuple[ReportSponsor, ...]
    actions: tuple[ReportAction, ...]

    def digest(self) -> str:
        """What the cursor keeps per bill: a change here means a new commit. Made from the
        parsed fields, not the HTML, because the report marks the actions in its date range
        in red, so one bill's HTML differs from one report to the next."""
        data = json.dumps(asdict(self), default=str, sort_keys=True)
        return hashlib.sha256(data.encode()).hexdigest()[:20]


_FOUND = re.compile(r">\s*(\d+) bills? found\.")
_ITEM = re.compile(r'<div class="bill-list-item"[^>]*data-bhmastkey="(\d+)"[^>]*>')
_HEADER = re.compile(
    r'^<a name="\d+"></a><span style="font-weight:bold;">(?P<h>.*?)<br></span>', re.S
)
_HEAD = re.compile(
    r"^(?P<letter>[HS])[ *]0*(?P<num>[1-9]\d*)\s*(?:\((?P<notes>[^)]*)\))?\s*"
    r"(?P<kind>General Bill|Joint Resolution|Concurrent Resolution|Resolution),\s*By\s+"
    r"(?P<by>.*)$",
    re.S,
)
_SPONSOR_LINK = re.compile(
    r'<a href="/(?P<page>member|committee)\.php\?(?P<q>[^"]*)"[^>]*>(?P<name>.*?)</a>', re.S
)
_ROW = re.compile(
    r'<tr class="actionrow[^"]*"[^>]*>\s*<td class="actiondate col0"[^>]*>(?P<d>.*?)</td>\s*'
    r'<td class="actionchamber col1"[^>]*>(?P<c>.*?)</td>\s*'
    r'<td class="actionitem col2"[^>]*>(?P<a>.*?)</td>\s*</tr>',
    re.S,
)
_JOURNAL = re.compile(r"\s*\(\s*(?:House|Senate) Journal-page \d+\s*\)\s*$")
_RATIFIED = re.compile(r"\s*-\s*RATIFIED TITLE\s*$")


def _sponsors(by: str) -> tuple[ReportSponsor, ...]:
    out: list[ReportSponsor] = []
    end = 0
    for m in _SPONSOR_LINK.finditer(by):
        between = _text(by[end : m.start()]).strip(" ,")
        if between not in ("", "and"):
            raise ShapeChanged(f"unexpected text between sponsors: {between!r}")
        end = m.end()
        name = _text(m["name"])
        chamber = re.search(r"chamber=([HS])", m["q"])
        code = re.search(r"code=(\d+)", m["q"])
        out.append(
            ReportSponsor(
                name=name,
                member_code=code[1] if code and m["page"] == "member" else None,
                chamber_id=CHAMBERS[chamber[1]] if chamber else None,
                committee=m["page"] == "committee",
            )
        )
    if _text(by[end:]).strip(" ,") or not out:
        raise ShapeChanged(f"unexpected sponsor list: {_text(by)!r}")
    return tuple(out)


def _title(rest: str) -> str:
    """The title: the text between the header (and any 'Similar (...)' line) and the first
    link after it ('View full text')."""
    cut = rest.split('<br class="nodisplay"', 1)[0]
    cut = re.sub(r"^\s*Similar \(.*?\)<br>", "", cut, flags=re.S | re.I)
    title = _RATIFIED.sub("", _text(cut))
    if not title:
        raise ShapeChanged("a bill with no title")
    return title


def _day(text: str) -> date:
    return datetime.strptime(_text(text), "%m/%d/%y").date()


def _bill(key: str, chunk: str, year: int) -> ReportBill:
    header = _HEADER.match(chunk)
    if header is None:
        raise ShapeChanged(f"bill {key}: no header")
    head = _HEAD.match(html.unescape(header["h"]).replace("\xa0", " ").strip())
    if head is None:
        raise ShapeChanged(f"bill {key}: unexpected header {_text(header['h'])!r}")
    bill = BillRef(head["letter"], int(head["num"]))
    if key != f"{session_number(year)}{bill.number:04d}":
        raise ShapeChanged(f"bill {key} is headed {bill.identifier}")
    table = chunk.find('<table class="billactions"')
    if table < 0:
        raise ShapeChanged(f"bill {bill.identifier}: no action table")
    end = chunk.find("</table>", table)
    rows = list(_ROW.finditer(chunk, table, end))
    if chunk[table:end].count("<tr") != len(rows):
        raise ShapeChanged(f"bill {bill.identifier}: unexpected action rows")
    actions = []
    for row in rows:
        body = _text(row["c"])
        if body not in ("", *BODIES):
            raise ShapeChanged(f"bill {bill.identifier}: unexpected body {body!r}")
        description = _JOURNAL.sub("", _text(row["a"]))
        actions.append(ReportAction(_day(row["d"]), body, description))
    return ReportBill(
        bill=bill,
        kind=head["kind"],
        title=_title(chunk[header.end() : table]),
        sponsors=_sponsors(head["by"]),
        actions=tuple(actions),
    )


def report(body: bytes, year: int) -> list[ReportBill]:
    """Every measure in one status activity report. The report's own count must match."""
    page = decode(body)
    found = _FOUND.search(page)
    if found is None:
        raise ShapeChanged("status activity report without a 'bills found' count")
    starts = list(_ITEM.finditer(page))
    if len(starts) != int(found[1]):
        raise ShapeChanged(f"report says {found[1]} bills, lists {len(starts)}")
    out = []
    for i, m in enumerate(starts):
        stop = starts[i + 1].start() if i + 1 < len(starts) else len(page)
        out.append(_bill(m[1], page[m.end() : stop], year))
    return out


# --- the bill page -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    summary: str | None
    versions: tuple[tuple[str, date, str], ...]  # (key, printed on, url), oldest first


# The heading is a bold paragraph on most pages and a <b> on an enacted bill's older layout. The
# list is one link a version, each followed by <br>, closed by </p> or (on the older layout's
# plain-text pages) by the next <p>. The links are absolute on most pages and relative
# ("../prever/3969_20250212.htm") on the older layout (decision 0479).
_VERSIONS = re.compile(r"VERSIONS OF THIS BILL\s*</(?:p|b)>\s*<p>", re.S)
_VERSION = re.compile(
    r'\s*<a href="(?P<url>(?:https://www\.scstatehouse\.gov/sess\d+_\d{4}-\d{4}/|\.\./)prever/'
    r'(?P<key>\d+_(?P<ymd>\d{8}))\.htm)">(?P<label>[^<]*)</a><br>'
)
_LIST_END = re.compile(r"\s*</?p>")
# A ratified appropriations act lists no printed versions: its page indexes the act's parts
# (Word and PDF file names, not links) under the same heading.
_APPROPRIATIONS_INDEX = re.compile(
    r"\s*(?:<br>)?\s*NOTE:\s+THE FOLLOWING IS AN INDEX OF THE DOCUMENTS CONTAINING SECTIONS OF THE"
    r"\s+APPROPRIATIONS ACT\b"
)
_SUMMARY = re.compile(r"Summary:\s*(?P<s>[^<]*)<")


def _versions(page: str, base: str | None) -> tuple[tuple[str, date, str], ...]:
    """The printed versions the page lists, oldest first, as (key, printed on, absolute url)."""
    listed = _VERSIONS.search(page)
    if listed is None:
        if "VERSIONS OF THIS BILL" in page or "/prever/" in page:
            raise ShapeChanged("a version list this parser cannot read")
        return ()
    at = listed.end()
    versions: list[tuple[str, date, str]] = []
    while (m := _VERSION.match(page, at)) is not None:
        url = m["url"]
        if url.startswith("../"):
            if base is None:
                raise ShapeChanged("a relative version link with no page URL to resolve it")
            url = urljoin(base, url)
        versions.append((m["key"], datetime.strptime(m["ymd"], "%Y%m%d").date(), url))
        at = m.end()
    if _LIST_END.match(page, at) is None and not (
        not versions and _APPROPRIATIONS_INDEX.match(page, at)
    ):
        raise ShapeChanged("unexpected version list")
    return tuple(versions)


def bill_page(body: bytes, base: str | None = None) -> Page:
    """The summary and printed versions on a bill page. `base` is the page's own URL, which
    resolves a relative version link."""
    page = decode(body)
    if "HISTORY OF LEGISLATIVE ACTIONS" not in page:
        raise ShapeChanged("bill page without its action history")
    summary = _SUMMARY.search(page)
    return Page(
        summary=_text(summary["s"]) or None if summary else None,
        versions=_versions(page, base),
    )


# --- classification ------------------------------------------------------------------------------

# Each pattern matches the start of a description (lower case). The first match wins.
_CLASSES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"prefiled", ("filing",)),
    (r"introduced(,| and) adopted", ("introduction", "passage")),
    (r"introduced(,| and) read first time", ("introduction", "reading-1")),
    (r"introduced\b", ("introduction",)),
    (
        r"(pursuant to rule [\d.]+, )?referred to (committee on|subcommittee|delegation)",
        ("referral-committee",),
    ),
    (r"referred to .* delegation", ("referral-committee",)),
    (r"(recommitted|committed) to (committee on|delegation)", ("referral-committee",)),
    (
        r"committee report: (majority )?favorable",
        ("committee-passage", "committee-passage-favorable"),
    ),
    (
        r"delegation report: (majority )?favorable",
        ("committee-passage", "committee-passage-favorable"),
    ),
    (r"committee report: (majority )?unfavorable", ("committee-passage-unfavorable",)),
    (r"read second time", ("reading-2",)),
    (r"second reading failed", ("failure",)),
    (r"read third time and (sent to|returned to|enrolled)", ("reading-3", "passage")),
    (r"read third time", ("reading-3",)),
    (r"adopted, (sent to|returned to)", ("passage",)),
    (r"adopted\b", ("passage",)),
    (r"concurred in (house|senate) amendment", ("concurrence",)),
    (r"(committee )?amendment adopted|amended\b", ("amendment-passage",)),
    (r"committee amendment tabled", ("amendment-failure",)),
    (r"reconsidered vote whereby read third time", ("reconsideration",)),
    (r"ratified\b", ("executive-receipt",)),
    (r"signed by governor", ("executive-signature",)),
    (r"certain items vetoed by governor", ("executive-veto-line-item",)),
    (r"vetoed by governor", ("executive-veto",)),
    (r"veto overridden", ("veto-override-passage",)),
    (r"veto sustained", ("veto-override-failure",)),
    (r"became law without", ("became-law",)),
    (r"act no\.", ("became-law",)),
)
_COMPILED = tuple((re.compile(p), c) for p, c in _CLASSES)
_EXECUTIVE = {
    "executive-receipt",
    "executive-signature",
    "executive-veto",
    "executive-veto-line-item",
    "became-law",
}

# The committee a referral names: 'Referred to Committee on Fish, Game and Forestry',
# 'Pursuant to Rule 47.5, Referred to Committee on Judiciary', 'Recommitted to Committee on
# Labor, Commerce and Industry'.
_REFERRAL = re.compile(
    r"^(?:pursuant to rule [\d.]+, )?(?:re)?(?:referred|committed) to committee on (?P<c>.+)$",
    re.I,
)


def classify(description: str) -> tuple[ActionClass, ...]:
    d = description.lower()
    for pattern, classes in _COMPILED:
        if pattern.match(d):
            return classes
    return ()


def action_snap(action: ReportAction) -> ActionSnap:
    classes = classify(action.description)
    chamber_id = BODIES.get(action.body)
    actor: Literal["chamber", "executive", "other"] = (
        "executive"
        if set(classes) & _EXECUTIVE and chamber_id is None
        else "chamber"
        if chamber_id
        else "other"
    )
    referral = _REFERRAL.match(action.description)
    return ActionSnap(
        acted_on=action.acted_on,
        chamber_id=chamber_id,
        actor=actor,
        description=action.description,
        classification=classes,
        committee_ref=referral["c"].strip(" .,;") if referral else None,
    )


# --- the snapshot --------------------------------------------------------------------------------


def snapshot(year: int, entry: ReportBill, page_html: bytes) -> BillSnapshot:
    """One measure from its report entry (actions, sponsors, title) and its bill page
    (summary and versions)."""
    bill = entry.bill
    page = bill_page(page_html, page_url(year, bill))
    actions = tuple(action_snap(a) for a in entry.actions)
    filed = next((a.acted_on for a in actions if "filing" in a.classification), None)
    introduced = next((a.acted_on for a in actions if "introduction" in a.classification), None)
    sponsors = tuple(
        SponsorSnap(
            name_raw=s.name,
            kind="primary" if i == 0 else "cosponsor",
            ordinal=1 if i == 0 else i,
            source_member_id=s.member_code,
            chamber_id=s.chamber_id,
        )
        for i, s in enumerate(entry.sponsors)
    )
    versions = tuple(
        VersionSnap(
            source_version_key=key,
            version_label=f"{on:%m/%d/%Y}",
            version_date=on,
            url=url,
            media_type="text/html",
        )
        for key, on, url in page.versions
    )
    if not versions:  # a measure printed once: its bill page is its only text
        versions = (
            VersionSnap(
                source_version_key=f"{bill.number}",
                version_label="Introduced",
                version_date=filed or introduced,
                url=page_url(year, bill),
                media_type="text/html",
            ),
        )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session_identifier(year)}/{bill.code}",
        jurisdiction_id=SC,
        session_identifier=session_identifier(year),
        bill_type=bill.letter,
        base_number=bill.number,
        identifier=bill.identifier,
        origin_chamber_id=bill.chamber_id,
        title=entry.title,
        short_title=page.summary,
        classification=(CLASSIFICATIONS[entry.kind],),
        introduced_on=filed or introduced or (actions[0].acted_on if actions else None),
        actions=actions,
        versions=versions,
        sponsors=sponsors,
        simple_resolution=entry.kind == "Resolution",
    )
