"""Parse leg.colorado.gov pages (K-122, decision 0257).

Three kinds of page, all HTML from the General Assembly's own Rails site:

* **The bill search**, sorted by "Last Action Descending": 25 measures a page, each with its
  number, session, and last action ("06/04/2026 | Governor Signed"). This is the change list.
* **The bill page** (`/bills/HB26-1116`): titles, subjects, summary, versions (listed only: the
  text downloads are disallowed by robots.txt), committee hearings with links to their vote
  pages, floor vote links, the history, sponsors, and the session law.
* **Vote pages**: a floor roll call (`/bill_votes/<id>`) and a committee vote
  (`/committee_meeting_hearing_items/<item>/votes/<id>`), each with counts and every member's
  vote.

The site has no published API, so every parser checks the shape it reads and raises
`ShapeChanged` instead of writing a bad row (decision 0149, section 1, item 9).
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import SEATS
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "co-leg"
CO = "ocd-jurisdiction/country:us/state:co/government"
TZ = "America/Denver"
ZONE = ZoneInfo(TZ)
BASE = "https://leg.colorado.gov"
SORT = "Last Action Descending"
PAGE_SIZE = 25
LOWER, UPPER = "co-lower", "co-upper"
_SEATS = SEATS["co"]
SEATS_BY_CHAMBER = {UPPER: _SEATS[0], LOWER: _SEATS[1]} if isinstance(_SEATS, tuple) else {}


class ShapeChanged(ValueError):
    """A page no longer looks the way the parser expects. Stop; never guess."""


# --- small helpers -------------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def clean(fragment: str) -> str:
    """Text of an HTML fragment: tags dropped, entities decoded, spaces collapsed."""
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", fragment))).strip()


def us_date(text: str) -> date:
    return datetime.strptime(text.strip(), "%m/%d/%Y").date()


def decode(body: bytes) -> str:
    return body.decode("utf-8", "replace")


def _tab(page: str, tab_id: str) -> str:
    """One tab pane of the bill page, or '' when the page has no such tab."""
    start = page.find(f'id="{tab_id}" role="tabpanel"')
    if start < 0:
        return ""
    end = page.find('role="tabpanel"', start + len(tab_id) + 20)
    if end < 0:  # the last tab runs to the quick links below the tabs
        end = page.find("bill-detail-quick-links", start)
    return page[start : end if end > 0 else len(page)]


_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r'<td\b[^>]*data-label="([^"]*)"[^>]*>(.*?)</td>', re.S)


def _rows(block: str) -> list[dict[str, str]]:
    """The labelled cells of each table row, raw HTML by label."""
    out = []
    for row in _ROW.findall(block):
        cells = {label: inner for label, inner in _CELL.findall(row)}
        if cells:
            out.append(cells)
    return out


_TOKENS = re.compile(
    rb'(<meta name="csrf-token" content=")[^"]*(")|(name="authenticity_token" value=")[^"]*(")'
)


def stable_digest(body: bytes) -> str:
    """A page's SHA-256 without its per-request form tokens: the site sends a new CSRF token
    with every answer, so two fetches of an unchanged page differ only there."""
    return hashlib.sha256(_TOKENS.sub(rb"\1\2\3\4", body)).hexdigest()


def digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


# --- bill numbers --------------------------------------------------------------------------------

_BILL_ID = re.compile(r"^(?P<type>[HS][A-Z]{0,3})(?P<yy>\d{2})(?P<letter>[A-Z]?)-0*(?P<num>\d+)$")

BILL_TYPES = {
    "HB": "bill",
    "SB": "bill",
    "HR": "resolution",
    "SR": "resolution",
    "HJR": "joint resolution",
    "SJR": "joint resolution",
    "HCR": "concurrent resolution",
    "SCR": "concurrent resolution",
    "HM": "memorial",
    "SM": "memorial",
    "HJM": "joint memorial",
    "SJM": "joint memorial",
}
# One chamber's own measures: adoption there is final (the stage machine's simple resolution).
SIMPLE = {"HR", "SR", "HM", "SM"}
# Concurrent resolutions refer constitutional amendments to the voters: two-thirds of each house.
TWO_THIRDS = {"HCR", "SCR"}


@dataclass(frozen=True)
class BillId:
    raw: str  # 'HB26-1116', 'SB25B-001'
    bill_type: str  # 'HB'
    year: int  # 2026
    letter: str  # '' for the regular session, 'B' for the first extraordinary session
    number: int

    @property
    def session_identifier(self) -> str:
        """The Open States session identifier: '2026A' regular, '2025B' extraordinary."""
        return f"{self.year}{self.letter or 'A'}"

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"

    @property
    def base_number(self) -> int:
        return self.number

    @property
    def chamber_id(self) -> str:
        return LOWER if self.bill_type.startswith("H") else UPPER

    @property
    def url(self) -> str:
        return f"{BASE}/bills/{self.raw}"


def parse_bill_id(raw: str) -> BillId:
    text = raw.strip().upper()
    m = _BILL_ID.match(text)
    if not m or m["type"] not in BILL_TYPES:
        raise ShapeChanged(f"not a Colorado measure number: {raw!r}")
    return BillId(text, m["type"], 2000 + int(m["yy"]), m["letter"], int(m["num"]))


# --- sessions ------------------------------------------------------------------------------------


def regular_session_dates(year: int) -> tuple[date, date]:
    """A regular session starts no later than the second Wednesday of January and lasts at most
    120 days (Colo. Const. art. V, sec. 7): 2026 ran January 14 to May 13."""
    first = date(year, 1, 1)
    wednesday = first + timedelta(days=(2 - first.weekday()) % 7)
    start = wednesday + timedelta(days=7)
    return start, start + timedelta(days=119)


_SESSION_NAME = re.compile(r"^(\d{4}) (Regular|Extraordinary) Session$")


def session_year(name: str) -> int:
    m = _SESSION_NAME.match(name)
    if not m:
        raise ShapeChanged(f"not a Colorado session name: {name!r}")
    return int(m[1])


# --- the bill search -----------------------------------------------------------------------------


def search_url(sessions: list[str], page: int = 1, extra: tuple[tuple[str, str], ...] = ()) -> str:
    """The bill search, newest last action first. `extra` adds filters (the fixtures use
    `measures[]=Memorial` to keep a whole search small)."""
    params: list[tuple[str, str]] = [("sessions[]", s) for s in sessions]
    params += list(extra)
    params.append(("sort", SORT))
    if page > 1:
        params.append(("page", str(page)))
    return f"{BASE}/bills/bill-search?{urlencode(params)}"


@dataclass(frozen=True)
class Listed:
    """One row of the search: a measure and its last action."""

    bill_id: str  # 'HB26-1116'
    session_name: str  # '2026 Regular Session'
    last_action_on: date | None
    last_action: str

    @property
    def digest(self) -> str:
        on = self.last_action_on.isoformat() if self.last_action_on else ""
        return digest(self.bill_id, on, self.last_action)


@dataclass(frozen=True)
class SearchPage:
    rows: tuple[Listed, ...]
    total: int  # every measure the search finds, over all pages
    sessions: tuple[str, ...]  # the session filter's choices, newest first


_SHOWING = re.compile(r"Showing (\d+) - (\d+) of (\d+)")
_SESSION_CHOICE = re.compile(r'name="sessions\[\]"[^>]*value="([^"]+)"')
_RESULT_TAG = re.compile(r"sponsor-bill-or-resolution-tag[^>]*>(.*?)</h2>", re.S)
_RESULT_TYPE = re.compile(r'class="col-6 bill-type[^"]*">(.*?)</div>', re.S)
_LAST_ACTION = re.compile(r"LAST ACTION: </span>(.*?)</div>", re.S)


def parse_search(body: bytes) -> SearchPage:
    page = decode(body)
    if "all-search-results-data-list" not in page:
        raise ShapeChanged("the bill search has no results list")
    sessions = tuple(html.unescape(s) for s in _SESSION_CHOICE.findall(page))
    if not sessions:
        raise ShapeChanged("the bill search has no session filter")
    blocks = page.split('<div class="bill-result">')[1:]
    rows = []
    for block in blocks:
        tag = _RESULT_TAG.search(block)
        kind = _RESULT_TYPE.search(block)
        if not tag or not kind:
            raise ShapeChanged("a search result has no number or session")
        bill_id = parse_bill_id(clean(tag[1])).raw
        session_name = clean(kind[1]).split("|")[-1].strip()
        last = _LAST_ACTION.search(block)
        on, text = None, ""
        if last:
            when, _, text = clean(last[1]).partition("|")
            on = us_date(when) if when.strip() else None
            text = text.strip()
        rows.append(Listed(bill_id, session_name, on, text))
    shown = _SHOWING.search(page)
    if shown:
        total = int(shown[3])
    elif not rows:
        total = 0
    else:
        raise ShapeChanged("the bill search shows results but no count")
    if len(rows) > PAGE_SIZE:
        raise ShapeChanged(f"the bill search shows {len(rows)} results on one page")
    return SearchPage(tuple(rows), total, sessions)


# --- vote pages ----------------------------------------------------------------------------------

# The page's tags: Senate Rule 17(c) is a member with a personal interest who does not vote, and
# 17(d) is a member present who refuses to vote.
POSITION = {
    "Yes": "aye",
    "No": "nay",
    "Absent": "absent",
    "Excused": "excused",
    "oneseven-c": "not_voting",
    "oneseven-d": "present",
}
VACANT = "Vacant"  # an empty seat: counted on the page, but nobody's vote
VOICE = "voice-vote"  # a committee motion passed without objection: no member votes
# A voice vote's page still tags the members who were not there ('Excused', 'Absent'). That is
# attendance, not a vote, so a voice vote keeps no casts (K-254, decision 0326).
ATTENDANCE = {"absent", "excused"}
_COUNT = re.compile(r'<div class="count-tag ([^"]+)">\s*(\d+)\s*</div>')
_MEMBER = re.compile(
    r'<tr role="row">\s*<td>([^<]+)</td>\s*<td class="text-right">.*?'
    r'<span class="vote-tag ([^"]+)">',
    re.S,
)
_HEADING_PLACE = re.compile(r'<h3><span class="icon"><i [^>]*></i></span>([^<]*)</h3>')
_DISTRICT = re.compile(r"^District \d+$")


def _counts(page: str) -> dict[str, int]:
    """The page's counts by position, {} for a voice vote."""
    counts: dict[str, int] = {}
    for tag, n in _COUNT.findall(page):
        if tag == VACANT:
            continue
        if tag not in POSITION:
            raise ShapeChanged(f"unknown vote count {tag!r}")
        counts[POSITION[tag]] = int(n)
    if counts and ("aye" not in counts or "nay" not in counts):
        raise ShapeChanged("a vote page has no Yes and No counts")
    return counts


def _casts(page: str, counts: dict[str, int]) -> tuple[tuple[CastSnap, ...], bool]:
    """Each member's vote, and whether the vote was a voice vote. A Senate page may list its
    President a second time, by title ('President'), after the members: that row is left out
    when it is the one row more than the counts."""
    start = page.find("Votes by ")
    if start < 0:
        raise ShapeChanged("a vote page has no member table")
    casts = []
    voice = 0
    for name, tag in _MEMBER.findall(page[start:]):
        name = clean(name)
        if tag == VOICE:
            voice += 1
            continue
        if tag == VACANT or _DISTRICT.match(name):
            continue
        if tag not in POSITION:
            raise ShapeChanged(f"unknown vote {tag!r} for {name}")
        casts.append(CastSnap(name_raw=name, position=POSITION[tag]))  # type: ignore[arg-type]
    if voice:
        if any(c.position not in ATTENDANCE for c in casts):
            raise ShapeChanged("a vote page mixes voice and recorded votes")
        return (), True
    titled = [c for c in casts if c.name_raw == "President"]
    if len(titled) == 1 and len(casts) == sum(counts.values()) + 1:
        casts.remove(titled[0])
    return tuple(casts), bool(voice)


def _summary(page: str) -> dict[str, str]:
    start = page.find('<h3 class="text-center">Summary</h3>')
    if start < 0:
        raise ShapeChanged("a vote page has no summary")
    rows = _rows(page[start : page.find("</table>", start)])
    if len(rows) != 1:
        raise ShapeChanged(f"a vote summary has {len(rows)} rows")
    return {k: clean(v) for k, v in rows[0].items()}


# The Motion column of a final vote on the measure itself ('Bill', 'Mem' on the House's
# Memorials calendar). Anything else on third reading ('Perm', an amendment) is not passage.
_MEASURE_MOTIONS = {"bill", "resolution", "res", "memorial", "mem", "adopt"}


def floor_motion_rule(calendar: str, motion: str, bill_type: str) -> tuple[str, int | None, str]:
    """(motion kind, direction, threshold) for a floor roll call."""
    c, m = calendar.lower(), motion.lower()
    both = f"{c} {m}"
    if "override" in both:
        return "override", 1, "two_thirds_elected"
    if "concur" in both or "repass" in both:
        return "concurrence", 1, "majority_elected"
    if "conference" in both:
        return "other", None, "other"
    if "amend" in m:
        return "amendment", None, "majority_voting"
    if m in _MEASURE_MOTIONS and ("third reading" in c or "memorial" in c or "resolution" in c):
        if bill_type in TWO_THIRDS:
            return "passage", 1, "two_thirds_elected"
        if bill_type in ("HB", "SB"):
            return "passage", 1, "majority_elected"
        return "passage", 1, "majority_voting"
    return "other", None, "other"


def floor_result(threshold: str, chamber_id: str, counts: dict[str, int]) -> str | None:
    """pass or fail from the counts: the floor vote page prints no result."""
    aye, nay = counts.get("aye", 0), counts.get("nay", 0)
    seats = SEATS_BY_CHAMBER[chamber_id]
    if threshold == "majority_elected":
        passed = aye * 2 > seats
    elif threshold == "two_thirds_elected":
        passed = aye * 3 >= seats * 2
    elif threshold == "majority_voting":
        passed = aye > nay
    else:
        return None
    return "pass" if passed else "fail"


_VOTE_ID = re.compile(r"/bill_votes/(\d+)$")
_COMMITTEE_VOTE_ID = re.compile(r"/committee_meeting_hearing_items/(\d+)/votes/(\d+)$")


def vote_source_key(url: str) -> str | None:
    """The key a vote page's vote is stored under, from its URL alone: a page that cannot be
    read still names the stored vote it stands for."""
    if m := _VOTE_ID.search(url):
        return f"{SOURCE}:bill_votes:{m[1]}"
    if m := _COMMITTEE_VOTE_ID.search(url):
        return f"{SOURCE}:committee_votes:{m[2]}"
    return None


def parse_floor_vote(body: bytes, url: str, bill_type: str) -> VoteSnap:
    page = decode(body)
    m = _VOTE_ID.search(url)
    if m is None or "<h1>Floor Vote</h1>" not in page:
        raise ShapeChanged(f"{url}: not a floor vote page")
    place = _HEADING_PLACE.search(page, max(page.find("<main"), 0))
    house = clean(place[1]) if place else ""
    if house not in ("House", "Senate"):
        raise ShapeChanged(f"{url}: no chamber in the heading ({house!r})")
    chamber = LOWER if house == "House" else UPPER
    summary = _summary(page)
    calendar, motion = summary.get("Calendar", ""), summary.get("Motion", "")
    when = datetime.strptime(summary["Voted on"], "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=ZONE)
    counts = _counts(page)
    casts, voice = _casts(page, counts)
    if voice or not counts:
        raise ShapeChanged(f"{url}: a floor vote page with no recorded votes")
    kind, direction, threshold = floor_motion_rule(calendar, motion, bill_type)
    return VoteSnap(
        source_key=f"{SOURCE}:bill_votes:{m[1]}",
        chamber_id=chamber,
        voted_on=when.date(),
        voted_at=when,
        motion=", ".join(p for p in (calendar, motion) if p),
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=floor_result(threshold, chamber, counts),  # type: ignore[arg-type]
        reported_counts=counts,
        casts=casts,
    )


_RESULT = re.compile(r'<span class="tag-final[^"]*">([^<]+)</span>')
_LONG_DATE = re.compile(r"<p>\s*([A-Z][a-z]+ \d{1,2}, \d{4})\s*</p>")


def _outcome(text: str) -> str | None:
    """'Pass', 'Pass without objection', 'Fail', 'Failed' -> pass or fail."""
    if text.startswith("pass"):
        return "pass"
    if text.startswith("fail"):
        return "fail"
    return None


def committee_motion_rule(motion: str) -> tuple[str, int | None]:
    m = motion.lower()
    if "amendment" in m.split(",")[0] and not m.startswith("refer"):
        return "amendment", None
    if "postpone indefinitely" in m:
        return "committee", -1
    if m.startswith("refer"):
        return "committee", 1
    return "other", None


def committee_chamber(name: str) -> str | None:
    if name.startswith("House "):
        return LOWER
    if name.startswith("Senate "):
        return UPPER
    return None


def parse_committee_vote(body: bytes, url: str) -> tuple[VoteSnap | None, str]:
    """The vote and the committee's name ('House Health & Human Services'). A joint
    committee's vote has no chamber, so it is not stored (None)."""
    page = decode(body)
    m = _COMMITTEE_VOTE_ID.search(url)
    if m is None or "Vote Summary</h1>" not in page:
        raise ShapeChanged(f"{url}: not a committee vote page")
    place = _HEADING_PLACE.search(page, max(page.find("<main"), 0))
    committee = clean(place[1]) if place else ""
    day = _LONG_DATE.search(page)
    if not committee or not day:
        raise ShapeChanged(f"{url}: no committee or date in the heading")
    voted_on = datetime.strptime(day[1], "%B %d, %Y").date()
    summary = _summary(page)
    motion = summary.get("Motion", "")
    time_text = summary.get("Time", "")
    voted_at = None
    if time_text:
        clock = datetime.strptime(time_text, "%I:%M:%S %p").time()
        voted_at = datetime.combine(voted_on, clock, tzinfo=ZONE)
    result = _RESULT.search(page)
    outcome = clean(result[1]).lower() if result else ""
    chamber = committee_chamber(committee)
    if chamber is None:
        return None, committee
    kind, direction = committee_motion_rule(motion)
    counts = _counts(page)
    casts, voice = _casts(page, counts)
    if voice and counts:
        raise ShapeChanged(f"{url}: a voice vote with counts")
    return (
        VoteSnap(
            source_key=f"{SOURCE}:committee_votes:{m[2]}",
            committee_ref=committee,
            chamber_id=chamber,
            voted_on=voted_on,
            voted_at=voted_at,
            motion=motion,
            motion_kind=kind,  # type: ignore[arg-type]
            direction=direction,  # type: ignore[arg-type]
            threshold="majority_committee",
            record_kind="voice" if voice else "roll_call",
            result=_outcome(outcome),  # type: ignore[arg-type]
            reported_counts=counts,
            casts=casts,
        ),
        committee,
    )


# --- the bill page -------------------------------------------------------------------------------

_NUMBER_TAG = re.compile(r"bill-detail-bill-number-tag'>\s*([^<\s]+)\s*<")
_H1 = re.compile(r"<div class='full-bill-topic[^']*'>\s*<h1>(.*?)</h1>", re.S)
_SPEC = re.compile(r"<th>([^<]+)</th>\s*<td>(.*?)</td>", re.S)
_SUBJECT = re.compile(r'<span class="subject-tag">(.*?)</span>', re.S)
_LONG_TITLE = re.compile(r"<p class='bill-long-title[^']*'>(.*?)</p>", re.S)
_SUMMARY = re.compile(r"<div class='bill-summary-content'>(.*?)</div>", re.S)
_HREF = re.compile(r'href="([^"]+)"')
_FLOOR_LINK = re.compile(r'href="(?:https://leg\.colorado\.gov)?(/bill_votes/\d+)"')
_COMMITTEE_LINK = re.compile(
    r'href="(?:https://leg\.colorado\.gov)?(/committee_meeting_hearing_items/\d+/votes/\d+)"'
)
_SPONSOR_LINK = re.compile(r'<a class="link-primary" href="/legislators/([^"]+)">([^<]+)</a>')
_FILE_ID = re.compile(r"/bill_files/(\d+)/")


@dataclass(frozen=True)
class BillPage:
    """What the bill page links to: the vote pages to fetch with it."""

    bill_id: BillId
    floor_votes: tuple[str, ...]  # absolute URLs
    committee_votes: tuple[str, ...]


def bill_links(body: bytes) -> BillPage:
    page = decode(body)
    tag = _NUMBER_TAG.search(page)
    if not tag:
        raise ShapeChanged("the bill page has no number")
    floor = sorted(set(_FLOOR_LINK.findall(_tab(page, "bill-activity-votes"))), key=_natural)
    committee = sorted(
        set(_COMMITTEE_LINK.findall(_tab(page, "bill-activity-committees"))), key=_natural
    )
    return BillPage(
        parse_bill_id(tag[1]),
        tuple(BASE + p for p in floor),
        tuple(BASE + p for p in committee),
    )


def _natural(path: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", path))


_ACTOR = {"House": LOWER, "Senate": UPPER}
_ASSIGNED = re.compile(r"Assigned to (.+)$")
_COMMITTEE_ACTION = re.compile(
    r"^(House|Senate) Committee on (.+?) (Refer|Postpone|Lay Over|Witness)"
)


def classify(description: str) -> tuple[tuple[ActionClass, ...], str | None]:
    """Open Civic Data classes for a history line, and the committee it names."""
    d = description
    low = d.lower()
    out: list[ActionClass] = []
    committee: str | None = None
    if low.startswith("introduced in"):
        out.append("introduction")
        m = _ASSIGNED.search(d)
        if m:
            out.append("referral-committee")
            committee = m[1].split(" + ")[0].strip()
    m = _COMMITTEE_ACTION.match(d)
    if m:
        committee = m[2]
        if m[3] == "Refer":
            out.append("committee-passage")
            out.append("committee-passage-favorable")
        elif m[3] == "Postpone":
            out.append("committee-failure")
    if "second reading" in low and "passed" in low:
        out.append("reading-2")
    if "laid over" in low:
        out.append("deferral")
    if "third reading" in low:
        if "passed" in low:
            out += ["reading-3", "passage"]
        elif "lost" in low or "failed" in low:
            out += ["reading-3", "failure"]
    if "result was to concur" in low or "result was to adopt" in low:
        out.append("concurrence")
    if low == "sent to the governor":
        out.append("executive-receipt")
    if low.startswith("governor signed"):
        out.append("executive-signature")
    if "partial veto" in low or "line item veto" in low:
        out.append("executive-veto-line-item")
    elif low.startswith("governor vetoed"):
        out.append("executive-veto")
    if "became law without" in low:
        out.append("became-law")
    if re.search(r"\b(adopted|agreed to)\b", low) and "amendment" not in low and not out:
        out.append("passage")
    if "lost" in low and not out and ("resolution" in low or "memorial" in low):
        out.append("failure")
    return tuple(dict.fromkeys(out)), committee


def _actions(page: str) -> tuple[ActionSnap, ...]:
    tab = _tab(page, "bill-activity-bill-history")
    if not tab:
        raise ShapeChanged("the bill page has no history")
    rows = _rows(tab)
    actions = []
    for cells in reversed(rows):  # the page lists the newest first, mostly
        if not {"Date", "Location", "Action"} <= set(cells):
            raise ShapeChanged(f"a history row has cells {sorted(cells)}")
        place = clean(cells["Location"])
        description = clean(cells["Action"])
        classes, committee = classify(description)
        chamber = _ACTOR.get(place)
        actor = "chamber" if chamber else "executive" if place == "Governor" else "other"
        if committee and chamber:
            actor = "committee" if classes[:1] != ("introduction",) else "chamber"
        actions.append(
            ActionSnap(
                acted_on=us_date(clean(cells["Date"])),
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=description,
                classification=classes,
                committee_ref=committee,
            )
        )
    # A few lines sit out of date order on the page; sort by date, keeping the page's order
    # within a day.
    return tuple(sorted(actions, key=lambda a: a.acted_on))


def _versions(page: str, bill: BillId) -> tuple[VersionSnap, ...]:
    """Listed with their download links, which robots.txt disallows: the text job leaves
    them alone (`text.fetch.not_fetchable`)."""
    start = page.find("id=bill-files-all-versions")
    if start < 0:
        return ()
    block = page[start : page.find("</table>", start)]
    out = []
    for cells in _rows(block):
        hrefs = _HREF.findall(cells.get("Documents", ""))
        file_id = next((m[1] for h in hrefs if (m := _FILE_ID.search(h))), None)
        if file_id is None:
            continue
        href = next(h for h in hrefs if f"/bill_files/{file_id}/" in h)
        out.append(
            VersionSnap(
                source_version_key=f"bill_files/{file_id}",
                version_label=clean(cells.get("Version", "")),
                version_date=us_date(clean(cells["Date"]))
                if clean(cells.get("Date", ""))
                else None,
                url=href if href.startswith("http") else BASE + href,
                media_type="application/pdf",
            )
        )
    return tuple(reversed(out))  # oldest first


_SPONSOR_KINDS = (
    ("bill-detail-prime", "primary"),
    ("bill-detail-additional-sponsor", "cosponsor"),
    ("bill-detail-co-sponsor", "cosponsor"),
)
_TITLE = re.compile(r"^(Rep|Sen)\. ")


def _sponsors(page: str) -> tuple[SponsorSnap, ...]:
    tab = _tab(page, "bill-activity-sponsors")
    out: list[SponsorSnap] = []
    for marker, kind in _SPONSOR_KINDS:
        start = tab.find(f'class="{marker} ')
        if start < 0:
            continue
        end = min(
            (
                i
                for i in (tab.find(f'class="{m} ', start + 1) for m, _ in _SPONSOR_KINDS)
                if i > start
            ),
            default=len(tab),
        )
        # The sections are the first and second chamber, though both are labelled as if the
        # House came first: the member's own title gives the chamber.
        for slug, label in _SPONSOR_LINK.findall(tab[start:end]):
            text = clean(label)
            title = _TITLE.match(text)
            if title is None:
                raise ShapeChanged(f"a sponsor with no Rep. or Sen.: {text!r}")
            out.append(
                SponsorSnap(
                    name_raw=text[title.end() :],
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out) + 1,
                    source_member_id=slug,
                    chamber_id=LOWER if title[1] == "Rep" else UPPER,
                )
            )
    return tuple(out)


def _session_law(page: str) -> tuple[date | None, str | None]:
    tab = _tab(page, "bill-activity-session-laws")
    for cells in _rows(tab):
        effective = clean(cells.get("Effective Date", ""))
        chapter = clean(cells.get("Chapter #", ""))
        on = us_date(effective) if re.fullmatch(r"\d\d/\d\d/\d{4}", effective) else None
        return on, (f"Chapter {chapter}" if chapter else None)
    return None, None


def parse_bill(body: bytes, votes: tuple[VoteSnap, ...], today: date) -> BillSnapshot:
    """The bill as its page and vote pages show it."""
    page = decode(body)
    links = bill_links(body)
    bill = links.bill_id
    specs = {clean(k): clean(v) for k, v in _SPEC.findall(page)}
    session_name = specs.get("Session", "")
    if session_year(session_name) != bill.year:
        raise ShapeChanged(f"{bill.raw} is listed in {session_name!r}")
    h1 = _H1.search(page)
    long_title = _LONG_TITLE.search(page)
    if not h1 or not long_title:
        raise ShapeChanged(f"{bill.raw}: no title")
    summary = _SUMMARY.search(page)
    actions = _actions(page)
    effective_on, cite = _session_law(page)
    session_ended = False
    if not bill.letter:
        session_ended = today > regular_session_dates(bill.year)[1]
    return BillSnapshot(
        source=SOURCE,
        source_key=bill.raw,
        jurisdiction_id=CO,
        session_identifier=bill.session_identifier,
        bill_type=bill.bill_type,
        base_number=bill.number,
        identifier=bill.identifier,
        origin_chamber_id=bill.chamber_id,
        title=clean(long_title[1]),
        short_title=clean(h1[1]) or None,
        description=(clean(summary[1]) or None) if summary else None,
        classification=(BILL_TYPES[bill.bill_type],),
        subjects=tuple(clean(s) for s in _SUBJECT.findall(page)),
        introduced_on=actions[0].acted_on if actions else None,
        effective_on=effective_on,
        session_law_cite=cite,
        actions=actions,
        versions=_versions(page, bill),
        sponsors=_sponsors(page),
        votes=votes,
        simple_resolution=bill.bill_type in SIMPLE,
        session_ended=session_ended,
    )
