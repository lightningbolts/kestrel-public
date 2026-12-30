"""Arkansas General Assembly bill pages and roll calls (arkleg.state.ar.us, decision 0094).

* A bill page, `/Bills/Detail?id=HB1001&ddBienniumSession=2025%2F2025R`, lists the bill's
  history newest first: chamber, date and time, action, and for a recorded vote a link to its
  roll call (`/Bills/Votes?id=HB1001&rcs=29&chamber=House&ddBienniumSession=...`). `rcs` is
  the chamber's roll call number, which runs on through the biennium.
* A roll call page gives the chamber and the time in its heading ("House Vote - Wednesday,
  January 22, 2025 1:48:07 PM"), then each position with its count and the members who took
  it, each linked by the legislature's member key (`/Legislators/Detail?member=F.+Allen`).
  It prints no motion; the motion is the history action that links to it.

Positions say aye and nay (AGENTS.md rule 9): Yeas are aye and Nays are nay. Times are the
legislature's own, Central (rule 7).
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import parse_qs, unquote_plus, urlsplit
from zoneinfo import ZoneInfo

from kestrel_ingest.congress.votes import direction, motion_kind, result
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/Chicago"
BASE = "https://arkleg.state.ar.us"
SOURCE = "ar-arkleg"  # ingest.raw_objects.source and the vote source_key prefix

# The heading printed for each position, and the position. reported_counts is keyed by position,
# so both the committer's counts_match and core.vote_tallies.casts_match compare it with casts.
_POSITIONS: dict[str, CastPosition] = {
    "yeas": "aye",
    "nays": "nay",
    "non voting": "not_voting",
    "present": "present",
    "excused": "excused",
}


def session_code(identifier: str) -> str:
    """The site's session code for an Open States session identifier: the biennium's first
    year, a slash, then the session ('2025' -> '2025/2025R', '2024F' -> '2023/2024F',
    '2026S1' -> '2025/2026S1')."""
    m = re.fullmatch(r"(\d{4})([A-Z]\w*)?", identifier)
    if not m:
        raise ValueError(f"Arkansas session {identifier!r}")
    year = int(m[1])
    start = year if year % 2 else year - 1
    return f"{start}/{year}{m[2] or 'R'}"


def bill_url(bill: str, code: str) -> str:
    return f"{BASE}/Bills/Detail?id={bill}&ddBienniumSession={code.replace('/', '%2F')}"


def member_key(raw: str) -> str:
    """A member key for matching: decoded, spaces collapsed, lower case ('F.+Allen' and
    'F.%20Allen' are both 'f. allen')."""
    return " ".join(unquote_plus(raw).split()).lower()


def member_key_of(url: str) -> str | None:
    """The member key in a legislator page URL, or None for any other URL."""
    parts = urlsplit(html.unescape(url))
    if not (parts.hostname or "").endswith("arkleg.state.ar.us") and parts.hostname:
        return None
    if not parts.path.lower().endswith("/legislators/detail"):
        return None
    found = parse_qs(parts.query).get("member")
    return member_key(found[0]) if found and found[0].strip() else None


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


@dataclass(frozen=True)
class VoteLink:
    chamber: str  # 'House' or 'Senate'
    rcs: int
    url: str
    action: str  # the history action that links to the roll call: the vote's motion
    acted_at: datetime


_ROW = re.compile(
    r'<div class="row tableRow(?:Alt)?"[^>]*role="row">(.*?)(?=<div class="row|$)', re.S
)
_CELL = re.compile(r'aria-colindex="(\d)" role="gridcell">(.*?)</div>', re.S)
_VOTE_HREF = re.compile(r'href="(/Bills/Votes\?[^"]+)"')


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=ZoneInfo(TZ))


def parse_bill_page(page: bytes) -> list[VoteLink]:
    """The roll calls a bill page links to, oldest first, each once."""
    text = page.decode("utf-8", "replace")
    found: dict[tuple[str, int], VoteLink] = {}
    for row in _ROW.finditer(text):
        cells = {int(i): body for i, body in _CELL.findall(row[1])}
        href = _VOTE_HREF.search(cells.get(4, ""))
        if href is None:
            continue
        url = BASE + html.unescape(href[1])
        query = parse_qs(urlsplit(url).query)
        chamber = query.get("chamber", [""])[0]
        if chamber not in ("House", "Senate") or not query.get("rcs"):
            raise ValueError(f"vote link {url!r}")
        link = VoteLink(
            chamber=chamber,
            rcs=int(query["rcs"][0]),
            url=url,
            action=_text(cells.get(3, "")),
            acted_at=_when(_text(cells.get(2, ""))),
        )
        found.setdefault((chamber, link.rcs), link)
    return sorted(found.values(), key=lambda v: (v.acted_at, v.chamber, v.rcs))


@dataclass(frozen=True)
class RollCall:
    chamber: str
    voted_at: datetime
    title: str  # 'HB1001 - AN ACT ...'
    counts: dict[str, int]  # by position
    casts: tuple[tuple[str, str | None, CastPosition], ...]  # (name, member key, position)


_HEADING = re.compile(r"<h1>\s*(House|Senate) Vote - \w+, (.+?)\s*</h1>")
_BOLD = re.compile(r'<b style="font-size:23px;">(.*?)</b>', re.S)
_MEMBER = re.compile(r'<a href="([^"]*Legislators/Detail\?[^"]*)">(.*?)</a>', re.S)


def parse_roll_call(page: bytes) -> RollCall:
    text = page.decode("utf-8", "replace")
    head = _HEADING.search(text)
    if head is None:
        raise ValueError("no roll call heading")
    voted_at = datetime.strptime(head[2], "%B %d, %Y %I:%M:%S %p").replace(tzinfo=ZoneInfo(TZ))
    bolds = list(_BOLD.finditer(text))
    title = ""
    counts: dict[str, int] = {}
    casts: list[tuple[str, str | None, CastPosition]] = []
    for i, b in enumerate(bolds):
        label = _text(b[1])
        m = re.fullmatch(r"([A-Za-z ]+): (\d+)", label)
        if m is None:
            title = title or label
            continue
        key = " ".join(m[1].split()).lower()
        if key not in _POSITIONS:
            raise ValueError(f"roll call position {m[1]!r}")
        position = _POSITIONS[key]
        counts[position] = counts.get(position, 0) + int(m[2])
        end = bolds[i + 1].start() if i + 1 < len(bolds) else len(text)
        for href, name in _MEMBER.findall(text[b.end() : end]):
            casts.append((_text(name), member_key_of(href), position))
    if not counts:
        raise ValueError("no roll call counts")
    return RollCall(head[1], voted_at, title, counts, tuple(casts))


def threshold(motion: str, title: str) -> str:
    """What the roll call needs (decision 0094). An emergency clause needs two-thirds of the
    members elected (Ark. Const. art. 5, sec. 1). An appropriation's passage may need
    three-fourths or a majority depending on its purpose, which the page does not say, so it is
    'other'. Any other measure needs a majority of the members elected (art. 5, sec. 22)."""
    m = motion.lower()
    if "emergency clause" in m:
        return "two_thirds_elected"
    if "appropriation" in title.lower():
        return "other"
    return "majority_elected"


def ar_motion_kind(motion: str) -> str:
    """The Arkansas history wording first ("Read the third time and failed.", "Senate
    amendment # 1 read and concurred in."), then the shared rules. An emergency clause is a
    vote of its own on whether the act takes effect at once: 'other'."""
    m = motion.lower()
    if "emergency clause" in m:
        return "other"
    if "third time" in m:
        return "passage"
    if "concur" in m:
        return "concurrence"
    if "refer" in m or "roll call requested" in m:  # "Rerefer"; a motion the page does not name
        return "procedural" if "refer" in m else "other"
    return motion_kind(motion)


def ar_result(motion: str) -> str | None:
    if "concurred in" in motion.lower() and "not concurred" not in motion.lower():
        return "pass"
    return result(motion)


def vote_snap(
    link: VoteLink, roll: RollCall, code: str, bill: str, person: dict[str | None, str | None]
) -> VoteSnap:
    """One roll call as a VoteSnap. `person` maps a member key to a core.people id."""
    if roll.chamber != link.chamber:
        raise ValueError(f"roll call {link.url} is a {roll.chamber} vote")
    motion = link.action or f"Roll call {link.rcs}"
    kind = ar_motion_kind(motion)
    return VoteSnap(
        source_key=f"{SOURCE}:{code}:{link.chamber}:{link.rcs}:{bill}",
        chamber_id=f"ar-{'lower' if link.chamber == 'House' else 'upper'}",
        voted_on=roll.voted_at.date(),
        voted_at=roll.voted_at,
        motion=motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, motion),  # type: ignore[arg-type]
        threshold=threshold(motion, roll.title),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=ar_result(motion),  # type: ignore[arg-type]
        reported_counts=dict(roll.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, person_id=person.get(key), source_member_id=key)
            for name, key, pos in roll.casts
        ),
    )


def central_today(now: datetime | None = None) -> date:
    return (now or datetime.now(ZoneInfo(TZ))).astimezone(ZoneInfo(TZ)).date()


_TOKEN = re.compile(rb'(name="__RequestVerificationToken" type="hidden" value=")[^"]*')


def page_print(body: bytes) -> str:
    """The page's SHA-256 (first 16 hex digits) without its form token, which the site sets
    anew on every request (K-290, decision 0368). Equal prints are the same page."""
    return hashlib.sha256(_TOKEN.sub(rb"\1", body)).hexdigest()[:16]
