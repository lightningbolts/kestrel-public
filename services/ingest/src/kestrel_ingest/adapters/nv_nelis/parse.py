"""Parse NELIS payloads (K-135) into BillSnapshots."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nv_nelis.endpoints import session_identifier, session_year
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "nv-nelis"
NV = jurisdiction_id(BY_ABBR["nv"])
TZ = "America/Los_Angeles"


class ShapeChanged(ValueError):
    """A payload no longer has the shape this parser was written for. The run stops on it
    instead of writing bad rows (decision 0149, section 1, rule 9)."""


@dataclass(frozen=True)
class TreeBill:
    key: int  # NELIS's bill key: /Bill/<key>/Overview
    bill_type: str  # 'AB', 'SJR', 'IP'
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"


_TREE_TEXT = re.compile(r"^([A-Z]{2,3})(\d+)$")


def parse_tree(body: bytes) -> list[TreeBill]:
    """The bills under one bill tree node: [{"Id": 11742, "text": "AB1", ...}, ...]."""
    try:
        rows = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"bill tree is not JSON: {e}") from e
    if not isinstance(rows, list):
        raise ShapeChanged("bill tree is not a list")
    out: list[TreeBill] = []
    for row in rows:
        if not isinstance(row, dict) or "Id" not in row or "text" not in row:
            raise ShapeChanged(f"bill tree row without Id and text: {row!r}"[:200])
        m = _TREE_TEXT.match(str(row["text"]).strip())
        if not m:
            raise ShapeChanged(f"bill tree row with an unknown bill name: {row['text']!r}")
        out.append(TreeBill(int(row["Id"]), m[1], int(m[2])))
    return out


# --- shared text helpers --------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<script\b.*?</script>", re.S | re.I)


def text_of(fragment: str) -> str:
    """Visible text: tags dropped, entities decoded, white space collapsed."""
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).split())


def _region(body: str, name: str) -> str:
    """The markup between `<!-- #region <name>` and the next `#endregion`."""
    m = re.search(
        r"<!--\s*#region " + re.escape(name) + r".*?-->(.*?)<!--\s*#endregion", body, re.S
    )
    return m[1] if m else ""


def _day(raw: str) -> date:
    """'Apr 15, 2025', 'Tuesday, April 15, 2025', 'Sep 27, 2024'."""
    text = " ".join(raw.replace(",", " ").split())
    words = text.split()
    if words and words[0].rstrip(".").lower() in _WEEKDAYS:
        words = words[1:]
    for fmt in ("%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(" ".join(words), fmt).date()
        except ValueError:
            continue
    raise ShapeChanged(f"not a NELIS date: {raw!r}")


_WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}


# --- chambers and bill kinds ----------------------------------------------------------------------

LOWER, UPPER = "nv-lower", "nv-upper"
_CHAMBER_WORD = {"assembly": LOWER, "senate": UPPER}

# Bill type -> (classification, simple resolution). Open States uses the same types for Nevada.
BILL_KINDS: dict[str, tuple[str, bool]] = {
    "AB": ("bill", False),
    "SB": ("bill", False),
    "AJR": ("joint resolution", False),
    "SJR": ("joint resolution", False),
    "ACR": ("concurrent resolution", False),
    "SCR": ("concurrent resolution", False),
    "AR": ("resolution", True),
    "SR": ("resolution", True),
    "IP": ("bill", False),  # an initiative petition, which the Legislature takes up like a bill
}


def origin_chamber(bill_type: str) -> str:
    """Every Nevada measure starts in the house its letter names; initiative petitions are
    listed under the Assembly."""
    return UPPER if bill_type.startswith("S") else LOWER


# --- the Overview tab -----------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryRow:
    on: date
    text: str


@dataclass(frozen=True)
class Overview:
    summary: str
    title: str | None
    introduced_on: date | None
    sponsors: tuple[SponsorSnap, ...]
    hearings: tuple[HearingSnap, ...]
    history: tuple[HistoryRow, ...]
    effective_on: date | None


_ROW_FIELD = r'<div class="col-md-2 font-weight-bold">{}</div>\s*<div class="col[^"]*">(.*?)</div>'
_HISTORY_ROW = re.compile(
    r'<tr class="row[^"]*">\s*<td[^>]*data-th="Date">(.*?)</td>\s*'
    r'<td[^>]*data-th="Action">(.*?)</td>',
    re.S,
)
_SPONSOR_LINK = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.S)
_MEMBER_PATH = re.compile(r"/App/Legislator/A/(Assembly|Senate)/[^/]+/(\d+)")
_TITLES = re.compile(r"^(?:Senator|Assemblymember|Assemblyman|Assemblywoman)\s+")
_BDR = re.compile(r"\s*\(BDR\s+[^)]*\)\s*$")
_EFFECTIVE = re.compile(r"\bEffective\s+([A-Z][a-z]+ \d{1,2}, \d{4})")


def _field(body: str, label: str) -> str | None:
    m = re.search(_ROW_FIELD.format(re.escape(label)), body, re.S)
    return text_of(m[1]) if m else None


def _sponsors(body: str) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    for region, kind in (("Primary Sponsors", "primary"), ("Co-Sponsors", "cosponsor")):
        block = _region(body, region)
        # The collapse toggle is a link too; sponsor links are the ones inside the list.
        items = (
            block.split('<ul class="list-unstyled">', 1)[-1] if "list-unstyled" in block else block
        )
        for href, inner in _SPONSOR_LINK.findall(items):
            if href.startswith("#"):
                continue
            name = text_of(inner)
            m = _MEMBER_PATH.search(href)
            if m:
                chamber: str | None = _CHAMBER_WORD[m[1].lower()]
                name = _TITLES.sub("", name)
            else:  # a committee: 'Assembly Committee on Government Affairs'
                chamber = _CHAMBER_WORD.get(name.split(" ", 1)[0].lower())
            out.append(
                SponsorSnap(
                    name_raw=name,
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out) + 1,
                    chamber_id=chamber,
                )
            )
    return tuple(out)


_HEARING_ROW = re.compile(r"<tr>\s*(<td.*?)</tr>", re.S)
_CELL = re.compile(r'<td[^>]*data-th="([^"]+)"[^>]*>(.*?)</td>', re.S)
_MEETING = re.compile(r"/Meeting/(\d+)")
_COMMITTEE = re.compile(r"/Committee/(\d+)/")
_HREF = re.compile(r"href=['\"]([^'\"]+)['\"]")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})\s*([AP]M)$", re.I)


def _hearings(body: str, slug: str) -> tuple[HearingSnap, ...]:
    out: list[HearingSnap] = []
    for region, status in (("Upcoming Hearings", "scheduled"), ("Past Hearings", "held")):
        for row in _HEARING_ROW.findall(_region(body, region)):
            cells = {k: v for k, v in _CELL.findall(row)}
            if "Date" not in cells or "Committee" not in cells:
                continue
            meeting = _MEETING.search(cells["Date"])
            clock = _CLOCK.match(text_of(cells.get("Time", "")))
            if meeting is None or clock is None:
                # "See Agenda": the meeting starts on a call of the chair, so there is no time
                # to store, and HearingSnap needs one. The history still carries the outcome.
                continue
            hour = int(clock[1]) % 12 + (12 if clock[3].upper() == "PM" else 0)
            day = _day(text_of(cells["Date"]))
            committee_cell = cells["Committee"]
            work_session = "Work Session" in committee_cell
            name = text_of(_TAG.sub(" ", committee_cell.split("<span", 1)[0]))
            committee_key = _COMMITTEE.search(committee_cell)
            agenda = _HREF.search(cells.get("Agenda", ""))
            outcome = text_of(cells.get("Recommendation", "")) or None
            out.append(
                HearingSnap(
                    source_key=f"{SOURCE}:{slug}:meeting:{meeting[1]}",
                    chamber_id=_CHAMBER_WORD.get(name.split(" ", 1)[0].lower()),
                    committee_source_key=(
                        f"{SOURCE}/committee/{committee_key[1]}" if committee_key else None
                    ),
                    committee_name=name,
                    kind="work_session" if work_session else "committee",
                    starts_at=datetime(
                        day.year, day.month, day.day, hour, int(clock[2]), tzinfo=ZoneInfo(TZ)
                    ),
                    status=status,  # type: ignore[arg-type]
                    agenda_url=agenda[1] if agenda else None,
                    items=(
                        HearingItemSnap(
                            item_kind="executive_action" if work_session else "public_hearing",
                            description=outcome,
                        ),
                    ),
                )
            )
    return tuple(out)


def parse_overview(body: bytes, slug: str) -> Overview:
    page = _SCRIPT.sub("", body.decode("utf-8"))
    summary = _field(page, "Summary")
    if summary is None or "#region Bill History" not in page:
        raise ShapeChanged("overview tab without a summary or a bill history")
    introduced = _field(page, "Introduction Date")
    title_m = re.search(r'<div id="title" class="collapse">(.*?)</div>', page, re.S)
    history_block = _region(page, "Bill History")
    history = tuple(
        HistoryRow(_day(text_of(d)), text_of(a)) for d, a in _HISTORY_ROW.findall(history_block)
    )
    effective = _EFFECTIVE.search(text_of(history_block.split("</table>")[-1]))
    return Overview(
        summary=_BDR.sub("", summary),
        title=text_of(title_m[1]) if title_m else None,
        introduced_on=_day(introduced) if introduced else None,
        sponsors=_sponsors(page),
        hearings=_hearings(page, slug),
        history=history,
        effective_on=_day(effective[1]) if effective else None,
    )


# --- history rows into actions --------------------------------------------------------------------

# A history row holds a day's actions as sentences: "From committee: Do pass. Placed on General
# File. Read third time. Passed. Title approved. (Yeas: 42, Nays: None.) To Senate. In Senate."
# Each sentence is one action, so a row that grows during the day only adds actions (an action's
# hash covers its whole description, rule 8). A parenthetical belongs to the sentence before it.
_SENTENCE_END = re.compile(r"(?<=[.)])\s+(?=[A-Z(])|(?<=[a-z0-9]\.)(?=[A-Z])")
_ABBREVIATIONS = ("No.", "Nos.", "Amend.", "Sec.", "Secs.")


def sentences(row: str) -> list[str]:
    out: list[str] = []
    for piece in _SENTENCE_END.split(row.strip()):
        piece = piece.strip()
        if not piece:
            continue
        if out and (piece.startswith("(") or out[-1].endswith(_ABBREVIATIONS)):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return out


_REFERRAL = re.compile(r"\b(?:re-?)?referred to (?:the )?committee on ([^.]+)", re.I)
_MOVE = re.compile(r"^In (Assembly|Senate)\.$")
_CHAPTER = re.compile(r"^Chapter (\d+)\.$")


@dataclass(frozen=True)
class Kind:
    classes: tuple[ActionClass, ...]
    actor: str = "chamber"  # 'chamber' or 'executive'


def classify(sentence: str, in_origin: bool) -> Kind:
    """One sentence's OCD classes (spec section 5). Unknown wording gets none, which the stage
    machine ignores."""
    s = sentence.lower()
    if s.startswith("approved by the governor"):
        return Kind(("executive-signature",), "executive")
    if s.startswith("vetoed by the governor"):
        return Kind(("executive-veto",), "executive")
    if _CHAPTER.match(sentence):
        return Kind(("became-law",), "executive")
    if "notwithstanding the veto" in s or "veto overridden" in s:
        return Kind(("veto-override-passage",))
    if s.startswith("enrolled and delivered to governor"):
        return Kind(("executive-receipt",))
    if "no further action" in s:  # a Joint Standing Rule deadline, or sine die
        return Kind(("failure",))
    if s.startswith("action of passage reconsidered"):
        return Kind(("reconsideration",))
    classes: list[ActionClass] = []
    if s.startswith("prefiled"):
        classes.append("filing")
    if s.startswith("read first time") or s.startswith("resolution read"):
        classes.append("reading-1")
        if in_origin:
            classes.append("introduction")
    if _REFERRAL.search(sentence) or s.startswith("to committee"):
        classes.append("referral-committee")
    if s.startswith("from committee:"):
        if "do not pass" in s or "not be adopted" in s:
            classes.append("committee-passage-unfavorable")
        elif "do pass" in s or "be adopted" in s:
            classes.append("committee-passage-favorable")
        else:
            classes.append("committee-passage")
    if s.startswith("read second time"):
        classes.append("reading-2")
    if s.startswith("read third time"):
        classes.append("reading-3")
    if (
        s.startswith("passed")
        or s.startswith("resolution read and adopted")
        or s.startswith("adopted")
    ):
        classes.append("passage")
    if s.startswith("lost") or s.startswith("failed"):
        classes.append("failure")
    if s.startswith("amended"):
        classes.append("amendment-passage")
    if "concurred in" in s and "not concurred" not in s:
        classes.append("concurrence")
    if s.startswith("withdrawn"):
        classes.append("withdrawal")
    if _MOVE.match(sentence):
        classes.append("receipt")
    return Kind(tuple(dict.fromkeys(classes)))


def actions_of(history: tuple[HistoryRow, ...], origin: str) -> tuple[ActionSnap, ...]:
    """Each sentence of each row, with the house it happened in. NELIS names no actor, so the
    house is tracked through the history: "In Senate." moves the bill there."""
    chamber = origin
    out: list[ActionSnap] = []
    for row in history:
        for sentence in sentences(row.text):
            move = _MOVE.match(sentence)
            if move:
                chamber = _CHAMBER_WORD[move[1].lower()]
            kind = classify(sentence, chamber == origin)
            ref = _REFERRAL.search(sentence)
            executive = kind.actor == "executive"
            out.append(
                ActionSnap(
                    acted_on=row.on,
                    chamber_id=None if executive else chamber,
                    actor="executive" if executive else "chamber",
                    description=sentence,
                    classification=kind.classes,
                    committee_ref=ref[1].strip() if ref else None,
                )
            )
    return tuple(out)


# --- the Text tab ---------------------------------------------------------------------------------

_VERSION_LINK = re.compile(
    r'<a href="(https?://[^"]*/Session/[^"]*/Bills/[A-Z]+/([A-Z]+\d+(?:_[A-Z0-9]+)?)\.pdf)"'
    r"[^>]*>(.*?)</a>",
    re.S,
)


def parse_text(body: bytes) -> tuple[VersionSnap, ...]:
    """Each version's PDF: 'As Introduced' (AB1.pdf), 'Reprint 1' (AB1_R1.pdf), 'As Enrolled'
    (AB1_EN.pdf). Amendment PDFs sit under /Bills/Amendments/ and are not versions."""
    out: dict[str, VersionSnap] = {}
    for url, stem, label in _VERSION_LINK.findall(body.decode("utf-8")):
        out.setdefault(
            stem,
            VersionSnap(
                source_version_key=stem,
                version_label=text_of(label),
                url=url,
                media_type="application/pdf",
            ),
        )
    return tuple(out.values())


# --- the Votes tab --------------------------------------------------------------------------------

_TYPE_NAME = re.compile(r'voteTypeId=(\d+)">([^<]+)</a>')
_VOTE_BLOCK = re.compile(
    r'<h2 class="h4">([^<]*)</h2>\s*<div id="billVoteTitleForVoteKey (\d+)"'
    r'(.*?)(?=<h2 class="h4">|\Z)',
    re.S,
)
_SPANS = re.compile(r"<span>(.*?)</span>", re.S)
_COUNT = re.compile(r">(All|Yea|Nay|Excused|Not Voting|Absent): (\d+)</a>")
_CAST = re.compile(r'<div class="vote-([a-z]+) vote[^"]*">(.*?)</div>', re.S)
_CAST_POSITION: dict[str, CastPosition] = {
    "yea": "aye",
    "nay": "nay",
    "excused": "excused",
    "notvoting": "not_voting",
    "absent": "absent",
}
_COUNT_LABEL = {
    "Yea": "yea",
    "Nay": "nay",
    "Excused": "excused",
    "Not Voting": "not voting",
    "Absent": "absent",
}


def recorded_votes(panel: bytes) -> set[str]:
    """The vote keys of the roll calls on a vote panel that someone voted on. A "No Vote
    Recorded" placeholder (every count but Absent zero) is left out: `parse_bill` stores
    nothing for it, so its member list need not be read (K-290)."""
    out: set[str] = set()
    for _heading, vote_key, block in _VOTE_BLOCK.findall(panel.decode("utf-8", "replace")):
        counts = {_COUNT_LABEL.get(label): int(n) for label, n in _COUNT.findall(block)}
        if any(counts.get(k) for k in ("yea", "nay", "excused", "not voting")):
            out.add(vote_key)
    return out


def vote_type_names(body: bytes) -> dict[str, str]:
    return {k: html.unescape(v).strip() for k, v in _TYPE_NAME.findall(body.decode("utf-8"))}


def _motion_kind(name: str) -> str:
    n = name.lower()
    if "override" in n or "veto" in n:
        return "override"
    if "concur" in n:
        return "concurrence"
    if "amendment" in n:
        return "amendment"
    if "reconsider" in n:
        return "reconsider"
    if "passage" in n:
        return "passage"
    return "other"


def _threshold(text: str) -> str:
    t = text.lower()
    if "two-thirds" in t or "two thirds" in t:
        return "two_thirds_elected"
    if "constitutional majority" in t:
        return "majority_elected"
    return "other"


def _casts(body: bytes) -> list[CastSnap]:
    out: list[CastSnap] = []
    for css, inner in _CAST.findall(body.decode("utf-8")):
        position = _CAST_POSITION.get(css)
        if position is None:
            raise ShapeChanged(f"member list with an unknown position: vote-{css}")
        name = re.sub(r"\s*\([^)]*\)\s*$", "", text_of(inner))
        out.append(CastSnap(name_raw=name, position=position))
    return out


def parse_votes(
    type_name: str, panel: bytes, members: dict[str, bytes], slug: str
) -> list[VoteSnap]:
    """One kind of vote's roll calls. A member list that does not add up to its counts leaves
    the roll call with counts only (count_failed), so it waits for review (section 15)."""
    out: list[VoteSnap] = []
    for heading, vote_key, block in _VOTE_BLOCK.findall(panel.decode("utf-8")):
        head = text_of(heading)  # 'Assembly (1st Reprint)'
        house, _, version = head.partition(" ")
        chamber = _CHAMBER_WORD.get(house.lower())
        spans = [text_of(s) for s in _SPANS.findall(block)]
        if chamber is None or len(spans) < 3:
            raise ShapeChanged(f"roll call {vote_key} without a house, result, or date")
        result_text, day_text = spans[1], spans[2]
        counts = {
            _COUNT_LABEL[label]: int(n) for label, n in _COUNT.findall(block) if label != "All"
        }
        if not any(counts.get(k) for k in ("yea", "nay", "excused", "not voting")):
            # "No Vote Recorded": NELIS lists a placeholder with every member absent for a
            # bill that never reached the floor (SB 2 of 2025). Nobody voted; store nothing.
            continue
        casts: list[CastSnap] = _casts(members[vote_key]) if vote_key in members else []
        motion = f"{type_name} {version.strip()}".strip()
        vote = VoteSnap(
            source_key=f"{SOURCE}:{slug}:{vote_key}",
            chamber_id=chamber,
            voted_on=_day(day_text),
            motion=motion,
            motion_kind=_motion_kind(type_name),  # type: ignore[arg-type]
            threshold=_threshold(result_text),  # type: ignore[arg-type]
            result="pass" if result_text.lower().startswith("yes") else "fail",
            reported_counts=counts,
            casts=tuple(casts),
        )
        if casts and _counts_off(vote):
            vote = vote.model_copy(update={"casts": (), "count_failed": True})
        out.append(vote)
    return out


def _counts_off(vote: VoteSnap) -> bool:
    by: dict[str, int] = {}
    for c in vote.casts:
        by[c.position] = by.get(c.position, 0) + 1
    want = {
        "aye": vote.reported_counts.get("yea", 0),
        "nay": vote.reported_counts.get("nay", 0),
        "excused": vote.reported_counts.get("excused", 0),
        "not_voting": vote.reported_counts.get("not voting", 0),
        "absent": vote.reported_counts.get("absent", 0),
    }
    return any(by.get(k, 0) != n for k, n in want.items())


# --- one bill -------------------------------------------------------------------------------------


_CHAPTER_IN = re.compile(r"\bChapter (\d+)\.")


def parse_bill(
    parts: dict[str, bytes], bill: TreeBill, slug: str, *, session_ended: bool
) -> BillSnapshot:
    """One bill from its parts (fetch.py names them)."""
    overview = parse_overview(parts["overview"], slug)
    origin = origin_chamber(bill.bill_type)
    kind, simple = BILL_KINDS.get(bill.bill_type, ("bill", False))
    actions = actions_of(overview.history, origin)
    votes: list[VoteSnap] = []
    if "votes" in parts:
        names = vote_type_names(parts["votes"])
        members = {
            name.removeprefix("members-"): body
            for name, body in parts.items()
            if name.startswith("members-")
        }
        for type_id, type_name in names.items():
            panel = parts.get(f"votes-{type_id}")
            if panel is None:
                raise ShapeChanged(f"{bill.identifier}: vote type {type_id} was not fetched")
            votes.extend(parse_votes(type_name, panel, members, slug))
    chapter = next(
        (
            m[1]
            for a in actions
            if a.actor == "executive"
            for m in [_CHAPTER_IN.search(a.description + ".")]
            if m
        ),
        None,
    )
    year = session_year(slug)
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{slug}/{bill.identifier}",
        jurisdiction_id=NV,
        session_identifier=session_identifier(slug),
        bill_type=bill.bill_type,
        base_number=bill.base_number,
        identifier=bill.identifier,
        origin_chamber_id=origin,
        title=overview.summary,
        description=overview.title,
        classification=(kind,),
        introduced_on=overview.introduced_on,
        effective_on=overview.effective_on,
        session_law_cite=f"Statutes of Nevada {year}, Chapter {chapter}" if chapter else None,
        actions=actions,
        versions=parse_text(parts["text"]) if "text" in parts else (),
        sponsors=overview.sponsors,
        votes=tuple(votes),
        hearings=overview.hearings,
        simple_resolution=simple,
        session_ended=session_ended,
    )
