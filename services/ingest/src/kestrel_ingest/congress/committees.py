"""congress-legislators committees -> core.committees and core.committee_members (K-171).

Reads `committees-current.yaml` (committees and their subcommittees) and
`committee-membership-current.yaml` (members by bioguide id, keyed by thomas id: 'HSAG' for a
committee, 'HSAG03' for its subcommittee).

A committee's key is the BILLSTATUS one, `govinfo/<thomas id><subcommittee id or 00>` in lower
case ('govinfo/hsag00', 'govinfo/hsag03'), so both sources name one row. A row BILLSTATUS
already stored is left as it is (`commit.add_committee`); a missing one is added with a name in
the BILLSTATUS style ('Agriculture Committee'). Seats go to the current Congress
(`committee_seats.current_sessions`) and replace the stored set there (decision 0264). Writes
no events (rule 5).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import yaml

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import US, ensure_us
from kestrel_ingest.pipeline.commit import add_committee, reclassify_committees
from kestrel_ingest.pipeline.committee_seats import (
    Seat,
    current_sessions,
    replace_seats,
    seat_role,
)
from kestrel_ingest.snapshot import CommitteeSnap

COMMITTEES = "committees-current.yaml"
MEMBERSHIP = "committee-membership-current.yaml"
CHAMBERS = {"house": "us-lower", "senate": "us-upper", "joint": None}
_PREFIX = re.compile(
    r"^(?:house|senate|joint)\s+(?:permanent\s+|special\s+|select\s+)*committee\s+(?:on\s+)?"
    r"(?:the\s+)?",
    re.I,
)


def source_key(thomas_id: str, sub_id: str | None = None) -> str:
    return f"govinfo/{thomas_id.lower()}{(sub_id or '00').lower()}"


def committee_name(name: str) -> str:
    """'House Committee on Agriculture' -> 'Agriculture Committee', as BILLSTATUS names it. A
    name without that prefix ('Joint Economic Committee') is kept."""
    short = _PREFIX.sub("", name).strip()
    return f"{short} Committee" if short != name.strip() else name.strip()


def parse_committees(doc: list[dict[str, Any]]) -> list[CommitteeSnap]:
    out: list[CommitteeSnap] = []
    for c in doc:
        chamber = CHAMBERS.get(str(c.get("type")))
        key = source_key(str(c["thomas_id"]))
        classification = "joint" if chamber is None else "committee"
        out.append(
            CommitteeSnap(
                source_key=key,
                name=committee_name(str(c["name"])),
                chamber_id=chamber,
                classification=classification,  # type: ignore[arg-type]
            )
        )
        for s in c.get("subcommittees") or []:
            out.append(
                CommitteeSnap(
                    source_key=source_key(str(c["thomas_id"]), str(s["thomas_id"])),
                    name=f"{' '.join(str(s['name']).split())} Subcommittee",
                    chamber_id=chamber,
                    classification="subcommittee",
                    parent_source_key=key,
                )
            )
    return out


def membership_key(thomas: str) -> str:
    """'HSAG' -> 'govinfo/hsag00', 'HSAG03' -> 'govinfo/hsag03'."""
    return source_key(thomas[:4], thomas[4:] or None)


def import_committees(
    conn: Any, run: Run, raws: list[RawObject], today: date | None = None
) -> None:
    day = today or date.today()
    by_name = {raw.url.rsplit("/", 1)[-1]: raw for raw in raws}
    if COMMITTEES not in by_name or MEMBERSHIP not in by_name:
        run.error("congress-committees", "both committee files are needed")
        return
    ensure_us(conn)
    cur = conn.cursor()
    sessions = current_sessions(cur, US, day)
    if not sessions:
        run.error("congress-committees", "no Congress session is stored")
        return
    listing = by_name[COMMITTEES]
    ids: dict[str, str] = {}
    errors = len(run.errors)
    for snap in parse_committees(yaml.safe_load(listing.payload)):
        with run.item(snap.source_key):
            ids[snap.source_key] = add_committee(cur, US, snap, listing.id, run.id)
            run.counts["committees"] += 1
    members = yaml.safe_load(by_name[MEMBERSHIP].payload) or {}
    cur.execute("select bioguide_id, id from core.people where bioguide_id is not null")
    people = {str(k): str(v) for k, v in cur.fetchall()}
    seats: list[Seat] = []
    for thomas, rows in sorted(members.items()):
        committee_id = ids.get(membership_key(str(thomas)))
        if committee_id is None:
            run.counts["membership_without_committee"] += 1
            continue
        for m in rows or []:
            pid = people.get(str(m.get("bioguide") or ""))
            if pid is None:
                run.counts["members_unmatched"] += 1
            else:
                seats.append((committee_id, pid, seat_role(m.get("title"))))
    complete = len(run.errors) == errors and bool(seats)
    added, removed = replace_seats(cur, US, sessions, seats, remove=complete)
    run.counts["seats_added"] += added
    run.counts["seats_removed"] += removed
    if not complete:
        run.counts["seats_removal_skipped"] += 1
    run.counts["kinds_changed"] += reclassify_committees(cur, run.id)
