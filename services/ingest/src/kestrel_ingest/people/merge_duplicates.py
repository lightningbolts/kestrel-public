"""Merge duplicate Washington legislator profiles (F-02, decision 0107).

    python -m kestrel_ingest.people.merge_duplicates [--dry-run]

Before decision 0107 the WSLWS roster loader made a second core.people row for a member who
moved from the House to the Senate during the biennium when Open States had loaded the person
first (Sen. V. Hunt, LD 5, and Sen. E. Alvarado, LD 34), so the Senate showed 51 seats.

Two profiles are one person when both hold an open role in the same Washington chamber and
district and have the same family and given names, and no two different Open States or
Bioguide ids are involved. The profile with an outside id is kept, else the older one. The
other's source ids, roles, casts, sponsorships, committee seats, amendments, and contributions
move to it through `pipeline.commit.merge_people`, a role that overlaps the kept one in the
same chamber is deleted, and the empty profile is deleted. The moved roles are marked as the
roster's (core.person_roles.source), so the daily Open States people import, which lists only
the Senate seat, keeps the House service. A row in app (a workspace follow or note) or ml (a
legislator score) that still points at the profile blocks the delete: the profile stays with no
roles, so it is no longer a duplicate, core.people.merged_into names the kept profile so the
profile page can send its links there, and its id is printed for the owner, because only the
web app writes app and only ML jobs write ml (AGENTS.md rule 2).

Writes no events and no deliveries. A second run finds no pair and changes nothing. Connects as
the normalizer (KESTREL_NORMALIZER_DATABASE_URL), the only writer of core.
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from typing import Any

from kestrel_ingest.adapters.wa_wslws.parse import SOURCE as WSLWS
from kestrel_ingest.pipeline.commit import merge_people

# (kept, duplicate) pairs. A pair where both carry an Open States id, or both a Bioguide id,
# is two people and never matches.
DUPLICATES = """
select distinct k.id::text, d.id::text
  from core.person_roles rk
  join core.person_roles rd on rd.chamber_id = rk.chamber_id and rd.person_id <> rk.person_id
   and rd.end_date is null
  join core.districts dk on dk.id = rk.district_id
  join core.districts dd on dd.id = rd.district_id and dd.code = dk.code
  join core.people k on k.id = rk.person_id
  join core.people d on d.id = rd.person_id
 where rk.end_date is null and rk.chamber_id like %s
   and lower(k.family_name) = lower(d.family_name)
   and lower(coalesce(k.given_name, '')) = lower(coalesce(d.given_name, ''))
   and (k.ocd_person_id is null or d.ocd_person_id is null)
   and (k.bioguide_id is null or d.bioguide_id is null)
   and ((k.ocd_person_id is not null or k.bioguide_id is not null)
          and d.ocd_person_id is null and d.bioguide_id is null
        or (k.ocd_person_id is null) = (d.ocd_person_id is null)
          and (k.bioguide_id is null) = (d.bioguide_id is null) and k.id < d.id)
 order by 1, 2
"""


def duplicate_pairs(cur: Any, state: str = "wa") -> list[tuple[str, str]]:
    cur.execute(DUPLICATES, (f"{state}-%",))
    return [(str(k), str(d)) for k, d in cur.fetchall()]


def merge_duplicates(conn: Any, *, dry_run: bool = False) -> tuple[Counter[str], list[str]]:
    """Merge every duplicate pair. Returns the counts and the ids of profiles left in place
    because app or ml rows point at them. Commits, or rolls back on a dry run."""
    cur = conn.cursor()
    totals: Counter[str] = Counter()
    kept: list[str] = []
    merged: set[str] = set()
    # Three profiles of one person merge over two passes.
    for _ in range(5):
        pairs = [(k, d) for k, d in duplicate_pairs(cur) if k not in merged and d not in merged]
        if not pairs:
            break
        for keep, dup in pairs:
            if keep in merged or dup in merged:
                continue
            merged.add(dup)
            totals["pairs"] += 1
            # The duplicate is the profile the roster made, so its roles are the roster's.
            counts = merge_people(cur, keep, dup, role_source=WSLWS)
            totals.update(counts)
            if counts.get("people_kept"):
                kept.append(dup)
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return totals, kept


def main(argv: list[str]) -> int:
    from kestrel_ingest.db import connect

    if argv not in ([], ["--dry-run"]):
        print(
            "usage: python -m kestrel_ingest.people.merge_duplicates [--dry-run]", file=sys.stderr
        )
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        totals, kept = merge_duplicates(conn, dry_run=argv == ["--dry-run"])
    finally:
        conn.close()
    print(("dry run, rolled back: " if argv else "") + f"merged people: {dict(totals)}")
    for person_id in kept:
        print(f"  kept {person_id}, merged_into set: an app or ml row still points at it")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
