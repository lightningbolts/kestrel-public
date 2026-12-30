"""Committee seats from a full committee listing (K-171, decision 0264).

A listing (openstates/people's `data/<state>/committees`, or congress-legislators'
`committee-membership-current.yaml`) is the whole current membership of a jurisdiction's
committees. Outside Washington, whose roster writes its own seats, it is the one source of
`core.committee_members` for the sessions it fills, so each import replaces that set: a seat
not in the listing is removed and a new one added. An unchanged listing writes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

# One seat: committee id, person id, role.
Seat = tuple[str, str, str]

ROLES = ("chair", "vice_chair", "ranking", "assistant_ranking", "member")


def seat_role(title: str | None) -> str:
    """A source's title for a seat ('Chairman', 'co-chair', 'Ranking Member', 'vice chair',
    'presidente', 'Ex Officio') as a core.committee_members role. A title that names no chair
    or ranking seat (ex officio, alternate, secretary) is 'member'."""
    text = " ".join((title or "").lower().replace("-", " ").split())
    if not text:
        return "member"
    if "assistant ranking" in text:
        return "assistant_ranking"
    if "ranking" in text:
        return "ranking"
    # Illinois names its ranking minority member the party's spokesperson ('Republican
    # Spokesperson'), Minnesota the party's lead ('DFL party lead'), decision 0714.
    if "spokesperson" in text or text.endswith(" lead"):
        return "ranking"
    if "vice" in text and ("chair" in text or "presid" in text):
        return "vice_chair"
    if "chair" in text or text in ("presidente", "presidenta"):
        return "chair"
    return "member"


def current_sessions(cur: Any, jurisdiction_id: str, today: date) -> list[str]:
    """The sessions a current listing fills: the newest top-level session that has started,
    and every later one (the People page reads the newest top-level session, which can be one
    that has not started yet). A session that a newer one has followed is left as it was."""
    cur.execute(
        "select id, start_date from core.sessions where jurisdiction_id = %s"
        " and parent_id is null order by start_date desc nulls last, identifier desc",
        (jurisdiction_id,),
    )
    rows = cur.fetchall()
    out: list[str] = []
    for sid, start in rows:
        if start is not None and start > today:
            out.append(str(sid))
            continue
        out.append(str(sid))
        break
    return out


def replace_seats(
    cur: Any,
    jurisdiction_id: str,
    session_ids: Iterable[str],
    seats: Iterable[Seat],
    remove: bool = True,
) -> tuple[int, int]:
    """Make the jurisdiction's committee seats in these sessions exactly `seats`. With
    `remove` false (a partial listing), only add the missing ones. Returns (added, removed)."""
    unique = sorted(set(seats))
    committees = [s[0] for s in unique]
    people = [s[1] for s in unique]
    roles = [s[2] for s in unique]
    added = removed = 0
    for sid in session_ids:
        if remove and unique:
            cur.execute(
                "delete from core.committee_members m using core.committees k"
                " where k.id = m.committee_id and k.jurisdiction_id = %s and m.session_id = %s"
                " and (m.committee_id, m.person_id, m.role) not in"
                " (select * from unnest(%s::uuid[], %s::uuid[], %s::text[]))",
                (jurisdiction_id, sid, committees, people, roles),
            )
            removed += max(int(cur.rowcount or 0), 0)
        cur.execute(
            "insert into core.committee_members (committee_id, person_id, session_id, role)"
            " select u.c, u.p, %s, u.r from unnest(%s::uuid[], %s::uuid[], %s::text[])"
            " as u(c, p, r) on conflict (committee_id, person_id, session_id, role) do nothing",
            (sid, committees, people, roles),
        )
        added += max(int(cur.rowcount or 0), 0)
    return added, removed
