"""Former members from openstates/people `data/<state>/retired/` (K-220, decision 0300).

The people import reads only `data/<state>/legislature`, the members seated now, so a vote
from an earlier term has no roster for the members who have since left: the name matcher
(`pipeline.cast_names`) finds no one to link, and those casts have no person and no party.
This import reads every state's retired files from the same repository archive the committees
import reads (`committees.ARCHIVE`, decision 0264) and stores each former member's ended
roles, then, for each state:

- fills party and district on the casts of these people that were linked with no party
  (`cast_parties`), and
- links that state's casts and sponsors with no person by name (`legislators.relink_chambers`,
  K-225, decision 0306), now that the roster on the vote date includes them.

Only ended roles are stored: a retired member holds no seat, so a role with no end date is
left out and counted, and `close_departed` never has to end it again. A file with no usable
role adds no profile. `us` is skipped: Congress comes from congress-legislators. Washington is
read like every other state (K-259, decision 0338): the WSLWS roster knows only the members of
the bienniums it loaded, so its former members' earlier votes need these files. A former member
the WSLWS roster stored first (a profile with no OCD id) is adopted, so the casts the roster
linked by member id and the earlier casts linked by name land on one profile (`adopt_former`).

Writes no events (rule 5).
"""

from __future__ import annotations

import io
import re
import tarfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

import yaml

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.roles import replace_roles
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state
from kestrel_ingest.people import cast_parties
from kestrel_ingest.people.committees import ARCHIVE
from kestrel_ingest.people.openstates import (
    StatePerson,
    parse_person,
    replace_other_names,
    upsert_person,
)
from kestrel_ingest.pipeline.legislators import Span, earliest, relink_chambers, role_spans

__all__ = ["ARCHIVE", "importer", "retired_files"]

_PATH = re.compile(r"(?:^|/)data/([a-z]{2})/retired/([^/]+\.ya?ml)$")
# Congress comes from congress-legislators (decision 0005). Washington is not skipped, unlike
# the committees import: its roster writes committees, but not the members of earlier terms.
SKIP = frozenset({"us"})

# A profile another loader made (the WSLWS roster): no OCD or Bioguide id, a role in the same
# chamber and district, the same family name, and a span that meets one of the former member's
# roles.
_SAME_SERVICE = (
    "select distinct p.id from core.people p join core.person_roles r on r.person_id = p.id"
    " join core.districts d on d.id = r.district_id"
    " where p.ocd_person_id is null and p.bioguide_id is null and p.merged_into is null"
    " and r.chamber_id = %s and d.code = %s and lower(p.family_name) = lower(%s)"
    " and r.start_date <= %s and (r.end_date is null or r.end_date >= %s)"
)


def adopt_former(conn: Any, run: Run, p: StatePerson) -> None:
    """Give the OCD id to the one profile with no outside id that served in one of this former
    member's seats while they held it, so the import updates that profile instead of making a
    second one with the member's votes split between them. More than one such profile is left
    as it is: a second profile is safer than joining two people."""
    if not p.family_name:
        return
    cur = conn.cursor()
    cur.execute("select 1 from core.people where ocd_person_id = %s", (p.ocd_person_id,))
    if cur.fetchone() is not None:
        return
    found: set[Any] = set()
    for r in p.roles:
        if r.district_code and r.end_date is not None:
            cur.execute(
                _SAME_SERVICE,
                (r.chamber_id, r.district_code, p.family_name, r.end_date, r.start_date),
            )
            found.update(row[0] for row in cur.fetchall())
    if len(found) != 1:
        return
    cur.execute(
        "update core.people set ocd_person_id = %s, updated_at = now() where id = %s",
        (p.ocd_person_id, found.pop()),
    )
    run.counts["people_adopted"] += 1


def retired_files(archive: bytes) -> dict[str, list[tuple[str, bytes]]]:
    """The retired member files in a repository archive (.tar.gz), by state, in path order."""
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


def import_state(
    conn: Any, run: Run, raw: RawObject, state: str, files: list[tuple[str, bytes]], day: date
) -> None:
    chambers = [c.id for c in ensure_state(conn, state)]
    # Commit the seed rows before the load, so no chamber row lock waits on it
    # (K-311, decision 0384). Tests roll back instead.
    if run.commit_every:
        conn.commit()
    loaded: list[str] = []
    since: date | None = None  # the earliest role start of a member added or changed
    spans: list[Span] = []  # the days those members sat, before and after (decision 0691)
    for path, body in files:
        with run.item(path):
            person = parse_person(yaml.safe_load(body), state, day)
            run.counts["roles_skipped"] += person.skipped_roles
            if person.covered_roles:
                run.counts["roles_covered"] += person.covered_roles
            ended = [r for r in person.roles if r.end_date is not None]
            if dropped := len(person.roles) - len(ended):
                run.counts["open_roles_dropped"] += dropped
            if not ended:
                run.counts["people_without_roles"] += 1
                continue
            person = replace(person, roles=ended)
            adopt_former(conn, run, person)
            written = run.counts["people_inserted"] + run.counts["people_updated"]
            person_id = upsert_person(conn, run, raw, person)
            seats: list[tuple[str, date, date | None, bool]] = []
            replaced = replace_roles(conn, person_id, chambers, person.roles, day, seats=seats)
            # The other names the file gives, which the matcher reads (decision 0377).
            named = replace_other_names(conn, person_id, person.other_names)
            if named:
                run.counts["other_names_replaced"] += 1
            changed = run.counts["people_inserted"] + run.counts["people_updated"] > written
            if replaced or named or changed:
                since = earliest(since, person.roles)
                spans.extend(role_spans(seats))
            if replaced:
                run.counts["roles_replaced"] += 1
                # The person's casts and the roles they read commit together (decision 0273).
                mine = cast_parties.votes_of(conn.cursor(), [], chambers, [person_id])
                if refreshed := cast_parties.fill(conn, mine, [person_id]):
                    run.counts["casts_filled"] += refreshed
            loaded.append(person_id)
    votes = cast_parties.votes_of(conn.cursor(), loaded, chambers)
    if filled := cast_parties.fill(conn, votes, commit=bool(run.commit_every)):
        run.counts["casts_filled"] += filled
    # Link the state's casts and sponsors with no person from the earliest changed role, in
    # batches each committed when the run commits as it goes (tests roll back instead). The
    # trigger fills party and district on what it links. Casts only on the days the changed
    # members sat (K-710, decision 0691).
    if since is not None:
        run.counts.update(
            relink_chambers(conn, chambers, since, spans=spans, commit=bool(run.commit_every))
        )


def importer(
    today: date | None = None, states: set[str] | None = None
) -> Callable[[Any, Run, list[RawObject]], None]:
    """The `retired-people` backfill: every state in the archive (or `states`)."""

    def import_retired(conn: Any, run: Run, raws: list[RawObject]) -> None:
        day = today or date.today()
        for raw in raws:
            by_state = retired_files(raw.payload)
            for state in sorted(by_state):
                if state in SKIP or state not in BY_ABBR:
                    continue
                if states is not None and state not in states:
                    continue
                import_state(conn, run, raw, state, by_state[state], day)
                if run.commit_every:
                    conn.commit()

    return import_retired
