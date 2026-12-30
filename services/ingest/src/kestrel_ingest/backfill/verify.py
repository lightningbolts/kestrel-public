"""The K-04 "Done when" check, run against the local database.

1. Every current member of Congress and every current Washington legislator has a party, a
   term start, and a district (a House district, or a state seat for a senator).
2. No district holds more current members than it has seats, and no chamber more than its
   seat count.
3. A point in downtown Seattle falls in exactly three districts: one congressional, one state
   senate, and one state house district.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from kestrel_ingest.backfill.db import connect
from kestrel_ingest.districts.lookup import districts_at

CHAMBERS = ("us-lower", "us-upper", "wa-lower", "wa-upper")
SEATTLE = (-122.3301, 47.6038)  # Seattle City Hall


@dataclass
class Report:
    members: dict[str, int] = field(default_factory=dict)
    seats: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    seattle: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def check(conn: Any, today: date | None = None) -> Report:
    day = today or date.today()
    report = Report()
    cur = conn.cursor()
    cur.execute(
        "select r.chamber_id, p.full_name, r.party, r.start_date, r.district_id, r.seat_label,"
        " d.valid_from <= %s and (d.valid_to is null or d.valid_to > %s)"
        " from core.person_roles r join core.people p on p.id = r.person_id"
        " left join core.districts d on d.id = r.district_id"
        " where r.end_date is null and r.chamber_id = any(%s) order by 1, 2",
        (day, day, list(CHAMBERS)),
    )
    for chamber, name, party, start, district_id, seat, district_current in cur.fetchall():
        report.members[chamber] = report.members.get(chamber, 0) + 1
        where = f"{chamber} {name}"
        if not party:
            report.problems.append(f"{where}: no party")
        if start is None or start > day:
            report.problems.append(f"{where}: no current term start")
        if chamber == "us-upper":
            if not seat:
                report.problems.append(f"{where}: no state seat")
        elif district_id is None:
            report.problems.append(f"{where}: no district")
        elif not district_current:
            report.problems.append(f"{where}: district is not in effect today")
    cur.execute("select id, seats from core.chambers where id = any(%s)", (list(CHAMBERS),))
    report.seats = {r[0]: int(r[1]) for r in cur.fetchall()}
    for chamber in CHAMBERS:
        if chamber not in report.members:
            report.problems.append(f"{chamber}: no current members")
    for chamber, count in report.members.items():
        # The House count includes the six delegates and the resident commissioner.
        limit = report.seats.get(chamber, 0) + (6 if chamber == "us-lower" else 0)
        if count > limit:
            report.problems.append(f"{chamber}: {count} current members for {limit} seats")
    cur.execute(
        "select d.chamber_id, d.code, d.seats, count(*) from core.person_roles r"
        " join core.districts d on d.id = r.district_id where r.end_date is null"
        " and r.chamber_id = any(%s) group by 1, 2, 3 having count(*) > d.seats",
        (list(CHAMBERS),),
    )
    for chamber, code, seats, count in cur.fetchall():
        report.problems.append(f"{chamber} {code}: {count} current members for {seats} seats")
    matches = districts_at(conn, *SEATTLE, on=day)
    report.seattle = [f"{m.chamber_id} {m.code}" for m in matches]
    if sorted(m.chamber_id for m in matches) != ["us-lower", "wa-lower", "wa-upper"]:
        report.problems.append(f"Seattle lookup returned {report.seattle}, not three districts")
    return report


def main() -> int:
    conn = connect()
    try:
        report = check(conn)
    finally:
        conn.close()
    for chamber in CHAMBERS:
        seats = report.seats.get(chamber, 0)
        print(f"{chamber}: {report.members.get(chamber, 0)} current members, {seats} seats")
    print(f"Seattle {SEATTLE}: {', '.join(report.seattle) or 'no districts'}")
    for p in report.problems:
        print(f"PROBLEM {p}")
    print("OK" if report.ok else f"{len(report.problems)} problems")
    return 0 if report.ok else 1
