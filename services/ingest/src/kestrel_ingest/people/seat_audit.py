"""Every chamber's stated seats against the voting members sitting (K-174, decision 0263).

    python -m kestrel_ingest.people.seat_audit

Read-only: it runs in a read-only transaction and writes nothing. One line per chamber that has
members or a stated total: the stated voting seats (`core.chambers.seats`), the voting members
sitting, the vacancies (seats less voting members), the members without a floor vote shown
apart, and the seats the current district map records (`core.districts.seats`), which also
holds the delegates' districts. The last
column flags what a reader would see wrong: more voting members than seats, no stated total
(the page says "N seats filled"), or a district map whose seats do not add up to the total.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

AUDIT_SQL = """
select c.id, c.seats,
       count(r.id) filter (where r.voting) as voting,
       count(r.id) filter (where not r.voting) as nonvoting,
       count(r.id) filter (where not r.voting and r.district_id is not null) as nonvoting_districts,
       (select sum(d.seats) from core.districts d
         where d.chamber_id = c.id and d.valid_from <= current_date
           and (d.valid_to is null or d.valid_to > current_date)) as district_seats
  from core.chambers c
  left join core.person_roles r on r.chamber_id = c.id and r.end_date is null
 group by c.id, c.seats
having count(r.id) > 0 or c.seats is not null
 order by c.id
"""


@dataclass(frozen=True)
class Line:
    chamber_id: str
    seats: int | None
    voting: int
    nonvoting: int
    district_seats: int | None
    nonvoting_districts: int = 0

    @property
    def vacant(self) -> int | None:
        return None if self.seats is None else max(self.seats - self.voting, 0)

    def flags(self) -> list[str]:
        out = []
        if self.seats is None:
            out.append("no stated total: shown as seats filled")
        elif self.voting > self.seats:
            out.append(f"{self.voting - self.seats} more voting members than seats")
        # A delegate's district is on the map too (the U.S. House's DC-AL), outside the seats.
        if self.seats is not None and self.district_seats is not None:
            if self.district_seats != self.seats + self.nonvoting_districts:
                out.append(f"district map has {self.district_seats} seats")
        return out


def audit(conn: Any) -> list[Line]:
    cur = conn.cursor()
    cur.execute("set transaction read only")
    cur.execute(AUDIT_SQL)
    return [
        Line(r[0], None if r[1] is None else int(r[1]), int(r[2]), int(r[3]),
             None if r[5] is None else int(r[5]), int(r[4]))
        for r in cur.fetchall()
    ]  # fmt: skip


def render(lines: list[Line]) -> str:
    def cell(v: int | None) -> str:
        return "-" if v is None else str(v)

    head = f"{'chamber':<16}{'seats':>6}{'voting':>8}{'vacant':>8}{'non-vot':>8}{'map':>6}  flags"
    rows = [
        f"{x.chamber_id:<16}{cell(x.seats):>6}{x.voting:>8}{cell(x.vacant):>8}"
        f"{x.nonvoting:>8}{cell(x.district_seats):>6}  {'; '.join(x.flags())}".rstrip()
        for x in lines
    ]
    return "\n".join([head, *rows])


def main() -> int:
    from kestrel_ingest.backfill.db import connect

    conn = connect()
    try:
        print(render(audit(conn)))
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
