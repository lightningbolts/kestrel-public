"""One committee row per committee across sources (K-422, decision 0480).

Several sources name one committee under their own keys: the Ohio fast adapter's
`oh-solar/cmte_h_finance_1`, the Open States people repository's `ocd-organization/...` (which
itself carries two files, two ids, for some committees), a hearing feed's code. A top-level
committee is one committee per jurisdiction, chamber (None for a joint committee), and name as
`group_name` reduces it (`committee_kinds.match_name`, less a leading chamber word).

The canonical row of such a group is its active row with seats, then the Open States row, then
the oldest (the lowest uuid v7 id). A writer that brings a key with no active row of its own
takes the canonical row's id instead of inserting one, and resolves by name again on every run:
no alias table, so the same payload gives the same id twice and writes nothing new. A key whose
own row is active keeps it (that row is the group's only active one once the repair command,
`pipeline.committee_dedupe`, has run). Subcommittees are not folded: their parent and name
already tell them apart.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from kestrel_ingest.committee_kinds import match_name
from kestrel_ingest.snapshot import CommitteeSnap

__all__ = [
    "Group",
    "Stored",
    "active_groups",
    "canonical_committees",
    "canonical_parent",
    "group_name",
    "group_of",
    "resolve_keys",
]

Group = tuple[str | None, str]  # (chamber id, group_name)

OPEN_STATES = "ocd-organization/"

# Active top-level committees, best first within a group (decision 0480).
CANONICAL = """
select c.id::text, c.chamber_id, c.name, c.source_key, c.kind
  from core.committees c
 where c.jurisdiction_id = %s and c.parent_id is null and c.active
 order by exists (select 1 from core.committee_members m where m.committee_id = c.id) desc,
          coalesce(left(c.source_key, 17) = 'ocd-organization/', false) desc,
          c.id
"""


@dataclass(frozen=True)
class Stored:
    committee_id: str
    source_key: str | None
    kind: str


# A leading chamber word ("House Finance Committee"); "select" and "joint" stay, since a select
# committee and a standing one of one subject can sit side by side.
_CHAMBER_LEAD = re.compile(r"^(?:house|senate|assembly) (?:committee (?:on |of )?(?:the )?)?")


def group_name(name: str) -> str:
    """'Finance', 'Committee on Finance', 'House Finance Committee': 'finance'."""
    text = match_name(name)
    return _CHAMBER_LEAD.sub("", text) or text


def group_of(chamber_id: str | None, name: str) -> Group:
    return (chamber_id, group_name(name))


def active_groups(cur: Any, jurisdiction_id: str) -> dict[Group, list[Stored]]:
    """The jurisdiction's active top-level committees by group, the canonical row first."""
    cur.execute(CANONICAL, (jurisdiction_id,))
    out: dict[Group, list[Stored]] = {}
    for cid, chamber, name, key, kind in cur.fetchall():
        group = group_of(chamber, str(name))
        if group[1]:
            stored = Stored(str(cid), None if key is None else str(key), str(kind))
            out.setdefault(group, []).append(stored)
    return out


def canonical_committees(cur: Any, jurisdiction_id: str) -> dict[Group, Stored]:
    """The canonical active top-level committee of each group in the jurisdiction."""
    return {g: rows[0] for g, rows in active_groups(cur, jurisdiction_id).items()}


def resolve_keys(
    cur: Any, jurisdiction_id: str, committees: Iterable[CommitteeSnap]
) -> dict[str, Stored]:
    """For each top-level committee snap whose key has no active row, the canonical committee
    of its chamber and name, when one is stored. Snaps not in the result are written under
    their own key as before."""
    top = [c for c in committees if c.parent_source_key is None and group_name(c.name)]
    if not top:
        return {}
    cur.execute(
        "select source_key from core.committees where source_key = any(%s) and active",
        (sorted({c.source_key for c in top}),),
    )
    live = {str(r[0]) for r in cur.fetchall()}
    wanted = [c for c in top if c.source_key not in live]
    if not wanted:
        return {}
    canonical = canonical_committees(cur, jurisdiction_id)
    out: dict[str, Stored] = {}
    for c in wanted:
        found = canonical.get(group_of(c.chamber_id, c.name))
        if found is not None and found.source_key != c.source_key:
            out[c.source_key] = found
    return out


def canonical_parent(cur: Any, jurisdiction_id: str, row: tuple[Any, ...]) -> tuple[str, str]:
    """A subcommittee's parent as stored (id, kind, active, chamber, name, parent id): a
    retired top-level copy gives way to its group's canonical row."""
    cid, kind, active, chamber, name, parent = row
    if not active and parent is None:
        found = canonical_committees(cur, jurisdiction_id).get(group_of(chamber, str(name)))
        if found is not None:
            return found.committee_id, found.kind
    return str(cid), str(kind)
