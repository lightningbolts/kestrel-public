"""Parsers for the Kentucky Legislative Record (K-125, decision 0238).

The Legislative Research Commission publishes each session's Record as static pages under
`apps.legislature.ky.gov/record/<session>/` (`26RS` is the 2026 Regular Session):

* `proceedings_House.html` and `proceedings_Senate.html`: what each chamber did on its latest
  legislative day, by kind of action ("Introduced", "Passed", ...), each line naming a bill page.
  The next day's compile replaces the page. It carries no date of its own; the footer's
  "Last updated" stamp is the time the whole Record was last compiled.
* `house_bills.html`, `senate_bills.html`, `house_resolutions.html`, `senate_resolutions.html`:
  every measure of the session, for the first run (the backfill).
* `<type><number>.html` (`hb1.html`): one measure: title, sponsors, documents, index headings
  (subjects), the dated action list, and a link to `<type><number>/vote_history.pdf`.
* `vote_history.pdf`: one page per floor roll call, both chambers, with the names under each
  position. The PDF has a text layer; names are read by position, because one name can hold a
  space ("Huff T", "Tackett Laferty").

Actions follow the Open States Kentucky scraper's reading of the same page, so the action hash
(AGENTS.md rule 8) of an action both sources hold is the same and the takeover writes no
duplicate: each text node of an `<li>` (and of its `<strong>`) is one action, and an action's
chamber is the one its text ends with ("(H)", "House", "(S)", "Senate"), else the chamber the
bill is in, which starts at the origin and moves at each "received in House" or "Senate".
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ky_lrc.fiscal import fiscal_links
from kestrel_ingest.pipeline.normalize import clean
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ky-lrc"
KY = "ocd-jurisdiction/country:us/state:ky/government"
TZ = "America/New_York"  # Frankfort; core.jurisdictions has Kentucky on Eastern time
BASE = "https://apps.legislature.ky.gov/record/"
LOWER, UPPER = "ky-lower", "ky-upper"
SEATS = {LOWER: 100, UPPER: 38}

PROCEEDINGS_PAGES = ("proceedings_House.html", "proceedings_Senate.html")
LIST_PAGES = (
    "house_bills.html",
    "senate_bills.html",
    "house_resolutions.html",
    "senate_resolutions.html",
)

# Page prefix -> (bill type, origin chamber, Open Civic Data classification).
BILL_TYPES: dict[str, tuple[str, str, str]] = {
    "hb": ("HB", LOWER, "bill"),
    "sb": ("SB", UPPER, "bill"),
    "hr": ("HR", LOWER, "resolution"),
    "sr": ("SR", UPPER, "resolution"),
    "hcr": ("HCR", LOWER, "concurrent resolution"),
    "scr": ("SCR", UPPER, "concurrent resolution"),
    "hjr": ("HJR", LOWER, "joint resolution"),
    "sjr": ("SJR", UPPER, "joint resolution"),
}
_ORDER = {prefix: i for i, prefix in enumerate(BILL_TYPES)}
_PAGE = re.compile(r"^(?P<prefix>hcr|scr|hjr|sjr|hb|sb|hr|sr)(?P<num>[1-9]\d*)\.html$")
_HREF = re.compile(r'href="((?:hcr|scr|hjr|sjr|hb|sb|hr|sr)[1-9]\d*\.html)"')


class ShapeChanged(ValueError):
    """A page no longer looks the way the parser expects: stop, never write a guess."""


def session_code(identifier: str) -> str:
    """The Record's code for a core.sessions identifier: '2026RS' -> '26RS'."""
    if not re.fullmatch(r"\d{4}[A-Z]+\d*", identifier):
        raise ValueError(f"not a Kentucky session identifier: {identifier!r}")
    return identifier[2:]


def regular_session(year: int) -> tuple[str, str, date, date]:
    """(identifier, name, start, end) of a year's regular session, named as Open States names
    it. The General Assembly convenes on the first Tuesday after the first Monday in January and
    adjourns no later than March 30 in an odd year and April 15 in an even year (Kentucky
    Constitution, sections 36 and 42): 2027RS runs January 5 to March 30, 2027."""
    first = date(year, 1, 1)
    monday = first + timedelta(days=(0 - first.weekday()) % 7)
    end = date(year, 3, 30) if year % 2 else date(year, 4, 15)
    return f"{year}RS", f"{year} Regular Session", monday + timedelta(days=1), end


def page_url(code: str, page: str) -> str:
    return f"{BASE}{code.lower()}/{page}"


@dataclass(frozen=True)
class BillPage:
    """A bill page name such as 'hb1.html', split."""

    page: str
    prefix: str
    number: int

    @property
    def bill_type(self) -> str:
        return BILL_TYPES[self.prefix][0]

    @property
    def chamber_id(self) -> str:
        return BILL_TYPES[self.prefix][1]

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"

    @property
    def base_number(self) -> int:
        return self.number


def bill_page(page: str) -> BillPage | None:
    m = _PAGE.match(page)
    if m is None:
        return None
    return BillPage(page, m["prefix"], int(m["num"]))


def _sorted_pages(pages: set[str]) -> list[str]:
    def key(p: str) -> tuple[int, int]:
        b = bill_page(p)
        assert b is not None
        return (_ORDER[b.prefix], b.number)

    return sorted(pages, key=key)


def _text(fragment: str) -> str:
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", fragment)))


# --- lists and proceedings ---------------------------------------------------------------------


def listed_bills(body: bytes) -> list[str]:
    """Every bill page a bill or resolution list links, in type and number order."""
    return _sorted_pages(set(_HREF.findall(body.decode("utf-8", "replace"))))


@dataclass(frozen=True)
class ProceedingsLine:
    heading: str  # 'Passed', 'Referred', ...
    page: str  # 'hb869.html'
    text: str  # the line as printed: 'A&R(H) - 94 hcs to A&R(H),'


@dataclass(frozen=True)
class Proceedings:
    chamber_id: str
    updated: str | None  # the Record's "Last updated" stamp: '11/16/2026 9:31 AM'
    lines: tuple[ProceedingsLine, ...]

    @property
    def pages(self) -> list[str]:
        return _sorted_pages({line.page for line in self.lines})

    @property
    def digest(self) -> str:
        """What the day's proceedings say, without the compile stamp: the Record is compiled
        again (a new stamp) without new proceedings, even out of session."""
        text = "\n".join(f"{x.heading}\x1f{x.page}\x1f{x.text}" for x in self.lines)
        return hashlib.sha256(text.encode()).hexdigest()


_UPDATED = re.compile(r"Last updated:\s*([0-9/]+\s+[0-9:]+\s*[AP]M)")
_H3 = re.compile(r"<h3>\s*Proceedings of the (House|Senate)\s*</h3>")
_H4 = re.compile(r"<h4>(.*?)</h4>", re.S)
_SPAN = re.compile(r"<span>(.*?)</span>", re.S)


def updated_stamp(body: bytes) -> str | None:
    m = _UPDATED.search(body.decode("utf-8", "replace"))
    return " ".join(m[1].split()) if m else None


def parse_proceedings(body: bytes) -> Proceedings:
    text = body.decode("utf-8", "replace")
    title = _H3.search(text)
    if title is None:
        raise ShapeChanged("no 'Proceedings of the House/Senate' heading")
    chamber = LOWER if title[1] == "House" else UPPER
    end = text.find("Last updated:")
    content = text[title.end() : end if end > 0 else len(text)]
    lines: list[ProceedingsLine] = []
    heads = list(_H4.finditer(content))
    for i, head in enumerate(heads):
        stop = heads[i + 1].start() if i + 1 < len(heads) else len(content)
        heading = _text(head[1])
        for span in _SPAN.finditer(content[head.end() : stop]):
            href = _HREF.search(span[1])
            if href is None:
                continue
            lines.append(ProceedingsLine(heading, href[1], _text(span[1])))
    return Proceedings(chamber, updated_stamp(body), tuple(lines))


# --- bill pages --------------------------------------------------------------------------------


class _LiText(HTMLParser):
    """The text nodes of one <li> that sit in the <li> itself or directly in a <strong>, each
    on its own: the Open States reading (`li/text() | li/strong/text()`)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.pieces: list[str] = []

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag not in ("br",):
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_data(self, data: str) -> None:
        if self.stack in ([], ["strong"]) and data.strip():
            self.pieces.append(" ".join(data.split()))


def li_actions(fragment: str) -> list[str]:
    parser = _LiText()
    parser.feed(fragment)
    parser.close()
    return parser.pieces


_ROW = re.compile(r"<tr>\s*<th>([^<]*)</th>\s*<td>(.*?)</td>\s*</tr>", re.S)
_ACTION_ROW = re.compile(r"<tr>\s*<th>(\d\d/\d\d/\d\d)</th>\s*<td>(.*?)</td>\s*</tr>", re.S)
_LI = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
_ANCHOR = re.compile(r'<a href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_WITHDRAWN = re.compile(r"(\d\d/\d\d/\d\d): WITHDRAWN")
# The title Open States gives a bill withdrawn before it had one, so both sources agree.
WITHDRAWN_TITLE = "Withdrawn."


@dataclass(frozen=True)
class ParsedPage:
    page: BillPage
    title: str
    last_action: str
    sponsors: tuple[str, ...]
    summary: str | None
    subjects: tuple[str, ...]
    documents: tuple[tuple[str, str], ...]  # (label, absolute URL)
    votes_url: str | None
    actions: tuple[tuple[date, tuple[str, ...]], ...]  # each day's action texts, in order
    fiscal: tuple[FiscalLinkSnap, ...] = ()  # the fiscal impact statements (K-468)


def parse_bill_page(body: bytes, code: str, page: str) -> ParsedPage:
    which = bill_page(page)
    if which is None:
        raise ValueError(f"not a bill page: {page}")
    text = body.decode("utf-8", "replace")
    url = page_url(code, page)
    heading = re.search(r"<h3>([^<]*)</h3>", text)
    if heading is None or not _text(heading[1]):
        raise ShapeChanged(f"{page}: no bill heading")
    split = text.find('<a id="actions"></a>')
    head = text if split < 0 else text[:split]
    fields: dict[str, str] = {}
    for m in _ROW.finditer(head):
        fields.setdefault(_text(m[1]), m[2])
    withdrawn: tuple[date, str] | None = None
    if "Title" not in fields:
        # A bill withdrawn before it got a title keeps only its Last Action ("01/14/26:
        # WITHDRAWN"), request number and sponsors: no Title row and no action table. That page
        # is read as Open States reads it (decision 0347); any other page without a title stops.
        last = _text(fields.get("Last Action", ""))
        stamp = _WITHDRAWN.fullmatch(last)
        if stamp is None or split >= 0:
            raise ShapeChanged(f"{page}: no Title row")
        withdrawn = (datetime.strptime(stamp[1], "%m/%d/%y").date(), last)
    sponsors = tuple(
        name
        # 'Sponsor' for one, 'Sponsors' for several
        for span in _SPAN.findall(fields.get("Sponsors") or fields.get("Sponsor", ""))
        if (name := _text(span).rstrip(",").strip())
    )
    subjects = tuple(
        dict.fromkeys(
            _text(label)
            for _, label in _ANCHOR.findall(fields.get("Index Headings of Original Version", ""))
        )
    )
    documents = tuple(
        (_text(label), urljoin(url, href))
        for href, label in _ANCHOR.findall(fields.get("Bill Documents", ""))
    )
    votes = re.search(r'href="([^"]*vote_history\.pdf)"', fields.get("Votes", ""))
    actions: list[tuple[date, tuple[str, ...]]] = []
    if split >= 0:
        stop = text.find('<a id="amendments"></a>', split)
        table = text[split : stop if stop > 0 else len(text)]
        for m in _ACTION_ROW.finditer(table):
            day = datetime.strptime(m[1], "%m/%d/%y").date()
            texts = tuple(t for li in _LI.findall(m[2]) for t in li_actions(li))
            if not texts:
                raise ShapeChanged(f"{page}: an action row with no text on {m[1]}")
            actions.append((day, texts))
    if withdrawn is not None:
        actions.append((withdrawn[0], (withdrawn[1],)))
    summary = (
        _text(fields["Summary of Original Version"])
        if fields.get("Summary of Original Version")
        else None
    )
    return ParsedPage(
        page=which,
        title=WITHDRAWN_TITLE if withdrawn is not None else _text(fields["Title"]),
        last_action=_text(fields.get("Last Action", "")),
        sponsors=sponsors,
        summary=summary or None,
        subjects=subjects,
        documents=documents,
        votes_url=urljoin(url, votes[1]) if votes else None,
        actions=tuple(actions),
        fiscal=fiscal_links(body),
    )


# --- actions -----------------------------------------------------------------------------------

_RECEIVED = re.compile(r"^received in (House|Senate)\b", re.I)
_RULES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^introduced in (House|Senate)", ("introduction",)),
    (r"^received in (House|Senate)", ("receipt",)),
    (r"^to .+ \((H|S)\)$", ("referral-committee",)),
    (r"^reported favorably, 2nd reading", ("committee-passage-favorable", "reading-2")),
    (r"^reported favorably", ("committee-passage-favorable",)),
    (r"^reported unfavorably", ("committee-passage-unfavorable",)),
    (r"^1st reading", ("reading-1",)),
    (r"^2nd reading", ("reading-2",)),
    (r"^3rd reading, (passed|adopted)", ("reading-3", "passage")),
    (r"^3rd reading, (defeated|failed)", ("reading-3", "failure")),
    (r"^3rd reading", ("reading-3",)),
    (r"^(adopted|passed) (by voice vote|\d)", ("passage",)),
    (r"^floor amendments? .*filed", ("amendment-introduction",)),
    (r"^line items? vetoed", ("executive-veto-line-item",)),
    (r"^vetoed", ("executive-veto",)),
    (r"^veto overridden", ("veto-override-passage",)),
    (r"^delivered to Governor", ("executive-receipt",)),
    (r"^signed by Governor", ("executive-signature",)),
    (r"^(became law without|delivered to Secretary of State)", ("became-law",)),
    (r"^(House|Senate) (concurred|refused to concur)", ("concurrence",)),
    (r"^(\d\d/\d\d/\d\d: )?withdrawn", ("withdrawal",)),
)
_CLASSES = tuple((re.compile(p, re.I), c) for p, c in _RULES)


def classify(text: str, after_override: bool) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one action. The tally that follows "veto overridden" on the
    same day ("passed 77-14-1") is the override vote, not a second passage."""
    for pattern, classes in _CLASSES:
        if pattern.search(text):
            if after_override and "passage" in classes:
                return ()
            return classes
    return ()


_EXECUTIVE = {"executive-receipt", "executive-signature", "executive-veto", "became-law"}


def _actor(classes: tuple[ActionClass, ...]) -> Literal["chamber", "executive"]:
    """The governor's steps are the executive's. The chamber stays the one the bill is in, as
    Open States reads it, so the two sources' action hashes agree."""
    return (
        "executive"
        if _EXECUTIVE & set(classes) or "executive-veto-line-item" in classes
        else "chamber"
    )


def actions_of(parsed: ParsedPage) -> tuple[ActionSnap, ...]:
    current = parsed.page.chamber_id
    out: list[ActionSnap] = []
    for day, texts in parsed.actions:
        after_override = False
        for raw in texts:
            text = raw.strip()
            received = _RECEIVED.match(text)
            if received:
                current = LOWER if received[1].lower() == "house" else UPPER
            if text.endswith(("House", "(H)")):
                chamber = LOWER
            elif text.endswith(("Senate", "(S)")):
                chamber = UPPER
            else:
                chamber = current
            classes = classify(text, after_override)
            after_override = after_override or "veto-override-passage" in classes
            actor = _actor(classes)
            # The committee by name, without the chamber mark the action's chamber already gives:
            # 'to Appropriations & Revenue (H)' names 'Appropriations & Revenue' (decision 0118).
            ref = re.match(r"^(?:to|taken from|returned to) (.+) \([HS]\)$", text)
            out.append(
                ActionSnap(
                    acted_on=day,
                    chamber_id=chamber,
                    actor=actor,
                    description=text,
                    classification=classes,
                    committee_ref=ref[1]
                    if ref and ref[1] not in ("Rules", "Committee on Committees")
                    else None,
                )
            )
    return tuple(out)


# --- vote history PDF --------------------------------------------------------------------------

Position = Literal["aye", "nay", "present", "not_voting"]
_SECTIONS: dict[str, tuple[str, Position]] = {
    "YEAS": ("yea", "aye"),
    "NAYS": ("nay", "nay"),
    "ABSTAINED": ("abstain", "present"),  # the House's word
    "PASSES": ("abstain", "present"),  # the Senate's word for the same thing
    "NOT VOTING": ("not voting", "not_voting"),
}
_SECTION = re.compile(r"^(YEAS|NAYS|ABSTAINED|PASSES|NOT VOTING) : (\d+)$")
_COUNT = re.compile(r"^(YEAS|NAYS|ABSTAINED|PASSES|NOT VOTING): (\d+)$")
_ROLL = re.compile(
    r"^(?P<bill>(?:HB|SB|HR|SR|HCR|SCR|HJR|SJR) \d+)(?P<rest>.*?)\s*"
    r"(?P<kind>RCS|RSN)# ?(?P<num>\d+)"
)
_TITLE_START = re.compile(r"\s(?:AN ACT|A (?:CONCURRENT |JOINT )?RESOLUTION)\b")
_WHEN = re.compile(r"(\d{1,2}):(\d\d):(\d\d)\s*([AP]M)")
_DAY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
NAME_GAP = 6.0  # points between two names on one row; a space inside a name is about 2


@dataclass
class _Word:
    x0: float
    x1: float
    y: float
    text: str


@dataclass
class Line:
    y: float
    words: list[_Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    def names(self) -> list[str]:
        out: list[list[_Word]] = []
        for w in self.words:
            if out and w.x0 - out[-1][-1].x1 < NAME_GAP:
                out[-1].append(w)
            else:
                out.append([w])
        return [" ".join(w.text for w in group) for group in out]


def pdf_lines(body: bytes) -> list[list[Line]]:
    """Each page's lines, top to bottom, with each word's position."""
    import pypdfium2 as pdfium  # imported here: only the vote parser needs it

    pages: list[list[Line]] = []
    pdf = pdfium.PdfDocument(body)
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            tp = page.get_textpage()
            text = tp.get_text_range()
            words: list[_Word] = []
            current: _Word | None = None
            for i in range(tp.count_chars()):
                ch = text[i] if i < len(text) else " "
                if not ch.strip():
                    current = None
                    continue
                left, bottom, right, _top = tp.get_charbox(i, loose=True)
                y = round(bottom, 0)
                if current is not None and abs(current.y - y) <= 1 and left - current.x1 < 1.5:
                    current.text += ch
                    current.x1 = max(current.x1, right)
                else:
                    current = _Word(left, right, y, ch)
                    words.append(current)
            lines: dict[float, Line] = {}
            for w in words:
                key = next((k for k in lines if abs(k - w.y) <= 1.5), w.y)
                lines.setdefault(key, Line(key)).words.append(w)
            ordered = sorted(lines.values(), key=lambda line: -line.y)
            for line in ordered:
                line.words.sort(key=lambda w: w.x0)
            pages.append(ordered)
            tp.close()
            page.close()
    finally:
        pdf.close()
    return pages


def _motion_kind(motion: str, amendment: str) -> str:
    m = motion.lower()
    if "override" in m or "veto" in m:
        return "override"
    if "concur" in m:
        return "concurrence"
    if "reconsider" in m:
        return "reconsider"
    if any(w in m for w in ("table", "suspend", "rules", "previous question", "recommit")):
        return "procedural"
    if amendment or "amend" in m:
        return "amendment"
    if re.search(r"\b(pass|passage|adopt|adoption)\b", m):
        return "passage"
    return "other"


def parse_vote_history(body: bytes, code: str) -> tuple[VoteSnap, ...]:
    """One roll call per PDF page. A page that does not read as a roll call stops the parse."""
    votes: list[VoteSnap] = []
    tz = ZoneInfo(TZ)
    for number, lines in enumerate(pdf_lines(body), start=1):
        texts = [line.text for line in lines]
        if not texts:
            continue
        chamber = (
            UPPER
            if any("SENATE" in t for t in texts[:2])
            else LOWER
            if any("House of Representatives" in t for t in texts[:3])
            else None
        )
        roll = next((m for t in texts if (m := _ROLL.match(t))), None)
        day = next((m for line in lines for w in line.words if (m := _DAY.match(w.text))), None)
        if chamber is None or roll is None or day is None:
            raise ShapeChanged(f"vote history page {number} is not a roll call")
        voted_on = date(int(day[3]), int(day[1]), int(day[2]))
        when_line = next((line for line in lines if _WHEN.search(line.text)), None)
        voted_at = None
        motion = ""
        if when_line is not None:
            w = _WHEN.search(when_line.text)
            assert w is not None
            hour = int(w[1]) % 12 + (12 if w[4] == "PM" else 0)
            voted_at = datetime(
                voted_on.year, voted_on.month, voted_on.day, hour, int(w[2]), int(w[3]), tzinfo=tz
            )
            motion = clean(_WHEN.sub(" ", when_line.text))
        counts: dict[str, int] = {}
        casts: list[CastSnap] = []
        position: Position | None = None
        for line in lines:
            t = line.text
            if (c := _COUNT.match(t)) is not None:
                label = _SECTIONS[c[1]][0]
                counts[label] = counts.get(label, 0) + int(c[2])
                position = None
                continue
            if (s := _SECTION.match(t)) is not None:
                position = _SECTIONS[s[1]][1]
                continue
            if position is not None:
                casts.extend(CastSnap(name_raw=n, position=position) for n in line.names())
        if not counts:
            raise ShapeChanged(f"vote history page {number} has no counts")
        # The title can share the roll call's line: 'HB 311 AN ACT relating to ... RCS# 87'.
        amendment = clean(_TITLE_START.split(roll["rest"], maxsplit=1)[0])
        kind = _motion_kind(motion, amendment)
        ayes, nays = counts.get("yea", 0), counts.get("nay", 0)
        elected = kind in ("passage", "override")
        result: Literal["pass", "fail"] = (
            "pass" if (ayes > SEATS[chamber] // 2 if elected else ayes > nays) else "fail"
        )
        label = f"{roll['bill']} {amendment}".strip()
        by_position = {p: sum(1 for c in casts if c.position == p) for _, p in _SECTIONS.values()}
        expected = {p: counts.get(lbl, 0) for lbl, p in _SECTIONS.values()}
        failed = by_position != expected
        votes.append(
            VoteSnap(
                source_key=f"{code}/{'H' if chamber == LOWER else 'S'}/{roll['kind']}{roll['num']}",
                chamber_id=chamber,
                voted_on=voted_on,
                voted_at=voted_at,
                motion=f"{motion or 'Roll call'} ({label})",
                motion_kind=kind,  # type: ignore[arg-type]
                threshold="majority_elected" if elected else "majority_voting",
                result=result,
                reported_counts=counts,
                casts=() if failed else tuple(casts),
                count_failed=failed,
            )
        )
    return tuple(votes)


# --- the snapshot ------------------------------------------------------------------------------

_ACTS = re.compile(r"\(Acts Ch\. (\d+)\)")


def _version_key(url: str) -> str:
    name = url.rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    return "acts" if "/law/acts/" in url.lower() else name


def snapshot(
    parsed: ParsedPage,
    *,
    session_identifier: str,
    code: str,
    votes: tuple[VoteSnap, ...] = (),
    session_ended: bool = False,
) -> BillSnapshot:
    page = parsed.page
    actions = actions_of(parsed)
    cite = None
    for a in actions:
        if m := _ACTS.search(a.description):
            cite = f"{session_identifier[:4]} Ky. Acts ch. {m[1]}"
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{code}/{page.identifier}",
        jurisdiction_id=KY,
        session_identifier=session_identifier,
        bill_type=page.bill_type,
        base_number=page.number,
        identifier=page.identifier,
        origin_chamber_id=page.chamber_id,
        title=parsed.title,
        description=parsed.summary,
        classification=(BILL_TYPES[page.prefix][2],),
        subjects=parsed.subjects,
        introduced_on=actions[0].acted_on if actions else None,
        session_law_cite=cite,
        actions=actions,
        versions=tuple(
            VersionSnap(
                source_version_key=_version_key(url),
                version_label=label,
                url=url,
                media_type="application/pdf" if url.lower().endswith(".pdf") else None,
            )
            for label, url in parsed.documents
        ),
        sponsors=tuple(
            SponsorSnap(
                name_raw=name,
                kind="primary" if i == 0 else "cosponsor",
                ordinal=i + 1,
                chamber_id=page.chamber_id,
            )
            for i, name in enumerate(parsed.sponsors)
        ),
        votes=votes,
        simple_resolution=page.prefix in ("hr", "sr"),
        session_ended=session_ended,
        fiscal_links=parsed.fiscal,
    )
