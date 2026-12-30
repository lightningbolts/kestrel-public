"""Parse the Senate Periodical Press Gallery floor log (K-151, decision 0152).

The gallery posts one floor log a session day in its WordPress category 37 (`floor-logs`) and
edits the post through the day. Each result is one line, for example

    Passed, 62-33: Passage of Cal. #453, H.R.2347, Bipartisan American ... Act of 2026, as amended.
    Invoked (73-25): Motion to invoke cloture on the motion to proceed to Cal. #453, H.R.2347, ...
    Agreed to by voice vote: S.Res.917, ...
    The Senate passed four bills en bloc by unanimous consent:      (then one bill a line)

A line becomes a `Hint` only when it names an outcome, names a bill, and is a vote on the bill
itself: final passage or adoption, cloture, cloture on the motion to proceed, or the motion to
proceed. Votes on amendments, points of order, motions to waive or table, and nominations are
skipped, as are lines about what the Senate will do later.

The same four kinds are read from the official BILLSTATUS text by `pipeline.early.floor_kind`, so
a hint and the official action can be matched (decision 0152).
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from kestrel_ingest.congress.identity import CongressBillId, parse_congress_bill_id

SOURCE = "us-senate-press"
SOURCE_LABEL = "Senate Periodical Press Gallery"
FLOOR_LOGS = 37  # the WordPress category id of `floor-logs`
BASE = "https://www.periodicalpress.senate.gov/wp-json/wp/v2/posts"
FIELDS = "id,date,date_gmt,modified_gmt,link,title,content"
# The two most recently edited floor logs: today's, and yesterday's when the gallery finishes it
# after midnight.
LIST_URL = f"{BASE}?categories={FLOOR_LOGS}&orderby=modified&order=desc&per_page=2&_fields={FIELDS}"

FAMILIES = ("final", "cloture", "cloture_proceed", "proceed")


def post_url(post_id: int) -> str:
    return f"{BASE}/{post_id}?_fields={FIELDS}"


@dataclass(frozen=True)
class Post:
    id: int
    acted_on: date  # the post's own date, in the Senate's time zone (the site's local time)
    modified_gmt: str
    link: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Hint:
    bill: CongressBillId
    congress: int
    acted_on: date
    family: str  # one of FAMILIES
    prevailed: bool  # passed, adopted, agreed to, or invoked
    yeas: int | None  # None for a voice vote or unanimous consent
    nays: int | None
    description: str  # the gallery's line, as posted
    post_id: int


def congress_of(day: date) -> int:
    """The Congress sitting on `day`. A Congress starts at noon on January 3 of an odd year, so
    January 1 and 2 belong to the one before."""
    year = day.year
    if year % 2 == 1 and day.month == 1 and day.day < 3:
        year -= 1
    return (year - 1789) // 2 + 1


# --- posts -------------------------------------------------------------------------------------

_BREAK = re.compile(r"<br\s*/?>|</p>|</li>|</h\d>|</div>", re.I)
_TAG = re.compile(r"<[^>]+>")


def post_lines(rendered: str) -> tuple[str, ...]:
    text = html.unescape(_TAG.sub("", _BREAK.sub("\n", rendered)))
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in text.splitlines())
    return tuple(line for line in lines if line)


def _post(obj: dict[str, Any]) -> Post:
    return Post(
        id=int(obj["id"]),
        acted_on=date.fromisoformat(str(obj["date"])[:10]),
        modified_gmt=str(obj["modified_gmt"]),
        link=str(obj.get("link") or ""),
        lines=post_lines(str((obj.get("content") or {}).get("rendered") or "")),
    )


def parse_posts(body: bytes) -> list[Post]:
    """A list response, or one post."""
    data = json.loads(body)
    return [_post(o) for o in (data if isinstance(data, list) else [data])]


# --- lines -------------------------------------------------------------------------------------

_YES = r"passed|adopted|agreed to|invoked|cloture invoked|confirmed"
_NO = r"not passed|failed|not adopted|not agreed to|not invoked|cloture not invoked|rejected"
_OUTCOME = rf"(?P<outcome>{_NO}|{_YES})"
# "Passed, 62-33: ..." and "Invoked (73-25): ..."
_VOTED = re.compile(
    rf"^{_OUTCOME}\s*(?:,\s*|\(\s*)(?P<yeas>\d+)\s*[-–]\s*(?P<nays>\d+)\s*\)?\s*:\s*(?P<motion>.+)$",
    re.I,
)
# "Agreed to by voice vote: S.Res.917" and "Adopted by unanimous consent: S.Res.967"
_UNRECORDED = re.compile(
    rf"^{_OUTCOME}\s+by\s+(?:voice vote|unanimous consent)\s*:\s*(?P<motion>.+)$", re.I
)
# "By voice vote, the Senate passed S. 3798" and "The Senate passed S. 12 by unanimous consent"
_SENTENCE = re.compile(
    r"^(?:by (?:voice vote|unanimous consent),\s*)?the senate (?P<verb>passed|adopted|agreed to)"
    r"\s+(?P<motion>.+)$",
    re.I,
)
# "The Senate passed four bills en bloc by unanimous consent:" and
# "The following were adopted/passed by unanimous consent:"
_BLOCK = re.compile(
    r"^the (?:senate|following) .*\b(?:passed|adopted|agreed to)\b.*"
    r"\bby (?:unanimous consent|voice vote)\b.*:$",
    re.I,
)

_BILL = re.compile(
    r"(?<![A-Za-z.])(?P<type>H\.\s?J\.\s?Res\.|S\.\s?J\.\s?Res\.|H\.\s?Con\.\s?Res\.|"
    r"S\.\s?Con\.\s?Res\.|H\.\s?Res\.|S\.\s?Res\.|H\.\s?R\.|S\.)\s?(?P<number>[1-9]\d*)\b",
    re.I,
)
# Words before the bill that make the vote one on something else.
_NOT_THE_BILL = re.compile(
    r"amendment|amdt|point of order|waive|table|discharge|reconsider|instruct|commit|recommit|"
    r"concur|executive calendar|nomination|\bPN\s?\d|confirmation|veto",
    re.I,
)


def _family(before: str) -> str | None:
    """The kind of vote, from the words before the bill."""
    if _NOT_THE_BILL.search(before):
        return None
    low = before.lower()
    if "cloture" in low:
        return "cloture_proceed" if "motion to proceed" in low else "cloture"
    if "motion to proceed" in low:
        return "proceed"
    words = low.strip(" ,:").replace("cal.", "").replace("#", "")
    if not words or re.fullmatch(r"(?:passage|adoption|agreeing to|of|the|\d+|[\s,])*", words):
        return "final"
    return None


def _hint(
    post: Post, congress: int, line: str, motion: str, prevailed: bool, yeas: Any, nays: Any
) -> Hint | None:
    match = _BILL.search(motion)
    if match is None:
        return None
    family = _family(motion[: match.start()])
    if family is None:
        return None
    return Hint(
        bill=parse_congress_bill_id(f"{match['type']}{match['number']}"),
        congress=congress,
        acted_on=post.acted_on,
        family=family,
        prevailed=prevailed,
        yeas=None if yeas is None else int(yeas),
        nays=None if nays is None else int(nays),
        description=line.rstrip(" ,"),
        post_id=post.id,
    )


def _prevailed(outcome: str) -> bool:
    return re.fullmatch(_NO, outcome.strip(), re.I) is None


def hints(post: Post) -> list[Hint]:
    """Every result line in the post about a bill itself, in post order."""
    congress = congress_of(post.acted_on)
    out: list[Hint] = []
    in_block = False
    how = ""
    for line in post.lines:
        if _BLOCK.match(line):
            in_block = True
            how = "voice vote" if "voice vote" in line.lower() else "unanimous consent"
            continue
        if in_block:
            if bill := _BILL.match(line):  # one bill a line, passed in the block
                verb = "Adopted" if "res" in bill["type"].lower() else "Passed"
                said = f"{verb} by {how}: {line}"
                hint = _hint(post, congress, said, line, True, None, None)
                if hint is not None:
                    out.append(hint)
                continue
            in_block = False
        hint = None
        if m := _VOTED.match(line):
            prevailed = _prevailed(m["outcome"])
            hint = _hint(post, congress, line, m["motion"], prevailed, m["yeas"], m["nays"])
        elif m := _UNRECORDED.match(line):
            hint = _hint(post, congress, line, m["motion"], _prevailed(m["outcome"]), None, None)
        elif m := _SENTENCE.match(line):
            hint = _hint(post, congress, line, m["motion"], True, None, None)
        if hint is not None:
            out.append(hint)
    return out
