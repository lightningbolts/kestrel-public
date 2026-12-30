"""Mississippi bill status XML and roll call PDFs (billstatus.ls.state.ms.us, K-124).

The Legislature's bill status system publishes static files per session (`2026`, `20261E`):

* `<session>/pdf/all_measures/allmsrs.xml`: every measure of the session with its last action
  ("03/17 Approved by Governor"), title, author, current document and a link to its history.
  `DATETIMELASTCHG` says when the file was last rebuilt, to the minute. It is the change list.
* `<session>/pdf/history/<type>/<type><nnnn>.xml`: one measure's full action list, its
  committees, authors and documents. A floor vote action carries `ACT_VOTE`, a link to its roll
  call PDF under `<session>/pdf/votes/<house|senate>/`.

The files are ISO-8859-1 and say so in their XML declaration. Dates are "MM/DD" with no year:
the year is the session's (an extraordinary session's identifier starts with its year too).
They are the Legislature's own Central dates (rule 7).

Actions keep the wording Open States stores for the same file (the "(H)" or "(S)" chamber mark
taken off and turned into the chamber), so the rule 8 action hash matches across the two sources
and an action never alerts twice (decision 0014). Positions say aye and nay (rule 9).
"""

from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin

import pypdf

from kestrel_ingest.congress.votes import direction
from kestrel_ingest.identity import MS
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ms-billstatus"
TZ = "America/Chicago"
HOST = "https://billstatus.ls.state.ms.us"
SESSIONS_URL = f"{HOST}/sessions.htm"
LOWER, UPPER = "ms-lower", "ms-upper"

# Measure type -> (Open Civic Data classification, one chamber's measure only). A simple
# resolution and a Senate nomination are final once their own chamber acts (pipeline.stage).
TYPES: dict[str, tuple[str, bool]] = {
    "HB": ("bill", False),
    "SB": ("bill", False),
    "HC": ("concurrent resolution", False),
    "SC": ("concurrent resolution", False),
    "HR": ("resolution", True),
    "SR": ("resolution", True),
    "JR": ("joint resolution", False),
    "SN": ("appointment", True),
}

_SESSION = re.compile(r"^(\d{4})(\d+E)?$", re.I)  # old specials link as "20041e"
_MEASURE = re.compile(r"^([A-Z]{2})\s*0*(\d+)$")
_ACTION = re.compile(r"^(\d{2})/(\d{2})\s+(.*)$", re.S)
_MARK = re.compile(r"^\(([HS])\)\s*")
_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class ShapeChanged(ValueError):
    """A file no longer has the shape this parser knows. The run stops on it instead of
    writing bad rows."""


def session_year(session: str) -> int:
    m = _SESSION.match(session)
    if m is None:
        raise ValueError(f"Mississippi session {session!r}")
    return int(m[1])


def listing_url(session: str) -> str:
    return f"{HOST}/{session}/pdf/all_measures/allmsrs.xml"


def history_url(session: str, bill_type: str, number: int) -> str:
    return f"{HOST}/{session}/pdf/history/{bill_type}/{bill_type}{number:04d}.xml"


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def _xml(body: bytes, root: str) -> ET.Element:
    """Parse one of the system's files. Some carry stray control bytes, which XML forbids."""
    try:
        el = ET.fromstring(_CONTROL.sub(b"", body))
    except ET.ParseError as e:
        raise ShapeChanged(f"not XML: {e}") from e
    if el.tag != root:
        raise ShapeChanged(f"root is <{el.tag}>, not <{root}>")
    return el


def _t(el: ET.Element, path: str) -> str:
    return _clean(el.findtext(path))


# --- the sessions page ------------------------------------------------------------------------

_SESSION_LINK = re.compile(r'<a\s+href="/(\d{4}(?:\d+E)?)/pdf/mainmenu\.htm"\s*>([^<]*)</a>', re.I)


def parse_sessions(body: bytes) -> dict[str, str]:
    """Every session the sessions page links to: identifier -> name ('2026 Regular
    Session')."""
    out: dict[str, str] = {}
    for ident, name in _SESSION_LINK.findall(body.decode("latin-1")):
        out.setdefault(ident, _clean(name))
    return out


# --- the change list ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Measure:
    bill_type: str
    number: int
    action: str  # the last action as listed: '03/17 Approved by Governor'
    history_url: str
    digest: str  # of every field the listing shows: a change in any of them is a change

    @property
    def key(self) -> str:
        return f"{self.bill_type}{self.number}"


@dataclass(frozen=True)
class Listing:
    session_name: str  # '2026 Regular Session'
    changed: str  # DATETIMELASTCHG: '06/22/2026 at 10:56'
    measures: tuple[Measure, ...]


def measure_id(text: str) -> tuple[str, int]:
    m = _MEASURE.match(_clean(text))
    if m is None or m[1] not in TYPES:
        raise ShapeChanged(f"measure {text!r}")
    return m[1], int(m[2])


def parse_listing(body: bytes, url: str) -> Listing:
    root = _xml(body, "LASTACTION")
    measures: list[Measure] = []
    for group in root.findall("MSRGROUP"):
        bill_type, number = measure_id(group.findtext("MEASURE") or "")
        link = _t(group, "ACTIONLINK")
        if not link:
            raise ShapeChanged(f"{bill_type} {number} has no history link")
        fields = "\x1f".join(_clean(child.text) for child in group)
        measures.append(
            Measure(
                bill_type,
                number,
                _t(group, "ACTION"),
                urljoin(url, link),
                hashlib.sha256(fields.encode()).hexdigest()[:16],
            )
        )
    if not measures and root.find("MSRGROUP") is None and not _t(root, "FORMATSESSION"):
        raise ShapeChanged("no session name and no measures")
    return Listing(_t(root, "FORMATSESSION"), _t(root, "DATETIMELASTCHG"), tuple(measures))


# --- action classes -------------------------------------------------------------------------------

# (description prefix in lower case, classes). The first match wins, so a longer phrase comes
# before a shorter one that starts it. Written from the action wording in the 2026 sessions'
# files (decision 0165); a description no rule names gets no class.
_RULES: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    ("referred to", ("referral-committee",)),
    ("recommitted to committee", ("referral-committee",)),
    ("title suff do pass", ("committee-passage", "committee-passage-favorable")),
    ("title suff do be adopted", ("committee-passage", "committee-passage-favorable")),
    ("title suff adopted comm sub", ("committee-passage", "committee-passage-favorable")),
    ("do pass", ("committee-passage", "committee-passage-favorable")),
    ("do be adopted", ("committee-passage", "committee-passage-favorable")),
    ("do advise and consent", ("committee-passage", "committee-passage-favorable")),
    ("dr - tsdp", ("committee-passage", "committee-passage-favorable")),
    ("dr - dp", ("committee-passage", "committee-passage-favorable")),
    ("died in committee", ("committee-failure",)),
    ("committee substitute adopted", ("substitution",)),
    ("amendment", ("amendment-introduction",)),
    ("amended", ("amendment-passage",)),
    ("passed", ("passage",)),
    ("adopted", ("passage",)),
    ("appointment confirmed", ("passage",)),
    ("failed", ("failure",)),
    ("appointment not confirmed", ("failure",)),
    ("concurred in amend", ("concurrence",)),
    ("conference report adopted", ("concurrence",)),
    ("reconsidered", ("reconsideration",)),
    ("transmitted to governor", ("executive-receipt",)),
    ("approved by governor", ("executive-signature",)),
    ("partially vetoed", ("executive-signature", "executive-veto-line-item")),
    ("vetoed", ("executive-veto",)),
    ("law w/out governor's signature", ("became-law",)),
    ("veto overridden", ("veto-override-passage",)),
    ("veto sustained", ("veto-override-failure",)),
)


def classify(description: str) -> tuple[ActionClass, ...]:
    text = description.lower()
    for prefix, classes in _RULES:
        if text.startswith(prefix):
            return classes
    return ()


# --- one measure's history ------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryAction:
    acted_on: date
    chamber_id: str | None
    description: str
    vote_url: str | None


@dataclass(frozen=True)
class History:
    session: str
    bill_type: str
    number: int
    chamber_id: str
    title: str
    long_title: str
    actions: tuple[HistoryAction, ...]
    sponsors: tuple[SponsorSnap, ...]
    versions: tuple[VersionSnap, ...]
    changed: str  # DATETIMELASTCHG: '06/05/26 at 09:27'

    @property
    def vote_urls(self) -> list[str]:
        """Each roll call PDF the history links to, once, in action order."""
        return list(dict.fromkeys(a.vote_url for a in self.actions if a.vote_url))


def _action(text: str, year: int, url: str, vote_link: str) -> HistoryAction:
    m = _ACTION.match(_clean(text))
    if m is None:
        raise ShapeChanged(f"action {text!r}")
    rest = m[3]
    mark = _MARK.match(rest)
    chamber = None
    if mark is not None:
        chamber = LOWER if mark[1] == "H" else UPPER
        rest = rest[mark.end() :]
    return HistoryAction(
        date(year, int(m[1]), int(m[2])),
        chamber,
        rest,
        urljoin(url, vote_link) if vote_link else None,
    )


# Document element -> version label. CURRENT repeats whichever of these is newest.
_DOCUMENTS = (
    ("INTRO", "As Introduced"),
    ("CMTESUB", "Committee Substitute"),
    ("PASSED", "As Passed"),
    ("ASG", "Approved by the Governor"),
    ("VETO", "Veto Message"),
    ("CURRENT", "Current Version"),
)


def _versions(root: ET.Element, url: str) -> tuple[VersionSnap, ...]:
    docs = root.find("DOCUMENTS")
    out: dict[str, VersionSnap] = {}
    if docs is None:
        return ()
    for tag, label in _DOCUMENTS:
        el = docs.find(tag)
        link = _t(el, f"{tag}_PDF") if el is not None else ""
        if not link or "documents/" not in link:
            continue
        pdf = urljoin(url, link)
        if pdf in out:
            continue
        key = pdf.rsplit("/", 1)[-1].removesuffix(".pdf")
        out[pdf] = VersionSnap(
            source_version_key=key, version_label=label, url=pdf, media_type="application/pdf"
        )
    return tuple(out.values())


def _sponsors(root: ET.Element, chamber_id: str) -> tuple[SponsorSnap, ...]:
    names: list[tuple[str, str]] = []
    for el in root.findall("AUTHORS/PRINCIPAL"):
        names.append((_clean(_t(el, "P_NAME").replace("*", "")), "primary"))
    for el in root.findall("AUTHORS/ADDITIONAL"):
        names.append((_clean(_t(el, "CO_NAME").replace("*", "")), "cosponsor"))
    return tuple(
        SponsorSnap(name_raw=name, kind=kind, ordinal=i, chamber_id=chamber_id)  # type: ignore[arg-type]
        for i, (name, kind) in enumerate((n for n in names if n[0]), start=1)
    )


def parse_history(body: bytes, url: str, session: str) -> History:
    root = _xml(body, "HISTORY")
    m = root.find("MEASURE")
    if m is None:
        raise ShapeChanged("history has no <MEASURE>")
    bill_type, number = measure_id(_t(m, "SHORT_MSRID"))
    # OWNER is the chamber the measure belongs to. MSR_HS is the type's first letter, which is
    # 'J' for a joint resolution (JR 201 of 2026 is a Senate measure).
    owner = _t(m, "OWNER") or _t(m, "MSR_HS")
    if owner not in ("H", "S"):
        raise ShapeChanged(f"{bill_type} {number}: chamber {owner!r}")
    chamber_id = LOWER if owner == "H" else UPPER
    year = session_year(session)
    actions = tuple(
        _action(el.findtext("ACT_DESC") or "", year, url, _t(el, "ACT_VOTE"))
        for el in root.findall("ACTION")
    )
    return History(
        session=session,
        bill_type=bill_type,
        number=number,
        chamber_id=chamber_id,
        title=_t(root, "SHORTTITLE"),
        long_title=_t(root, "LONGTITLE"),
        actions=actions,
        sponsors=_sponsors(root, chamber_id),
        versions=_versions(root, url),
        changed=_t(root, "DATETIMELASTCHG"),
    )


# --- roll call PDFs -------------------------------------------------------------------------------

# A roll call PDF's headings, and the position each gives (rule 9). "Absent or those not
# voting" is one list in the source, so it is one position.
_HEADINGS: tuple[tuple[str, CastPosition], ...] = (
    ("yeas", "aye"),
    ("nays", "nay"),
    ("absent or those not voting", "not_voting"),
    ("absent and those not voting", "not_voting"),
    ("not voting", "not_voting"),
    ("voting present", "present"),
    ("present", "present"),
)
_HEADING = re.compile(
    r"\b(" + "|".join(re.escape(h) for h, _ in _HEADINGS) + r")\s*-{2,}", re.IGNORECASE
)
# A list ends at its total. What follows the last one ("Necessary for Passage--66.",
# "Vacancies--2.") is not a list.
_TOTAL = re.compile(r"^(.*?)\.?\s*Total\s*-+\s*(\d+)", re.S)
_NONE = re.compile(r"^\W*None\b", re.IGNORECASE)


@dataclass(frozen=True)
class RollCall:
    chamber_id: str
    counts: dict[str, int]  # by position, as the PDF's totals print them
    casts: tuple[tuple[str, CastPosition], ...]
    sums_match: bool  # the names under each heading add up to its total


def pdf_text(body: bytes) -> str:
    reader = pypdf.PdfReader(io.BytesIO(body))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _join_lines(text: str) -> str:
    """One line of text: a line that ends in a hyphen joins the next with no space
    ('Butler-' and 'Washington' are 'Butler-Washington')."""
    out = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if out.endswith("-") and not out.endswith("--"):
            out += line
        else:
            out += (" " if out else "") + line
    return out


def parse_roll_call(body: bytes, url: str) -> RollCall:
    """The positions and names in a roll call PDF. The chamber comes from the PDF's folder."""
    if "/votes/house/" in url:
        chamber_id = LOWER
    elif "/votes/senate/" in url:
        chamber_id = UPPER
    else:
        raise ShapeChanged(f"roll call {url}: no chamber folder")
    text = _join_lines(pdf_text(body))
    text = re.split(r"\bDISCLAIMER\b", text, maxsplit=1)[0]
    heads = list(_HEADING.finditer(text))
    if not heads or heads[0][1].lower() != "yeas":
        raise ShapeChanged(f"roll call {url}: no Yeas list")
    positions = {h: p for h, p in _HEADINGS}
    counts: dict[str, int] = {}
    casts: list[tuple[str, CastPosition]] = []
    sums_match = True
    for i, head in enumerate(heads):
        position = positions[" ".join(head[1].lower().split())]
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body_text = text[head.end() : end].strip()
        if _NONE.match(body_text):
            counts.setdefault(position, 0)
            continue
        total = _TOTAL.match(body_text)
        if total is None:
            sums_match = False
            continue
        names = [_clean(n) for n in total[1].split(",") if _clean(n)]
        counts[position] = counts.get(position, 0) + int(total[2])
        if len(names) != int(total[2]):
            sums_match = False
        casts.extend((name, position) for name in names)
    return RollCall(chamber_id, counts, tuple(casts), sums_match)


def _motion_kind(motion: str) -> str:
    m = motion.lower()
    if m.startswith("veto"):
        return "override"
    if m.startswith(("concurred", "decline", "conference report", "motion to concur")):
        return "concurrence"
    if m.startswith(("reconsider", "motion to reconsider", "motion to recnsdr")):
        return "reconsider"
    if m.startswith(("committee substitute", "amend")):
        return "amendment"
    if m.startswith(("passed", "adopted", "failed", "appointment")):
        return "passage"
    if m.startswith(("tabled", "motion to", "failed to suspend", "recommitted")):
        return "procedural"
    return "other"


def _result(motion: str) -> str | None:
    m = motion.lower()
    if any(w in m for w in ("failed", "lost", "sustained", "not confirmed")):
        return "fail"
    if any(w in m for w in ("passed", "adopted", "confirmed", "overridden", "concurred")):
        return "pass"
    return None


def vote_snap(action: HistoryAction, roll: RollCall, session: str, key: str) -> VoteSnap:
    """One roll call. When its names do not add up to its totals, the casts are left out and
    the vote is marked as failing the count check, so its alerts wait for review."""
    assert action.vote_url is not None
    if action.chamber_id is not None and action.chamber_id != roll.chamber_id:
        raise ShapeChanged(f"roll call {action.vote_url} is not a vote of the action's chamber")
    kind = _motion_kind(action.description)
    stem = action.vote_url.rsplit("/", 1)[-1].removesuffix(".pdf")
    house = "house" if roll.chamber_id == LOWER else "senate"
    return VoteSnap(
        source_key=f"{SOURCE}:{session}:{house}:{stem}:{key}",
        day_seq=int(stem),
        chamber_id=roll.chamber_id,
        voted_on=action.acted_on,
        motion=action.description[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, action.description),  # type: ignore[arg-type]
        threshold="other",
        record_kind="roll_call",
        result=_result(action.description),  # type: ignore[arg-type]
        reported_counts=dict(roll.counts),
        casts=tuple(CastSnap(name_raw=n, position=p) for n, p in roll.casts)
        if roll.sums_match
        else (),
        count_failed=not roll.sums_match,
    )


def snapshot(history: History, rolls: Mapping[str, RollCall]) -> BillSnapshot:
    """The measure as one BillSnapshot. `rolls` maps a roll call PDF URL to its parsed roll
    call; a vote whose PDF is missing from it is left out (the runner fetches every one)."""
    classification, simple = TYPES[history.bill_type]
    key = f"{history.bill_type}{history.number}"
    actions = tuple(
        ActionSnap(
            acted_on=a.acted_on,
            chamber_id=a.chamber_id,
            actor="chamber" if a.chamber_id else "executive",
            description=a.description,
            classification=classify(a.description),
        )
        for a in history.actions
    )
    votes = []
    seen: set[str] = set()
    for a in history.actions:
        if a.vote_url is None or a.vote_url in seen or a.vote_url not in rolls:
            continue
        seen.add(a.vote_url)
        votes.append(vote_snap(a, rolls[a.vote_url], history.session, key))
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{history.session}/{key}",
        jurisdiction_id=MS,
        session_identifier=history.session,
        bill_type=history.bill_type,
        base_number=history.number,
        identifier=f"{history.bill_type} {history.number}",
        origin_chamber_id=history.chamber_id,
        title=history.title or f"{history.bill_type} {history.number}",
        description=history.long_title or None,
        classification=(classification,),
        introduced_on=min((a.acted_on for a in actions), default=None),
        actions=actions,
        versions=history.versions,
        sponsors=history.sponsors,
        votes=tuple(votes),
        simple_resolution=simple,
    )


def bill_snapshots(
    histories: Iterable[tuple[bytes, str]], session: str, rolls: Mapping[str, RollCall]
) -> list[BillSnapshot]:
    return [snapshot(parse_history(body, url, session), rolls) for body, url in histories]
