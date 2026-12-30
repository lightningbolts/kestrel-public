"""Party and district on linked vote casts, from the people's roles (decision 0110).

A linked cast takes party_at_vote and district_at_vote from the person's role in the vote's
chamber, the role picked as `commit.fill_cast_roles` picks it (decision 0053). A cast linked
before its person had a role, or whose person's roles changed, keeps a stale or empty party
until something fills it again, and party unity then leaves it out. The people import
refills the casts of the people it loads; this command repairs the casts already stored.

It writes through `commit.fill_missing_cast_roles`, since the committer is the one writer of
votes and casts (rule 2). Unlike `fill_cast_roles`, which rewrites every cast on a vote, that
touches only casts with no party, or casts of the people whose roles changed, and never
writes a null over a stored party or district: an ended role often has no district
(`backfill.roles.replace_roles` resolves one only for the open stretch), and the district a
vote recorded stays. Both write only casts: no event and no change to any vote or bill.

    python -m kestrel_ingest.people.cast_parties --state nc [--state ...]
    python -m kestrel_ingest.people.cast_parties --all
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from kestrel_ingest.pipeline.commit import fill_missing_cast_roles

MAX_CASTS = 5000  # casts per update, to stay well under the statement timeout (decision 0273)
PEOPLE = 25  # people per lookup of casts to fill

# Both read vote_casts_no_party, which holds only linked casts with no party, so neither reads
# every cast of a state from the table (K-185, decision 0273).
_MISSING = (
    "select c.vote_id, count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
    " where v.chamber_id = any(%s) and c.person_id is not null and c.party_at_vote is null"
    " group by c.vote_id"
)
# The votes to visit: those on which one of the loaded people has a linked cast with no party,
# or one of the people whose roles changed has any cast.
_MISSING_OF = (
    "select distinct c.vote_id from core.vote_casts c join core.votes v on v.id = c.vote_id"
    " where c.person_id = any(%s::uuid[]) and c.person_id is not null"
    " and c.party_at_vote is null and v.chamber_id = any(%s)"
)
_ALL_OF = (
    "select distinct c.vote_id from core.vote_casts c join core.votes v on v.id = c.vote_id"
    " where c.person_id = any(%s::uuid[]) and v.chamber_id = any(%s)"
)
# On those votes, every cast the fill may write, as `commit._MISSING_ROLE` picks them: any
# linked cast with no party (a former member's too), and every cast of a changed person.
_ELIGIBLE = (
    "select vote_id, count(*) from core.vote_casts where vote_id = any(%s::uuid[])"
    " and person_id is not null and (party_at_vote is null or person_id = any(%s::uuid[]))"
    " group by vote_id"
)
VOTES = 2000  # votes per count of the casts to fill

VoteCasts = tuple[Any, int]  # a vote id and the casts on it the fill may write


def _merge(rows: Sequence[Sequence[Any]], into: dict[Any, int]) -> None:
    for vote_id, n in rows:
        into[vote_id] = into.get(vote_id, 0) + int(n)


def _sorted(counts: dict[Any, int]) -> list[VoteCasts]:
    return sorted(counts.items(), key=lambda r: str(r[0]))


def missing_votes(cur: Any, chambers: Sequence[str]) -> list[VoteCasts]:
    """Votes in these chambers with a linked cast that has no party, each with the number of
    such casts."""
    cur.execute(_MISSING, (list(chambers),))
    counts: dict[Any, int] = {}
    _merge(cur.fetchall(), counts)
    return _sorted(counts)


def votes_of(
    cur: Any, people: Sequence[str], chambers: Sequence[str], changed: Sequence[str] = ()
) -> list[VoteCasts]:
    """Votes in these chambers on which one of these people has a linked cast with no party,
    or on which one of the `changed` people (whose roles were rewritten) has any cast, each
    with the number of casts the fill writes at most on it: every linked cast there with no
    party, whoever it belongs to, and every cast of a changed person."""
    if not people and not changed:
        return []
    found: set[Any] = set()
    for sql, ids in ((_MISSING_OF, [str(p) for p in people]), (_ALL_OF, [str(p) for p in changed])):
        for i in range(0, len(ids), PEOPLE):
            cur.execute(sql, (ids[i : i + PEOPLE], list(chambers)))
            found.update(r[0] for r in cur.fetchall())
    votes = sorted(found, key=str)
    counts: dict[Any, int] = {}
    for i in range(0, len(votes), VOTES):
        cur.execute(_ELIGIBLE, ([str(v) for v in votes[i : i + VOTES]], [str(p) for p in changed]))
        _merge(cur.fetchall(), counts)
    return _sorted(counts)


def batches(votes: Sequence[VoteCasts], limit: int) -> list[list[Any]]:
    """Vote ids in order, grouped so that each group's casts add up to at most `limit`. A vote
    with more casts than that is a group of its own."""
    out: list[list[Any]] = []
    size = 0
    for vote_id, n in votes:
        if out and size + n <= limit:
            out[-1].append(vote_id)
            size += n
        else:
            out.append([vote_id])
            size = n
    return out


def fill(
    conn: Any,
    votes: Sequence[VoteCasts | Any],
    changed: Sequence[str] = (),
    commit: bool = False,
) -> int:
    """On these votes, fill party and district on linked casts with no party, and refresh the
    casts of the `changed` people, at most MAX_CASTS casts an update (decision 0273). `votes`
    holds (vote id, casts) pairs as `votes_of` returns them, or bare vote ids (one cast each).
    A stored party or district is never replaced by a null. With `commit`, each batch is
    committed, so a later failure keeps the casts already filled. Returns the casts changed."""
    pairs = [v if isinstance(v, tuple) else (v, 1) for v in votes]
    done = 0
    for batch in batches(pairs, MAX_CASTS):
        done += fill_missing_cast_roles(conn.cursor(), batch, changed)
        if commit:
            conn.commit()
    return done


def repair(conn: Any, chambers: Sequence[str], commit: bool = True) -> int:
    """Fill every linked cast in these chambers that has no party. With `commit`, each batch
    is committed."""
    votes = missing_votes(conn.cursor(), chambers)
    if commit:
        conn.commit()
    return fill(conn, votes, commit=commit)


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.seed import BY_ABBR, STATES, US_CHAMBERS, state_chambers

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.people.cast_parties")
    parser.add_argument("--state", action="append", help="postal code, or 'us' for Congress")
    parser.add_argument("--all", action="store_true", help="every state, D.C., and Congress")
    args = parser.parse_args(argv)
    if not args.all and not args.state:
        parser.error("name --state or --all")
    codes = [s.abbr for s in STATES] + ["us"] if args.all else [s.lower() for s in args.state]
    conn = connect()
    try:
        for code in codes:
            if code == "us":
                chambers = [c.id for c in US_CHAMBERS]
            elif code in BY_ABBR:
                chambers = [c.id for c in state_chambers(BY_ABBR[code])]
            else:
                print(f"cast parties {code}: unknown state", file=sys.stderr)
                return 2
            changed = repair(conn, chambers)
            if changed:
                print(f"cast parties {code}: {changed} casts filled")
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
