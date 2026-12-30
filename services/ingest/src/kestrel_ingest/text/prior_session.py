"""Link a bill to the same bill in an earlier session (K-575, decision 0611).

The related_bills job already holds this bill's nearest matches by text
(`core.related_bills`). After it writes them, this module keeps the matches that are earlier
sessions of the same jurisdiction and turns each one into a `core.bill_relations` row of kind
`prior_session` and source `related_bills`. A bill links to at most one bill per earlier session:
the strongest text match, then the one whose normalised title matches, then the lowest identifier.

    python -m kestrel_ingest.text.prior_session

The one-time backfill does the same for every bill that already has related_bills rows, in keyset
batches of BATCH bills. It writes no events and no deliveries (AGENTS.md rule 5) and is safe to
run twice: a run that changes nothing writes nothing (rule 4).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from datetime import date
from typing import Any

from kestrel_ingest.backfill.db import connect

SOURCE = "related_bills"
KIND = "prior_session"

# A match at this text similarity is a reintroduced bill whatever its title says.
STRONG_SIMILARITY = 0.8
# Below that, the normalised titles must match at this similarity or more.
TITLE_SIMILARITY = 0.5

# Bills per keyset batch in the backfill.
BATCH = 2_000

_NON_WORD = re.compile(r"[^a-z0-9]+")

_BILL = """
select b.title, s.id::text, s.identifier, s.start_date
  from core.bills b
  join core.sessions s on s.id = b.session_id
 where b.id = %s
"""

_CANDIDATES = """
select r.related_bill_id::text, r.similarity, b.identifier, b.title,
       s.id::text, s.identifier, s.start_date
  from core.related_bills r
  join core.bills b on b.id = r.related_bill_id
  join core.sessions s on s.id = b.session_id
 where r.bill_id = %s and r.same_jurisdiction
"""


def normalised_title(title: str) -> str:
    """Lower case, punctuation collapsed to spaces, whitespace collapsed."""
    return " ".join(_NON_WORD.sub(" ", (title or "").lower()).split())


def _earlier(current: tuple[date | None, str], candidate: tuple[date | None, str]) -> bool:
    """Whether the candidate's session started before the current bill's. With no start date
    (or the same one) the session identifiers order them."""
    current_start, current_ident = current
    candidate_start, candidate_ident = candidate
    if (
        current_start is not None
        and candidate_start is not None
        and current_start != candidate_start
    ):
        return candidate_start < current_start
    return candidate_ident < current_ident


def _wanted(cur: Any, bill_id: str) -> list[tuple[str, str]]:
    """(related bill id, its identifier) of the best earlier-session match per session."""
    cur.execute(_BILL, (bill_id,))
    row = cur.fetchone()
    if row is None:
        return []
    title, _session_id, session_ident, start_date = row
    current = (start_date, str(session_ident))
    title_key = normalised_title(str(title))
    cur.execute(_CANDIDATES, (bill_id,))
    candidates: dict[str, list[tuple[float, bool, str, str]]] = {}
    for (
        related,
        similarity,
        identifier,
        other_title,
        session,
        other_ident,
        other_start,
    ) in cur.fetchall():
        if not _earlier(current, (other_start, str(other_ident))):
            continue
        score = float(similarity)
        same_title = normalised_title(str(other_title)) == title_key
        if score < STRONG_SIMILARITY and not (score >= TITLE_SIMILARITY and same_title):
            continue
        candidates.setdefault(str(session), []).append(
            (score, same_title, str(identifier), str(related))
        )
    out: list[tuple[str, str]] = []
    for rows in candidates.values():
        rows.sort(key=lambda r: (-r[0], not r[1], r[2]))
        _score, _same, identifier, related = rows[0]
        out.append((related, identifier))
    return out


def derive(cur: Any, bill_id: str) -> int:
    """Replace this source's prior_session rows of one bill. Returns how many rows changed."""
    wanted = _wanted(cur, bill_id)
    wanted_ids = [related for related, _ in wanted]
    cur.execute(
        "delete from core.bill_relations where bill_id = %s and kind = %s and source = %s"
        " and (related_bill_id is null or not (related_bill_id = any(%s::uuid[])))",
        (bill_id, KIND, SOURCE, wanted_ids),
    )
    changed = max(int(cur.rowcount), 0)
    if wanted:
        cur.execute(
            "insert into core.bill_relations (bill_id, related_bill_id, related_identifier, kind,"
            " source) select %s, x.id, x.identifier, %s, %s"
            " from unnest(%s::uuid[], %s::text[]) as x(id, identifier)"
            " on conflict do nothing",
            (
                bill_id,
                KIND,
                SOURCE,
                wanted_ids,
                [identifier for _, identifier in wanted],
            ),
        )
        changed += max(int(cur.rowcount), 0)
    return changed


def _bills_with_related(conn: Any, after: str | None, limit: int) -> list[str]:
    # Order by the native uuid column (not bill_id::text) so Postgres uses an
    # index-only scan on core.related_bills_pkey with early Limit stop.
    sql = "select distinct bill_id from core.related_bills"
    params: list[Any] = []
    if after is not None:
        sql += " where bill_id > %s::uuid"
        params.append(after)
    sql += " order by bill_id limit %s"
    params.append(limit)
    cur = conn.cursor()
    cur.execute("set local statement_timeout = '10min'")
    cur.execute(sql, params)
    return [str(r[0]) for r in cur.fetchall()]


def backfill(conn: Any, batch: int = BATCH) -> Counter[str]:
    """Derive the rows for every bill that has related_bills rows, one keyset batch at a time."""
    counts: Counter[str] = Counter()
    after: str | None = None
    while True:
        bills = _bills_with_related(conn, after, batch)
        if not bills:
            break
        cur = conn.cursor()
        for bill_id in bills:
            changed = derive(cur, bill_id)
            counts["bills"] += 1
            if changed:
                counts["bills_changed"] += 1
                counts["rows"] += changed
        conn.commit()
        after = bills[-1]
        if len(bills) < batch:
            break
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Derive prior_session bill relations from stored related_bills matches."
    )
    parser.add_argument("--batch", type=int, default=BATCH, help="bills per keyset batch")
    args = parser.parse_args(argv)
    conn = connect()  # the normalizer's URL, the one writer of core (rule 2)
    try:
        counts = backfill(conn, args.batch)
    finally:
        conn.close()
    print(
        f"derived {counts['rows']} prior_session rows for {counts['bills_changed']}"
        f" of {counts['bills']} bills"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
