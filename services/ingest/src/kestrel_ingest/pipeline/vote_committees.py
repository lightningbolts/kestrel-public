"""Resolve the voting body from source fields kept on a vote (decision 0771).

The upsert, historical repair and coverage audit use the same PostgreSQL predicate.
A reference to another committee in the disposition is never the voting body.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import groupby
from typing import Any

from kestrel_ingest.pipeline.committee_refs import CommitteeRow, actor_ref, committees, resolve

# v is either the upsert's RETURNING row or a stored vote. A committee majority
# identifies the body even on a reconsideration or an amendment. South Dakota
# calls final passage "Do Pass" too (BillStatus.FullBody, decision 0185).
ACCEPT_REPORT = (
    r"|^\s*(ac|acc|accept|acceptance)\s+(of\s+)?"
    r"(maj|min|majority|minority|otp|ontp|ought|rep|report)\b"
)
# Maine's roll call service publishes floor roll calls only (me-legislature, every one of
# its 1,542 on 2026-12-14 had at least 29 members voting).
FLOOR_SOURCE = "^rollcall/"
FLOOR_MOTION = (
    r"\b(committee of the whole|conference committee report|discharg(e|ed|ing)"
    r"|withdraw(al|n)? .*committee|motion to (re[- ]?refer|recommit))\b"
    r"|^\s*((motion|move|moved) (to )?)?(re[- ]?refer|recommit|refer)\b"
    # The chamber taking up a committee's report: Maine's "Acc Maj OTP as Amended Rep",
    # Vermont's and Iowa's "Shall the ...?" questions (full-chamber tallies, 2026-12-14).
    + ACCEPT_REPORT
    + r"|^\s*shall the\b"
)
COMMITTEE_MOTION = (
    r"^\s*committee vote\b|\b(sub)?committee\s*:|\bcommittee(\(s\))? (on .+ )?recommend"
    r"|\brecommended for passage\b|\breported (favorabl|out of committee|from )"
    r"|\bfailed (to report|in s/c)|\bin (sub)?committee\b"
    r"|^\s*(un)?favorable( with .*)? \(.*(sub)?committee\)"
    r"|\brecommended by (joint )?committee on\b"
    r"|\b(do (not )?pass)\b"
)
# PostgreSQL spells the word boundary \y. Only these fixed expressions enter SQL.
_FLOOR = FLOOR_MOTION.replace(r"\b", r"\y")
_COMMITTEE = COMMITTEE_MOTION.replace(r"\b", r"\y")
COMMITTEE_VOTE = rf"""
v.record_kind <> 'committee_report' and (
  v.threshold = 'majority_committee'
  or (
    v.motion !~* '{_FLOOR}'
    and v.source_key !~ '^ca-leginfo:[^:]+:[AS]FLOOR[|]|^co-leg:bill_votes:|^hi-capitol:.*:floor:'
    and v.source_key !~ '{FLOOR_SOURCE}'
    and (
      v.motion_kind = 'committee'
      or (
        v.source_key !~ '^sd-legislature/|^mt-legmt/'
        -- Montana's floor second reading is "Do Pass" too, with the whole chamber voting.
        and v.chamber_id !~ '^mt-'
        and v.motion !~* '^(second|third|2nd|3rd) reading'
        and not (v.chamber_id in ('sd-lower','sd-upper') and v.motion_kind = 'passage'
                 and v.motion ~* '^do pass( amended)?[.]?$')
        and v.motion ~* '{_COMMITTEE}'
      )
      -- Older Illinois rows kept the printed committee name but lost the file URL.
      or (v.chamber_id in ('il-lower','il-upper') and exists (
          select from core.committees il where il.chamber_id = v.chamber_id
            and lower(il.name) = regexp_replace(lower(v.motion), ', amendment [0-9]+$', '')
      ))
    )
  )
)
"""

# The chamber accepting a committee's report is floor business. Before 0771 Maine's 836 such
# roll calls took the bill's last referral (0308) and left the floor list.
FLOOR_LINKED = (
    "v.committee_id is not null and v.removed_at is null and v.record_kind = 'roll_call'"
    f" and (v.motion ~* '{ACCEPT_REPORT[1:].replace(chr(92) + 'b', chr(92) + 'y')}'"
    f" or v.source_key ~ '{FLOOR_SOURCE}')"
)


def unlink_floor_votes(
    cur: Any, jurisdiction_id: str, scope: str = "", extra: tuple[Any, ...] = ()
) -> int:
    """Clear the committee of this jurisdiction's floor roll calls that accept a committee's
    report. In place: no events, casts or hashes change."""
    from kestrel_ingest.pipeline.commit import clear_vote_committees

    return clear_vote_committees(cur, jurisdiction_id, f"{FLOOR_LINKED} {scope}", extra)


# A separate marker per chamber keeps the roll call and all its casts visible.
# Never include one in the set of real committees eligible for a name match.
UNRESOLVED = "unresolved-vote:"
NEEDS_LINK = f"""(v.committee_id is null or v.committee_id in (
  select id from core.committees where starts_with(source_key, '{UNRESOLVED}')
)) and v.removed_at is null and ({COMMITTEE_VOTE})"""

_HAWAII = {"WAM": "Ways and Means", "AGR": "Agriculture", "JDC": "Judiciary"}


def vote_ref(chamber: str, key: str, motion: str) -> str | None:
    """The committee that voted, never the destination of a referral."""
    if chamber.startswith("hi-"):
        if key.startswith("hi-capitol:"):
            return key.split(":")[-2]
        match = re.search(r"committee(?:\(s\))? on\s+(.+?)\s+recommend", motion, re.I)
        if match:
            # Joint meetings can print a separate tally for each committee.
            code = re.search(r"\(([A-Z0-9]{2,6})\)\.?$", motion)
            return code[1] if code else match[1]
    match = re.match(r"committee vote\s*\((.+?)\)\s*:", motion, re.I)
    if match:
        return match[1]
    if chamber.startswith("wy-"):
        match = re.match(r"[HSJ]\d{2}\s*-\s*([^:]+):", motion, re.I)
        if match:
            return match[1].strip()
    if chamber.startswith("il-") and not re.search(COMMITTEE_MOTION, motion, re.I):
        return re.sub(r", amendment \d+$", "", motion, flags=re.I)
    if chamber.startswith("fl-"):
        match = re.search(r"\(([^()]+)\)\s*$", motion)
        if match:
            return match[1]
    if chamber.startswith("wi-"):
        match = re.search(r"\bby ((?:Joint )?Committee on .+?)(?:, |$)", motion, re.I)
        if match:
            return match[1]
    prefix, colon, _ = motion.partition(":")
    if colon and prefix.lower() not in ("from committee", "committee", "committee vote"):
        if chamber.startswith(("sd-", "md-")) or prefix.lower().endswith("committee"):
            return prefix.strip()
    return actor_ref(motion)


def named_committee(ref: str, rows: Sequence[CommitteeRow], chamber: str) -> str | None:
    """Only this chamber can supply a named vote. A joint tally is not its first code."""
    if chamber.startswith("hi-") and re.search(r"[/,]", ref):
        return None
    own = [c for c in rows if c.chamber_id == chamber]
    if chamber.startswith("hi-") and ref in _HAWAII:
        if not any(c.short_name and c.short_name.upper() == ref for c in own):
            ref = _HAWAII[ref]
    return resolve(ref, own, chamber)


# CA's source key retains the bill (first eight digits = session years) and
# location. Its lookup table is the recorded pubinfo mirror, even after os rotates.
# A single same-day report can identify the voting committee. A same-day
# referral alone points forward and is excluded (decision 0308).
_EVIDENCE = f"""
select v.session_id::text, ch.jurisdiction_id, v.chamber_id, v.id::text, v.source_key, v.motion,
       v.committee_id::text,
       coalesce(nullif(loc.value->>'long_description', ''), loc.value->>'description'),
       (select case when count(distinct a.committee_id) = 1 then min(a.committee_id::text) end
          from core.bill_actions a join core.committees b on b.id = a.committee_id
         where b.chamber_id = v.chamber_id and a.bill_id = v.bill_id
           and a.chamber_id = v.chamber_id and a.removed_at is null
           and a.acted_on = v.voted_on and not ('referral-committee' = any(a.classification))
           and a.classification && array['committee-passage', 'committee-passage-favorable',
                                        'committee-passage-unfavorable', 'committee-failure']),
       (select a.committee_id::text
          from core.bill_actions a join core.committees b on b.id = a.committee_id
         where b.chamber_id = v.chamber_id and a.bill_id = v.bill_id
           and a.chamber_id = v.chamber_id and a.removed_at is null
           and a.acted_on < v.voted_on
           and 'referral-committee' = any(a.classification)
         order by a.acted_on desc, a.ordinal desc limit 1)
  from core.votes v join core.chambers ch on ch.id = v.chamber_id
  left join ingest.ca_pubinfo_codes loc on starts_with(v.source_key, 'ca-leginfo:')
    and loc.kind = 'location' and loc.value->>'type' = 'B'
    and loc.code = left(split_part(v.source_key, ':', 2), 8) || '/' ||
                   split_part(split_part(v.source_key, ':', 3), '|', 1)
 where v.id = any(%s::uuid[]) and {NEEDS_LINK}
 order by v.session_id, v.chamber_id, v.id
 for update of v
"""


def _unresolved(cur: Any, jurisdiction: str, chamber: str) -> str:
    key = UNRESOLVED + chamber
    cur.execute("select id::text from core.committees where source_key = %s", (key,))
    row = cur.fetchone()
    if row:
        return str(row[0])
    from kestrel_ingest.pipeline.commit import add_unresolved_committee

    return add_unresolved_committee(cur, jurisdiction, chamber, key)


def link_vote_committees(
    cur: Any, vote_ids: Sequence[Any], refs: dict[str, str] | None = None
) -> int:
    """Resolve one batch inside the normalizer transaction. No events or cast changes."""
    if not vote_ids:
        return 0
    cur.execute(_EVIDENCE, ([str(v) for v in vote_ids],))
    changes: dict[str, str] = {}
    markers: dict[str, str] = {}
    for (session, jur, chamber), group in groupby(cur.fetchall(), key=lambda r: tuple(r[:3])):
        rows = committees(cur, jur, session)
        names: dict[str, str | None] = {}
        for _, _, _, vid, key, motion, old, location, report, prior in group:
            ref = (refs or {}).get(key) or location or vote_ref(chamber, key, motion)
            if ref:
                if ref not in names:
                    names[ref] = named_committee(ref, rows, chamber)
                match = names[ref]
            else:
                match = report or prior
            if not match:
                if old:
                    continue
                if chamber not in markers:
                    markers[chamber] = _unresolved(cur, jur, chamber)
                match = markers[chamber]
            if match != old:
                changes[vid] = match
    if not changes:
        return 0
    from kestrel_ingest.pipeline.commit import set_vote_committees

    return set_vote_committees(cur, changes)
