"""openstates/people YAML -> core.people and core.person_roles (spec section 8).

Reads one file per person from data/<state>/legislature. A person is keyed by ocd_person_id.
The source already lists stretches of service, so its roles are kept as they are; only an
overlap inside one chamber is clipped. A current role with no start date starts at the start of
the current term (term_start, decision 0087), and an ended role with no start date the day
before its end; either is stored with start_known = false, and the name matcher counts the
member as seated before that date (decision 0334). An ended role with no start date that
overlaps a dated role of the same type is left out and counted: after a redistricting the source
lists the old district that way, ending after the new term began, and it would otherwise end the
current role (decision 0436). A role with no party is left out and counted.

The other full names the source gives for a person are kept in core.person_other_names and
replaced on each import (decision 0377): each `other_names` entry with a first name of two or
more letters, and the name a profile URL's last path segment spells on Ballotpedia or on the
legislature's own site ("rafael-santos-ortiz" for Rafy Santos), less the nickname the member
goes by ("chino" in "axel-chino-roque-gracia"). The sponsor and cast matcher reads their
first names.
"""

from __future__ import annotations

import io
import json
import re
import tarfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import partial
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.roles import (
    DistrictCache,
    Role,
    close_current,
    jsonb,
    merge_stretches,
    party_name,
    replace_roles,
    resolve_roles,
    roles_unchanged,
)
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import BY_ABBR, STATES, ensure_state, jurisdiction_id
from kestrel_ingest.people import cast_parties
from kestrel_ingest.pipeline.legislators import (
    TITLES,
    Span,
    earliest,
    fold,
    other_first,
    relink_chambers,
    role_spans,
)

ARCHIVE = "https://codeload.github.com/openstates/people/tar.gz/refs/heads/main"
_LEGISLATURE_PATH = re.compile(r"(?:^|/)data/([a-z]{2})/legislature/([^/]+\.ya?ml)$")
ROLE_TYPES = {"upper", "lower", "legislature"}


def legislature_files(archive: bytes) -> dict[str, list[tuple[str, bytes]]]:
    """Current legislature YAML files in an openstates/people .tar.gz archive, by state."""
    out: dict[str, list[tuple[str, bytes]]] = defaultdict(list)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for info in tar:
            m = _LEGISLATURE_PATH.search(info.name)
            if not info.isfile() or m is None:
                continue
            f = tar.extractfile(info)
            if f is not None:
                out[m.group(1)].append((info.name, f.read()))
    return {s: sorted(files) for s, files in out.items()}


@dataclass(frozen=True)
class StatePerson:
    ocd_person_id: str
    full_name: str
    given_name: str | None
    family_name: str | None
    sort_name: str
    image_url: str | None
    contact: dict[str, Any]
    links: list[dict[str, str]]
    roles: list[Role]
    skipped_roles: int
    # (name, source) pairs: the other full names the source gives (decision 0377).
    other_names: tuple[tuple[str, str], ...] = ()
    # Undated ended roles left out because a dated role covers them (decision 0436).
    covered_roles: int = 0


def _d(value: Any) -> date | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def term_start(today: date) -> date:
    """January 1 of the latest odd year: the start of the current two-year term period, which
    every legislature's current members were serving in or were elected into (decision 0087)."""
    return date(today.year if today.year % 2 else today.year - 1, 1, 1)


def _party_on(parties: list[dict[str, Any]], day: date) -> str | None:
    best: tuple[date, str] | None = None
    for p in parties:
        start, end = _d(p.get("start_date")) or date.min, _d(p.get("end_date"))
        if start <= day and (end is None or day <= end) and (best is None or start >= best[0]):
            best = (start, party_name(p["name"]))
    return best[1] if best else None


def _party_changes(parties: list[dict[str, Any]], start: date, end: date | None) -> list[date]:
    """Start dates of party entries that fall inside (start, end), in order."""
    days = {_d(p.get("start_date")) for p in parties}
    return sorted(d for d in days if d and start < d and (end is None or d < end))


def chamber_for(state: str, role_type: str) -> str:
    if role_type == "legislature":
        return "ne-legislature" if state == "ne" else f"{state}-council"
    return f"{state}-{role_type}"


# Sites whose profile URL spells a member's full name (decision 0377): Ballotpedia for every
# state, and the legislature's own sites. Another host's path (LinkedIn, Wikipedia, a vendor's
# copy of a chamber's site) is not read.
PROFILE_HOSTS: tuple[str, ...] = ("ballotpedia.org",)
LEGISLATURE_HOSTS: dict[str, tuple[str, ...]] = {"pr": ("senado.pr.gov", "camara.pr.gov")}
_URL_WORDS = re.compile(r"[-_\s]+")
_LETTERS = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")  # "Montañez", "O'Brien"; not "(Ohio)"


def url_name(
    url: str, family: str | None, nicknames: set[str], hosts: tuple[str, ...]
) -> str | None:
    """The full name a profile URL spells, or None. The host must be one of `hosts`; the last
    path segment is split on '-' and '_' and percent-decoded, a leading title ("hon") goes, and
    a later word that is a nickname goes ("axel-chino-roque-gracia" is "Axel Roque Gracia").
    Kept only when it is two or more words of letters, its first word is a first name of two or
    more letters that is not the nickname, and the member's family name follows it."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not family or not any(host == h or host.endswith("." + h) for h in hosts):
        return None
    segments = [x for x in parts.path.split("/") if x]
    if not segments:
        return None
    words = [w for w in _URL_WORDS.split(unquote(segments[-1])) if w]
    while words and fold(words[0]) in TITLES:
        words = words[1:]
    folded = [fold(w) for w in words]
    if len(words) < 2 or not all(_LETTERS.fullmatch(w) and fold(w) for w in words):
        return None
    if len(folded[0]) < 2 or folded[0] in nicknames:
        return None
    keep = [0] + [i for i in range(1, len(words)) if folded[i] not in nicknames]
    words, folded = [words[i] for i in keep], [folded[i] for i in keep]
    fam = fold(family).split()
    if not any(folded[i : i + len(fam)] == fam for i in range(1, len(folded) - len(fam) + 1)):
        return None
    return " ".join(w[:1].upper() + w[1:] for w in words)


def other_names(doc: dict[str, Any], state: str) -> tuple[tuple[str, str], ...]:
    """The other full names one person file gives, as (name, source) pairs; source is
    'other_names' or 'profile_url'. One name spelled twice is kept once, the source's own
    `other_names` first; the person's `name` is not repeated."""
    name = " ".join(str(doc.get("name") or "").split())
    nicknames = {w for n in (doc.get("given_name"), name) if n for w in fold(str(n)).split()[:1]}
    seen = {fold(name)}
    out: list[tuple[str, str]] = []
    for o in doc.get("other_names") or []:
        text = " ".join(str(o.get("name") or "").split())
        if text and fold(text) not in seen and other_first(text):
            seen.add(fold(text))
            out.append((text, "other_names"))
    hosts = PROFILE_HOSTS + LEGISLATURE_HOSTS.get(state, ())
    for link in [*(doc.get("links") or []), *(doc.get("sources") or [])]:
        found = url_name(str(link.get("url") or ""), doc.get("family_name"), nicknames, hosts)
        if found and fold(found) not in seen and other_first(found):
            seen.add(fold(found))
            out.append((found, "profile_url"))
    return tuple(out)


def replace_other_names(conn: Any, person_id: str, names: tuple[tuple[str, str], ...]) -> bool:
    """Make the person's stored other names these (decision 0377). True when they changed."""
    cur = conn.cursor()
    cur.execute(
        "select name, source from core.person_other_names where person_id = %s", (person_id,)
    )
    if {(n, src) for n, src in cur.fetchall()} == set(names):
        return False
    cur.execute("delete from core.person_other_names where person_id = %s", (person_id,))
    if names:
        cur.execute(
            "insert into core.person_other_names (person_id, name, source)"
            " select %s, n, s from unnest(%s::text[], %s::text[]) as x(n, s)",
            (person_id, [n for n, _ in names], [src for _, src in names]),
        )
    return True


def parse_person(doc: dict[str, Any], state: str, today: date) -> StatePerson:
    jur = jurisdiction_id(BY_ABBR[state])
    parties = doc.get("party") or []
    roles: list[Role] = []
    skipped = covered = 0
    ours = [r for r in doc.get("roles") or [] if r.get("type") in ROLE_TYPES]
    ours = [r for r in ours if r.get("jurisdiction") == jur]
    dated = [
        (r["type"], _d(r.get("start_date")), _d(r.get("end_date")))
        for r in ours
        if r.get("start_date")
    ]
    for r in ours:
        start = _d(r.get("start_date"))
        end = _d(r.get("end_date"))
        known = start is not None
        if start is None and end is not None and _covered(r["type"], end, dated):
            covered += 1
            continue
        if start is None:
            # The source gives no start: a current role starts at the term's start, an ended
            # one the day before its end, and either is marked so (decision 0334).
            start = term_start(today) if end is None else end - timedelta(days=1)
            if end is not None and end > today and start > term_start(today):
                start = term_start(today)
        party = _party_on(parties, start) or (None if known else _party_on(parties, end or today))
        if party is None:
            skipped += 1
            continue
        reason = r.get("end_reason") if end else None
        chamber, district = chamber_for(state, r["type"]), str(r["district"]).strip()
        # A party change during the role splits it; the earlier part ends with party_change.
        for cut in _party_changes(parties, start, end):
            new_party = _party_on(parties, cut)
            if new_party is None or new_party == party:
                continue
            roles.append(
                Role(chamber, district, None, party, None, start, cut, "party_change", known)
            )
            start, party, known = cut, new_party, True
        roles.append(
            Role(
                chamber,
                district,
                None,
                party,
                None,
                start,
                end,
                reason if reason in _END_REASONS else ("other" if end else None),
                known,
            )
        )
    # A huge gap means the source's stretches are never joined, only clipped where they overlap.
    roles = sorted(roles, key=lambda r: (r.start_date, r.end_date or date.max))
    roles = close_current(merge_stretches(roles, gap_days=-36500), today)
    title = (doc.get("extras") or {}).get("title")
    roles = [replace(r, title=title) if r.end_date is None and title else r for r in roles]
    name = " ".join(str(doc["name"]).split())
    given, family = doc.get("given_name"), doc.get("family_name")
    offices = [
        {k: v for k, v in o.items() if k in ("classification", "address", "voice", "fax") and v}
        for o in doc.get("offices") or []
    ]
    contact: dict[str, Any] = {"offices": offices}
    if doc.get("email"):
        contact["email"] = doc["email"]
    links = [
        {k: v for k, v in link.items() if k in ("url", "note")}
        for link in doc.get("links") or []
        if link.get("url")
    ]
    return StatePerson(
        ocd_person_id=doc["id"],
        full_name=name,
        given_name=given,
        family_name=family,
        sort_name=f"{family}, {given}" if family and given else name,
        image_url=doc.get("image") or None,
        contact=contact,
        links=links,
        roles=roles,
        skipped_roles=skipped,
        other_names=other_names(doc, state),
        covered_roles=covered,
    )


def _covered(role_type: str, end: date, dated: list[tuple[str, date | None, date | None]]) -> bool:
    """Whether a role with no start date that ends on `end` overlaps a dated role of the same
    type (decision 0436). After a redistricting, openstates/people lists a member's new
    district from election day and also the old district, with no start, ending on the day the
    old term ended: Hawaii's 2022-12-30 after a new term from 2022-11-08. The import would give
    the undated role a start of the day before its end, and the clip in one chamber would then
    end the current role there. The dated role is the source's own record of that time, so the
    undated one is left out."""
    return any(
        t == role_type and s is not None and s < end and (e is None or e >= end)
        for t, s, e in dated
    )


_END_REASONS = {
    "term_end",
    "resigned",
    "died",
    "appointed_elsewhere",
    "expelled",
    "party_change",
    "redistricting",
    "other",
}


# A profile another loader made first (the Washington roster, decision 0053): no OCD id, an
# open role in the same chamber and district, and the same family name.
_SAME_SEAT = (
    "select distinct p.id from core.people p join core.person_roles r on r.person_id = p.id"
    " join core.districts d on d.id = r.district_id"
    " where p.ocd_person_id is null and p.bioguide_id is null and r.end_date is null"
    " and r.chamber_id = %s and d.code = %s and lower(p.family_name) = lower(%s)"
)


def adopt_same_seat(conn: Any, run: Run, p: StatePerson) -> None:
    """Give the OCD id to the one existing profile that already holds this person's current
    seat, so the import updates it instead of making a second profile with split votes."""
    current = [r for r in p.roles if r.end_date is None and r.district_code]
    if not current or not p.family_name:
        return
    cur = conn.cursor()
    cur.execute("select 1 from core.people where ocd_person_id = %s", (p.ocd_person_id,))
    if cur.fetchone() is not None:
        return
    r = current[-1]
    cur.execute(_SAME_SEAT, (r.chamber_id, r.district_code, p.family_name))
    rows = cur.fetchall()
    if len(rows) != 1:  # none, or not one clear match: a new profile, as before
        return
    cur.execute(
        "update core.people set ocd_person_id = %s, updated_at = now() where id = %s",
        (p.ocd_person_id, rows[0][0]),
    )
    run.counts["people_adopted"] += 1


def upsert_person(conn: Any, run: Run, raw: RawObject, p: StatePerson) -> str:
    adopt_same_seat(conn, run, p)
    cur = conn.cursor()
    cur.execute(
        "insert into core.people (ocd_person_id, full_name, given_name, family_name, sort_name,"
        " image_url, contact, links, raw_object_id, last_run_id)"
        " values (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)"
        " on conflict (ocd_person_id) do update set full_name = excluded.full_name,"
        " given_name = excluded.given_name, family_name = excluded.family_name,"
        " sort_name = excluded.sort_name, image_url = excluded.image_url,"
        " contact = excluded.contact, links = excluded.links,"
        " raw_object_id = excluded.raw_object_id, last_run_id = excluded.last_run_id,"
        " updated_at = now()"
        " where (people.full_name, people.given_name, people.family_name, people.sort_name,"
        " people.image_url, people.contact, people.links) is distinct from"
        " (excluded.full_name, excluded.given_name, excluded.family_name, excluded.sort_name,"
        " excluded.image_url, excluded.contact, excluded.links)"
        " returning id, (xmax = 0)",
        (
            p.ocd_person_id,
            p.full_name,
            p.given_name,
            p.family_name,
            p.sort_name,
            p.image_url,
            jsonb(p.contact),
            jsonb(p.links),
            raw.id,
            run.id,
        ),
    )
    row = cur.fetchone()
    if row is None:
        cur.execute("select id from core.people where ocd_person_id = %s", (p.ocd_person_id,))
        run.counts["people_unchanged"] += 1
        return str(cur.fetchone()[0])
    run.counts["people_inserted" if row[1] else "people_updated"] += 1
    return str(row[0])


def close_departed(conn: Any, chambers: list[str], seen: list[str], today: date) -> int:
    """Ends the open roles in these chambers of everyone not in `seen` (decision 0005).

    openstates/people moves a departed member's file out of the legislature directory, so a
    complete listing that no longer has a person means the person left. The role ends on the
    day the import noticed, with end_reason 'other'.
    """
    cur = conn.cursor()
    cur.execute(
        "update core.person_roles r set end_date = %s, end_reason = 'other'"
        " from core.people p where p.id = r.person_id and r.end_date is null"
        " and r.chamber_id = any(%s) and r.start_date < %s"
        " and (p.ocd_person_id is null or not (p.ocd_person_id = any(%s)))",
        (today, chambers, today, seen),
    )
    return int(cur.rowcount or 0)


def departed_spans(chambers: list[str], day: date) -> list[Span]:
    """The days `close_departed` changes who sits: from `day`, when the roles it ends stop
    counting, in each of the chambers (decision 0691)."""
    return [Span(c, day, date.max) for c in chambers]


def _preload_state(
    conn: Any, ocd_ids: list[str], chambers: list[str]
) -> tuple[
    dict[str, tuple[str, tuple[Any, ...]]],
    dict[str, list[tuple[Any, ...]]],
    dict[str, list[tuple[Any, ...]]],
    dict[str, set[tuple[str, str]]],
]:
    """Preload existing people, roles, and other_names for a state in 3 bulk queries."""
    if not ocd_ids:
        return {}, {}, {}, {}
    cur = conn.cursor()
    cur.execute(
        "select id, ocd_person_id, full_name, given_name, family_name, sort_name,"
        " image_url, contact, links from core.people where ocd_person_id = any(%s)",
        (ocd_ids,),
    )
    people: dict[str, tuple[str, tuple[Any, ...]]] = {}
    person_ids: list[str] = []
    for row in cur.fetchall():
        pid = str(row[0])
        person_ids.append(pid)
        contact = json.loads(row[7]) if isinstance(row[7], str) else row[7]
        links = json.loads(row[8]) if isinstance(row[8], str) else row[8]
        people[str(row[1])] = (pid, (row[2], row[3], row[4], row[5], row[6], contact, links))
    if not person_ids:
        return people, {}, {}, {}
    null_roles: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    other_roles: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    cur.execute(
        "select person_id, chamber_id, district_id, seat_label, party, title,"
        " start_date, end_date, end_reason, voting, start_known, source"
        " from core.person_roles where person_id = any(%s) and chamber_id = any(%s)",
        (person_ids, chambers),
    )
    for row in cur.fetchall():
        pid = str(row[0])
        if row[11] is None:
            null_roles[pid].append((row[1], str(row[2]) if row[2] else None, *row[3:11]))
        else:
            other_roles[pid].append((row[1], row[6], row[7]))
    other_names_map: dict[str, set[tuple[str, str]]] = defaultdict(set)
    cur.execute(
        "select person_id, name, source from core.person_other_names where person_id = any(%s)",
        (person_ids,),
    )
    for pid, name, src in cur.fetchall():
        other_names_map[str(pid)].add((str(name), str(src)))
    return people, null_roles, other_roles, other_names_map


def _import_state_items(
    conn: Any,
    run: Run,
    state: str,
    items: list[tuple[str, bytes, RawObject]],
    day: date,
    check_departed: bool,
    expected_count: int | None = None,
    district_cache: DistrictCache | None = None,
) -> None:
    chambers = [c.id for c in ensure_state(conn, state)]
    # Commit the seed rows before the load, so no chamber row lock waits on it
    # (K-311, decision 0384). Tests roll back instead.
    if run.commit_every:
        conn.commit()
    cache: DistrictCache = district_cache if district_cache is not None else {}
    parsed: list[tuple[str, RawObject, StatePerson]] = []
    errors_before = len(run.errors)
    for label, payload, raw in items:
        try:
            person = parse_person(yaml.safe_load(payload), state, day)
        except Exception as err:  # noqa: BLE001 - one bad file must not stop the rest
            run.error(label, f"{type(err).__name__}: {err}")
            continue
        parsed.append((label, raw, person))

    people_map, null_roles, other_roles, other_names_map = _preload_state(
        conn, [p.ocd_person_id for _, _, p in parsed], chambers
    )
    cur = conn.cursor()
    seen: list[str] = []
    loaded: list[str] = []
    since: date | None = None  # the earliest role start of a person added or changed
    spans: list[Span] = []  # the days those people sat, before and after (decision 0691)

    def one(raw: RawObject, person: StatePerson) -> None:
        nonlocal since
        written = run.counts["people_inserted"] + run.counts["people_updated"]
        person_id = upsert_person(conn, run, raw, person)
        seats: list[tuple[str, date, date | None, bool]] = []
        replaced = replace_roles(
            conn, person_id, chambers, person.roles, day, district_cache=cache, seats=seats
        )
        # A new other name may be the one a stored sponsor or cast prints (decision 0377).
        named = replace_other_names(conn, person_id, person.other_names)
        if named:
            run.counts["other_names_replaced"] += 1
        changed = run.counts["people_inserted"] + run.counts["people_updated"] > written
        if replaced or named or changed:
            since = earliest(since, person.roles)
            spans.extend(role_spans(seats))
        if replaced:
            run.counts["roles_replaced"] += 1
            # Refresh this person's casts inside the same item, so the new roles and the
            # casts that read them commit or roll back together: a retry after a failure
            # sees the roles change again (K-185, decision 0273).
            mine = cast_parties.votes_of(conn.cursor(), [], chambers, [person_id])
            if refreshed := cast_parties.fill(conn, mine, [person_id]):
                run.counts["casts_filled"] += refreshed
        seen.append(person.ocd_person_id)
        loaded.append(person_id)

    for label, raw, person in parsed:
        run.counts["roles_skipped"] += person.skipped_roles
        if person.covered_roles:
            run.counts["roles_covered"] += person.covered_roles
        existing = people_map.get(person.ocd_person_id)
        if existing is not None:
            pid, stored_fields = existing
            person_fields = (
                person.full_name,
                person.given_name,
                person.family_name,
                person.sort_name,
                person.image_url,
                person.contact,
                person.links,
            )
            if stored_fields == person_fields and other_names_map.get(pid, set()) == set(
                person.other_names
            ):
                resolved = resolve_roles(cur, person.roles, day, district_cache=cache)
                if roles_unchanged(resolved, null_roles.get(pid, []), other_roles.get(pid, [])):
                    run.counts["people_unchanged"] += 1
                    seen.append(person.ocd_person_id)
                    loaded.append(pid)
                    continue
        # Ending a seat sets ml.member_activity.listed_role_id to null, and the members
        # refresh rewrites that table in one transaction: when the two meet, Postgres ends
        # one with a deadlock. The person is tried again rather than lost for the run (K-298).
        run.attempt(label, partial(one, raw, person))

    state_errors = len(run.errors) > errors_before
    target = expected_count if expected_count is not None else len(items)
    complete = check_departed and target > 0 and len(seen) == target
    if complete and not state_errors:
        closed = close_departed(conn, chambers, seen, day)
        run.counts["roles_closed_departed"] += closed
        if closed:
            spans.extend(departed_spans(chambers, day))
    elif check_departed:
        run.counts["departed_check_skipped"] += 1
    # A new or changed member may be the one a stored sponsor or cast names: link those
    # chambers' unlinked rows again in this run (K-225, decision 0306), on the days the
    # changed members sat (K-710, decision 0691).
    if since is not None:
        run.counts.update(
            relink_chambers(conn, chambers, since, spans=spans, commit=bool(run.commit_every))
        )
    # Casts take party and district from these roles (decision 0110). A changed person's
    # casts were refreshed with the roles above; here, any of these people's casts that
    # still have no party.
    votes = cast_parties.votes_of(conn.cursor(), loaded, chambers)
    filled = cast_parties.fill(conn, votes, commit=bool(run.commit_every))
    if filled:
        run.counts["casts_filled"] += filled


def importer_for(
    state: str, today: date | None = None, listing: list[str] | None = None
) -> Callable[[Any, Run, list[RawObject]], None]:
    """`listing`: the URLs of the complete current directory. When given, and every file in it
    loaded without error, open roles of people missing from it are ended."""

    def import_people(conn: Any, run: Run, raws: list[RawObject]) -> None:
        day = today or date.today()
        items = [(raw.url, raw.payload, raw) for raw in raws]
        _import_state_items(
            conn,
            run,
            state,
            items,
            day,
            check_departed=listing is not None,
            expected_count=len(listing) if listing is not None else None,
        )

    return import_people


def archive_importer(
    states: set[str] | None = None, today: date | None = None
) -> Callable[[Any, Run, list[RawObject]], None]:
    """Import current legislators for one or all states from one openstates/people .tar.gz."""

    def import_archive(conn: Any, run: Run, raws: list[RawObject]) -> None:
        if not raws:
            return
        day = today or date.today()
        raw = raws[0]
        by_state = legislature_files(raw.payload)
        target_states = sorted(s.abbr for s in STATES if states is None or s.abbr in states)
        district_cache: DistrictCache = {}
        for state in target_states:
            files = by_state.get(state, [])
            if not files:
                continue
            items = [(path, payload, raw) for path, payload in files]
            _import_state_items(
                conn,
                run,
                state,
                items,
                day,
                check_departed=True,
                expected_count=len(files),
                district_cache=district_cache,
            )

    return import_archive
