"""Washington bill history lines: merging the source's copies, chamber, and classification.

GetLegislativeStatusChangesByBillNumber repeats a bill's history once per version label
(HB 1710, SHB 1710, ..., E3SHB 1710), and each copy holds an overlapping slice. `merge`
rebuilds the one history. The lines carry no chamber, so `annotate` follows the bill between
chambers from the lines themselves. Both rules are recorded in decision 0003.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from kestrel_ingest.snapshot import ActionClass, ActionSnap

LOWER, UPPER = "wa-lower", "wa-upper"


@dataclass(frozen=True)
class Line:
    acted_on: date
    text: str


def _contains(seq: list[str], part: list[str]) -> bool:
    n = len(part)
    return any(seq[i : i + n] == part for i in range(len(seq) - n + 1))


def merge(blocks: Sequence[Sequence[Line]]) -> list[Line]:
    """One history from the per-version copies.

    Within each day, a later copy either repeats a run of lines already seen, or starts with
    the tail of what is already there and adds the lines after it. So per day: skip a copy that
    is a contiguous run of the merged lines; otherwise find the longest overlap between the end
    of the merged lines and the start of the copy, and append the rest.
    """
    days: dict[date, list[str]] = {}
    for block in blocks:
        per_day: dict[date, list[str]] = {}
        for line in block:
            per_day.setdefault(line.acted_on, []).append(line.text)
        for day, texts in per_day.items():
            merged = days.setdefault(day, [])
            if _contains(merged, texts):
                continue
            overlap = 0
            for k in range(min(len(merged), len(texts)), 0, -1):
                if merged[-k:] == texts[:k]:
                    overlap = k
                    break
            merged.extend(texts[overlap:])
    return [Line(day, text) for day in sorted(days) for text in days[day]]


_COMMITTEE_REPORT = re.compile(r"^[A-Z][A-Z&]{0,7} - (Majority|Minority|Executive action)")
_REPORT_ACRONYM = re.compile(r"^([A-Z][A-Z&]{0,7}) - ")
_REFERRAL = re.compile(r"(?:\b[Rr]eferred to|^And refer to) (?P<name>[^.()]+?)\s*(?:\(.*\))?\.?$")


def committee_ref(text: str, previous: str | None = None) -> str | None:
    """The committee a history line names, as the line names it (decision 0118).

    A committee report or executive action starts with the committee's acronym
    ('TR - Majority; do pass.' -> 'TR'). A referral ends with its name ('First reading,
    referred to Transportation.' -> 'Transportation'), with any note in parentheses dropped.
    A 'Minority; ...' line is the second half of the report just before it, so it takes
    `previous`, that line's ref, even past an 'And refer to ...' line between them. WSLWS
    history carries no committee id, so this text is all there is; the committer matches it to
    a committee."""
    if _COMMITTEE_REPORT.match(text) and (m := _REPORT_ACRONYM.match(text)):
        return m.group(1)
    if text.startswith("Minority;"):
        return previous
    if m := _REFERRAL.search(text):
        return m.group("name").strip() or None
    return None


_PASSAGE = re.compile(
    r"^(Third reading, (passed|adopted)|Passed final passage|Final passage|Adopted\.|Confirmed)"
)
_FAILURE = re.compile(r"^(Third reading, failed|Final passage failed|Failed to pass)")
_CHAMBER_START = re.compile(r"^(House|Senate)\b")
_RETURNED_TO = re.compile(r"returned to (House|Senate) Rules")
_EXECUTIVE = re.compile(r"^(Governor |Chapter \d|Effective date|Delivered to Governor)")


def classify(text: str, first_in_origin: bool) -> tuple[ActionClass, ...]:
    c: list[ActionClass] = []
    if text.startswith("Prefiled for introduction"):
        c.append("filing")
    if re.match(r"^(First reading|Read first time|First Reading|Introduced\.)", text):
        if first_in_origin:
            c.append("introduction")
        c.append("reading-1")
    if re.search(r"\b[Rr]eferred to\b|\bAnd refer to\b", text):
        c.append("referral-committee")
    if m := _COMMITTEE_REPORT.match(text):
        rest = text[m.end(1) :]
        if m.group(1) == "Majority" and re.match(
            r"^; (do pass|do confirm|without recommendation)", rest
        ):
            c.append("committee-passage")
        elif m.group(1) == "Majority" and rest.startswith("; do not pass"):
            c.append("committee-failure")
        elif m.group(1) == "Majority" and "substitute bill be substituted, do pass" in rest:
            c.append("committee-passage")
    if re.match(r"^Placed on second reading|^Rules Committee relieved.*second reading", text):
        c.append("reading-2")
    if _PASSAGE.match(text):
        c.append("passage")
    if _FAILURE.match(text):
        c.append("failure")
    if re.search(r"concurred in", text) and "refuses" not in text:
        c.append("concurrence")
    if re.match(r"^(Floor|Committee) amendment\(s\) adopted", text):
        c.append("amendment-passage")
    if text.startswith("Delivered to Governor"):
        c.append("executive-receipt")
    if re.match(r"^Governor signed", text):
        c.append("executive-signature")
    if re.match(r"^Governor partially vetoed", text):
        c.extend(["executive-signature", "executive-veto-line-item"])
    if re.match(r"^Governor vetoed", text):
        c.append("executive-veto")
    if re.search(r"without (the )?Governor'?s signature", text):
        c.append("became-law")
    if re.search(r"notwithstanding the (Governor's )?veto|[Vv]eto overridden", text):
        c.append("veto-override-passage")
    if re.search(r"will be reconsidered|^Reconsidered", text):
        c.append("reconsideration")
    if text.startswith("Filed with Secretary of State"):
        c.append("filing")
    return tuple(dict.fromkeys(c))


def annotate(lines: Sequence[Line], origin: str | None) -> list[ActionSnap]:
    """Chamber, actor, and classification for each merged line.

    The bill starts in its origin chamber. After it passes a chamber, the next first reading
    is in the other chamber. A line that begins with "House" or "Senate" (concurrence,
    refusal, Rules files) or names "returned to House/Senate Rules" happened in that chamber,
    and the bill is there afterwards. "Speaker signed" is the House and "President signed" the
    Senate. Governor, chapter, and effective date lines are the executive, with no chamber.
    """
    current = origin
    passed_here = False
    introduced = False
    last_ref: str | None = None  # the last report line's committee, for 'Minority;'
    actions: list[ActionSnap] = []
    for line in lines:
        text = line.text
        chamber = current
        actor = "chamber"
        if _EXECUTIVE.match(text):
            chamber, actor = None, "executive"
        elif text.startswith("Filed with Secretary of State"):
            chamber, actor = None, "other"
        elif text == "Speaker signed.":
            chamber = LOWER
        elif text == "President signed.":
            chamber = UPPER
        elif m := (_CHAMBER_START.match(text) or _RETURNED_TO.search(text)):
            chamber = LOWER if m.group(1) == "House" else UPPER
            if chamber != current:
                passed_here = False
            current = chamber
        elif re.match(r"^(First reading|Read first time|First Reading)", text) and passed_here:
            current = UPPER if current == LOWER else LOWER
            chamber = current
            passed_here = False
        if _COMMITTEE_REPORT.match(text) or text.startswith(("Minority;", "And refer to")):
            actor = "committee"
        first_in_origin = not introduced and chamber == origin and chamber is not None
        classes = classify(text, first_in_origin)
        if "introduction" in classes:
            introduced = True
        if "passage" in classes and chamber == current:
            passed_here = True
        ref = committee_ref(text, last_ref) if chamber is not None else None
        if actor == "committee" and _REPORT_ACRONYM.match(text):
            last_ref = ref
        actions.append(
            ActionSnap(
                acted_on=line.acted_on,
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=text,
                classification=classes,
                committee_ref=ref,
            )
        )
    return actions


def stored_refs(rows: Sequence[tuple[object, str | None, str, str]]) -> list[str | None]:
    """`committee_ref` for stored actions, as `annotate` gives it at parse time: `rows` are one
    bill's (action id, chamber, actor, description) in display order, so a 'Minority;' line
    takes the report line before it (decision 0118)."""
    out: list[str | None] = []
    last: str | None = None
    for _id, chamber, actor, text in rows:
        ref = committee_ref(text, last) if chamber is not None else None
        if actor == "committee" and _REPORT_ACRONYM.match(text):
            last = ref
        out.append(ref)
    return out
