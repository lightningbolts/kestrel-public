"""Fill the member an Alabama roll call counted and did not list (K-361, decision 0432).

ALISON's House roll calls of the 2026 Regular Session counted Kristin Nelson in their tallies
for a stretch of the session before their lists named her, so those votes were stored one cast
short and flagged (`counts_match = false`). `parse.fill_unlisted` names such a member when the
session's later roll calls prove who it is. The live writer (`live.Runner.commit_roll_call`)
takes that proof from the roll calls core holds when it writes a new roll call. This module
does the same for the roll calls already stored:

    python -m kestrel_ingest.adapters.al_alison.live --recount <ALISON session> [--dry-run]

For each of the session's stored roll calls whose casts do not add up, it reads the stored
response again (rule 3: no request to ALISON): an `alRollCall` response stored before the move
to alaleg.gov, or the `alBills` response stored since (decision 0459). When `fill_unlisted`
names the missing member it adds that one cast (`commit.add_cast_rows`, the one writer of bill
tables). Then the vote is counted again (`commit.recount_votes`): a vote that announced a
vote.recorded event keeps its hold for a person (decision 0025), so a catch-up never sends an
old alert, and any other vote that now adds up takes `counts_match = true`. The new cast is
linked to a person by name (`cast_names.link_cast_names`). The run is a `backfill`: it writes no
events and no deliveries (rule 5). A roll call already filled, or one nothing proves, is left,
so a second run changes nothing. `--dry-run` writes nothing, opens no run, and prints what it
would add.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.pipeline.cast_names import link_cast_names
from kestrel_ingest.pipeline.commit import add_cast_rows, recount_votes
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run

BATCH = 200  # votes per commit

# Each printed name's highest roll call number among one chamber's stored roll calls of one
# ALISON session whose casts add up. The vote key is `al-alison:<session>:<body>:<roll>:<bill>`.
_LAST_LISTED = """
select c.name_raw, max(split_part(v.source_key, ':', 4)::int)
  from core.votes v join core.vote_casts c on c.vote_id = v.id
 where v.source_key like %s and v.removed_at is null and v.counts_match
 group by c.name_raw
"""

# The session's stored roll calls whose casts do not add up, with their stored response.
_SHORT = """
select v.id::text, v.source_key, r.object_key,
       (select count(*) from core.vote_casts c where c.vote_id = v.id),
       array(select c.name_raw from core.vote_casts c where c.vote_id = v.id)
  from core.votes v join ingest.raw_objects r on r.id = v.raw_object_id
 where v.source_key like %s and v.removed_at is null and v.counts_match is not true
   and r.source = %s
 order by v.source_key
"""


def _prefix(abbr: str, body: str | None = None) -> str:
    if not abbr.isalnum() or (body is not None and not body.isalpha()):
        raise ValueError(f"not an ALISON session and chamber: {abbr!r} {body!r}")
    return f"{p.SOURCE}:{abbr}:" + (f"{body}:" if body else "")


def last_listed(cur: Any, abbr: str, body: str) -> dict[str, int]:
    """Each member's last listing on a stored roll call of this session and chamber that adds
    up: the proof `parse.fill_unlisted` reads."""
    cur.execute(_LAST_LISTED, (_prefix(abbr, body) + "%",))
    return {str(name): int(n) for name, n in cur.fetchall()}


def _roll_number(source_key: str) -> tuple[str, int, str]:
    """(chamber, roll call number, bill number) from a vote key."""
    parts = source_key.split(":")
    return parts[2], int(parts[3]), parts[4]


def recount_session(
    conn: Any, store: RawStore, abbr: str, *, dry_run: bool = False
) -> tuple[Counter[str], list[dict[str, str]]]:
    """Fill the session's stored short roll calls (module docstring). Returns the counts and
    the errors; commits as it goes unless `dry_run`, which rolls back."""
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    cur.execute(_SHORT, (_prefix(abbr) + "%", p.VOTES_SOURCE))
    short = cur.fetchall()
    conn.commit()
    proof: dict[str, Mapping[str, int]] = {}
    filled: list[str] = []
    for vote_id, source_key, object_key, n_casts, names in short:
        counts["votes_short"] += 1
        chamber, number, bill = _roll_number(str(source_key))
        try:
            roll = p.stored_roll_call(store.get(str(object_key)), chamber, number, bill)
        except Exception as e:  # a missing object or a payload of another shape
            errors.append({"ref": str(source_key), "error": f"{type(e).__name__}: {e}"})
            continue
        if roll is None:
            counts["votes_without_roll"] += 1
            continue
        if chamber not in proof:
            proof[chamber] = last_listed(cur, abbr, chamber)
            conn.commit()
        full = p.fill_unlisted(roll, number, proof[chamber])
        if full == roll:
            counts["votes_not_proven"] += 1
            continue
        name, position = full.casts[-1]
        # The member must not be on the vote yet, and its stored casts must be the roll as
        # printed: a vote whose casts something else changed is left for a person.
        if name in set(names or []):
            counts["votes_already_filled"] += 1
            continue
        if int(n_casts) != len(roll.casts):
            counts["votes_stored_otherwise"] += 1
            continue
        counts["casts_added"] += 1
        counts[f"casts_added_{position}"] += 1
        if dry_run:
            continue
        add_cast_rows(cur, [(str(vote_id), name, position)])
        filled.append(str(vote_id))
        if len(filled) % BATCH == 0:
            _settle(cur, filled[-BATCH:], counts)
            conn.commit()
    if dry_run:
        conn.rollback()
        return counts, errors
    rest = filled[len(filled) - len(filled) % BATCH :]
    if rest:
        _settle(cur, rest, counts)
    conn.commit()
    return counts, errors


def _settle(cur: Any, vote_ids: list[str], counts: Counter[str]) -> None:
    """Count the filled votes again and link their new casts."""
    counts["casts_linked"] += link_cast_names(cur, vote_ids)
    counts["votes_now_match"] += recount_votes(cur, vote_ids)
    cur.execute(
        "select count(*) from core.votes where id = any(%s::uuid[]) and counts_match is not true",
        (vote_ids,),
    )
    counts["votes_held"] += int(cur.fetchone()[0])


def run_recount(conn: Any, store: RawStore, abbr: str, *, dry_run: bool = False) -> RunResult:
    """One recount of an ALISON session, as a `backfill` run of `al-alison` (none when dry)."""
    if dry_run:
        counts, errors = recount_session(conn, store, abbr, dry_run=True)
        return RunResult(0, "dry_run", counts, errors)
    run_id = start_run(conn, p.SOURCE, p.AL, "backfill")
    try:
        counts, errors = recount_session(conn, store, abbr)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": abbr, "error": f"{type(e).__name__}: {e}"}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)
