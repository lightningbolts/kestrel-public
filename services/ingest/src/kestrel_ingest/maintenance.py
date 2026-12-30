"""Daily database maintenance for hosts without pg_cron (local Docker, the worker server).

    python -m kestrel_ingest.maintenance

Runs `call partman.run_maintenance_proc()`, which makes the next monthly partitions of
core.bill_events before they are needed. On Supabase, pg_cron runs the same call (Alembic
revision 0002), so the worker's cron entry stays off there.

Connects with DATABASE_URL. Partition maintenance creates tables in core, so the URL must be
the migration owner's, not a worker role's.

    python -m kestrel_ingest.maintenance recount-votes [--dry-run] [--jurisdiction <abbr>]

Sets `counts_match` again, by `commit.counts_match`, on stored votes now false (K-352, decision
0423). Connects with KESTREL_NORMALIZER_DATABASE_URL, since it writes core (rule 2).

    python -m kestrel_ingest.maintenance dc-final-reading [--dry-run]

Counts the D.C. Council's stored final readings as passage, in place, with no events
(K-346, decision 0417; `openstates.dc_final_reading`). Connects with
KESTREL_NORMALIZER_DATABASE_URL, the one writer of core.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest.db import connect

BATCH = 500  # votes a statement and a commit


def run_partman_maintenance(url: str) -> None:
    # The session pooler: the procedure commits between partition sets inside one CALL, which
    # the transaction pooler (run.sh's default since decision 0365) cannot follow.
    conn = connect(url, session=True)
    try:
        # The procedure commits between partition sets, so it cannot run inside a transaction.
        conn.autocommit = True
        conn.cursor().execute("call partman.run_maintenance_proc()")
    finally:
        conn.close()


_FALSE_VOTES = """
select v.id::text, v.chamber_id, v.source_key, v.reported_counts, v.checked_at is not null,
       exists (select 1 from core.event_keys k
                where k.type = 'vote.recorded' and k.dedupe_key = v.source_key)
  from core.votes v
  join core.chambers ch on ch.id = v.chamber_id
  join core.jurisdictions j on j.id = ch.jurisdiction_id
 where v.counts_match is false and v.reported_counts <> '{}'::jsonb
   and v.id > %s::uuid and (%s::text is null or j.abbr = %s::text)
 order by v.id
 limit %s
"""

_CASTS = (
    "select c.vote_id::text, c.name_raw, c.position, c.source_member_id, c.person_id::text"
    " from core.vote_casts c where c.vote_id = any(%s::uuid[]) order by c.vote_id, c.id"
)


@dataclass
class Recount:
    matched: Counter[str] = field(default_factory=Counter)  # chamber -> votes set true
    held: Counter[str] = field(default_factory=Counter)  # chamber -> announced, left false
    checked: Counter[str] = field(default_factory=Counter)  # announced, already checked
    held_votes: list[tuple[str, str, str]] = field(default_factory=list)  # chamber, id, key


def recount_false_votes(
    conn: Any, *, jurisdiction: str | None = None, dry_run: bool = False
) -> Recount:
    """Recount the stored votes whose `counts_match` is false, from their stored
    `reported_counts` and casts, `BATCH` votes a commit. A vote that now adds up is set true
    only when it never announced a vote.recorded event; one that did holds an alert (decision
    0025) and is listed, unchanged, for a person to release with `alerts.holds check`, so a
    catch-up never sends an old alert (rule 5, as `commit.drop_stored_repeats`); the write goes
    through `commit.recount_votes`, the one writer of votes. Writes no events and no
    deliveries. With `dry_run`, every batch rolls back."""
    from kestrel_ingest.pipeline.commit import counts_match, recount_votes
    from kestrel_ingest.snapshot import CastSnap, VoteSnap

    out = Recount()
    last = "00000000-0000-0000-0000-000000000000"
    while True:
        cur = conn.cursor()
        cur.execute(_FALSE_VOTES, (last, jurisdiction, jurisdiction, BATCH))
        votes = cur.fetchall()
        if not votes:
            break
        last = votes[-1][0]
        cur.execute(_CASTS, ([v[0] for v in votes],))
        casts: dict[str, list[CastSnap]] = defaultdict(list)
        for vote_id, name, position, mid, pid in cur.fetchall():
            casts[vote_id].append(
                CastSnap.model_construct(
                    name_raw=name, position=position, source_member_id=mid, person_id=pid
                )
            )
        to_true: list[str] = []
        for vote_id, chamber, key, counts, checked, announced in votes:
            counts = json.loads(counts) if isinstance(counts, str) else counts
            snap = VoteSnap.model_construct(
                reported_counts=counts, casts=tuple(casts.get(vote_id, ())), count_failed=False
            )
            if counts_match(snap) is not True:
                continue
            if announced and checked:
                out.checked[chamber] += 1  # a person already released its alerts
            elif announced:
                out.held[chamber] += 1
                out.held_votes.append((chamber, vote_id, key))
            else:
                out.matched[chamber] += 1
                to_true.append(vote_id)
        if to_true and not dry_run:
            # The one writer of core.votes (rule 2): it sets these true by the same rule.
            recount_votes(cur, to_true)
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    return out


def recount_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.maintenance recount-votes")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--jurisdiction", metavar="ABBR")
    args = parser.parse_args(argv)
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        result = recount_false_votes(
            conn, jurisdiction=args.jurisdiction and args.jurisdiction.lower(), dry_run=args.dry_run
        )
    finally:
        conn.close()
    verb = "would set" if args.dry_run else "set"
    for chamber in sorted(set(result.matched) | set(result.held) | set(result.checked)):
        print(
            f"{chamber}: {verb} counts_match true on {result.matched[chamber]};"
            f" {result.held[chamber]} add up but hold an alert;"
            f" {result.checked[chamber]} add up and were checked"
        )
    print(
        f"total: {verb} {result.matched.total()}; held {result.held.total()};"
        f" checked {result.checked.total()}"
    )
    if result.held_votes:
        print("add up but announced vote.recorded (release with `alerts.holds check`):")
        for chamber, vote_id, key in result.held_votes:
            print(f"  {chamber} {vote_id} {key}")
    return 0


def dc_final_reading(args: list[str]) -> int:
    from kestrel_ingest.openstates import dc_final_reading as command

    if any(a != "--dry-run" for a in args):
        print("usage: maintenance dc-final-reading [--dry-run]", file=sys.stderr)
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        counts = command.run(conn, dry_run="--dry-run" in args)
    finally:
        conn.close()
    print(("would change " if "--dry-run" in args else "changed ") + repr(counts))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["recount-votes"]:
        return recount_main(argv[1:])
    if argv[:1] == ["dc-final-reading"]:
        return dc_final_reading(argv[1:])
    if argv:
        print(
            "usage: maintenance [recount-votes [--dry-run] [--jurisdiction <abbr>]"
            " | dc-final-reading [--dry-run]]",
            file=sys.stderr,
        )
        return 2
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    run_partman_maintenance(url)
    print("partman maintenance done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
