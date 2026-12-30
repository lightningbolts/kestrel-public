"""Florida House bill pages, floor votes, and the Online Sunshine citators (K-128, decision 0168).

The House bill page, `www.flhouse.gov/Sections/Bills/billsdetail.aspx?BillId=<n>`, carries both
chambers' history, each line stamped to the minute and marked `H ` or `S ` (governor and
chapter lines carry no mark), every floor roll call of both chambers, the version list, and the
sponsors. Its floor vote page (`floorvote.aspx`) names every member's vote, and so does the
committee vote page (`/Sections/Committees/billvote.aspx`) of each House committee roll call the
bill's committee list links (K-357, decision 0428). robots.txt on flhouse.gov sets no
Crawl-delay and disallows none of these pages.

The citators (`www.leg.state.fl.us/data/session/<session>/citator/Daily/senhist.pdf` and
`hsehist.pdf`) list every bill's full history for one session. The runner reads them only as
a change list: a bill whose block of text changed is fetched again.

Bill identity follows decision 0144: a special session's letter (`HB 1D`, `SB 8-D` on the
House site) is the numbering session's own last letter and stays in the display form only.
`CS/` and `CS/CS/` mark committee substitutes: version labels, not parts of the key (rule 6).
Action text is written as Open States writes the same line from flsenate.gov: the chamber mark
and a trailing journal page (`-SJ 742`) come off, so the rule 8 action hash matches and the two
sources share one row.
"""

from __future__ import annotations

import hashlib
import html
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "fl-flhouse"
FL = "ocd-jurisdiction/country:us/state:fl/government"
TZ = "America/New_York"
LOWER = "fl-lower"
UPPER = "fl-upper"
HOUSE = "https://www.flhouse.gov"
SUNSHINE = "https://www.leg.state.fl.us"
SENATE = "https://www.flsenate.gov"
_ET = ZoneInfo(TZ)


def bill_url(bill_id: int) -> str:
    return f"{HOUSE}/Sections/Bills/billsdetail.aspx?BillId={bill_id}"


def citator_url(session: str, chamber: Literal["senhist", "hsehist"] | str) -> str:
    return f"{SUNSHINE}/data/session/{session}/citator/Daily/{chamber}.pdf"


def senate_bill_url(year: str, number: str) -> str:
    return f"{SENATE}/Session/Bill/{year}/{number}"


class PageChanged(ValueError):
    """The page no longer has the shape this parser reads: stop instead of writing bad rows."""


# --- names -------------------------------------------------------------------------------------

# Florida's measure types: bill, joint resolution, concurrent resolution, resolution, memorial,
# proposed bill. H is the House, S the Senate.
_TYPE = r"[HS](?:B|JR|CR|R|M|PB)"
_NAME = re.compile(
    rf"^(?P<label>(?:CS/)*)(?P<type>{_TYPE})\s+0*(?P<num>[1-9]\d*)(?:-?(?P<letter>[A-Z]))?"
    r"(?:\s*\((?P<session>\d{4}[A-Z]?)\))?$"
)
_TITLE_YEAR = re.compile(r"<title>[^<]*?\((\d{4})\)[^<]*</title>", re.S)
_CLASSIFICATION = {
    "B": "bill",
    "JR": "joint resolution",
    "CR": "concurrent resolution",
    "R": "resolution",
    "M": "memorial",
    "PB": "proposed bill",
}


@dataclass(frozen=True)
class BillName:
    session: str  # the numbering session: '2026', '2026D'
    bill_type: str  # 'HB'
    number: int
    letter: str  # a special session's letter, '' in a regular session
    label: str  # the version prefix as written: 'CS/CS/'

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}{self.letter}"

    @property
    def key(self) -> str:
        """The source key and the cursor's key: '2026D/HB 1'."""
        return f"{self.session}/{self.bill_type} {self.number}"

    @property
    def chamber_id(self) -> str:
        return LOWER if self.bill_type[0] == "H" else UPPER

    @property
    def organization(self) -> bool:
        """The organization session after an election ('HR 1O', 'SCR 2-Org.'): its rules
        resolutions are not stored, as Open States leaves that session out."""
        return self.session[4:] == "O"


def parse_name(text: str, year: str | None = None) -> BillName:
    """'CS/CS/SB 536 (2026)', 'HB 1D (2026D)', 'SB 8-D (2026D)'. The page leaves the session
    out for the current one ('SB 22'); then it is `year` (the page title's) and the number's
    letter. A letter must be the session's own last letter (decision 0144)."""
    m = _NAME.match(re.sub(r"-Org\.(?= \(|$)", "O", " ".join(text.split())))
    if not m:
        raise PageChanged(f"not a Florida bill name: {text!r}")
    letter = m["letter"] or ""
    session = m["session"] or (f"{year}{letter}" if year else "")
    if not session:
        raise PageChanged(f"no session for {text!r}")
    if letter != (session[4:] or ""):
        raise PageChanged(f"bill letter {letter!r} is not session {session}'s: {text!r}")
    return BillName(session, m["type"], int(m["num"]), letter, m["label"])


# --- the bill page -----------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryRow:
    event: str  # as the page shows it: 'S Read 2nd time -SJ 742'
    at: datetime
    member: str
    committee: str
    version: str  # '__', 'c1', 'er'


@dataclass(frozen=True)
class VoteRow:
    vote_id: int
    url: str
    chamber_id: str
    at: datetime
    yeas: int
    nays: int
    motion: str  # 'Passage', or the page's first action column when the second is empty


@dataclass(frozen=True)
class CommitteeVoteRow:
    """A House committee roll call the bill page links ('See Votes')."""

    vote_id: int
    url: str


@dataclass(frozen=True)
class VersionRow:
    code: str  # 'Filed', 'c1', 'e1', 'er': the flsenate.gov bill text path
    label: str  # 'Committee Substitute 1'


@dataclass(frozen=True)
class BillPage:
    bill_id: int
    name: BillName
    subject: str
    kind: str  # 'General Bill'
    sponsors: str  # 'by Eskamani and Tramont (CO-SPONSORS) Bankson; Bartleman'
    summary: str
    effective: str
    versions: tuple[VersionRow, ...]
    votes: tuple[VoteRow, ...]
    history: tuple[HistoryRow, ...]  # newest first, as the page lists them
    committee_votes: tuple[CommitteeVoteRow, ...] = ()  # House committee roll calls

    @property
    def digest(self) -> str:
        """What the page says, without its markup: equal for two fetches of an unchanged bill."""
        return hashlib.sha256(repr(self).encode()).hexdigest()[:16]


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _by_id(page: str, element_id: str) -> str | None:
    m = re.search(rf'<span[^>]*\bid="{element_id}"[^>]*>(.*?)</span>', page, re.S)
    return None if m is None else _text(m[1])


def _section(page: str, start: str, end: str = "</table>") -> str:
    i = page.find(start)
    if i < 0:
        return ""
    j = page.find(end, i)
    return page[i : j if j >= 0 else len(page)]


def _cells(row: str) -> list[str]:
    return re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)


def _rows(table: str) -> list[str]:
    body = table.split("</thead>", 1)[-1]
    return re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)


def _at(text: str) -> datetime:
    """'07/01/2026 - 2:34 PM' or '03/05/2026 01:47 PM', Eastern."""
    clean = text.replace(" - ", " ")
    try:
        return datetime.strptime(clean, "%m/%d/%Y %I:%M %p").replace(tzinfo=_ET)
    except ValueError as e:
        raise PageChanged(f"not a time: {text!r}") from e


_CHAMBERS = {"House": LOWER, "Senate": UPPER}


def read_bill_page(body: bytes, bill_id: int | None = None) -> BillPage | None:
    """The bill page, or None when the id names no bill (the site answers its site map)."""
    page = body.decode("utf-8", "replace")
    display = _by_id(page, "bill-display-name")
    if display is None:
        if "billsdetail" in page and "dgBillHistory" in page:
            raise PageChanged("a bill page with no bill-display-name")
        return None
    title_year = _TITLE_YEAR.search(page)
    name = parse_name(display.rstrip(" -\u00a0"), title_year[1] if title_year else None)
    if bill_id is None:
        m = re.search(r"[?&;]billid=(\d+)", page, re.I)
        if m is None:
            raise PageChanged("no BillId on the page")
        bill_id = int(m[1])

    history_table = _section(page, 'id="dgBillHistory"')
    if not history_table:
        raise PageChanged(f"{name.identifier}: no bill history table")
    history = []
    for row in _rows(history_table):
        cells = [_text(c) for c in _cells(row)]
        if len(cells) != 5:
            raise PageChanged(f"{name.identifier}: a history row with {len(cells)} cells")
        history.append(HistoryRow(cells[0], _at(cells[1]), cells[2], cells[3], cells[4]))

    votes = []
    for row in _rows(_section(page, 'id="dgHistory"')):
        cells = _cells(row)
        if len(cells) < 7:
            continue
        link = re.search(r'href="([^"]*floorvote\.aspx\?[^"]*)"', cells[6])
        if link is None:
            continue
        href = html.unescape(link[1])
        vote_id = re.search(r"VoteId=(\d+)", href)
        chamber = _CHAMBERS.get(_text(cells[0]))
        if vote_id is None or chamber is None:
            raise PageChanged(f"{name.identifier}: a vote row with no id or chamber")
        motion = _text(cells[5]) or _text(cells[4]) or "Floor vote"
        votes.append(
            VoteRow(
                int(vote_id[1]),
                HOUSE + href if href.startswith("/") else href,
                chamber,
                _at(_text(cells[1])),
                int(_text(cells[2]) or 0),
                int(_text(cells[3]) or 0),
                motion,
            )
        )

    committee_votes = []
    for href in dict.fromkeys(
        re.findall(r'href="([^"]*/Sections/Committees/billvote\.aspx\?[^"]*)"', page)
    ):
        href = html.unescape(href)
        vote_id = re.search(r"VoteId=(\d+)", href)
        if vote_id is None:
            raise PageChanged(f"{name.identifier}: a committee vote link with no id")
        committee_votes.append(
            CommitteeVoteRow(int(vote_id[1]), HOUSE + href if href.startswith("/") else href)
        )

    versions = []
    texts = _section(page, 'id="divBillTextDisplay"', "</ul>")
    for href, label in re.findall(
        r'<a[^>]*href="([^"]*DocumentType=Bill[^"]*)"[^>]*>(.*?)</a>', texts, re.S
    ):
        m = re.search(r"FileName=_[hs]\d{4}[A-Z]?(\w\w)\.docx", html.unescape(href), re.I)
        if m is None:
            raise PageChanged(f"{name.identifier}: a version file {href!r}")
        code = "Filed" if m[1] == "__" else m[1].lower()
        versions.append(VersionRow(code, _text(label)))

    kind = re.search(r'<div id="bill-type">\s*<span[^>]*>(.*?)</span>', page, re.S)
    return BillPage(
        bill_id=bill_id,
        name=name,
        subject=_by_id(page, "header-bill-subject") or "",
        kind=_text(kind[1]) if kind else "",
        sponsors=_by_id(page, "lblSponsors") or "",
        summary=_by_id(page, "lblShortTitle") or "",
        effective=_by_id(page, "lblEffectiveDate") or "",
        versions=tuple(versions),
        votes=tuple(votes),
        history=tuple(history),
        committee_votes=tuple(committee_votes),
    )


# --- floor votes -------------------------------------------------------------------------------

_POSITIONS = {
    "Voted Yes": "aye",
    "Voted No": "nay",
    "Did Not Vote": "not_voting",
    "Abstained": "present",
}


@dataclass(frozen=True)
class FloorVote:
    casts: tuple[CastSnap, ...]
    counts: dict[str, int]  # as the page prints them: yea, nay, abstain, not voting


def read_floor_vote(body: bytes) -> FloorVote:
    page = body.decode("utf-8", "replace")
    casts = []
    for vote, name in re.findall(
        r'<div role="row" class="[^"]*-vote">\s*<span role="gridcell" class="vote-string">\s*'
        r'<span class="sr-only">([^<]*)</span>.*?</span>\s*<span role="gridcell">([^<]*)</span>',
        page,
        re.S,
    ):
        label = " ".join(vote.split())
        if label not in _POSITIONS:
            raise PageChanged(f"a floor vote position {label!r}")
        casts.append(CastSnap(name_raw=_text(name), position=_POSITIONS[label]))  # type: ignore[arg-type]
    counts = {}
    for element_id, label in (
        ("lblYeas", "yea"),
        ("lblNays", "nay"),
        ("lblAbstained", "abstain"),
        ("lblMissed", "not voting"),
    ):
        m = re.search(rf'id="{element_id}"[^>]*>\s*(\d+)', page)
        if m is None:
            raise PageChanged(f"a floor vote page with no {element_id}")
        counts[label] = int(m[1])
    if not casts:
        raise PageChanged("a floor vote page with no members")
    return FloorVote(tuple(casts), counts)


# --- committee votes (K-357, decision 0428) ----------------------------------------------------


@dataclass(frozen=True)
class CommitteeVote:
    """A House committee roll call page (`billvote.aspx`)."""

    committee: str  # 'Intergovernmental Affairs Subcommittee'
    action: str  # 'Favorable', 'Favorable With Committee Substitute', 'Unfavorable'
    on: date  # the meeting's day
    casts: tuple[CastSnap, ...]
    counts: dict[str, int]  # as the page prints them: yea, nay, not voting (Total Missed)


def _label(page: str, element_id: str) -> str | None:
    m = re.search(rf'id="ctl00_MainContent_{element_id}"[^>]*>(.*?)</span>', page, re.S)
    return None if m is None else _text(m[1])


def read_committee_vote(body: bytes) -> CommitteeVote:
    """The committee vote page. A member who did not vote and later recorded a position is
    printed 'Did Not Vote' with the position in parentheses ('(Y)'), and the page counts the
    member as missed: so is the cast (not voting)."""
    page = body.decode("utf-8", "replace")
    casts = []
    for vote, name in re.findall(
        r'<div role="row" class="[^"]*-vote">\s*<span role="gridcell" class="vote-string">\s*'
        r'<span class="sr-only">([^<]*)</span>.*?</span>\s*<span role="gridcell">([^<]*)</span>',
        page,
        re.S,
    ):
        label = " ".join(vote.split())
        if label not in _POSITIONS:
            raise PageChanged(f"a committee vote position {label!r}")
        casts.append(CastSnap(name_raw=_text(name), position=_POSITIONS[label]))  # type: ignore[arg-type]
    counts = {}
    for element_id, label in (("lblYeas", "yea"), ("lblNays", "nay"), ("lblMissed", "not voting")):
        value = _label(page, element_id)
        if value is None or not value.isdigit():
            raise PageChanged(f"a committee vote page with no {element_id}")
        counts[label] = int(value)
    abstained = _label(page, "lblAbstained")
    if abstained and abstained.isdigit() and int(abstained):
        counts["abstain"] = int(abstained)
    committee, action, when = (_label(page, i) for i in ("lblCommittee", "lblAction", "lblDate"))
    if not committee or not action or not when:
        raise PageChanged("a committee vote page with no committee, action, or date")
    try:
        on = datetime.strptime(when.split()[0], "%m/%d/%Y").date()
    except ValueError as e:
        raise PageChanged(f"a committee vote date {when!r}") from e
    if not casts:
        raise PageChanged("a committee vote page with no members")
    return CommitteeVote(committee, action, on, tuple(casts), counts)


def committee_vote_snap(page: BillPage, row: CommitteeVoteRow, vote: CommitteeVote) -> VoteSnap:
    """A House committee roll call, worded as Open States words the same vote ('Favorable
    (Intergovernmental Affairs Subcommittee)'), dated the meeting's day. Casts that do not add
    up to the page's totals are left out and the vote fails the count check (section 15)."""
    tally = Counter(c.position for c in vote.casts)
    failed = (
        tally["aye"] != vote.counts["yea"]
        or tally["nay"] != vote.counts["nay"]
        or tally["not_voting"] != vote.counts["not voting"]
        or tally["present"] != vote.counts.get("abstain", 0)
    )
    unfavorable = vote.action.lower().startswith("unfavorable")
    return VoteSnap(
        source_key=f"{page.name.key}/committee-vote/{row.vote_id}",
        chamber_id=LOWER,
        voted_on=vote.on,
        motion=f"{vote.action} ({vote.committee})",
        motion_kind="committee",
        threshold="majority_committee",
        result="fail" if unfavorable or vote.counts["yea"] <= vote.counts["nay"] else "pass",
        reported_counts=vote.counts,
        casts=() if failed else vote.casts,
        count_failed=failed,
    )


# --- the snapshot ------------------------------------------------------------------------------

_JOURNAL = re.compile(r"\s*-[HS]J\s+\d+$")
_MARK = re.compile(r"^([HS]) ")

# First match wins. Florida's own wording, as the bill history writes it.
_CLASS_RULES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^filed$", ("filing",)),
    (r"^introduced\b", ("introduction",)),
    (r"^1st reading\b|\bread 1st time$", ("reading-1",)),
    (r"^read 2nd time\b", ("reading-2",)),
    (r"^read 3rd time\b", ("reading-3",)),
    (r"^(?:(?:CS/)*CS )?passed\b|^adopted\b", ("passage",)),
    (r"^failed\b", ("failure",)),
    (r"^referred to\b", ("referral-committee",)),
    (r"^favorable\b|^(?:CS/)*CS by\b", ("committee-passage-favorable",)),
    (r"^unfavorable\b", ("committee-passage-unfavorable",)),
    (r"^in messages\b|^received\b", ("receipt",)),
    (r"^substituted\b", ("substitution",)),
    (r"^withdrawn (?:prior to introduction|from consideration)", ("withdrawal",)),
    (r"^signed by officers and presented to governor", ("executive-receipt",)),
    (r"^approved by governor", ("executive-signature",)),
    (r"^vetoed by governor", ("executive-veto",)),
    (r"^became law without governor|^chapter no\.", ("became-law",)),
)
_CLASSES = tuple((re.compile(p, re.I), c) for p, c in _CLASS_RULES)
_COMMITTEE_ACTION = re.compile(
    r"^(?:favorable|unfavorable|(?:CS/)*CS by|reported out|temporarily postponed|not considered)",
    re.I,
)
_CHAPTER = re.compile(r"^Chapter No\. (\d{4}-\d+)")
_MEMBERISH = re.compile(r"^[A-ZÀ-Ý][\w'.\-À-ÿ]*(?: [A-Z][\w'.\-]*)?(?:, [A-Z][\w.\-]*)?$")


def action_text(event: str) -> tuple[str | None, str]:
    """('fl-upper', 'Read 2nd time') from 'S Read 2nd time -SJ 742'."""
    m = _MARK.match(event)
    chamber = None if m is None else (LOWER if m[1] == "H" else UPPER)
    text = event[2:] if m else event
    return chamber, _JOURNAL.sub("", text).strip()


def classify(text: str) -> tuple[ActionClass, ...]:
    for pattern, classes in _CLASSES:
        if pattern.search(text):
            return classes
    return ()


def sponsors(text: str, chamber_id: str) -> tuple[SponsorSnap, ...]:
    """'by Eskamani and Tramont (CO-SPONSORS) Bankson; Bartleman'. The introducers are split on
    'and' only when every piece looks like a member's name: committee names hold 'and' too
    ('Appropriations Committee on Criminal and Civil Justice'), so a list with a committee stays
    one name, as the page prints it."""
    body = re.sub(r"^by\s+", "", text.strip())
    primary, _, co = body.partition("(CO-SPONSORS)")
    pieces = [p.strip() for p in re.split(r" and |; ", primary.strip()) if p.strip()]
    if not all(_MEMBERISH.match(p) and "Committee" not in p for p in pieces):
        pieces = [primary.strip()] if primary.strip() else []
    out = [
        SponsorSnap(name_raw=p, kind="primary", ordinal=i, chamber_id=chamber_id)
        for i, p in enumerate(pieces, start=1)
    ]
    for p in (x.strip() for x in co.split(";")):
        if p:
            out.append(
                SponsorSnap(
                    name_raw=p, kind="cosponsor", ordinal=len(out) + 1, chamber_id=chamber_id
                )
            )
    return tuple(out)


def _effective(text: str) -> date | None:
    m = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4})", text.strip())
    return date(int(m[3]), int(m[1]), int(m[2])) if m else None


_TALLY = re.compile(r"YEAS (\d+),? NAYS (\d+)")
_FLOOR_RESULT = re.compile(r"\b(?:passed|adopted|failed)\b", re.I)


def _motion(page: BillPage, row: VoteRow) -> str:
    """The page's own motion ('Passage'). The Senate's rows give none: then the history line
    of the same chamber, within a few minutes, that reports the same tally ('Passed; YEAS 21
    NAYS 17')."""
    if row.motion != "Floor vote":
        return row.motion
    for h in page.history:
        chamber, text = action_text(h.event)
        tally = _TALLY.search(text)
        if (
            chamber == row.chamber_id
            and tally
            and (int(tally[1]), int(tally[2])) == (row.yeas, row.nays)
            and abs((h.at - row.at).total_seconds()) <= 600
            and _FLOOR_RESULT.search(text)
        ):
            return "Passage" if not text.lower().startswith("failed") else text
    return row.motion


def vote_snap(page: BillPage, row: VoteRow, floor: FloorVote | None) -> VoteSnap:
    motion = _motion(page, row)
    passage = "passage" in motion.lower()
    casts: tuple[CastSnap, ...] = ()
    counts = {"yea": row.yeas, "nay": row.nays}
    failed = False
    if floor is not None:
        counts = floor.counts
        tally = Counter(c.position for c in floor.casts)
        failed = (
            floor.counts["yea"] != row.yeas
            or floor.counts["nay"] != row.nays
            or tally["aye"] != floor.counts["yea"]
            or tally["nay"] != floor.counts["nay"]
            or tally["present"] != floor.counts["abstain"]
            or tally["not_voting"] != floor.counts["not voting"]
        )
        casts = () if failed else floor.casts
    return VoteSnap(
        source_key=f"{page.name.key}/vote/{row.vote_id}",
        day_seq=int(row.vote_id),
        chamber_id=row.chamber_id,
        voted_on=row.at.date(),
        voted_at=row.at,
        motion=motion,
        motion_kind="passage" if passage else "other",
        threshold="majority_voting" if passage else "other",
        result=("pass" if row.yeas > row.nays else "fail") if passage else None,
        reported_counts=counts,
        casts=casts,
        count_failed=failed,
    )


def snapshot(
    page: BillPage,
    floor_votes: dict[int, FloorVote],
    *,
    session_ended: bool = False,
    committee_votes: dict[int, CommitteeVote] | None = None,
) -> BillSnapshot:
    name = page.name
    actions = []
    introduced: date | None = None
    law: str | None = None
    labels = {v.code: v.label for v in page.versions}
    for row in reversed(page.history):  # the page lists the newest first
        chamber, text = action_text(row.event)
        if not text:
            continue
        if text == "1st Reading":
            # flsenate.gov and the citators name the version read: '1st Reading (Committee
            # Substitute 1)'. The row's version column says which one.
            label = labels.get("Filed" if row.version == "__" else row.version.lower())
            if label:
                text = f"1st Reading ({label})"
        acted_on = row.at.date()
        if text.lower() == "filed" and introduced is None:
            introduced = acted_on
        chapter = _CHAPTER.match(text)
        if chapter:
            law = chapter[1]
        committee = row.committee or None
        actions.append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber,
                actor="executive"
                if chamber is None
                else ("committee" if committee and _COMMITTEE_ACTION.match(text) else "chamber"),
                description=text,
                classification=classify(text),
                committee_ref=committee,
            )
        )
    year = name.session[:4]
    versions = tuple(
        VersionSnap(
            source_version_key=f"{name.key}/{v.code}",
            version_label=v.label,
            url=f"{SENATE}/Session/Bill/{year}/{name.number}{name.letter}/BillText/{v.code}/PDF",
            media_type="application/pdf",
        )
        for v in page.versions
    )
    kind = re.sub(r"^[HS]", "", name.bill_type)
    return BillSnapshot(
        source=SOURCE,
        source_key=name.key,
        jurisdiction_id=FL,
        session_identifier=name.session,
        bill_type=name.bill_type,
        base_number=name.number,
        identifier=name.identifier,
        origin_chamber_id=name.chamber_id,
        title=page.subject or name.identifier,
        description=page.summary or None,
        classification=(_CLASSIFICATION[kind],),
        introduced_on=introduced,
        effective_on=_effective(page.effective),
        session_law_cite=law,
        actions=tuple(actions),
        versions=versions,
        sponsors=sponsors(page.sponsors, name.chamber_id),
        votes=(
            *(vote_snap(page, v, floor_votes.get(v.vote_id)) for v in page.votes),
            *(
                committee_vote_snap(page, c, (committee_votes or {})[c.vote_id])
                for c in page.committee_votes
                if c.vote_id in (committee_votes or {})
            ),
        ),
        simple_resolution=name.bill_type in ("HR", "SR"),
        session_ended=session_ended,
    )


# --- the day's calendars and agendas -----------------------------------------------------------

_NAMED_DAY = re.compile(
    r"(?:Special Order Calendar[ ,(]+|On Committee agenda-- [^,]+, )(\d{1,2})/(\d{1,2})/(\d{2,4})",
    re.I,
)
_WAITING = re.compile(
    r"^(?:Added to .*(?:agenda|Calendar)|Bill added to Special Order Calendar|"
    r"Bill (?:referred|released) to House Calendar|"
    r"Placed on (?:Calendar|Special Order|3rd reading)|"
    r"On Committee agenda)",
    re.I,
)


def named_days(snap: BillSnapshot) -> list[date]:
    """The days the history puts the bill on a floor calendar or a committee agenda:
    'Bill added to Special Order Calendar (4/29/2026)', 'Placed on Special Order Calendar,
    03/10/26', 'On Committee agenda-- Fiscal Policy, 03/02/26, 12:00 pm, 412 Knott Building'."""
    out = set()
    for a in snap.actions:
        for m in _NAMED_DAY.finditer(a.description):
            y = int(m[3])
            out.add(date(y + 2000 if y < 100 else y, int(m[1]), int(m[2])))
    return sorted(out)


def waiting_since(snap: BillSnapshot) -> date | None:
    """The day of the last action when that action puts the bill on a calendar or an agenda
    and nothing has happened since (a reading calendar or a House agenda names no day)."""
    if not snap.actions:
        return None
    last = snap.actions[-1]
    return last.acted_on if _WAITING.match(last.description) else None


# --- the citators ------------------------------------------------------------------------------

_CITATOR_BILL = re.compile(rf"^(?:CS/)*({_TYPE}) (\d+)(?:-([A-Z]))?$")
_CITATOR_KIND = re.compile(r"^[A-Z][A-Z/ ]+$")
_CITATOR_FRAME = re.compile(
    r"^(?:\d\d/\d\d/\d{4}|\d\d:\d\d:\d\d|FLORIDA LEGISLATURE|\d{4}|[A-Z]? ?- (?:REGULAR|SPECIAL)"
    r" SESSION|HISTORY OF (?:SENATE|HOUSE) BILLS|\(CONTINUED ON NEXT PAGE\)|\(PAGE NUMBERS REFLECT|"
    r"DAILY|SENATE JOURNALS -|PLACEMENT IN FINAL BOUND JOURNAL MAY VARY\)|\d+)$"
)


def citator_bills(pdf: bytes, session: str) -> dict[str, str]:
    """Per bill key ('2026D/HB 1'), a digest of the bill's block in one citator. A block starts
    at a bill line ('CS/SB 7046', 'HB 1-D') followed by its kind ('GENERAL BILL'), and the page
    frame (dates, titles, page numbers) is left out, so a block that only moved to another page
    keeps its digest."""
    from pypdf import PdfReader  # imported here: only the runner's change list needs it

    lines: list[str] = []
    for p in PdfReader(io.BytesIO(pdf)).pages:
        lines.extend(
            s for s in (" ".join(x.split()) for x in (p.extract_text() or "").splitlines()) if s
        )
    text = [s for s in lines if not _CITATOR_FRAME.match(s)]
    if not any("HISTORY OF" in s for s in lines):
        raise PageChanged(f"{session} citator: no 'HISTORY OF' title")
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for i, line in enumerate(text):
        m = _CITATOR_BILL.match(line)
        following = text[i + 1] if i + 1 < len(text) else ""
        if m and _CITATOR_KIND.match(following.split(" by ")[0]):
            letter = m[3] or ""
            if letter != session[4:]:
                raise PageChanged(f"{session} citator: {line!r} is not this session's")
            current = blocks.setdefault(f"{session}/{m[1]} {int(m[2])}", [])
            current.append(line)
        elif current is not None:
            current.append(line)
    return {
        k: hashlib.sha256(" ".join(v).encode()).hexdigest()[:16] for k, v in sorted(blocks.items())
    }
