"""unitedstates/congress-legislators YAML -> core.people and core.person_roles (spec section 8).

Reads legislators-current.yaml and legislators-historical.yaml. Each person is keyed by
bioguide id. Terms become roles: consecutive terms in one chamber, seat, and party merge into
one stretch, and a `party_affiliations` list splits a term at each party switch.

House seats use the district code 'WA-7' (at large: 'AK-AL'), which matches the TIGER
importer. A senator has no TIGER district: the seat label holds the state and class
('WA, Class 1'), as decision 0005 records.

An appointed senator's term ends on the special election date (`how: appointment`,
`end-type: special-election`), but the appointee serves until the winner takes the seat, and
the upstream file adds that next term only later. So while legislators-current.yaml still lists
the person and that appointed term is their latest, it stays current past its end date
(decision 0109). Once the file records the next term or moves the person to the historical
file, the role ends as the file says.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import yaml

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.roles import Role, close_current, jsonb, merge_stretches, party_name
from kestrel_ingest.backfill.roles import replace_roles as write_roles
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_us
from kestrel_ingest.people import cast_parties
from kestrel_ingest.pipeline.legislators import Span, earliest, relink_chambers, role_spans

CHAMBERS = {"rep": "us-lower", "sen": "us-upper"}
CURRENT_FILE = "legislators-current.yaml"


class NoPartyError(ValueError):
    """No term of this person records a party."""


@dataclass(frozen=True)
class Legislator:
    bioguide_id: str
    full_name: str
    given_name: str | None
    family_name: str | None
    sort_name: str
    contact: dict[str, Any]
    links: list[dict[str, str]]
    roles: list[Role]
    held_over: bool = False  # an appointee still serving past the special election date


def _d(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def house_code(state: str, district: Any) -> str:
    n = int(district)
    return f"{state.upper()}-{'AL' if n == 0 else n}"


def senate_seat(state: str, klass: Any) -> str:
    return f"{state.upper()}, Class {int(klass)}"


def _holds_over(term: dict[str, Any]) -> bool:
    """An appointed term that ends at a special election: the appointee serves past that date
    until the winner takes the seat."""
    return term.get("how") == "appointment" and term.get("end-type") == "special-election"


def _term_roles(term: dict[str, Any], open_end: bool = False) -> list[Role]:
    chamber = CHAMBERS[term["type"]]
    state = term["state"]
    if chamber == "us-lower":
        code, seat = house_code(state, term.get("district", 0)), None
    else:
        code, seat = None, senate_seat(state, term["class"])
    start = _d(term["start"])
    end: date | None = None if open_end else _d(term["end"])
    end_reason = "other" if term.get("end-type") else "term_end"
    spans = term.get("party_affiliations") or [{"start": start, "party": term["party"]}]
    spans = sorted(spans, key=lambda s: _d(s["start"]))
    out = []
    for i, span in enumerate(spans):
        s_start = max(start, _d(span["start"]))
        last = i == len(spans) - 1
        s_end = end if last else _d(spans[i + 1]["start"])
        reason = end_reason if last else "party_change"
        out.append(
            Role(chamber, code, seat, party_name(span["party"]), None, s_start, s_end, reason)
        )
    return out


def _leadership_title(person: dict[str, Any], chamber: str, today: date) -> str | None:
    for lr in person.get("leadership_roles") or []:
        if CHAMBERS.get({"house": "rep", "senate": "sen"}.get(lr.get("chamber", ""), "")) != (
            chamber
        ):
            continue
        if _d(lr["start"]) <= today and ("end" not in lr or _d(lr["end"]) > today):
            return str(lr["title"])
    return None


def parse_legislator(
    person: dict[str, Any], today: date, listed_current: bool = False
) -> Legislator:
    """`listed_current`: the person is in legislators-current.yaml, so a latest appointed term
    whose special election has passed is still being served."""
    name = person["name"]
    first, last = name.get("first"), name.get("last")
    nick = name.get("nickname")
    full = name.get("official_full") or " ".join(
        p for p in (nick or first, last, name.get("suffix")) if p
    )
    # The earliest records have no party. core.person_roles.party is required, so those terms
    # are left out (counted in the run as terms_without_party).
    terms = sorted((t for t in person["terms"] if t.get("party")), key=lambda t: _d(t["start"]))
    if not terms:
        raise NoPartyError(person["id"]["bioguide"])
    latest = terms[-1]
    holds_over = listed_current and _holds_over(latest) and _d(latest["end"]) <= today
    roles = merge_stretches(
        [r for t in terms for r in _term_roles(t, open_end=holds_over and t is latest)]
    )
    roles = close_current(roles, today)
    roles = [
        r
        if r.end_date is not None
        else _with_title(r, _leadership_title(person, r.chamber_id, today))
        for r in roles
    ]
    office = {
        k: v
        for k, v in {
            "classification": "capitol",
            "address": latest.get("address"),
            "voice": latest.get("phone"),
            "fax": latest.get("fax"),
        }.items()
        if v
    }
    contact: dict[str, Any] = {"offices": [office] if len(office) > 1 else []}
    if latest.get("contact_form"):
        contact["contact_form"] = latest["contact_form"]
    links = [{"url": latest["url"]}] if latest.get("url") else []
    if latest.get("rss_url"):
        links.append({"url": latest["rss_url"], "note": "rss"})
    return Legislator(
        bioguide_id=person["id"]["bioguide"],
        full_name=full,
        given_name=first,
        family_name=last,
        sort_name=f"{last}, {nick or first}" if last and (nick or first) else full,
        contact=contact,
        links=links,
        roles=roles,
        held_over=holds_over,
    )


def _with_title(role: Role, title: str | None) -> Role:
    return replace(role, title=title)


def upsert_person(conn: Any, run: Run, raw: RawObject, leg: Legislator) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into core.people (bioguide_id, full_name, given_name, family_name, sort_name,"
        " contact, links, raw_object_id, last_run_id)"
        " values (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)"
        " on conflict (bioguide_id) do update set full_name = excluded.full_name,"
        " given_name = excluded.given_name, family_name = excluded.family_name,"
        " sort_name = excluded.sort_name, contact = excluded.contact, links = excluded.links,"
        " raw_object_id = excluded.raw_object_id, last_run_id = excluded.last_run_id,"
        " updated_at = now()"
        " where (people.full_name, people.given_name, people.family_name, people.sort_name,"
        " people.contact, people.links) is distinct from (excluded.full_name,"
        " excluded.given_name, excluded.family_name, excluded.sort_name, excluded.contact,"
        " excluded.links)"
        " returning id, (xmax = 0)",
        (
            leg.bioguide_id,
            leg.full_name,
            leg.given_name,
            leg.family_name,
            leg.sort_name,
            jsonb(leg.contact),
            jsonb(leg.links),
            raw.id,
            run.id,
        ),
    )
    row = cur.fetchone()
    if row is None:
        cur.execute("select id from core.people where bioguide_id = %s", (leg.bioguide_id,))
        run.counts["people_unchanged"] += 1
        return str(cur.fetchone()[0])
    run.counts["people_inserted" if row[1] else "people_updated"] += 1
    return str(row[0])


def import_legislators(
    conn: Any, run: Run, raws: list[RawObject], today: date | None = None
) -> None:
    today = today or date.today()
    ensure_us(conn)
    chambers = list(CHAMBERS.values())
    district_cache: dict[tuple[str, date], list[tuple[str, str, str]]] = {}
    loaded: list[str] = []
    since: date | None = None  # the earliest role start of a member added or changed
    spans: list[Span] = []  # the days those members sat, before and after (decision 0691)
    for raw in raws:
        listed_current = raw.url.endswith("/" + CURRENT_FILE)
        for person in yaml.safe_load(raw.payload) or []:
            bioguide = (person.get("id") or {}).get("bioguide", "?")
            run.counts["terms_without_party"] += sum(
                1 for t in person.get("terms") or [] if not t.get("party")
            )
            with run.item(f"bioguide {bioguide}"):
                try:
                    leg = parse_legislator(person, today, listed_current)
                except NoPartyError:
                    run.counts["people_skipped_no_party"] += 1
                    continue
                if leg.held_over:
                    run.counts["appointees_held_over"] += 1
                written = run.counts["people_inserted"] + run.counts["people_updated"]
                person_id = upsert_person(conn, run, raw, leg)
                seats: list[tuple[str, date, date | None, bool]] = []
                replaced = write_roles(
                    conn,
                    person_id,
                    chambers,
                    leg.roles,
                    today,
                    district_cache=district_cache,
                    seats=seats,
                )
                if (
                    replaced
                    or run.counts["people_inserted"] + run.counts["people_updated"] > written
                ):
                    since = earliest(since, leg.roles)
                    spans.extend(role_spans(seats))
                if replaced:
                    run.counts["roles_replaced"] += 1
                    # The person's casts are refreshed in the same item, so the new roles and
                    # the casts that read them commit together, as the Open States people
                    # import does (K-185, decision 0273).
                    mine = cast_parties.votes_of(conn.cursor(), [], chambers, [person_id])
                    if refreshed := cast_parties.fill(conn, mine, [person_id]):
                        run.counts["casts_filled"] += refreshed
                loaded.append(person_id)
    # A new or changed member may be the one a stored sponsor or cast names: link the House
    # and Senate rows still unlinked again in this run (K-225, decision 0306), on the days the
    # changed members sat (K-710, decision 0691).
    if since is not None:
        run.counts.update(
            relink_chambers(conn, chambers, since, spans=spans, commit=bool(run.commit_every))
        )
    # Casts take party and district from these roles (decision 0110). A House cast is linked by
    # Bioguide id, which can happen before the member's role is stored, and the roll call is not
    # written again, so the cast stays with no party (K-208, decision 0296). Fill any of these
    # people's casts that still have none, in bounded batches (decision 0273).
    votes = cast_parties.votes_of(conn.cursor(), loaded, chambers)
    if filled := cast_parties.fill(conn, votes, commit=bool(run.commit_every)):
        run.counts["casts_filled"] += filled
