"""Who each sitting member votes most and least like, into ml.member_vote_pairs (K-958,
docs/decisions/0860-connections-votes.md).

The connections explorer answers "who votes like them?" from these rows, so no page ever joins
one member's casts to another's. The rules, in full in the decision:

- A chamber's figures come from its newest session with at least MIN_COMPARED contested floor
  roll calls. Contested: at least one in ten of the aye and nay votes was on the losing side.
  Unanimous votes make everyone look alike, so they never count.
- Two members are compared on the contested roll calls where both voted aye or nay. Paired,
  excused, absent, and present never count, and neither does a committee's vote.
- Only sitting members, each in the chamber they sit in now: a member who moved chambers is
  compared on the new chamber's roll calls alone.
- A member's party is the one on their newest contested roll call, as the source printed it.
  Independents and nonpartisans have no other party to cross to, so they are in no cross-party row.

Each roll call is one row of the read, with its members as short numbers, and the comparison is a
bitwise AND per pair in Python: 435 members on 1,500 roll calls take about a second. SQL never
joins the casts to themselves. Only rows that differ are written.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from kestrel_ml.dashboards.sessions import session_start

# The fewest contested roll calls two members must share, and a session must have.
MIN_COMPARED = 20
CLOSEST = 5
CROSS_PARTY = 5
FURTHEST = 3

# The roll calls whose casts one statement reads, as in the vote count (decision 0378).
PAIR_BATCH = 1000
# A chamber whose newest sessions have few contested votes looks back this many sessions.
SESSIONS_BACK = 4

# One row per roll call and party: which sitting members (by their number in the given list) voted
# aye and nay. The tenth is taken over every aye and nay, linked to a person or not.
CASTS_SQL = """
with m as materialized (
  select id, n from unnest(%s::uuid[]) with ordinality as t(id, n)
), x as (
  select c.vote_id, c.party_at_vote as party,
         count(*) filter (where c.position = 'aye') as aye,
         count(*) filter (where c.position = 'nay') as nay,
         string_agg(m.n::text, ',') filter (where c.position = 'aye') as ayes,
         string_agg(m.n::text, ',') filter (where c.position = 'nay') as nays
    from core.vote_casts c left join m on m.id = c.person_id
   where c.vote_id = any(%s::uuid[]) and c.position in ('aye', 'nay')
   group by c.vote_id, c.party_at_vote
), y as (
  select x.*, sum(aye) over (partition by vote_id) as total_aye,
         sum(nay) over (partition by vote_id) as total_nay
    from x
)
select vote_id::text, party, ayes, nays from y
 where least(total_aye, total_nay) * 10 >= total_aye + total_nay
"""

# A chamber's standing floor roll calls of one session, newest first.
VOTES_SQL = """
select v.id::text from core.votes v
 where v.session_id = %s and v.chamber_id = %s
   and v.removed_at is null and v.record_kind = 'roll_call' and v.committee_id is null
 order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
"""

SITTING_SQL = """
select distinct on (r.person_id) r.person_id::text, r.chamber_id
  from core.person_roles r join core.chambers c on c.id = r.chamber_id
 where c.jurisdiction_id = %s
   and r.start_date <= current_date and (r.end_date is null or r.end_date > current_date)
 order by r.person_id, r.start_date desc, r.chamber_id
"""

# Write one chamber's pairs over the stored ones: only rows that differ (decision 0689).
SYNC_SQL = """
with x as materialized (
  select * from unnest(%s::uuid[], %s::uuid[], %s::int[], %s::int[], %s::text[], %s::int[])
    as t(person_id, other_id, same, compared, kind, rank)
),
gone as (
  delete from ml.member_vote_pairs m
   where m.jurisdiction_id = %s and m.chamber_id = %s
     and not (m.session_id is not distinct from %s::uuid
              and exists (select from x where x.person_id = m.person_id and x.kind = m.kind
                             and x.rank = m.rank))
  returning 1
),
fresh as (
  insert into ml.member_vote_pairs as p (person_id, other_id, session_id, chamber_id,
                                         jurisdiction_id, same, compared, kind, rank)
  select x.person_id, x.other_id, %s::uuid, %s, %s, x.same, x.compared, x.kind, x.rank from x
  on conflict (person_id, session_id, kind, rank) do update
     set other_id = excluded.other_id, chamber_id = excluded.chamber_id,
         jurisdiction_id = excluded.jurisdiction_id, same = excluded.same,
         compared = excluded.compared
   where (p.other_id, p.chamber_id, p.jurisdiction_id, p.same, p.compared)
         is distinct from (excluded.other_id, excluded.chamber_id, excluded.jurisdiction_id,
                           excluded.same, excluded.compared)
  returning 1
)
select (select count(*) from gone) + (select count(*) from fresh)
"""


# The members the count above compared, kept so the next refresh sees who joined or left.
ROSTER_SQL = """
insert into ml.member_pair_rosters as r (chamber_id, jurisdiction_id, people)
values (%s, %s, %s::uuid[])
on conflict (chamber_id) do update
   set jurisdiction_id = excluded.jurisdiction_id, people = excluded.people
 where (r.jurisdiction_id, r.people) is distinct from (excluded.jurisdiction_id, excluded.people)
"""


@dataclass(frozen=True)
class RollCall:
    """One contested roll call's votes from one party: member numbers, from 0."""

    vote: str
    party: str | None
    ayes: Sequence[int]
    nays: Sequence[int]


@dataclass(frozen=True)
class Pair:
    person: int
    other: int
    same: int
    compared: int
    kind: str
    rank: int


def party_side(party: str | None) -> str | None:
    """One word per party, so 'Democratic' and 'Democrat' are one; None for an independent."""
    p = (party or "").strip().lower()
    if not p or p.startswith(("independent", "nonpartisan", "no party")):
        return None
    if p.startswith("dem"):
        return "dem"
    if p.startswith("rep"):
        return "rep"
    return p


def rank_pairs(members: int, calls: Sequence[RollCall], votes: Sequence[str]) -> list[Pair]:
    """Every member's closest, closest from another party, and furthest. `votes` is the contested
    roll calls newest first."""
    at = {v: i for i, v in enumerate(votes)}
    size = len(votes) // 8 + 1
    aye = [bytearray(size) for _ in range(members)]
    nay = [bytearray(size) for _ in range(members)]
    # The newest roll call each member voted on, and the party printed there.
    newest: list[tuple[int, str | None] | None] = [None] * members
    for call in calls:
        i = at[call.vote]
        byte, bit = i >> 3, 1 << (i & 7)
        for voters, side in ((call.ayes, aye), (call.nays, nay)):
            for m in voters:
                side[m][byte] |= bit
                seen = newest[m]
                if call.party is not None and (seen is None or i < seen[0]):
                    newest[m] = (i, call.party)
    party = [party_side(n[1]) if n else None for n in newest]
    a = [int.from_bytes(b, "little") for b in aye]
    n = [int.from_bytes(b, "little") for b in nay]
    voted = [x | y for x, y in zip(a, n, strict=True)]

    shared: list[list[tuple[float, int, int, int]]] = [[] for _ in range(members)]
    for p in range(members):
        if voted[p].bit_count() < MIN_COMPARED:
            continue
        ap, np, vp = a[p], n[p], voted[p]
        for o in range(p + 1, members):
            compared = (vp & voted[o]).bit_count()
            if compared < MIN_COMPARED:
                continue
            same = (ap & a[o]).bit_count() + (np & n[o]).bit_count()
            rate = same / compared
            shared[p].append((rate, compared, o, same))
            shared[o].append((rate, compared, p, same))

    out: list[Pair] = []
    for p, others in enumerate(shared):
        # The most alike first; between equals the pair with more roll calls, then the list's order.
        others.sort(key=lambda r: (-r[0], -r[1], r[2]))
        closest = others[:CLOSEST]
        mine = party[p]
        cross = [r for r in others if mine and party[r[2]] and party[r[2]] != mine][:CROSS_PARTY]
        listed = {r[2] for r in closest} | {r[2] for r in cross}
        apart = sorted(others, key=lambda r: (r[0], -r[1], r[2]))
        furthest = [r for r in apart if r[2] not in listed][:FURTHEST]
        for kind, group in (("closest", closest), ("cross_party", cross), ("furthest", furthest)):
            for i, (_, compared, o, same) in enumerate(group):
                out.append(Pair(p, o, same, compared, kind, i + 1))
    return out


def _numbers(text: str | None) -> list[int]:
    return [int(x) - 1 for x in text.split(",")] if text else []


def _contested(
    conn: Any, session: str, chamber: str, people: list[str]
) -> tuple[list[str], list[RollCall]]:
    """The chamber's contested roll calls of the session, newest first, and their votes."""
    cur = conn.cursor()
    cur.execute(VOTES_SQL, (session, chamber))
    ids = [v for (v,) in cur.fetchall()]
    if len(ids) < MIN_COMPARED:
        return [], []
    calls: list[RollCall] = []
    for start in range(0, len(ids), PAIR_BATCH):
        cur.execute(CASTS_SQL, (people, ids[start : start + PAIR_BATCH]))
        calls += [RollCall(v, party, _numbers(y), _numbers(n)) for v, party, y, n in cur.fetchall()]
    found = {c.vote for c in calls}
    return [v for v in ids if v in found], calls


def _sync(
    conn: Any,
    jurisdiction_id: str,
    chamber: str,
    session: str | None,
    people: list[str],
    pairs: list[Pair],
) -> int:
    cur = conn.cursor()
    cur.execute(
        SYNC_SQL,
        (
            [people[p.person] for p in pairs],
            [people[p.other] for p in pairs],
            [p.same for p in pairs],
            [p.compared for p in pairs],
            [p.kind for p in pairs],
            [p.rank for p in pairs],
            jurisdiction_id, chamber, session, session, chamber, jurisdiction_id,
        ),
    )  # fmt: skip
    return int(cur.fetchone()[0])


def refresh_pairs(conn: Any, jurisdiction_id: str, counted: Collection[str]) -> int:
    """Recount the pairs of one legislature's chambers and return the rows written. `counted` is
    the sessions whose votes the caller just recounted: a chamber whose stored session is not one
    of them, and whose sitting members are the ones it was last counted with, is left alone
    without reading a cast. The caller commits."""
    cur = conn.cursor()
    cur.execute(SITTING_SQL, (jurisdiction_id,))
    sitting: dict[str, list[str]] = {}
    for person, chamber in cur.fetchall():
        sitting.setdefault(chamber, []).append(person)
    cur.execute(
        "select p.chamber_id, array_agg(distinct p.session_id::text),"
        " (select r.people::text[] from ml.member_pair_rosters r where r.chamber_id = p.chamber_id)"
        " from ml.member_vote_pairs p where p.jurisdiction_id = %s group by p.chamber_id",
        (jurisdiction_id,),
    )
    # No roster (None) is a chamber not counted since rosters were kept: it is counted again.
    stored = {c: (set(s), r) for c, s, r in cur.fetchall()}
    cur.execute(
        f"""
        with s as (
          select s.id, s.identifier, {session_start("s")} as starts,
                 (now() at time zone j.timezone)::date as today
            from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
           where s.jurisdiction_id = %s
        )
        select id::text from s where starts <= today order by starts desc, identifier desc
        """,
        (jurisdiction_id,),
    )
    sessions = [s for (s,) in cur.fetchall()]
    recounted = set(counted)
    written = 0
    for chamber in sorted(set(sitting) | set(stored)):
        people = sorted(sitting.get(chamber, []))
        have = stored.get(chamber)
        # Only sessions as new as the stored one could take its place.
        newer = (
            sessions[: sessions.index(min(have[0], key=sessions.index)) + 1]
            if (have and have[0] <= set(sessions))
            else sessions
        )
        if have and have[1] == people and not recounted & set(newer):
            continue
        votes: list[str] = []
        calls: list[RollCall] = []
        session = None
        if len(people) > 1:
            for candidate in _with_roll_calls(conn, chamber, sessions):
                votes, calls = _contested(conn, candidate, chamber, people)
                if len(votes) >= MIN_COMPARED:
                    session = candidate
                    break
        pairs = rank_pairs(len(people), calls, votes) if session else []
        written += _sync(conn, jurisdiction_id, chamber, session, people, pairs)
        cur.execute(ROSTER_SQL, (chamber, jurisdiction_id, people))
    return written


def _with_roll_calls(conn: Any, chamber: str, sessions: list[str]) -> list[str]:
    """The newest sessions the chamber has a standing floor roll call in, newest first."""
    out: list[str] = []
    cur = conn.cursor()
    for session in sessions:
        cur.execute(f"{VOTES_SQL} limit 1", (session, chamber))
        if cur.fetchone():
            out.append(session)
            if len(out) == SESSIONS_BACK:
                break
    return out
