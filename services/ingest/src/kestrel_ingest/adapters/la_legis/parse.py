"""Louisiana Legislature payloads to bill snapshots (K-134, spec section 5 step 2).

Four kinds of payload:

* `BillSearch.aspx?sid=26RS`: the search form. Its instrument type list carries each type's
  highest number ('HB-1259'), which `bill_numbers` turns into the session's bills.
* The Daily Legislative Actions PDF of a chamber and a day (`lastlegs/h0512.pdf`): every bill
  the chamber acted on that day, each headed by its number and author ('HB4 McMakin').
  `daily_bills` reads only those numbers.
* `BillInfo.aspx?s=26RS&b=HB1`: the bill page. `parse_bill_page` reads the title, the authors,
  the history table and the document menus.
* A floor vote PDF (`ViewDocument.aspx?d=1477014`): `parse_vote` reads the date and time, the
  names under YEAS, NAYS and ABSENT, and each section's printed total.

`parse_bill` joins a bill page, the menu pages it needed and its floor vote PDFs into one
snapshot. The bill matches the one the Open States backstop writes (decision 0014): the session
is the Open States identifier ('2026'), the type and number come from the bill id ('HB 1'), and
each action is the history row's text, its date in the session's year, and its chamber ('H' is
the House, 'S' the Senate). So the action hash (rule 8) of a row both sources publish is the
same, and the committer writes it once.

The history table prints a month and a day only ('06/18'). A Louisiana session falls within
one calendar year, prefiling included, so the year is the session's year (the Open States
scraper reads it the same way).
"""

from __future__ import annotations

import html
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.la_legis import endpoints
from kestrel_ingest.adapters.la_legis.fiscal import fiscal_links
from kestrel_ingest.pipeline.normalize import clean
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "la-legis"  # ingest.runs.adapter, ingest.raw_objects.source, the vote key prefix
LA = "ocd-jurisdiction/country:us/state:la/government"
TZ = "America/Chicago"
_ZONE = ZoneInfo(TZ)

CHAMBERS = {"H": "la-lower", "S": "la-upper"}
# The bill type after its chamber letter.
CLASSIFICATION = {
    "B": "bill",
    "R": "resolution",
    "CR": "concurrent resolution",
    "SR": "study request",
    "CSR": "concurrent study request",
}
SIMPLE = {"R", "SR"}  # one chamber's own resolution or study request

_BILL_ID = re.compile(r"^(?P<type>[HS](?:B|R|CR|SR|CSR))\s*(?P<num>[1-9]\d*)$")
_DAILY_ID = re.compile(r"^([HS](?:B|R|CR|SR|CSR)[1-9]\d*) ", re.MULTILINE)
_SEARCH_TYPE = re.compile(r'<option[^>]*value="([HS](?:B|R|CR|SR|CSR))-(\d+)"')


class NotABill(ValueError):
    """A number with no bill behind it (the site's error panel), or a type Kestrel does not
    store: counted as skipped."""


class ShapeChanged(ValueError):
    """The page no longer has the parts the parser reads: the run stops with a clear error
    instead of writing bad rows (decision 0149, section 1)."""


def _text(fragment: str) -> str:
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("\xa0", " "))


def pdf_text(body: bytes, *, layout: bool = False) -> str:
    reader = pypdf.PdfReader(io.BytesIO(body))
    mode: Literal["plain", "layout"] = "layout" if layout else "plain"
    return "\n".join(page.extract_text(extraction_mode=mode) or "" for page in reader.pages)


# --- the session's bill list and the daily PDFs ------------------------------------------------


def bill_numbers(search_page: bytes) -> list[str]:
    """Every bill id of the session, 'HB1' to 'HB1259', from the search form's type list."""
    text = search_page.decode("utf-8", errors="replace")
    found = _SEARCH_TYPE.findall(text)
    if not found and "InstTypes" not in text:
        raise ShapeChanged("BillSearch.aspx: no instrument type list")
    return [f"{t}{n}" for t, top in found for n in range(1, int(top) + 1)]


def daily_bills(pdf: bytes) -> list[str]:
    """The bill ids a Daily Legislative Actions PDF names, in its order, each once."""
    seen: dict[str, None] = {}
    for bill in _DAILY_ID.findall(pdf_text(pdf)):
        seen.setdefault(bill, None)
    return list(seen)


# --- the bill page -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    url: str
    label: str


@dataclass(frozen=True)
class HistoryRow:
    month_day: str  # '06/18'
    chamber: str  # 'H', 'S'
    text: str


@dataclass
class BillPage:
    bill_id: str  # 'HB1'
    session_name: str  # '2026 Regular Session'
    title: str
    status: str
    instrument: str  # the site's instrument id, for BillDocs.aspx
    author: str | None
    history: list[HistoryRow]
    menus: dict[str, list[Link]] = field(default_factory=dict)  # 'Votes' -> its links
    truncated: set[str] = field(default_factory=set)  # menus that link to their full list


_MENU_KINDS = {
    "Text": "text",
    "Amendments": "amendments",
    "Digests": "digests",
    "Votes": "votes",
    "Notes": "notes",
    "Other": "other",
    "Authors": "authors",
}


def _span(text: str, name: str) -> str | None:
    m = re.search(rf'id="ctl00_PageBody_{name}"[^>]*>(.*?)</(?:span|a)>', text, re.S)
    return None if m is None else _text(m[1])


def _links(fragment: str, base: str) -> list[Link]:
    return [
        Link(urljoin(base, html.unescape(href)), _text(label))
        for href, label in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', fragment, re.S)
    ]


def parse_bill_page(body: bytes, url: str) -> BillPage:
    text = body.decode("utf-8", errors="replace")
    if 'id="ctl00_PageBody_PanelError"' in text:
        bill = _span(text, "LabelErrBillId") or url
        raise NotABill(f"no such bill: {bill}")
    bill_id = _span(text, "LabelBillID")
    session_name = _span(text, "LabelSession")
    title = _span(text, "LabelShortTitle")
    instrument = re.search(r'id="ctl00_PageBody_HiddenFieldInstId" value="(\d+)"', text)
    if not bill_id or not session_name or title is None or instrument is None:
        raise ShapeChanged(f"{url}: the bill id, session, title or instrument id is missing")
    status = _span(text, "LabelCurrentStatus") or ""
    status = re.sub(r"^Current Status:\s*", "", status)

    menus: dict[str, list[Link]] = {}
    truncated: set[str] = set()
    for menu_id, label in re.findall(
        r'<td[^>]*id="(ctl00_PageBody_MenuDocumentsn\d+)"[^>]*>(.*?)</td>', text, re.S
    ):
        name = _text(label)
        items = re.search(rf'id="{menu_id}Items"(.*?)id="{menu_id}ItemsUp"', text, re.S)
        links = _links(items[1], url) if items else []
        if any("BillDocs.aspx" in link.url for link in links):
            truncated.add(name)
        menus[name] = [link for link in links if "BillDocs.aspx" not in link.url]

    start = text.find('id="ctl00_PageBody_ListViewHistory_lbtnSort"')
    if start < 0:
        raise ShapeChanged(f"{url}: no history table")
    end = text.find("</table>", start)
    history: list[HistoryRow] = []
    for row in re.findall(r"<tr valign=\"top\"[^>]*>(.*?)</tr>", text[start:end], re.S):
        cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 4 or not re.fullmatch(r"\d\d/\d\d", cells[0]):
            raise ShapeChanged(f"{url}: a history row of another shape: {cells}")
        if cells[1] not in CHAMBERS:
            raise ShapeChanged(f"{url}: a history row with chamber {cells[1]!r}")
        history.append(HistoryRow(cells[0], cells[1], cells[3]))

    return BillPage(
        bill_id=bill_id,
        session_name=session_name,
        title=title,
        status=status,
        instrument=instrument[1],
        author=_span(text, "LinkAuthor"),
        history=history,
        menus=menus,
        truncated=truncated,
    )


def parse_docs_page(body: bytes, url: str) -> list[Link]:
    """The full list behind one menu (BillDocs.aspx): its document links."""
    text = body.decode("utf-8", errors="replace")
    return [
        link
        for link in _links(text, url)
        if "ViewDocument.aspx" in link.url
        or "CommitteeVote.aspx" in link.url
        or "members.aspx" in link.url.lower()
        or "senate.la.gov" in link.url
    ]


def menu_kind(name: str) -> str:
    return _MENU_KINDS[name]


def full_menu(page: BillPage, name: str, docs: dict[str, bytes]) -> list[Link]:
    """A menu's links: from its BillDocs page when the bill page cut it short."""
    if name in page.truncated:
        url = endpoints.bill_docs(page.instrument, menu_kind(name))
        if url not in docs:
            raise KeyError(f"the {name} list of {page.bill_id} was not fetched")
        return parse_docs_page(docs[url], url)
    return page.menus.get(name, [])


# The menu prints 'Senate Vote on HB 1 FINAL PASSAGE (#1381)'; the BillDocs list puts a comma
# after the bill. Both give the same motion.
_VOTE_LABEL = re.compile(
    r"^(House|Senate) Vote on [HS][A-Z]* ?\d+,?\s*(?P<motion>.*?)\s*\(#(?P<seq>\d+)\)$"
)


def floor_vote_links(page: BillPage, docs: dict[str, bytes]) -> list[Link]:
    """The floor vote PDFs of a bill ('Senate Vote on HB 1 FINAL PASSAGE (#1381)'). Committee
    votes (`CommitteeVote.aspx`) are left out (decision file)."""
    return [
        link
        for link in full_menu(page, "Votes", docs)
        if "ViewDocument.aspx" in link.url and _VOTE_LABEL.match(link.label)
    ]


def doc_id(url: str) -> str:
    m = re.search(r"[?&]d=(\d+)", url)
    if m is None:
        raise ShapeChanged(f"not a document link: {url}")
    return m[1]


# --- floor votes -------------------------------------------------------------------------------

# Section headings of a floor vote PDF to cast positions (rule 9: yeas are ayes).
_SECTIONS = {"YEAS": "aye", "NAYS": "nay", "ABSENT": "absent"}
_TOTAL = re.compile(r"^Total\s*--\s*(\d+)$")
_WHEN = re.compile(r"Date:\s*(\d{1,2}/\d{1,2}/\d{4})\s*Time:\s*(\d{1,2}:\d\d:\d\d [AP]M)")


@dataclass(frozen=True)
class FloorVote:
    voted_at: datetime
    counts: dict[str, int]
    casts: tuple[CastSnap, ...]


def parse_vote_pdf(body: bytes) -> FloorVote:
    """The date and time come from pypdf's plain text. The roll call prints its names in up
    to three columns, and plain text joins a short row into one line ('Bagley Bayham
    Carpenter'), so the roll is read in layout mode, where columns stand at least two spaces
    apart, and each line is split there."""
    when = _WHEN.search(" ".join(pdf_text(body).split()))  # layout mode splits these up
    if when is None:
        raise ShapeChanged("a floor vote PDF with no date and time")
    voted_at = datetime.strptime(f"{when[1]} {when[2]}", "%m/%d/%Y %I:%M:%S %p").replace(
        tzinfo=_ZONE
    )
    text = pdf_text(body, layout=True)
    lines = [clean(line) for line in text.splitlines()]
    if "ROLL CALL" not in lines:
        raise ShapeChanged("a floor vote PDF with no ROLL CALL")
    position: str | None = None
    counts: Counter[str] = Counter()
    casts: list[CastSnap] = []
    for raw in text.splitlines()[lines.index("ROLL CALL") + 1 :]:
        line = clean(raw)
        if not line or line.startswith("The roll was called"):
            continue
        if line in _SECTIONS:
            position = _SECTIONS[line]
            continue
        total = _TOTAL.match(line)
        if total:
            if position is None:
                raise ShapeChanged(f"a total outside a section: {line!r}")
            counts[position] += int(total[1])
            position = None
            continue
        if position is None:
            raise ShapeChanged(f"a floor vote line outside a section: {line!r}")
        for name in re.split(r"\s{2,}", raw.strip()):
            casts.append(CastSnap(name_raw=clean(name), position=position))  # type: ignore[arg-type]
    if not counts:
        raise ShapeChanged("a floor vote PDF with no totals")
    return FloorVote(voted_at, dict(counts), tuple(casts))


def _motion(motion: str) -> tuple[str, int | None, str]:
    """motion_kind, direction, threshold of a floor vote (Louisiana Constitution, Article III,
    section 15: a bill passes by a majority of the members elected)."""
    m = motion.upper()
    if "VETO" in m and "OVERRIDE" in m:
        return "override", 1, "two_thirds_elected"
    if "CONCUR" in m:
        return "concurrence", 1, "majority_elected"
    if "RECONSIDER" in m:
        return "reconsider", None, "majority_voting"
    if m.startswith("AMENDMENT") or "AMENDMENT" in m and "ADOPT" in m:
        return "amendment", 1, "majority_voting"
    if "FINAL PASSAGE" in m or "FINAL ADOPTION" in m or "ON 3RD READING" in m:
        return "passage", 1, "majority_elected"
    if "MOTION" in m:
        return "procedural", None, "majority_voting"
    return "other", None, "other"


def floor_vote(session: str, link: Link, body: bytes) -> VoteSnap:
    m = _VOTE_LABEL.match(link.label)
    assert m is not None
    chamber = "la-lower" if m[1] == "House" else "la-upper"
    vote = parse_vote_pdf(body)
    motion = clean(m["motion"]) or "Floor vote"
    kind, direction, threshold = _motion(motion)
    ayes, nays = vote.counts.get("aye", 0), vote.counts.get("nay", 0)
    return VoteSnap(
        source_key=f"{SOURCE}:{session}:vote:{doc_id(link.url)}",
        chamber_id=chamber,
        voted_on=vote.voted_at.date(),
        voted_at=vote.voted_at,
        motion=motion,
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        record_kind="roll_call",
        # The PDF does not say whether the motion carried. A majority of those voting is the
        # most it can tell; the history row says the rest.
        result="pass" if ayes > nays else "fail",
        reported_counts=vote.counts,
        casts=vote.casts,
    )


# --- actions -----------------------------------------------------------------------------------

# (pattern, classes), tried in order on the action text; every match adds its classes.
_CLASSIFIERS: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...]], ...] = tuple(
    (re.compile(p, re.IGNORECASE), c)  # type: ignore[misc]
    for p, c in (
        (r"^Prefiled\b", ("filing",)),
        (r"\bRead first time\b", ("introduction", "reading-1")),
        (r"^Introduced in the (?:House|Senate)\b", ("introduction",)),
        (r"^Received in the (?:House|Senate)\b", ("receipt",)),
        (r"\bRead second time\b", ("reading-2",)),
        (r"\breferred to the Committee on\b", ("referral-committee",)),
        (r"^Reported favorably\b", ("committee-passage-favorable",)),
        # The Legislative Bureau's report ('Reported without Legislative Bureau amendments')
        # is a drafting review, not a committee's vote, so it has no class.
        (r"^(?:Rules suspended\. )?Reported with(?:out)? amendments\b", ("committee-passage",)),
        (r"^Reported unfavorably\b", ("committee-passage-unfavorable",)),
        (r"\bInvoluntarily deferred\b|\bVoluntarily deferred\b", ("deferral",)),
        (r"\bRead third time\b", ("reading-3",)),
        (r"\bFinally passed\b|\bpassed by a vote of\b|\bFinally adopted\b", ("passage",)),
        (r"\bfailed to pass\b|\bFinally failed\b", ("failure",)),
        # 'Read by title and adopted' (a resolution), never 'passed to 3rd reading'.
        (r"^Read by title(?:,| and) (?:adopted|passed)\b(?! to)", ("passage",)),
        (r"\bamendments concurred in\b|\bconcurred in the .* amendments\b", ("concurrence",)),
        (r"^Sent to the Governor\b", ("executive-receipt",)),
        (r"^Signed by the Governor\b", ("executive-signature",)),
        (r"\bline-item veto", ("executive-veto-line-item",)),
        (r"^Vetoed by the Governor\b", ("executive-veto",)),
        (r"\bBecomes Act No\b", ("became-law",)),
        (r"^Withdrawn from the files\b", ("withdrawal",)),
    )
)
_COMMITTEE_REF = re.compile(r"\breferred to the Committee on ([^.]+)\.", re.IGNORECASE)
# The last action of a bill that cannot act again in its session: the rotation stops
# refetching it, and only a daily PDF that names it brings it back (decision file).
_SETTLED = re.compile(
    r"\bBecomes Act No\b|^Vetoed by the Governor\b|^Sent to the Secretary of State\b"
    r"|^Withdrawn from the files\b|^Effective date\b|^Signed by the Governor\b",
    re.IGNORECASE,
)


def classify(text: str) -> tuple[ActionClass, ...]:
    out: list[ActionClass] = []
    for pattern, classes in _CLASSIFIERS:
        if pattern.search(text):
            out.extend(c for c in classes if c not in out)
    return tuple(out)


def _actor(text: str) -> str:
    lower = text.lower()
    if "governor" in lower and lower.startswith(("signed by the governor", "vetoed by the")):
        return "executive"
    if lower.startswith(("reported ", "rules suspended. reported")):
        return "committee"
    return "chamber"


def settled(page: BillPage) -> bool:
    """The bill's newest history row ends it in this session, or it is a one-chamber
    resolution its chamber has adopted."""
    if not page.history:
        return False
    newest = page.history[0].text  # the page lists the newest row first
    if _SETTLED.search(newest):
        return True
    kind = _BILL_ID.match(page.bill_id)
    return bool(kind and kind["type"][1:] in SIMPLE and re.search(r"\badopted\b", newest, re.I))


# --- one bill ----------------------------------------------------------------------------------


def _sponsor_chamber(url: str) -> str | None:
    lower = url.lower()
    if "house.louisiana.gov" in lower:
        return "la-lower"
    if "senate.la.gov" in lower:
        return "la-upper"
    return None


def parse_bill(
    session: str, page_body: bytes, page_url: str, docs: dict[str, bytes]
) -> BillSnapshot:
    """One bill: its page, the BillDocs lists it needed, and its floor vote PDFs, all by URL
    in `docs`. `session` is the `core.sessions` identifier ('2026')."""
    page = parse_bill_page(page_body, page_url)
    m = _BILL_ID.match(page.bill_id)
    if m is None:
        raise NotABill(f"not a bill type Kestrel stores: {page.bill_id}")
    bill_type, number = m["type"], int(m["num"])
    origin = CHAMBERS[bill_type[0]]
    kind = CLASSIFICATION[bill_type[1:]]
    year = endpoints.session_year(session)
    code = endpoints.session_code(session) or session

    actions: list[ActionSnap] = []
    for row in reversed(page.history):  # oldest first
        month, day = (int(x) for x in row.month_day.split("/"))
        committee = _COMMITTEE_REF.search(row.text)
        actions.append(
            ActionSnap(
                acted_on=date(year, month, day),
                chamber_id=CHAMBERS[row.chamber],
                actor=_actor(row.text),  # type: ignore[arg-type]
                description=row.text,
                classification=classify(row.text),
                committee_ref=clean(committee[1]) if committee else None,
            )
        )

    sponsors: list[SponsorSnap] = []
    for link in full_menu(page, "Authors", docs):
        name = re.sub(r"\s*\(primary\)$", "", link.label)
        sponsors.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if link.label.endswith("(primary)") else "cosponsor",
                ordinal=len(sponsors) + 1,
                chamber_id=_sponsor_chamber(link.url),
            )
        )
    if not sponsors and page.author:
        sponsors.append(SponsorSnap(name_raw=page.author, kind="primary", ordinal=1))

    versions = tuple(
        VersionSnap(
            source_version_key=doc_id(link.url),
            version_label=link.label,
            url=link.url,
            media_type="application/pdf",
        )
        for link in full_menu(page, "Text", docs)
        if "ViewDocument.aspx" in link.url
    )

    votes = []
    for link in floor_vote_links(page, docs):
        if link.url not in docs:
            raise KeyError(f"the floor vote {link.url} of {page.bill_id} was not fetched")
        votes.append(floor_vote(session, link, docs[link.url]))
    votes.sort(key=lambda v: (v.voted_on, v.source_key))

    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{bill_type} {number}",
        jurisdiction_id=LA,
        session_identifier=session,
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=origin,
        title=page.title,
        classification=(kind,),
        introduced_on=actions[0].acted_on if actions else None,
        actions=tuple(actions),
        versions=versions,
        sponsors=tuple(sponsors),
        votes=tuple(votes),
        simple_resolution=bill_type[1:] in SIMPLE,
        fiscal_links=fiscal_links(full_menu(page, "Notes", docs), code),
    )


def needed_docs(page: BillPage) -> list[str]:
    """The URLs `parse_bill` needs beyond the bill page, in fetch order: the BillDocs lists of
    cut-short menus first (their votes and fiscal notes are read from them)."""
    return [
        endpoints.bill_docs(page.instrument, menu_kind(name))
        for name in ("Text", "Votes", "Authors", "Notes")
        if name in page.truncated
    ]


def notes_docs(page: BillPage) -> list[str]:
    """The Notes menu's full list, when the bill page cut it short (the fiscal note reader)."""
    return [endpoints.bill_docs(page.instrument, "notes")] if "Notes" in page.truncated else []


def floor_vote_urls(page: BillPage, docs: dict[str, bytes]) -> list[str]:
    return [link.url for link in floor_vote_links(page, docs)]
