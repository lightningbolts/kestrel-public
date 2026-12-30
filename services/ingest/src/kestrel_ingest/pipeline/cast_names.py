"""Link roll-call casts to members by name, when no id linked them (K-172, decision 0267).

The name matcher is `pipeline.legislators`, shared with bill sponsors (K-225, decision 0306).

A cast is linked first by an id: the snapshot's own person, the Open States voter id, or the
source's member id. Many scrapers give no voter id, so those casts stayed without a person and
every per-member vote figure (unity, missed votes, the score map) missed them. This module is
the one fallback for every source: it matches each unlinked cast's name against the members
seated in the vote's chamber on the vote date (`core.person_roles`), with accents and case
folded. It tries these forms, in order, and links only when exactly one member fits:

1. full name, ignoring middle names and initials and suffixes (Jr., Sr., III): "Arthur Orr",
   "Bobby D. Singleton", "James Manning Jr.", "Wendy Ellen N Thomas";
2. "Last, First": "Stone, Jeff";
3. family name alone, when exactly one sitting member has it: "Bjorkman", "WEBB of Durham",
   "Rep Neron";
4. family name and first initial: "C. Wilson", "Jones, M", "Smith G";
5. the Congress form "Last (P-ST)": family name, party initial, and state; "XX" is a territory
   delegate, and a member whose ended House role stores no state is tried after the state's;
6. a middle name or initial, or a nickname in parentheses, quotes, or the nickname table:
   "C. Todd Gilbert", "Kerry (Bubba) Underwood", "Bill Ohm" for William Ohm, "Mike McLane" for
   Michael McLane (decision 0332).

A family name of several words printed alone ("Van Hollen (D-MD)", "Avila Farias") is tried
whole first, and a district in parentheses ("Crane(12)", Idaho) narrows the members to that
district's; a family name of two words may be printed as one of them ("Perez" for
Gluesenkamp Perez) when no family name fits whole.

A cast printed by the presiding officer's title ("Mr. President", "Speaker(C)") links to the one
seated member the rest of a complete roll leaves out (`pipeline.presiding`, decision 0337).

A cast that names no one ("7:56 a.m.", no letter at all) is deleted, and a cast a source printed
for several members ("Brinks Camilleri Cavanagh Chang", each word one seated member's family
name, no member fitting the whole name) becomes one linked cast per member; the votes either
changes are counted again (K-338, decision 0410).

A person is never put twice on one vote: a member two casts match, or one already linked on
the vote, is linked to neither. Linked casts then take party and district from the member's
role (`commit.fill_cast_roles`, decision 0053).

    python -m kestrel_ingest.pipeline.cast_names [--dry-run] [state ...]

relinks the casts already stored (all states, or the ones named), vote by vote, committing as
it goes. It writes no events and no deliveries: it only sets person_id, party, and district on
existing casts. Production runs it on the worker, never from a laptop (rule 24).
"""

from __future__ import annotations

import os
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Any

# The matcher itself is shared with sponsors (K-225, decision 0306).
from kestrel_ingest.pipeline.legislators import (
    CastName,
    Member,
    candidates,
    fold,
    match_vote,
    member,
    not_a_name,
    parse,
    split_members,
)
from kestrel_ingest.pipeline.presiding import presiding_links

__all__ = ["CastName", "Member", "candidates", "fold", "link_cast_names", "match_vote", "parse"]


# --- database ---------------------------------------------------------------------------------

# Members seated on the date in the vote's chamber, or, for a joint vote, in any chamber of the
# jurisdiction. The state is the seat's state for Congress: a senator's seat label ('SC, Class
# 2') or a representative's district code ('NV-2'). A role whose start the source did not give
# (start_known false, decision 0334) also counts before its stored start, back to the end of the
# member's earlier role: Alabama's Barbara Boyd has one House role stored from 2025-01-01 and
# has served since 1994.
#
# The members depend only on the vote's chamber and date, so they are read once per (chamber,
# date), not once per vote: a session's votes of one day share one roster (K-707, decision
# 0688). Each vote still gets the same members, in the same order.
_MEMBERS = """
select distinct on (u.chamber_id, u.voted_on, p.id) u.chamber_id, u.voted_on, p.id::text,
       p.full_name, p.given_name,
       p.family_name, r.party, upper(coalesce(substring(r.seat_label from '^([A-Za-z]{2}),'),
       substring(d.code from '^([A-Za-z]{2})-'))), d.code,
       array(select o.name from core.person_other_names o where o.person_id = p.id)
  from unnest(%s::text[], %s::date[]) as u(chamber_id, voted_on)
  join core.chambers vc on vc.id = u.chamber_id
  join core.chambers c on c.id = u.chamber_id
       or (vc.kind = 'joint' and c.jurisdiction_id = vc.jurisdiction_id)
  join core.person_roles r on r.chamber_id = c.id
       and (r.end_date is null or r.end_date > u.voted_on)
       and (r.start_date <= u.voted_on
            or (not r.start_known and not exists (
                  select 1 from core.person_roles o
                   where o.person_id = r.person_id and o.id <> r.id
                     and o.start_date < r.start_date
                     and coalesce(o.end_date, r.start_date) > u.voted_on)))
  join core.people p on p.id = r.person_id and p.merged_into is null
  left join core.districts d on d.id = r.district_id
 order by u.chamber_id, u.voted_on, p.id, r.start_date desc
"""

# Only the casts of votes with a cast that has no person: a vote whose casts are all linked has
# nothing to link, split, or drop (every one of those starts from a cast with no person), so
# its casts are not read (K-707, decision 0688). Through the index of unlinked casts. Each row
# carries its vote's chamber and date, which `_MEMBERS` is keyed by, so they cost no statement
# of their own (a round trip on a changed bill, decision 0364).
_CASTS = """
select c.vote_id, c.id::text, c.name_raw, c.person_id::text, c.position, v.chamber_id,
       v.voted_on
  from core.vote_casts c join core.votes v on v.id = c.vote_id
 where c.vote_id in (select u.vote_id from core.vote_casts u
                      where u.vote_id = any(%s::uuid[]) and u.person_id is null)
"""


def _splits(
    rows: list[tuple[str, str, str | None, str]],
    members: Sequence[Member],
    blocked: AbstractSet[str] = frozenset(),
) -> tuple[set[str], dict[str, list[tuple[str, str]]]]:
    """Cast id -> the members it names, for one vote's casts printed for several members
    (`legislators.split_members`, K-338, decision 0410). `rows` are the vote's casts (id,
    printed name, person, position). A cast already linked splits only when its person is one
    of the names, and keeps that person. A member who is on the vote already, whom two casts
    name, or who is `blocked` (another cast's name fits them) is in no split. The source's
    counts do not decide: Open States counted Michigan's printed lines, so they hold the same
    error; when the split casts disagree with them, the vote's count check says so. Also
    returns the ids of every cast printed that way, split or not: none of them is one
    member."""
    found: dict[str, list[tuple[str, str]]] = {}
    for cast_id, name, person_id, _ in rows:
        parts = split_members(name, members)
        if parts is None:
            continue
        if person_id is not None:
            if person_id not in {p for _, p in parts}:
                continue
            parts = sorted(parts, key=lambda part: part[1] != person_id)  # its person first
        found[cast_id] = parts
    if not found:
        return set(), {}
    on_vote = Counter(p for cast_id, _, p, _ in rows if p is not None and cast_id not in found)
    named = Counter(p for parts in found.values() for _, p in parts)
    out = {
        cast_id: parts
        for cast_id, parts in found.items()
        if not any(on_vote[p] or named[p] > 1 or p in blocked for _, p in parts)
    }
    return set(found), out


def link_cast_names(
    cur: Any,
    vote_ids: Sequence[Any],
    *,
    dry_run: bool = False,
    fresh: AbstractSet[str] = frozenset(),
) -> int:
    """Link these votes' casts that have no person, by name (module docstring), and fill their
    party and district. A cast that names no one is deleted, and a cast printed for several
    members becomes one cast per member (K-338, decision 0410); the votes those change are
    counted again (`commit.recount_votes`; `fresh` holds the votes the caller wrote in this
    transaction from the source's copy, whose check the recount is). Returns the casts linked,
    added, or deleted (with `dry_run`, that would be)."""
    from kestrel_ingest.pipeline.commit import (
        drop_cast_rows,
        recount_votes,
        set_cast_people,
        split_cast_rows,
    )

    ids = [str(v) for v in vote_ids]
    if not ids:
        return 0
    cur.execute(_CASTS, (ids,))
    rows: dict[str, list[tuple[str, str, str | None, str]]] = defaultdict(list)
    drops: list[str] = []
    changed_votes: set[str] = set()
    day_of: dict[str, tuple[str, Any]] = {}  # vote -> (chamber, date)
    for vote_id, cast_id, name_raw, person_id, position, chamber, on in cur.fetchall():
        vote_id = str(vote_id)
        day_of[vote_id] = (str(chamber), on)
        if person_id is None and not_a_name(name_raw):
            drops.append(cast_id)
            changed_votes.add(vote_id)
            continue
        rows[vote_id].append((cast_id, name_raw, person_id, position))
    open_votes = sorted(v for v, casts in rows.items() if any(c[2] is None for c in casts))
    links: list[tuple[str, str]] = []
    splits: dict[str, list[tuple[str, str]]] = {}
    if open_votes:
        days = sorted({day_of[v] for v in open_votes})
        cur.execute(_MEMBERS, ([d[0] for d in days], [d[1] for d in days]))
        by_day: dict[tuple[str, Any], list[Member]] = defaultdict(list)
        for chamber, on, pid, full, given, family, party, state, code, others in cur.fetchall():
            by_day[(str(chamber), on)].append(
                member(pid, full, given, family, party, state, code, others)
            )
        left: dict[str, list[tuple[str, str]]] = {}
        taken: dict[str, set[str]] = {}
        for vote_id in open_votes:
            casts = rows[vote_id]
            day = day_of.get(vote_id)
            pool = list(by_day.get(day, [])) if day is not None else []
            on_vote = {c[2] for c in casts if c[2] is not None}
            shaped, split = _splits(casts, pool)
            # A cast printed as several members is never matched whole: "Santana Shink" is not
            # Sue Shink by her initial. A member another cast's name fits is in no split.
            unlinked = [(c[0], c[1]) for c in casts if c[2] is None and c[0] not in shaped]
            found = match_vote(unlinked, pool, on_vote)
            if split and set(found.values()) & {p for ps in split.values() for _, p in ps}:
                _, split = _splits(casts, pool, set(found.values()))
            mine = {p for parts in split.values() for _, p in parts}
            links.extend(found.items())
            splits.update(split)
            if split:
                changed_votes.add(vote_id)
            taken[vote_id] = on_vote | mine | set(found.values())
            left[vote_id] = [c for c in unlinked if c[0] not in found]
        # A cast printed by the presiding officer's title, when the roll proves who it is (K-259).
        links.extend(presiding_links(cur, left, taken).items())
    if dry_run:
        return len(links) + sum(len(p) for p in splits.values()) + len(drops)
    done = drop_cast_rows(cur, drops)
    if splits:
        done += len(splits) + split_cast_rows(cur, list(splits.items()))
    if changed_votes:
        recount_votes(cur, sorted(changed_votes), fresh=fresh)
    return done + (set_cast_people(cur, links) if links else 0)


US_ID = "ocd-jurisdiction/country:us/government"
RELINK_BATCH = 500  # votes per statement and commit

_OPEN_VOTES = """
select distinct c.vote_id from core.vote_casts c
  join core.votes v on v.id = c.vote_id
  join core.chambers ch on ch.id = v.chamber_id
 where c.person_id is null
   and (%s::text is null or ch.jurisdiction_id = %s)
"""


def relink_stored(conn: Any, jurisdiction_id: str | None, *, dry_run: bool = False) -> int:
    """Link every stored cast with no person, by name, in one jurisdiction (or all),
    committing each batch. Writes no events. Returns the casts linked (or, dry, that would be)."""
    cur = conn.cursor()
    cur.execute(_OPEN_VOTES, (jurisdiction_id, jurisdiction_id))
    votes = sorted(str(r[0]) for r in cur.fetchall())
    conn.commit()
    total = 0
    for i in range(0, len(votes), RELINK_BATCH):
        total += link_cast_names(conn.cursor(), votes[i : i + RELINK_BATCH], dry_run=dry_run)
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    return total


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.db import connect
    from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS

    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args
    states = [a.lower() for a in args if a != "--dry-run"]
    unknown = [s for s in states if s not in JURISDICTIONS and s != "us"]
    if unknown:
        print(f"usage: cast_names [--dry-run] [state ...]; unknown: {unknown}", file=sys.stderr)
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    # A session-level timeout for the whole run, so this keeps the session pooler (decision 0340).
    conn = connect(url, session=True)
    try:
        conn.cursor().execute("set statement_timeout = '10min'")
        conn.commit()
        targets: list[tuple[str, str | None]] = [
            (s, US_ID if s == "us" else JURISDICTIONS[s].id) for s in states
        ] or [("all", None)]
        for label, jid in targets:
            print(label, relink_stored(conn, jid, dry_run=dry_run), flush=True)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
