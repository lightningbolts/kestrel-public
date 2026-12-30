"""Minnesota bill status from the Revisor's Bill Status API, driven by the journals (K-130,
decision 0239).

* **Bills.** `api.revisor.mn.gov/bills/v1/<legislature>/<year>/<type>/<HF|SF>/<number>/` is
  one bill's keyless XML: its short description, authors by chamber, text versions, and every
  House and Senate action (`www.revisor.mn.gov/bills/service.php`). `<legislature>` is 94 for
  2025-2026, `<type>` is 0 for the regular session and N for the Nth special session, and
  `<year>` is the year the bill was introduced (HF 4000 of 2026 is under `/2026/`). A bill that
  does not exist answers HTTP 500 with an HTML error page.
* **Change list.** The API has none, and its actions carry dates without times. The House and
  Senate journals of each legislative day name the bills that moved:
  - House: the index `www.house.mn.gov/cco/journals/journl.asp` links each day's journal as
    HTML (`/cco/journals/2025-26/J0514075.htm`). Bills are named "H. F. No. 3521".
  - Senate: the PDF journals on `mnsenate.gov/journals/journal_list.php`, the list the roll
    call reader already parses (`parse.parse_journal_list`). Bills are named "S.F. No. 4171".

Each action's description is the Revisor's action text, the committee it names, and its
detail, joined by spaces: the words of the Revisor's own bill page, which the Open States
scraper reads, so the two sources' action hashes agree (rule 8) and an action is stored once.
An action with no date in either its date or its detail is left out, as the page's undated
"Chapter number" row is. Dates are the legislature's own, Central (rule 7).
"""

from __future__ import annotations

import html
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime

import pypdf

from kestrel_ingest.adapters.mn_legislature.parse import BillRef
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import ActionClass, ActionSnap, BillSnapshot, SponsorSnap, VersionSnap

SOURCE = "mn-revisor"  # ingest.runs.adapter, ingest.cursors.adapter and the snapshots' source
MN = jurisdiction_id(BY_ABBR["mn"])
TZ = "America/Chicago"
API = "https://api.revisor.mn.gov/bills/v1"
HOUSE_JOURNALS_URL = "https://www.house.mn.gov/cco/journals/journl.asp"
HOUSE = "https://www.house.mn.gov"
CHAMBER = {"HOUSE": "mn-lower", "SENATE": "mn-upper"}
ORIGIN = {"HF": "mn-lower", "SF": "mn-upper"}
_ORDINAL_WORDS = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth"]


class ShapeChanged(ValueError):
    """The bill XML is not the shape this parser reads: stop, do not write bad rows."""


# --- sessions ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class RevisorSession:
    identifier: str  # core.sessions.identifier: '2025-2026', '2025s1'
    legislature: int  # 94
    kind: int  # 0 regular, N for the Nth special session
    years: tuple[int, ...]  # the years a bill of this session may be filed under


def revisor_session(identifier: str) -> RevisorSession | None:
    """'2025-2026' -> legislature 94, regular, 2025 and 2026; '2025s1' -> 94, special 1, 2025."""
    m = re.fullmatch(r"(\d{4})-(\d{4})", identifier)
    if m and int(m[1]) % 2 == 1 and int(m[2]) == int(m[1]) + 1:
        start = int(m[1])
        return RevisorSession(identifier, (start - 1837) // 2, 0, (start, start + 1))
    m = re.fullmatch(r"(\d{4})s(\d)", identifier)
    if m:
        year = int(m[1])
        start = year if year % 2 else year - 1
        return RevisorSession(identifier, (start - 1837) // 2, int(m[2]), (year,))
    return None


def bill_url(session: RevisorSession, year: int, bill: BillRef) -> str:
    return f"{API}/{session.legislature}/{year}/{session.kind}/{bill.bill_type}/{bill.number}/"


def bill_key(bill: BillRef) -> str:
    """The cursor's name for a bill: 'HF 10'."""
    return f"{bill.bill_type} {bill.number}"


def parse_bill_key(key: str) -> BillRef:
    kind, _, number = key.partition(" ")
    return BillRef(kind, int(number))


def is_bill(status: int, body: bytes) -> bool:
    """A 200 with the bill's XML. The API answers a bill that does not exist with HTTP 500 and
    an HTML page."""
    return status == 200 and body.lstrip()[:200].lower().startswith((b"<?xml", b"<bill"))


# --- one bill ----------------------------------------------------------------------------------


def _text(el: ET.Element | None, tag: str) -> str:
    raw = el.findtext(tag) if el is not None else None
    return " ".join((raw or "").split())


def _clean(text: str) -> str:
    return " ".join(text.split())


_DATE_IN = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b")


def _date_in(text: str) -> date | None:
    m = _DATE_IN.search(text)
    if m is None:
        return None
    year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    try:
        return date(year, int(m[1]), int(m[2]))
    except ValueError:
        return None


def _acted_on(raw: str, detail: str) -> date | None:
    """The action's date ('2025-02-06 00:00:00', a date with no time), else the first date in
    its detail ('06/12/25' after 'Presentment date'), as the bill page shows it."""
    raw = raw.strip()
    if raw:
        try:
            return datetime.strptime(raw[:10], "%Y-%m-%d").date()
        except ValueError as e:
            raise ShapeChanged(f"action date {raw!r}") from e
    return _date_in(detail)


# Classes by the Revisor's action text, in lower case. First match wins; each pattern is
# anchored at the start. The texts are those of the 2025-2026 records ('Introduction and first
# reading, referred to', 'Comm report: To pass as amended and re-refer to', 'Third reading
# Passed', 'Bill was passed', 'Senate adopted CC report and repassed bill', "Governor's action
# Approval"). Texts with no class ('Author added', 'Motion prevailed', 'Special Order') move no
# stage.
_REPORT = r"(comm(ittee)? report:?,?)"
_INTRO: tuple[ActionClass, ...] = ("introduction", "reading-1")
_REFER: tuple[ActionClass, ...] = ("referral-committee",)
_PASS_COMMITTEE: tuple[ActionClass, ...] = ("committee-passage-favorable",)
_CLASSES: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...]], ...] = tuple(
    (re.compile(p), c)
    for p, c in (
        (r"introduction and first reading.*refer", _INTRO + _REFER),
        (r"introduction and first reading", _INTRO),
        (r"(senate|house) file first reading,? referred to", ("reading-1", "referral-committee")),
        (r"(senate|house) file first reading", ("reading-1",)),
        (_REPORT + r".*(not to pass|indefinitely postpone)", ("committee-passage-unfavorable",)),
        (_REPORT + r" ?(to pass|to adopt).*re-?refer", _PASS_COMMITTEE + _REFER),
        (_REPORT + r" ?(to pass|to adopt)", _PASS_COMMITTEE),
        (_REPORT + r".*subst", (*_PASS_COMMITTEE, "substitution")),
        (r"referred to chief clerk", ()),
        (r"withdrawn and (re-?)?referred to", ("withdrawal", "referral-committee")),
        (r"second reading", ("reading-2",)),
        (r"third reading,? (passed|repassed)", ("reading-3", "passage")),
        (r"third reading.*(not passed|failed)", ("reading-3", "failure")),
        (r"third reading", ("reading-3",)),
        (r"bill was (re)?passed|bill repassed", ("passage",)),
        (r"bill was not passed|failed to pass", ("failure",)),
        (r"(house|senate) adopted .*repassed", ("passage",)),
        (r"(house|senate) concurred", ("concurrence", "passage")),
        (r"received from (house|senate)", ("receipt",)),
        (r"bills (not )?identical,? [hs]f substituted", ("substitution",)),
        (r"amendments? offered", ("amendment-introduction",)),
        (r"(special order: )?amended\b", ("amendment-passage",)),
        (r"presented to governor|presentment date", ("executive-receipt",)),
        (r"governor('s action)? ?(approval|approved|signed)", ("executive-signature",)),
        (r"governor('s action)? ?line.item veto", ("executive-veto-line-item",)),
        (r"governor('s action)? ?veto", ("executive-veto",)),
        (r"veto overridden", ("veto-override-passage",)),
        (r"(re-?)?referred to|.*\breferred to\b", ("referral-committee",)),
    )
)
_EXECUTIVE = {
    "executive-receipt",
    "executive-signature",
    "executive-veto",
    "executive-veto-line-item",
}


def classify(text: str) -> tuple[ActionClass, ...]:
    t = text.lower()
    for pattern, classes in _CLASSES:
        if pattern.match(t):
            return classes
    return ()


@dataclass(frozen=True)
class _Action:
    snap: ActionSnap
    group: int  # 0 for the origin chamber's list, 1 for the other's
    number: int


def _actions(root: ET.Element, origin: str) -> tuple[ActionSnap, ...]:
    found: list[_Action] = []
    actions = root.find("ACTIONS")
    if actions is None:
        raise ShapeChanged("no ACTIONS")
    for chamber_el in actions:
        chamber = CHAMBER.get(chamber_el.tag)
        if chamber is None:
            raise ShapeChanged(f"actions of {chamber_el.tag!r}")
        for el in chamber_el.findall("ACTION"):
            text = _text(el, "ACTION_TEXT")
            committee = _text(el, "COMMITTEE_NAME")
            detail = _text(el, "ACTION_DESCRIPTION")
            acted_on = _acted_on(el.findtext("ACTION_DATE") or "", detail)
            if acted_on is None or not text:
                continue
            classes = classify(text)
            executive = bool(set(classes) & _EXECUTIVE)
            number = _text(el, "ACTION_NUMBER")
            found.append(
                _Action(
                    ActionSnap(
                        acted_on=acted_on,
                        chamber_id=None if executive else chamber,
                        actor="executive" if executive else "chamber",
                        description=_clean(" ".join(p for p in (text, committee, detail) if p)),
                        classification=classes,
                        committee_ref=committee or None,
                    ),
                    0 if chamber == origin else 1,
                    int(number) if number.isdigit() else 0,
                )
            )
    # Day by day; on one day the origin chamber's list first, since a bill passes there before
    # the other chamber can act on it.
    found.sort(key=lambda a: (a.snap.acted_on, a.group, a.number))
    return tuple(a.snap for a in found)


def _version_label(engrossment: str) -> str:
    n = int(engrossment) if engrossment.isdigit() else 0
    if n == 0:
        return "Introduction"
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix} Engrossment"


def _versions(root: ET.Element) -> tuple[VersionSnap, ...]:
    out: list[VersionSnap] = []
    for el in root.findall("TEXT_VERSION_LIST/DOCUMENT"):
        name, url = _text(el, "DOCUMENT_NAME"), _text(el, "HTML_URI")
        if not name or not url:
            continue
        inserted = _text(el, "DATE_INSERT")
        kind = _text(el, "DOCUMENT_TYPE")
        out.append(
            VersionSnap(
                source_version_key=name,
                version_label=_version_label(_text(el, "DOCUMENT_ENGROSSMENT")),
                note=None if kind in ("", "official") else kind,
                version_date=datetime.strptime(inserted[:10], "%Y-%m-%d").date()
                if inserted
                else None,
                url=url,
                media_type="text/html",
            )
        )
    return tuple(out)


def _sponsors(root: ET.Element) -> tuple[SponsorSnap, ...]:
    """Each chamber's authors in order: its first is that chamber's chief author."""
    out: list[SponsorSnap] = []
    authors = root.find("AUTHORS")
    for chamber_el in authors if authors is not None else []:
        chamber = CHAMBER.get(chamber_el.tag)
        for i, el in enumerate(chamber_el.findall("AUTHOR")):
            name = _text(el, "MEMBER_NAME") or _text(el, "COMMITTEE_NAME")
            if not name:
                continue
            out.append(
                SponsorSnap(
                    name_raw=name,
                    kind="primary" if i == 0 else "cosponsor",
                    ordinal=len(out) + 1,
                    source_member_id=_text(el, "LEGISLATOR_KEY") or None,
                    chamber_id=chamber,
                )
            )
    return tuple(out)


def _ordinal_word(n: int) -> str:
    return _ORDINAL_WORDS[n - 1] if 1 <= n <= len(_ORDINAL_WORDS) else f"{n}th"


def _session_law(
    root: ET.Element, session: RevisorSession, actions: tuple[ActionSnap, ...]
) -> str | None:
    """'Laws 2025, chapter 12' or 'Laws 2025, First Special Session chapter 2', the year being
    the governor's approval (else the bill's last action)."""
    if _text(root, "LAW_TYPE").lower() != "chapter":
        return None
    number = _text(root, "LAW_NUMBER")
    if not number or number.lower() == "none":
        return None
    signed = [a.acted_on for a in actions if "executive-signature" in a.classification]
    year = (signed[-1] if signed else actions[-1].acted_on).year if actions else None
    if year is None:
        return None
    if session.kind:
        return f"Laws {year}, {_ordinal_word(session.kind)} Special Session chapter {number}"
    return f"Laws {year}, chapter {number}"


def parse_bill(body: bytes, session: RevisorSession) -> BillSnapshot:
    """One bill's XML as a snapshot. Raises ShapeChanged when the XML is not a bill of this
    session."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ShapeChanged(f"not XML: {e}") from e
    if root.tag != "BILL":
        raise ShapeChanged(f"root {root.tag!r}")
    bill_type = _text(root, "FILE_TYPE")
    number = _text(root, "FILE_NUMBER")
    if bill_type not in ORIGIN or not number.isdigit():
        raise ShapeChanged(f"bill {bill_type!r} {number!r}")
    kind = _text(root, "SESSION_TYPE")
    legislature = _text(root, "SESSION_NUMBER")
    if kind != str(session.kind) or legislature != str(session.legislature):
        raise ShapeChanged(f"session {legislature}/{kind} is not {session.identifier}")
    origin = ORIGIN[bill_type]
    actions = _actions(root, origin)
    intro = [a.acted_on for a in actions if "introduction" in a.classification]
    effective = [
        a.acted_on
        for a in actions
        if a.description.lower().startswith("effective date") and _date_in(a.description)
    ]
    identifier = f"{bill_type} {int(number)}"
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session.identifier}/{identifier}",
        jurisdiction_id=MN,
        session_identifier=session.identifier,
        bill_type=bill_type,
        base_number=int(number),
        identifier=identifier,
        origin_chamber_id=origin,
        title=_text(root, "DESCRIPTION") or identifier,
        classification=("bill",),
        introduced_on=intro[0] if intro else (actions[0].acted_on if actions else None),
        effective_on=effective[-1] if effective else None,
        session_law_cite=_session_law(root, session, actions),
        actions=actions,
        versions=_versions(root),
        sponsors=_sponsors(root),
    )


# --- journals ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class HouseJournal:
    session: str  # '2025-2026'
    url: str
    stem: str  # 'J0514075', 'J051826CAL'
    day: date


_HOUSE_ENTRY = re.compile(
    r">\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\w+ \d{1,2}, \d{4})\s*<"
    r"(?:(?!(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), ).){0,600}?"
    r"href=\s*\"?(https?://www\.house\.(?:mn\.gov|leg\.state\.mn\.us)/cco/journals/"
    r"(\d{4})-(\d{2})/(J\w+)\.htm)",
    re.S | re.I,
)


def parse_house_journals(page: bytes) -> list[HouseJournal]:
    """The House journal index: each day's HTML journal, oldest first. The folder names the
    biennium ('2025-26' -> session '2025-2026')."""
    text = page.decode("utf-8", "replace")
    found: dict[str, HouseJournal] = {}
    for m in _HOUSE_ENTRY.finditer(text):
        day = datetime.strptime(m[1], "%B %d, %Y").date()
        start = int(m[3])
        session = f"{start}-{start + 1}"
        url = m[2].replace("house.leg.state.mn.us", "house.mn.gov")
        found.setdefault(m[5], HouseJournal(session, url, m[5], day))
    return sorted(found.values(), key=lambda j: (j.day, j.stem))


_NAMED = re.compile(
    r"\b([HS])\.\s*F\.\s*(Nos?)\.\s*(\d{1,5}(?:(?:\s?,\s?|\s(?:and|to)\s|,\s?and\s)\d{1,5})*)"
)


def bills_named(text: str) -> set[BillRef]:
    """Every 'H. F. No. 3521', 'S.F. No. 4171' and 'H. F. Nos. 1, 2 and 3' in the text."""
    flat = " ".join(text.replace("​", " ").split())
    out: set[BillRef] = set()
    for m in _NAMED.finditer(flat):
        numbers = re.findall(r"\d{1,5}", m[3])
        if m[2] == "No":  # 'H.F. No. 4276 4074' is one bill and a companion's number
            numbers = numbers[:1]
        out.update(BillRef(f"{m[1]}F", int(n)) for n in numbers if int(n) > 0)
    return out


def house_journal_bills(page: bytes) -> set[BillRef]:
    """The bills a House journal names. The Secretary of State's table of filed acts lists
    numbers without 'H. F. No.' and is laid out with spaces, not cells, so it is not read: the
    governor's letters in each chamber's journal name the same bills."""
    text = page.decode("utf-8", "replace")
    return bills_named(html.unescape(re.sub(r"<[^>]+>", " ", text)))


def senate_journal_bills(pdf: bytes) -> set[BillRef]:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    return bills_named("\n".join(page.extract_text() or "" for page in reader.pages))
