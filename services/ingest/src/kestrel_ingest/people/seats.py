"""Chamber seat counts, and chambers with more current members than seats (decision 0110).

    python -m kestrel_ingest.people.seats [--apply]

Lists each chamber whose current members outnumber its seats: members, members with no
district (Maine's tribal representatives, at-large and floterial seats), and seats. With
--apply it first stores the seat count of every state chamber that has none, from
`backfill.seed.SEATS`, as the daily people import also does. It writes nothing else: no role
is closed and no event is written.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Any

from kestrel_ingest.backfill.seed import STATES, state_chambers

_SET = (
    "update core.chambers c set seats = x.seats"
    " from unnest(%s::text[], %s::int[]) as x(id, seats)"
    " where c.id = x.id and c.seats is null"
)
_OVER = (
    "select c.id, c.seats, count(r.id), count(r.id) filter (where r.district_id is null)"
    " from core.chambers c join core.person_roles r on r.chamber_id = c.id"
    " where r.end_date is null group by c.id, c.seats"
    " having c.seats is not null and count(r.id) > c.seats order by c.id"
)


@dataclass(frozen=True)
class Over:
    chamber_id: str
    seats: int
    members: int
    no_district: int


def store_seats(conn: Any) -> int:
    """Set the seat count of every stored state chamber that has none. Returns rows set."""
    pairs = [(c.id, c.seats) for s in STATES for c in state_chambers(s) if c.seats is not None]
    cur = conn.cursor()
    cur.execute(_SET, ([p[0] for p in pairs], [p[1] for p in pairs]))
    return int(cur.rowcount or 0)


def over_seats(conn: Any) -> list[Over]:
    cur = conn.cursor()
    cur.execute(_OVER)
    return [Over(r[0], int(r[1]), int(r[2]), int(r[3])) for r in cur.fetchall()]


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.backfill.db import connect

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.people.seats")
    parser.add_argument("--apply", action="store_true", help="store missing seat counts")
    args = parser.parse_args(argv)
    conn = connect()
    try:
        if args.apply:
            print(f"seats: {store_seats(conn)} chambers set")
            conn.commit()
        for o in over_seats(conn):
            print(f"{o.chamber_id}: {o.members} current members for {o.seats} seats"
                  f" ({o.no_district} with no district)")  # fmt: skip
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
