"""A cast printed by the presiding officer's title, not a name (K-259, decision 0337).

Louisiana, Maryland, New York, Rhode Island, West Virginia and other chambers print the member
in the chair as "Mr. President", "Mr. Speaker", "Madam President", "SPEAKER" or "Speaker(C)".
No name matches such a cast, and no stored table says who held the chair on a given day:
openstates/people gives a title only for the current term, with no start date, and most of
these states give none (decision 0337). So the cast is linked only when the roll itself proves
who it is:

* it is the vote's one cast left with no person after the name matcher, and it is a title;
* the vote is a floor roll call of one chamber (not a committee or joint vote), and its casts
  by position equal the counts the source reported (`counts_match`), so the title is one more
  member, not a copy of a member printed by name;
* the vote has exactly one cast for each member seated in the chamber on the vote date, and
  the chamber holds no more seated members than it has seats; and
* exactly one of those seated members is on no other cast of the vote.

Then that member is the one printed by title: every other member is accounted for by name. The
member in the chair is not always the officer elected to it (a speaker pro tempore presides,
and the speaker votes from the floor by name), and the roll shows who was in the chair on that
vote, so no office table could do better. A roll with any other unlinked cast proves nothing
and is left; it links on a later pass once the people imports store the member it names.

Writes no events (rule 5): only person, party and district on existing casts.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from kestrel_ingest.pipeline.legislators import fold

# After `fold`: "mr speaker", "madam president", "speaker c" (Texas "Speaker(C)"), "the chair",
# "president pro tem", "mr president pro tempore".
_TITLE = re.compile(
    r"^(?:the )?(?:mr|mister|madam|madame|mrs|ms)? ?"
    r"(?:speaker|president|chair|chairman|chairwoman|chairperson|presiding officer)"
    r"(?: pro tem(?:pore)?)?(?: c)?$"
)


def is_title(name_raw: str) -> bool:
    """Whether a printed cast name is a presiding officer's title and no name."""
    return bool(_TITLE.match(fold(name_raw)))


# For each vote: whether it can prove anything, its cast count, the chamber's seats, and the
# voting members seated on the vote date, with the same seating rule as the name matcher
# (`cast_names._MEMBERS`, decision 0334).
_ROLL = """
select v.id::text, v.counts_match is true and v.committee_id is null and c.kind <> 'joint'
       and v.record_kind = 'roll_call',
       (select count(*) from core.vote_casts o where o.vote_id = v.id), c.seats,
       array(select distinct r.person_id::text from core.person_roles r
               join core.people p on p.id = r.person_id and p.merged_into is null
              where r.chamber_id = v.chamber_id and r.voting
                and (r.end_date is null or r.end_date > v.voted_on)
                and (r.start_date <= v.voted_on
                     or (not r.start_known and not exists (
                           select 1 from core.person_roles o
                            where o.person_id = r.person_id and o.id <> r.id
                              and o.start_date < r.start_date
                              and coalesce(o.end_date, r.start_date) > v.voted_on))))
  from core.votes v join core.chambers c on c.id = v.chamber_id
 where v.id = any(%s::uuid[])
"""


def presiding_links(
    cur: Any,
    open_casts: Mapping[str, Iterable[tuple[str, str]]],
    linked: Mapping[str, Iterable[str]],
) -> dict[str, str]:
    """Cast id -> person id for the title casts the roll proves (module docstring).
    `open_casts`: each vote's casts with no person after the name matcher, as (cast id, printed
    name); `linked`: the people already on each vote, including the matcher's new links."""
    titled: dict[str, str] = {}
    for vote_id, casts in open_casts.items():
        left = list(casts)
        if len(left) == 1 and is_title(left[0][1]):
            titled[vote_id] = left[0][0]
    if not titled:
        return {}
    cur.execute(_ROLL, (sorted(titled),))
    found: dict[str, str] = {}
    for vote_id, provable, n_casts, seats, seated in cur.fetchall():
        members = set(seated or [])
        if not provable or int(n_casts) != len(members):
            continue
        if seats is not None and len(members) > int(seats):
            continue
        absent = members - set(linked.get(vote_id, ()))
        if len(absent) == 1:
            found[titled[vote_id]] = absent.pop()
    return found
