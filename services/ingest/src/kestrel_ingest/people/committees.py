"""openstates/people committees -> core.committees and core.committee_members (K-171).

Reads every state's `data/<state>/committees/*.yml` from one archive of the repository
(`ARCHIVE`, one request a day instead of one GitHub API listing per state, decision 0264).
Each file is one committee, keyed by its `ocd-organization/...` id (the key the Open States
live runner also uses), with its members by `ocd-person/...` id and their roles.

- A top-level committee already stored for the same chamber and name
  (`committee_identity.group_name`) under another key, by another adapter or by another file of
  this repository (which carries two files, two ids, for some committees: Ohio House Finance),
  is reused rather than stored twice: the group's canonical row (K-422, decision 0480).
- The kind comes from the shared classifier (`committee_kinds`), in `pipeline.commit`.
- Seats go to the jurisdiction's current sessions (`committee_seats.current_sessions`) and
  replace the stored set there. A state with any file that failed only adds seats.
- Washington (its roster writes its committees and seats) and the `us` directory (Congress
  comes from congress-legislators) are skipped.

Writes no events (rule 5).
"""

from __future__ import annotations

import io
import re
import tarfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import yaml

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.pipeline.commit import reclassify_committees, write_committees
from kestrel_ingest.pipeline.committee_identity import (
    Group,
    Stored,
    canonical_committees,
    group_of,
)
from kestrel_ingest.pipeline.committee_links import relink_jurisdiction
from kestrel_ingest.pipeline.committee_seats import (
    Seat,
    current_sessions,
    replace_seats,
    seat_role,
)
from kestrel_ingest.snapshot import CommitteeSnap

ARCHIVE = "https://codeload.github.com/openstates/people/tar.gz/refs/heads/main"
SKIP = frozenset({"us", "wa"})
_PATH = re.compile(r"(?:^|/)data/([a-z]{2})/committees/([^/]+\.ya?ml)$")


@dataclass(frozen=True)
class Member:
    ocd_person_id: str | None
    role: str


@dataclass(frozen=True)
class StateCommittee:
    org_id: str
    name: str
    chamber_id: str | None
    classification: str
    parent_org_id: str | None
    members: tuple[Member, ...]


def committee_files(archive: bytes) -> dict[str, list[tuple[str, bytes]]]:
    """The committee files in a repository archive (.tar.gz), by state, in path order."""
    out: dict[str, list[tuple[str, bytes]]] = defaultdict(list)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for info in tar:
            m = _PATH.search(info.name)
            if not info.isfile() or m is None:
                continue
            f = tar.extractfile(info)
            if f is not None:
                out[m.group(1)].append((info.name, f.read()))
    return {s: sorted(files) for s, files in out.items()}


def chamber_of(state: str, chamber: str) -> tuple[str | None, str]:
    """(chamber id, classification) for a file's `chamber`. 'legislature' is the whole
    legislature: Nebraska's and DC's one chamber, or a joint committee elsewhere."""
    if chamber in ("upper", "lower"):
        return f"{state}-{chamber}", "committee"
    if state == "ne":
        return "ne-legislature", "committee"
    if state == "dc":
        return "dc-council", "committee"
    return None, "joint"


def parse_committee(doc: dict[str, Any], state: str) -> StateCommittee:
    chamber_id, classification = chamber_of(state, str(doc.get("chamber") or "legislature"))
    parent = doc.get("parent")
    if doc.get("classification") == "subcommittee":
        classification = "subcommittee"
    members = tuple(
        Member(m.get("person_id") or None, seat_role(m.get("role")))
        for m in doc.get("members") or []
    )
    return StateCommittee(
        org_id=str(doc["id"]),
        name=" ".join(str(doc["name"]).split()),
        chamber_id=chamber_id,
        classification=classification,
        parent_org_id=str(parent) if parent else None,
        members=members,
    )


def _existing(cur: Any, jur: str) -> dict[Group, Stored]:
    """This jurisdiction's canonical top-level committees by (chamber, name) (decision 0480):
    the import's first read after it commits the seed rows."""
    return canonical_committees(cur, jur)


def import_state(
    conn: Any, run: Run, raw: RawObject, state: str, files: list[tuple[str, bytes]], day: date
) -> list[str]:
    """Returns the sessions it seated: the current ones, or none."""
    jur = jurisdiction_id(BY_ABBR[state])
    ensure_state(conn, state)
    # Commit the seed rows before the load, so no chamber row lock waits on it
    # (K-311, decision 0384). Tests roll back instead.
    if run.commit_every:
        conn.commit()
    cur = conn.cursor()
    sessions = current_sessions(cur, jur, day)
    if not sessions:
        run.counts["states_without_session"] += 1
        return []
    parsed: list[tuple[str, StateCommittee]] = []
    errors = len(run.errors)
    for path, body in files:
        with run.item(path):
            parsed.append((path, parse_committee(yaml.safe_load(body), state)))
    canonical = _existing(cur, jur)
    cur.execute(
        "select ocd_person_id, id from core.people where ocd_person_id = any(%s)",
        (sorted({m.ocd_person_id for _, c in parsed for m in c.members if m.ocd_person_id}),),
    )
    people = {str(k): str(v) for k, v in cur.fetchall()}
    seats: list[Seat] = []
    # Parents before their subcommittees, so a subcommittee finds its parent's kind.
    folded: dict[str, CommitteeSnap] = {}  # files reused for another row, by their key
    for path, c in sorted(parsed, key=lambda p: (p[1].parent_org_id is not None, p[0])):
        with run.item(path):
            snap = CommitteeSnap(
                source_key=c.org_id,
                name=c.name,
                chamber_id=c.chamber_id,
                classification=c.classification,  # type: ignore[arg-type]
                parent_source_key=c.parent_org_id,
            )
            group = group_of(c.chamber_id, c.name)
            reuse = canonical.get(group) if c.parent_org_id is None and group[1] else None
            if reuse is not None and reuse.source_key != c.org_id:
                committee_id = reuse.committee_id
                folded[c.org_id] = snap
                run.counts["committees_reused"] += 1
            else:
                # A subcommittee of a folded file goes under the row its parent folded into.
                parent = folded.get(c.parent_org_id or "")
                batch = [snap] if parent is None else [parent, snap]
                committee_id = write_committees(cur, jur, batch, raw.id, run.id)[c.org_id]
                if c.parent_org_id is None and group[1] and group not in canonical:
                    # A second file of this committee in the same archive folds into this one.
                    canonical[group] = Stored(committee_id, c.org_id, "")
            run.counts["committees"] += 1
            for m in c.members:
                pid = people.get(m.ocd_person_id or "")
                if pid is None:
                    run.counts["members_unmatched"] += 1
                else:
                    seats.append((committee_id, pid, m.role))
    complete = len(run.errors) == errors and bool(seats)
    added, removed = replace_seats(cur, jur, sessions, seats, remove=complete)
    run.counts["seats_added"] += added
    run.counts["seats_removed"] += removed
    if not complete:
        run.counts["seats_removal_skipped"] += 1
    run.counts["states"] += 1
    return sessions


def importer(
    today: date | None = None, states: set[str] | None = None
) -> Callable[[Any, Run, list[RawObject]], None]:
    """The `committees` backfill: every state in the archive (or `states`), then the shared
    classifier over every stored committee."""

    def import_committees(conn: Any, run: Run, raws: list[RawObject]) -> None:
        day = today or date.today()
        for raw in raws:
            by_state = committee_files(raw.payload)
            for state in sorted(by_state):
                if state in SKIP or state not in BY_ABBR:
                    continue
                if states is not None and state not in states:
                    continue
                sessions = import_state(conn, run, raw, state, by_state[state], day)
                if run.commit_every:  # tests roll back instead
                    conn.commit()
                # Actions and votes stored before these committees were seated (K-227), in the
                # sessions they were seated in: an earlier session's rows were tried when it
                # was current, and the catch-up command covers every session (K-311).
                linked = relink_jurisdiction(
                    conn,
                    jurisdiction_id(BY_ABBR[state]),
                    commit=bool(run.commit_every),
                    sessions=sessions,
                )
                run.counts.update(linked)
        run.counts["kinds_changed"] += reclassify_committees(conn.cursor(), run.id)

    return import_committees
