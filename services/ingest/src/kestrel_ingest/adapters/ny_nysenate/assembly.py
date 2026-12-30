"""The Assembly's committee and floor votes from its bill page (K-107, decision 0207).

Open Legislation carries the Senate's votes only, so the Assembly's come from
`nyassembly.gov/leg/?bn=...&Committee%26nbspVotes=Y&Floor%26nbspVotes=Y`. The page is plain
server HTML. Each committee vote is a table whose caption names the committee, the date, the
AYE/NAY count and the committee's action, with name and vote cells in pairs. Each floor vote is
a caption with the date and the YEA/NAY count, then one `vote-name` block per member.

The page gives no motion text and no time, and it marks a member who voted by videoconference
with a dagger (&#8225;), which is dropped. "Yes" and "No" are stored as aye and nay (rule 9).
A position the parser does not know raises, so a change in the page stops the bill with an
error instead of writing a wrong roll call (decision 0149, section 1). When the names do not
add up to the printed counts, the casts are left out and the vote waits for review.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Callable
from datetime import date

from kestrel_ingest.snapshot import CastPosition, CastSnap, CommitteeSnap, VoteSnap

LOWER = "ny-lower"
SEATS = 150  # Assembly seats: a bill passes with a majority of the members elected, 76

POSITIONS: dict[str, CastPosition] = {
    "yes": "aye",
    "aye": "aye",
    "no": "nay",
    "nay": "nay",
    "er": "excused",
    "excused": "excused",
    "ab": "absent",
    "absent": "absent",
    "abs": "absent",
    "nv": "not_voting",
    "abstain": "not_voting",
    "abstained": "not_voting",
    "abd": "not_voting",
}

_COMMITTEE_SECTION = re.compile(
    r"id='jump_to_Committee&nbspVotes'>(.*?)(?=id='jump_to_Floor|$)", re.S
)
_FLOOR_SECTION = re.compile(r"id='jump_to_Floor&nbspVotes'>(.*)", re.S)
_TABLE = re.compile(r"<table\b.*?</table>", re.S)
_CAPTION = re.compile(r"<caption\b.*?</caption>", re.S)
_CELL = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S)
_TAG = re.compile(r"<[^>]+>")
_DATE = re.compile(r"DATE:\s*(\d{2})/(\d{2})/(\d{4})")
_COMMITTEE = re.compile(r"Committee:\s*(.+?)\s+Chair:")
_COUNTS = re.compile(r"(?:AYE|YEA)/NAY:\s*(\d+)/(\d+)")
_ACTION = re.compile(r"Action:\s*(.+?)\s*$")
_FLOOR_BLOCK = re.compile(
    r"<table\b.*?<caption\b(.*?)</caption>.*?</table>(.*?)(?=<table\b|<div class='footnotes'|$)",
    re.S,
)
_MEMBER = re.compile(r"<div class='vote'\s*>(.*?)</div>\s*<div class='name'>(.*?)</div>", re.S)


class PageChanged(ValueError):
    """The Assembly page no longer has the shape this parser reads."""


def _text(fragment: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).replace("‡", " ").split())


def _position(raw: str) -> CastPosition:
    word = _text(raw).lower()
    if word not in POSITIONS:
        raise PageChanged(f"unknown Assembly vote {raw.strip()!r}")
    return POSITIONS[word]


def _date(caption: str) -> date:
    m = _DATE.search(caption)
    if not m:
        raise PageChanged(f"no date in vote caption {caption[:80]!r}")
    return date(int(m[3]), int(m[1]), int(m[2]))


def _counts(caption: str) -> tuple[int, int]:
    m = _COUNTS.search(caption)
    if not m:
        raise PageChanged(f"no AYE/NAY count in vote caption {caption[:80]!r}")
    return int(m[1]), int(m[2])


def committee_name(name: str) -> str:
    """A committee name to compare by: lower case, '&' as 'and', spaces collapsed."""
    return " ".join(name.lower().replace("&", " and ").split())


Committees = Callable[[str, str], CommitteeSnap]


def own_committee(chamber_id: str, name: str) -> CommitteeSnap:
    """A committee no other source holds yet, under this adapter's own key."""
    house = "assembly" if chamber_id == LOWER else "senate"
    return CommitteeSnap(
        source_key=f"ny-{house}/{committee_name(name)}", name=name.title(), chamber_id=chamber_id
    )


def _checked(casts: list[CastSnap], ayes: int, nays: int) -> tuple[tuple[CastSnap, ...], bool]:
    tally = Counter(c.position for c in casts)
    if tally["aye"] == ayes and tally["nay"] == nays:
        return tuple(casts), False
    return (), True


def _occurrence(seen: Counter[str], key: str) -> str:
    seen[key] += 1
    return key if seen[key] == 1 else f"{key}#{seen[key]}"


def parse_votes(
    page: bytes, bill: str, committee: Committees = own_committee
) -> tuple[list[VoteSnap], list[CommitteeSnap]]:
    """Every Assembly vote on the page, and the committees they name. `bill` is the bill's
    key, '2025/A3005'; each vote's key starts with it (core.votes.source_key is unique across
    every source)."""
    text = page.decode("utf-8", "replace")
    if "id='legcontent'" not in text and 'id="legcontent"' not in text:
        raise PageChanged("no bill content on the Assembly page")
    votes: list[VoteSnap] = []
    committees: dict[str, CommitteeSnap] = {}
    seen: Counter[str] = Counter()

    section = _COMMITTEE_SECTION.search(text)
    for table in _TABLE.findall(section[1]) if section else []:
        cap = _CAPTION.search(table)
        if cap is None:
            continue
        caption = _text(cap[0])
        name_m = _COMMITTEE.search(caption)
        if not name_m:
            raise PageChanged(f"no committee in vote caption {caption[:80]!r}")
        name = name_m[1].strip()
        voted_on = _date(caption)
        ayes, nays = _counts(caption)
        action = _ACTION.search(caption)
        result_text = action[1] if action else ""
        cells = [_text(c) for c in _CELL.findall(table[cap.end() :])]
        casts = [
            CastSnap(name_raw=cells[i], position=_position(cells[i + 1]))
            for i in range(0, len(cells) - 1, 2)
            if cells[i]
        ]
        kept, failed = _checked(casts, ayes, nays)
        snap = committee(LOWER, name)
        key = snap.source_key
        committees[key] = snap
        votes.append(
            VoteSnap(
                source_key=_occurrence(seen, f"ny/{bill}/assembly/committee/{voted_on}/{key}"),
                chamber_id=LOWER,
                committee_source_key=key,
                voted_on=voted_on,
                motion=f"{name.title()}: {result_text}" if result_text else name.title(),
                motion_kind="committee",
                threshold="majority_committee",
                result="pass" if result_text.lower().startswith("favorable") else None,
                reported_counts={"aye": ayes, "nay": nays},
                casts=kept,
                count_failed=failed,
            )
        )

    floor = _FLOOR_SECTION.search(text)
    for caption_html, members in _FLOOR_BLOCK.findall(floor[1]) if floor else []:
        caption = _text(caption_html)
        voted_on = _date(caption)
        ayes, nays = _counts(caption)
        casts = [
            CastSnap(name_raw=_text(name), position=_position(vote))
            for vote, name in _MEMBER.findall(members)
        ]
        kept, failed = _checked(casts, ayes, nays)
        votes.append(
            VoteSnap(
                source_key=_occurrence(seen, f"ny/{bill}/assembly/floor/{voted_on}"),
                chamber_id=LOWER,
                voted_on=voted_on,
                motion="Assembly Vote",
                motion_kind="passage",
                threshold="majority_elected",
                result="pass" if ayes > SEATS // 2 else "fail",
                reported_counts={"aye": ayes, "nay": nays},
                casts=kept,
                count_failed=failed,
            )
        )
    return votes, list(committees.values())
