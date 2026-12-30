"""Utah Legislature payloads to bill snapshots (K-132, decision 0167).

Three payloads, all from the Legislature's own servers:

* The per-bill JSON, `le.utah.gov/data/<session>/<bill>.json` (`HB0001.json`). It is keyless and
  is what the bill page itself loads (`/js/rexBill.js`). It carries every action with a
  millisecond local time, the roll call counts of each recorded vote ("71-0-4", ayes, nays and
  absent or not voting), the agenda of every committee meeting the bill was on, the versions,
  the sponsors and the subjects. Member positions are only on `/DynaBill/svotes.jsp`, which
  robots.txt disallows, so the votes here carry counts and no casts.
* The committee minutes, `le.utah.gov/interim/<year>/html/<n>.htm`, which the bill JSON links
  from each meeting on its agenda list (`minutesURL`). They print every motion with its tally
  and the members in each column (Yeas, Nays, Abs), so a committee roll call gets its casts from
  the motion on the bill with the same tally (K-357, decision 0428). robots.txt allows
  `/interim/`.
* The numbered bill list, `le.utah.gov/billlist.jsp?session=<session>`: every numbered bill, with
  the time of its current version. A new bill or a new substitute shows up here.
* The glen `billlist`, `glen.le.utah.gov/bills/<session>/billlist/<token>`, with a free
  developer token the Legislature issues (decision 0045): "the update time for each bill". Its
  shape is not documented and no payload has been seen (no token yet), so `parse_glen_billlist`
  accepts only the plain shapes and stops with `ShapeChanged` on anything else (decision 0149,
  section 1, point 9).

Open States reads the same per-bill JSON (its `ut` scraper), so the actions are written the way it
writes them: the description as given, with the owner in brackets when the description names a
committee or the rules ("Senate/ to standing committee [Senate Transportation ... Committee]"),
on the chamber of the action's class (H the House, S the Senate, G the governor, anything else
no chamber), on the local date. Each action then has the same rule 8 hash from both sources, so
the precedence rules keep one copy (decision 0014).
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.pipeline.normalize import clean
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ut-legislature"
UT = jurisdiction_id(BY_ABBR["ut"])
TZ = "America/Denver"
MOUNTAIN = ZoneInfo(TZ)
HOST = "https://le.utah.gov"
GLEN = "https://glen.le.utah.gov"
LOWER, UPPER = "ut-lower", "ut-upper"
CHAMBER = {"H": LOWER, "S": UPPER}
SEATS = {LOWER: 75, UPPER: 29}  # Utah Const. art. VI, sec. 2 and 3, as set by Utah Code 36-1-101

# Measure types: H.B., S.B., H.J.R., S.J.R., H.C.R., S.C.R., H.R., S.R.
BILL_TYPES = ("HB", "SB", "HJR", "SJR", "HCR", "SCR", "HR", "SR")
SIMPLE_RESOLUTIONS = {"HR", "SR"}
_BILL = re.compile(r"^(?P<type>[A-Z]+?)(?P<num>\d+)$")
_SESSION = re.compile(r"^(?P<year>\d{4})(?P<kind>GS|S\d)$")

# The official session dates, by core.sessions identifier, from the session boxes on
# https://le.utah.gov/ (checked 2026-11-26). Open States' scraper has the 2027 dates one day
# late (January 20 to March 6, "TODO: correct dates when published"), and whichever source
# writes the session first keeps its dates (decision 0167).
GENERAL_SESSIONS: dict[str, tuple[date, date]] = {
    "2026": (date(2026, 1, 20), date(2026, 3, 6)),
    "2027": (date(2027, 1, 19), date(2027, 3, 5)),
}


class ShapeChanged(ValueError):
    """A payload is not the shape this parser knows: stop instead of writing bad rows."""


def bill_url(session: str, number: str) -> str:
    return f"{HOST}/data/{session}/{number}.json"


def listing_url(session: str) -> str:
    return f"{HOST}/billlist.jsp?session={session}"


def glen_billlist_url(session: str, token: str) -> str:
    return f"{GLEN}/bills/{session}/billlist/{token}"


def session_identifier(session: str) -> str:
    """The core.sessions identifier Open States uses: '2026GS' is '2026', '2025S1' stays."""
    m = _SESSION.match(session)
    if not m:
        raise ValueError(f"not a Utah session id: {session!r}")
    return m["year"] if m["kind"] == "GS" else session


def general_session(today: date) -> str:
    """The general session whose bills are being numbered or moved on `today`. Bills for the
    next general session are numbered from December (S.B. 37 of 2026 was numbered on
    December 19, 2025), so December follows the next year's session."""
    return f"{today.year + 1 if today.month == 12 else today.year}GS"


def split_number(number: str) -> tuple[str, int]:
    """'HB0001' -> ('HB', 1); 'HJR001' -> ('HJR', 1). The code is six characters long."""
    m = _BILL.match(number)
    if not m or m["type"] not in BILL_TYPES or len(number) != 6:
        raise ShapeChanged(f"not a Utah bill number: {number!r}")
    return m["type"], int(m["num"])


def bill_code(bill_type: str, number: int) -> str:
    """('HB', 1) -> 'HB0001'; ('HJR', 1) -> 'HJR001'."""
    return f"{bill_type}{number:0{6 - len(bill_type)}d}"


def local_time(text: str) -> datetime:
    """'2026-01-28 11:31:08.713' (Mountain time, as the source writes it) or '1/31/2026'."""
    text = text.strip()
    if "/" in text:
        return datetime.strptime(text, "%m/%d/%Y").replace(tzinfo=MOUNTAIN)
    return datetime.fromisoformat(text).replace(tzinfo=MOUNTAIN)


# --- actions --------------------------------------------------------------------------------------

_COMMITTEE_WORDS = re.compile(r"(committee|comm|to rules)", re.IGNORECASE)
_PREFIX = re.compile(r"^(House|Senate|LFA)/ ")


def action_description(raw: dict[str, Any]) -> str:
    """The description as Open States writes it, so both sources hash one action alike."""
    text = str(raw["description"])
    if _COMMITTEE_WORDS.search(text):
        text = f"{text} [{raw['owner']}]"
    return clean(html.unescape(text))


def action_chamber(raw: dict[str, Any]) -> str | None:
    return CHAMBER.get(str(raw["actionClass"]))


def classify(raw: dict[str, Any]) -> tuple[ActionClass, ...]:
    """Open Civic Data classes from the description (the action codes are not documented)."""
    text = _PREFIX.sub("", str(raw["description"])).strip().lower()
    out: list[ActionClass] = []
    committee = str(raw["actionClass"]) == "A" or " comm - " in f" {text}"
    if committee:
        if "not recommended" in text or "fail" in text:
            out.append("committee-failure")
        elif "recommendation" in text:
            out += ["committee-passage", "committee-passage-favorable"]
        return tuple(out)
    if text.startswith("1st reading"):
        out += ["introduction", "reading-1"]
    elif text.startswith("to standing committee"):
        out.append("referral-committee")
    elif text.startswith("received from house") or text.startswith("received from senate"):
        out.append("receipt")
    if "2nd" in text and "reading" in text and "calendar" not in text:
        out.append("reading-2")
    if ("3rd reading" in text or "2nd & 3rd readings" in text) and "calendar" not in text:
        out.append("reading-3")
    if text.startswith("passed 3rd reading") or text.startswith("passed 2nd & 3rd readings"):
        out.append("passage")
    elif text.startswith("failed") and "amendment" not in text:
        out.append("failure")
    elif text.startswith("strike enacting clause"):
        out.append("failure")
    if "concurs with" in text:
        out.append("concurrence")
    if "amendment" in text and ("floor amendment" in text or text.startswith("amend")):
        out.append("amendment-passage")
    if text.startswith("to governor"):
        out.append("executive-receipt")
    if text == "governor signed":
        out.append("executive-signature")
    elif text == "governor vetoed":
        out.append("executive-veto")
    elif "line item veto" in text:
        # The governor signs the bill and strikes items from it (Utah Const. art. VII, sec. 8).
        out += ["executive-signature", "executive-veto-line-item"]
    elif "became law without" in text:
        out.append("became-law")
    if "veto override" in text and "pass" in text:
        out.append("veto-override-passage")
    return tuple(dict.fromkeys(out))


# --- votes ----------------------------------------------------------------------------------------

_VOTE_STR = re.compile(r"^(\d+)-(\d+)-(\d+)$")


def vote_counts(vote_str: str) -> dict[str, int]:
    """'71-0-4' -> ayes, nays, and absent or not voting (rule 9: Aye and Nay)."""
    m = _VOTE_STR.match(vote_str.strip())
    if not m:
        raise ShapeChanged(f"not a Utah vote count: {vote_str!r}")
    return {"aye": int(m[1]), "nay": int(m[2]), "absent": int(m[3])}


def _motion_kind(text: str, committee: bool) -> str:
    t = text.lower()
    if committee:
        return "committee"
    if "override" in t:
        return "override"
    if "concur" in t:
        return "concurrence"
    if "reconsider" in t:
        return "reconsider"
    if "amend" in t:
        return "amendment"
    if "3rd reading" in t or "final pass" in t:
        return "passage"
    if "circled" in t or "lifted" in t or "substituted" in t:
        return "procedural"
    return "other"


def _result(text: str, committee: bool) -> str | None:
    t = text.lower()
    if committee:
        if "not recommended" in t or "fail" in t:
            return "fail"
        return "pass" if "recommendation" in t else None
    if "failed" in t or "not concur" in t:
        return "fail"
    if "passed" in t or "concurs" in t or "final passage" in t:
        return "pass"
    return None


@dataclass(frozen=True)
class Committees:
    """The committees a bill's agenda list names, by name, for its committee votes."""

    by_name: dict[str, CommitteeSnap]

    @classmethod
    def of(cls, data: dict[str, Any]) -> Committees:
        out: dict[str, CommitteeSnap] = {}
        for item in data.get("agendaList") or []:
            cid, name = (
                str(item.get("committeeID") or ""),
                clean(str(item.get("committeeName", ""))),
            )
            if cid and name and name not in out:
                out[name] = CommitteeSnap(
                    source_key=f"{SOURCE}/{cid}",
                    name=name,
                    chamber_id=CHAMBER.get(cid[:1]),
                    classification="committee",
                )
        return cls(out)

    def named(self, owner: str) -> CommitteeSnap | None:
        return self.by_name.get(clean(owner))


def vote_snap(session: str, raw: dict[str, Any], committee: CommitteeSnap | None) -> VoteSnap:
    """One recorded roll call: a `voteID` with `voiceVote` "0" (floor) or "" (committee). A
    voice vote ("1") has no counts and is not stored; its action says what happened."""
    at = local_time(str(raw["actionDate"]))
    text = clean(str(raw["description"]))
    is_committee = str(raw["actionClass"]) == "A"
    house = str(raw.get("voteHouse") or "") or str(raw.get("actionCode", ""))[:1]
    chamber = CHAMBER.get(house)
    if chamber is None:
        raise ShapeChanged(f"no chamber for vote {raw.get('voteID')!r}")
    kind = _motion_kind(text, is_committee)
    threshold = (
        "majority_committee"
        if is_committee
        else "two_thirds_elected"
        if kind == "override"
        else "majority_elected"
    )
    key = (
        f"{session}/committee/{raw['voteID']}"
        if is_committee
        else f"{session}/{house}/{raw['voteID']}"
    )
    return VoteSnap(
        source_key=key,
        chamber_id=chamber,
        committee_source_key=committee.source_key if committee else None,
        voted_on=at.date(),
        voted_at=at,
        motion=text,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=_result(text, is_committee),  # type: ignore[arg-type]
        reported_counts=vote_counts(str(raw["voteStr"])),
    )


# --- committee minutes (K-357, decision 0428) -----------------------------------------------------


def minutes_url(path: str) -> str:
    """A committee meeting's minutes page, as the bill JSON's `minutesURL` names it."""
    return path if path.startswith("http") else f"{HOST}{path}"


# Bill names as the minutes print them: the code ('HB0011', 'HJR001S01') or the citation
# ('H.B. 11', '1st Sub. H.B. 47', 'S.C.R. 7', 'H.J.R. 1').
_CODE_REF = re.compile(r"\b(HJR|SJR|HCR|SCR|HB|SB|HR|SR)(\d{3,4})(?:S\d\d)?\b")
_CITED_REF = re.compile(r"\b([HS])\.\s?(J\.\s?R|C\.\s?R|B|R)\.\s?(\d{1,4})\b")


def bill_refs(text: str) -> tuple[str, ...]:
    """The bill codes a line of the minutes names, in order: ('HB0011',)."""
    out: list[tuple[int, str]] = []
    for m in _CODE_REF.finditer(text):
        if len(m[1]) + len(m[2]) == 6:
            out.append((m.start(), m[1] + m[2]))
    for m in _CITED_REF.finditer(text):
        kind = m[1] + re.sub(r"[.\s]", "", m[2])
        if kind in BILL_TYPES:
            out.append((m.start(), bill_code(kind, int(m[3]))))
    return tuple(dict.fromkeys(code for _, code in sorted(out)))


@dataclass(frozen=True)
class Motion:
    """One motion with a recorded vote in a committee's minutes."""

    text: str  # 'Sen. Brammer moved to pass HB0011 out favorably.'
    bills: tuple[str, ...]  # the bills it names, or else its agenda item's
    yeas: tuple[str, ...]  # names as printed, without 'Sen.' or 'Rep.': 'B. Brammer'
    nays: tuple[str, ...]
    absent: tuple[str, ...]
    counts: tuple[int, int, int]  # the printed Yeas, Nays, Abs

    @property
    def kind(self) -> str:
        return _minutes_motion_type(self.text)


_TOKENS = re.compile(
    r"<b>\s*(?P<item>\d+)\.\s*(?P<head>[^<]*)</b>"
    r"|<b>\s*MOTION:\s*</b>(?P<motion>.*?)</td>"
    r"|<u>\s*Yeas\s*-\s*(?P<y>\d+)\s*</u>.*?<u>\s*Nays\s*-\s*(?P<n>\d+)\s*</u>.*?"
    r"<u>\s*Abs\s*-\s*(?P<a>\d+)\s*</u>.*?</tr>\s*<tr[^>]*>(?P<cols>.*?)</tr>",
    re.S | re.I,
)
_MEMBER_TITLE = re.compile(r"^(?:Sen|Rep|Senator|Representative)\.?\s+")


def _text(fragment: str) -> str:
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", fragment)))


def _names(cell: str) -> tuple[str, ...]:
    out = []
    for piece in re.split(r"<br\s*/?>", cell, flags=re.I):
        name = _MEMBER_TITLE.sub("", _text(piece))
        if name:
            out.append(name)
    return tuple(out)


def parse_minutes(body: bytes) -> tuple[Motion, ...]:
    """Every motion with a tally table, in the order the minutes print them. A motion with no
    table (a voice vote) is left out."""
    text = body.decode("utf-8", "replace")
    if "MINUTES OF THE" not in text.upper():
        raise ShapeChanged("not a committee minutes page")
    out: list[Motion] = []
    item: tuple[str, ...] = ()
    pending: tuple[str, tuple[str, ...]] | None = None
    for m in _TOKENS.finditer(text):
        if m["item"] is not None:
            item = bill_refs(m["head"])
        elif m["motion"] is not None:
            words = _text(m["motion"])
            about = () if _ABOUT_THE_MEETING.search(words) else bill_refs(words) or item
            pending = (words, about)
        elif pending is not None:
            cols = re.findall(r"<td[^>]*>(.*?)</td>", m["cols"], re.S | re.I)
            if len(cols) < 3:
                raise ShapeChanged(f"a minutes tally with {len(cols)} columns")
            out.append(
                Motion(
                    text=pending[0],
                    bills=pending[1],
                    yeas=_names(cols[0]),
                    nays=_names(cols[1]),
                    absent=_names(cols[2]),
                    counts=(int(m["y"]), int(m["n"]), int(m["a"])),
                )
            )
            pending = None
    return tuple(out)


# What a motion does, read from the words after "moved to": "moved to pass HB0561 out favorably
# as amended" reports the bill, and "moved to pass 1st Substitute H.B. 59" too (K-376, decision
# 0446). The bill's own name and "as amended" are not what the motion does.
_MOVED_TO = re.compile(r"\bmoved\s+to\s+(.*)", re.I | re.S)
_NOT_THE_ACT = re.compile(
    r"\bas\s+(?:amended|substituted)\b|\b\d+(?:st|nd|rd|th)\s+Sub(?:stitute|\.)", re.I
)
# Motions about the meeting, not a bill: they never take a bill's roll call, even when the
# minutes print them under a bill's agenda item ("moved to adjourn" after the last bill).
_ABOUT_THE_MEETING = re.compile(
    r"\bmoved\s+to\s+(?:adjourn|recess|approve\s+(?:the\s+)?(?:[\w,]+\s+){0,4}minutes)\b",
    re.I,
)


def _minutes_motion_type(text: str) -> str:
    """The type of a motion in the minutes: what the words after "moved to" do."""
    m = _MOVED_TO.search(text)
    return _motion_type(_NOT_THE_ACT.sub(" ", m[1]) if m else text)


def _motion_type(text: str) -> str:
    """What a committee motion or a committee vote's action is about: a substitute, an
    amendment, or the committee's report on the bill."""
    t = text.lower()
    if "replace" in t or "substitut" in t:
        return "substitute"
    if "amend" in t:
        return "amend"
    return "report"


def motion_casts(motion: Motion) -> tuple[CastSnap, ...]:
    return tuple(
        CastSnap(name_raw=name, position=position)  # type: ignore[arg-type]
        for names, position in (
            (motion.yeas, "aye"),
            (motion.nays, "nay"),
            (motion.absent, "absent"),
        )
        for name in names
    )


# A minutes link to the PDF copy: /interim/2026/pdf/00001915.pdf. The same minutes are posted as
# HTML at /interim/2026/html/00001915.htm, which parse_minutes reads (K-376, decision 0446).
_PDF_MINUTES = re.compile(r"^(?:https?://le\.utah\.gov)?/interim/(\d{4})/pdf/(\d+)\.pdf$", re.I)


def minutes_page(link: str) -> str:
    """The minutes page to read for a `minutesURL`: its HTML copy when it links the PDF."""
    m = _PDF_MINUTES.match(link.strip())
    return f"/interim/{m[1]}/html/{m[2]}.htm" if m else link


def names_a_page(link: str) -> bool:
    """Whether a `minutesURL` names a page. The bill JSON links "/" (the site's home page) for
    a meeting whose minutes are not posted (K-375, decision 0445); a link ending in "/" names
    a folder, not minutes."""
    path = re.sub(r"^https?://[^/]+", "", link.strip())
    return bool(path) and not path.endswith("/")


def meeting_minutes(data: dict[str, Any], raw: dict[str, Any]) -> str | None:
    """The minutes path of the meeting a committee vote was taken at: the agenda list entry of
    the vote's committee on the vote's day, as its HTML copy when the entry links the PDF. None
    when the entry links no minutes page."""
    day = str(raw.get("actionDate", ""))[:10]
    owner = clean(str(raw.get("owner", "")))
    for item in data.get("agendaList") or []:
        if (
            clean(str(item.get("committeeName", ""))) == owner
            and str(item.get("mtgDate", ""))[:10] == day
            and names_a_page(str(item.get("minutesURL") or ""))
        ):
            return minutes_page(str(item["minutesURL"]))
    return None


def committee_roll_calls(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The bill's committee roll calls ('' voiceVote, actionClass A), in the source's order."""
    return [
        raw
        for raw in data.get("actionHistoryList") or []
        if raw.get("voteID")
        and str(raw.get("actionClass")) == "A"
        and str(raw.get("voiceVote") or "") != "1"
    ]


def wanted_minutes(body: bytes) -> list[str]:
    """The minutes paths the bill's committee roll calls need, for the runner to read."""
    data = json.loads(body)
    out = [meeting_minutes(data, raw) for raw in committee_roll_calls(data)]
    return list(dict.fromkeys(p for p in out if p))


class MinutesMatch:
    """Pairs a bill's committee roll calls with the motions in their meetings' minutes.

    The roll calls of one meeting are taken in the source's order, and each takes the next
    motion on the bill, after the one the last roll call took, with the same tally and of the
    same type (substitute, amendment, report), or failing that of any type. A roll call with no
    such motion gets no casts."""

    def __init__(self, number: str, minutes: Mapping[str, bytes]) -> None:
        self.number = number
        self.minutes = minutes
        self.parsed: dict[str, tuple[Motion, ...]] = {}
        self.after: dict[str, int] = {}

    def motions(self, path: str) -> tuple[Motion, ...]:
        if path not in self.parsed:
            self.parsed[path] = parse_minutes(self.minutes[path])
        return self.parsed[path]

    def find(self, path: str | None, raw: dict[str, Any]) -> Motion | None:
        if path is None or path not in self.minutes:
            return None
        counts = vote_counts(str(raw["voteStr"]))
        tally = (counts["aye"], counts["nay"], counts["absent"])
        start = self.after.get(path, 0)
        motions = self.motions(path)
        fits = [
            i
            for i in range(start, len(motions))
            if self.number in motions[i].bills and motions[i].counts == tally
        ]
        kind = _motion_type(str(raw.get("description", "")))
        same = [i for i in fits if motions[i].kind == kind]
        if not fits:
            return None
        pick = (same or fits)[0]
        self.after[path] = pick + 1
        return motions[pick]


def with_casts(vote: VoteSnap, motion: Motion | None) -> VoteSnap:
    """The roll call with the motion's members. Names that do not add up to the printed tally
    are left out and the vote fails the count check (spec section 15)."""
    if motion is None:
        return vote
    reported = vote.reported_counts
    sums = (len(motion.yeas), len(motion.nays), len(motion.absent))
    if sums != (reported["aye"], reported["nay"], reported["absent"]):
        return vote.model_copy(update={"count_failed": True})
    return vote.model_copy(update={"casts": motion_casts(motion)})


# --- hearings -----------------------------------------------------------------------------------


def _hearings(
    data: dict[str, Any], committees: Committees, used: dict[str, CommitteeSnap]
) -> tuple[HearingSnap, ...]:
    """Each committee meeting with the bill on its agenda (`agendaList`)."""
    out: dict[str, HearingSnap] = {}
    for item in data.get("agendaList") or []:
        mtg, when = str(item.get("mtgID") or ""), str(item.get("mtgDate") or "")
        if not mtg or not when:
            continue
        committee = committees.named(str(item.get("committeeName", "")))
        if committee is not None:
            used[committee.source_key] = committee
        agenda = str(item.get("agendaURL") or "")
        out.setdefault(
            mtg,
            HearingSnap(
                source_key=f"{SOURCE}/meeting/{mtg}",
                chamber_id=committee.chamber_id if committee else None,
                committee_source_key=committee.source_key if committee else None,
                committee_name=committee.name if committee else None,
                starts_at=local_time(when),
                location=clean(str(item.get("mtgPlace") or "")) or None,
                agenda_url=(agenda if agenda.startswith("http") else f"{HOST}{agenda}")
                if agenda
                else None,
                items=(HearingItemSnap(item_kind="public_hearing"),),
            ),
        )
    return tuple(sorted(out.values(), key=lambda h: (h.starts_at, h.source_key)))


# --- the bill -------------------------------------------------------------------------------------

_REQUIRED = ("sessionID", "billNumber", "shortTitle", "actionHistoryList", "billVersionList")
_NOT_VERSIONS = ("Fiscal Note", "Transmittal Letter", "Committee Report")


def _sponsor(name: str) -> str:
    return clean(name.replace("Sen. ", "").replace("Rep. ", ""))


def _versions(data: dict[str, Any]) -> tuple[VersionSnap, ...]:
    out: dict[str, VersionSnap] = {}
    for version in data.get("billVersionList") or []:
        for doc in version.get("billDocs") or []:
            label = clean(str(doc.get("shortDesc") or ""))
            url = str(doc.get("url") or "")
            if not url or any(w in label for w in _NOT_VERSIONS):
                continue
            if not url.lower().endswith(".xml"):
                continue
            if not url.startswith("http"):
                url = f"{HOST}{url}"
            when = str(doc.get("fileDate") or "")
            # Utah's own document name, folder and file ("introduced/SB0296S01"), as Washington
            # keys by its file name: stable, and never one Open States writes (note|date).
            folder, file = url.rsplit("/", 2)[-2:]
            out.setdefault(
                url,
                VersionSnap(
                    source_version_key=f"{folder}/{file.rsplit('.', 1)[0]}",
                    version_label=label or "Version",
                    version_date=local_time(when).date() if when else None,
                    url=url,
                    media_type="text/xml",
                ),
            )
    return tuple(sorted(out.values(), key=lambda v: (v.version_date or date.min, v.url)))


def _sponsors(data: dict[str, Any]) -> tuple[SponsorSnap, ...]:
    out: list[SponsorSnap] = []
    # The floor sponsor carries the bill in the other chamber: kind 'floor' (decision 0434).
    for field, kind in (("primeSponsor", "primary"), ("floorSponsor", "floor")):
        if data.get(field) and data.get(f"{field}Name"):
            out.append(
                SponsorSnap(
                    name_raw=_sponsor(str(data[f"{field}Name"])),
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out) + 1,
                    source_member_id=str(data[field]),
                    chamber_id=CHAMBER.get(str(data.get(f"{field}House") or "")),
                )
            )
    return tuple(out)


def _subjects(data: dict[str, Any]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for version in data.get("billVersionList") or []:
        for s in version.get("subjectList") or []:
            text = clean(str(s.get("description") or ""))
            if text:
                seen.setdefault(text, None)
    return tuple(sorted(seen))


def parse_bill(
    body: bytes,
    *,
    today: date,
    keep_vote: Callable[[VoteSnap], bool] = lambda v: True,
    minutes: Mapping[str, bytes] | None = None,
) -> BillSnapshot:
    """One bill JSON as a snapshot. `keep_vote` drops a roll call the runner already holds
    from another source with member positions (decision 0167). `minutes`, by the bill JSON's
    `minutesURL`, gives committee roll calls their casts (decision 0428)."""
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"bill JSON does not parse: {e}") from e
    if not isinstance(data, dict) or any(k not in data for k in _REQUIRED):
        raise ShapeChanged(
            "bill JSON is missing " + ", ".join(k for k in _REQUIRED if k not in data)
        )
    session = str(data["sessionID"])
    number = str(data["billNumber"])
    bill_type, base = split_number(number)
    origin = CHAMBER[bill_type[0]]
    committees = Committees.of(data)
    actions: list[ActionSnap] = []
    votes: list[VoteSnap] = []
    used: dict[str, CommitteeSnap] = {}
    matcher = MinutesMatch(number, minutes or {})
    for raw in data["actionHistoryList"]:
        at = local_time(str(raw["actionDate"]))
        is_committee = str(raw["actionClass"]) == "A"
        committee = committees.named(str(raw.get("owner", ""))) if is_committee else None
        if committee is not None:
            used[committee.source_key] = committee
        chamber = action_chamber(raw)
        if is_committee:
            chamber = CHAMBER.get(str(raw.get("actionCode", ""))[:1])
        actions.append(
            ActionSnap(
                acted_on=at.date(),
                chamber_id=chamber,
                actor="committee"
                if is_committee
                else "executive"
                if str(raw["actionClass"]) == "G"
                else "chamber"
                if chamber
                else "other",
                description=action_description(raw),
                classification=classify(raw),
                committee_source_key=committee.source_key if committee else None,
            )
        )
        # A voice vote is "1"; a floor roll call "0"; a committee roll call "".
        if raw.get("voteID") and str(raw.get("voiceVote") or "") != "1":
            vote = vote_snap(session, raw, committee)
            if is_committee:
                vote = with_casts(vote, matcher.find(meeting_minutes(data, raw), raw))
            if keep_vote(vote):
                votes.append(vote)
    actions.sort(key=lambda a: a.acted_on)  # stable: the source's own order within a day
    introduced = next((a.acted_on for a in actions if "introduction" in a.classification), None)
    end = GENERAL_SESSIONS.get(session_identifier(session))
    title = clean(html.unescape(str(data["shortTitle"])))
    provisions = clean(
        html.unescape(re.sub(r"<[^>]+>", " ", str(data.get("generalProvisions") or "")))
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{number}",
        jurisdiction_id=UT,
        session_identifier=session_identifier(session),
        bill_type=bill_type,
        base_number=base,
        identifier=f"{bill_type} {base}",
        origin_chamber_id=origin,
        title=title,
        description=provisions or None,
        classification=("resolution",) if "R" in bill_type[1:] else ("bill",),
        subjects=_subjects(data),
        introduced_on=introduced,
        actions=tuple(actions),
        versions=_versions(data),
        sponsors=_sponsors(data),
        votes=tuple(votes),
        hearings=_hearings(data, committees, used),
        committees=tuple(sorted(used.values(), key=lambda c: c.source_key)),
        simple_resolution=bill_type in SIMPLE_RESOLUTIONS,
        session_ended=end is not None and today > end[1],
    )


# --- what the runner reads from a bill to pick the watch set --------------------------------------


@dataclass(frozen=True)
class Hints:
    """What one bill JSON says about where the bill is now, for the watch set."""

    last_action_at: str  # the latest action's local time, as the source wrote it
    on_calendar: bool  # the bill sits on a floor reading calendar
    meetings: tuple[str, ...]  # local dates of committee meetings with the bill on the agenda
    final: bool = False  # filed with the Lieutenant Governor, or filed as not passed (K-278)


# Owners a bill reaches only at its end: "Lieutenant Governor's office for filing" after the
# governor acts or a resolution passes, "Senate file for bills not passed" after sine die.
_FINAL_OWNER = re.compile(r"office for filing|file for bills not passed", re.I)


def hints(body: bytes) -> Hints:
    data = json.loads(body)
    times = [str(a.get("actionDate", "")) for a in data.get("actionHistoryList") or []]
    owner = str(data.get("lastActionOwner") or "")
    meetings = sorted(
        {str(m.get("mtgDate", ""))[:10] for m in data.get("agendaList") or [] if m.get("mtgDate")}
    )
    return Hints(
        max(times, default=""),
        "calendar" in owner.lower(),
        tuple(meetings),
        bool(_FINAL_OWNER.search(owner)),
    )


# --- the bill lists -------------------------------------------------------------------------------

_LISTED = re.compile(
    r'/bills/static/(?P<num>[A-Z]+\d+)\.html"\s+class="billlink">.*?<em>(?P<stamp>[^<]*)</em>',
    re.S,
)


def parse_listing(body: bytes) -> dict[str, str]:
    """billlist.jsp: each numbered bill and its current version's time, as printed."""
    text = body.decode("latin-1")
    out: dict[str, str] = {}
    for m in _LISTED.finditer(text):
        number = m["num"]
        try:
            split_number(number)
        except ShapeChanged:
            continue
        out[number] = clean(m["stamp"])
    if not out and "billlink" in text:
        raise ShapeChanged("billlist.jsp lists bills in a form this parser does not know")
    return out


_NUMBER_KEYS = ("number", "billNumber", "billnumber", "bill", "billNum")
_TIME_KEYS = ("updatetime", "updateTime", "lastUpdate", "lastupdate", "updated", "update_time")


def _rows(doc: Any) -> Iterable[Any]:
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        lists = [v for v in doc.values() if isinstance(v, list)]
        if len(lists) == 1:
            return lists[0]
    raise ShapeChanged("glen billlist is neither a list nor an object holding one list")


def parse_glen_billlist(body: bytes) -> dict[str, str]:
    """The glen billlist: each bill and its update time. Only a list of objects that each have
    one of `_NUMBER_KEYS` and one of `_TIME_KEYS` is accepted; anything else is ShapeChanged
    (no payload has been recorded yet, decision 0167)."""
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"glen billlist does not parse: {e}") from e
    out: dict[str, str] = {}
    for row in _rows(doc):
        if not isinstance(row, dict):
            raise ShapeChanged("glen billlist row is not an object")
        number = next((str(row[k]) for k in _NUMBER_KEYS if row.get(k)), None)
        stamp = next((str(row[k]) for k in _TIME_KEYS if row.get(k)), None)
        if number is None or stamp is None:
            raise ShapeChanged(
                f"glen billlist row has no bill number or update time: {sorted(row)}"
            )
        split_number(number)
        out[number] = stamp
    return out
