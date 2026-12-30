"""The members seated in each Hawaii chamber on a date, for floor votes (K-355, decision 0426).

A Hawaii floor vote names only the members who did not vote a plain aye. The House prints no aye
count at all ("with Representative(s) Alcos voting aye with reservations; Representative(s)
Pierick voting no (1) and Representative(s) Garrett, Quinlan excused (2)"), and the Senate
prints its aye count but names only the noes and the excused ("Ayes, 24; ... Excused, 1
(Senator(s) Gabbard)"). Every other member seated that day voted aye.

The roster is Kestrel's own: `core.person_roles` in `hi-lower` and `hi-upper`, read with the
seated-on-date rule the cast name matcher uses (`pipeline.cast_names`). The Legislature's member
list shows only the current session and leaves out most appointment dates, so it cannot say who
sat on a day last year.

`fill` turns one floor line into casts only when the roster and the line agree:

* every name the line prints is exactly one seated member, and no member twice;
* the printed noes and excused equal the names listed under them;
* in the Senate, the members left over plus the ayes with reservations equal the printed ayes;
* in the House, which prints no aye count, the seated members and the seats the roster shows
  vacant that day number the chamber's seats (`core.chambers.seats`, 51). A seat is shown
  vacant when one member's role in its district ended on or before the day and another's starts
  after it, with no one seated between (District 28 from Daniel Holt's last day, 2026-02-13, to
  Cov Ratcliffe's appointment). A seat missing from the roster any other way fails the check.

Otherwise it returns None and the caller keeps what it stored before: the Senate vote with its
counts and no casts, and no House vote.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from kestrel_ingest.pipeline.legislators import Member, candidates, member, parse
from kestrel_ingest.snapshot import CastSnap

CHAMBERS = ("hi-lower", "hi-upper")


@dataclass(frozen=True)
class Role:
    member: Member
    chamber_id: str
    start: date
    end: date | None
    start_known: bool = True
    district: str | None = None  # the district's code


@dataclass(frozen=True)
class FloorLine:
    """What one floor status line prints: the named members, the printed counts, and the
    printed aye count (None in the House, which prints none)."""

    chamber_id: str
    voted_on: date
    reservations: tuple[str, ...]
    noes: tuple[str, ...]
    excused: tuple[str, ...]
    nay_count: int
    excused_count: int
    aye_count: int | None = None


@dataclass(frozen=True)
class Filled:
    counts: dict[str, int]
    casts: tuple[CastSnap, ...]


@dataclass
class Roster:
    roles: list[Role] = field(default_factory=list)  # the roles in hi-lower and hi-upper
    seats: dict[str, int] = field(default_factory=dict)  # chamber -> seats
    # person -> (start, end) of each of their roles in any chamber, for a role whose start the
    # source did not give; the Hawaii roles when not given
    spans: dict[str, list[tuple[date, date | None]]] | None = None

    def __post_init__(self) -> None:
        if self.spans is None:
            spans: dict[str, list[tuple[date, date | None]]] = defaultdict(list)
            for r in self.roles:
                spans[r.member.person_id].append((r.start, r.end))
            self.spans = dict(spans)

    def _sits(self, r: Role, on: date) -> bool:
        if r.end is not None and r.end <= on:
            return False
        if r.start <= on:
            return True
        # A role whose start the source did not give also counts before its stored start, back
        # to the end of the member's earlier role (decision 0334, as in cast_names._MEMBERS).
        return not r.start_known and not any(
            s < r.start and (e if e is not None else r.start) > on
            for s, e in (self.spans or {}).get(r.member.person_id, [])
            if (s, e) != (r.start, r.end)
        )

    def seated(self, chamber_id: str, on: date) -> list[Member]:
        """The members seated in the chamber on the date, one per person."""
        found: dict[str, Member] = {}
        for r in self.roles:
            if r.chamber_id == chamber_id and self._sits(r, on):
                found.setdefault(r.member.person_id, r.member)
        return sorted(found.values(), key=lambda m: (m.family_name or m.full_name, m.person_id))

    def vacant(self, chamber_id: str, on: date) -> set[str]:
        """The districts the roster shows vacant on the date: a role there ended on or before
        it, another starts after it, and no one sits there that day."""
        roles = [r for r in self.roles if r.chamber_id == chamber_id and r.district]
        held = {r.district for r in roles if self._sits(r, on)}
        ended = {r.district for r in roles if r.end is not None and r.end <= on}
        later = {r.district for r in roles if r.start > on}
        return {d for d in ended & later if d is not None and d not in held}

    def fill(self, line: FloorLine) -> Filled | None:
        """The line's casts, every seated member once, or None when the roster and the line
        disagree (module docstring)."""
        if line.nay_count != len(line.noes) or line.excused_count != len(line.excused):
            return None
        pool = self.seated(line.chamber_id, line.voted_on)
        if not pool:
            return None
        named: dict[str, tuple[str, str]] = {}  # person -> (printed name, position)
        for names, position in (
            (line.reservations, "aye"),
            (line.noes, "nay"),
            (line.excused, "excused"),
        ):
            for raw in names:
                name = parse(raw)
                ids = candidates(name, pool) if name is not None else []
                if len(ids) != 1 or ids[0] in named:
                    return None
                named[ids[0]] = (raw, position)
        others = [m for m in pool if m.person_id not in named]
        ayes = len(others) + len(line.reservations)
        if line.aye_count is not None:
            if ayes != line.aye_count:
                return None
        elif len(pool) + len(self.vacant(line.chamber_id, line.voted_on)) != self.seats.get(
            line.chamber_id
        ):
            return None
        casts = (
            *(
                CastSnap(name_raw=raw, position=pos, person_id=pid)  # type: ignore[arg-type]
                for pid, (raw, pos) in named.items()
            ),
            *(
                CastSnap(name_raw=printed_name(m, pool), position="aye", person_id=m.person_id)
                for m in others
            ),
        )
        order = {"aye": 0, "nay": 1, "excused": 2}
        casts = tuple(sorted(casts, key=lambda c: (order[c.position], c.name_raw)))
        return Filled({"aye": ayes, "nay": line.nay_count, "excused": line.excused_count}, casts)


def printed_name(m: Member, pool: list[Member]) -> str:
    """The member's name as Hawaii prints it on a vote: the family name, with the first initial
    when another seated member shares it ('Lee, M.')."""
    family = m.family_name or m.full_name.split()[-1]
    first = m.given_name or m.full_name.split()[0]
    shared = sum(1 for o in pool if (o.family_name or o.full_name.split()[-1]) == family) > 1
    return f"{family}, {first[:1]}." if shared and first else family


_ROLES = """
select p.id::text, p.full_name, p.given_name, p.family_name, r.party, r.chamber_id,
       r.start_date, r.end_date, r.start_known,
       array(select o.name from core.person_other_names o where o.person_id = p.id), d.code
  from core.person_roles r
  join core.people p on p.id = r.person_id and p.merged_into is null
  left join core.districts d on d.id = r.district_id
 where exists (select 1 from core.person_roles h
                where h.person_id = r.person_id and h.chamber_id = any(%s))
"""


def load_roster(conn: Any) -> Roster:
    """Every Hawaii legislator's roles, and each chamber's seats."""
    cur = conn.cursor()
    cur.execute(_ROLES, (list(CHAMBERS),))
    roles: list[Role] = []
    spans: dict[str, list[tuple[date, date | None]]] = defaultdict(list)
    for pid, full, given, family, party, chamber, start, end, known, others, code in cur.fetchall():
        spans[pid].append((start, end))
        if chamber in CHAMBERS:
            m = member(pid, full, given, family, party, None, code, others)
            roles.append(Role(m, chamber, start, end, bool(known), code))
    cur.execute("select id, seats from core.chambers where id = any(%s)", (list(CHAMBERS),))
    seats = {str(c): int(n) for c, n in cur.fetchall() if n is not None}
    conn.commit()
    return Roster(roles, seats, dict(spans))
