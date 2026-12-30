"""Washington members and committees from WSLWS (K-15, spec section 15, decision 0012).

The seat chart and the district map need each member's party and district, and the committee
views need committee seats. WSLWS publishes all three with no key:

* SponsorService GetHouseSponsors / GetSenateSponsors: every member of the biennium, with
  party, district, and the Id that each roll call vote carries as MemberId.
* CommitteeService GetActive{House,Senate}Committees and GetActiveCommitteeMembers.
* Each committee's page on leg.wa.gov, for the titles WSLWS leaves out: Chair, Vice Chair,
  Ranking Minority Member, Assistant Ranking Minority Member (decision 0714).

A member is one core.people row, found by core.person_source_ids ('wa-wslws', Id). A person
that another source loaded first (openstates/people, K-04) is reused when one open role in the
same chamber and district has the same family name, and keeps that source's roles. A member
who moves to the other chamber during the biennium (Hunt and Alvarado went from the House to
the Senate in 2025) keeps one Id in both chambers' lists, so that match tries the seat in every
chamber the Id is listed in before it makes a new person (decision 0107).

The members list covers the whole biennium, so it still names members who left. A role this
loader opened ends when the member is missing from the chamber's latest stored roll call
(settle_roles), the day after the member's last stored vote.
"""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.adapter import Fetcher, FetchFailed
from kestrel_ingest.adapters.wa_wslws.history import LOWER, UPPER
from kestrel_ingest.adapters.wa_wslws.parse import SOURCE, TZ, biennium_identifier, current_biennium
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import link_casts, upsert_committee
from kestrel_ingest.pipeline.committee_seats import seat_role
from kestrel_ingest.pipeline.legislators import relink_chambers
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run, store_raw

_NS = {"w": endpoints.NS}
AGENCIES = (("House", LOWER), ("Senate", UPPER))
PARTY = {"D": "Democratic", "Democrat": "Democratic", "R": "Republican", "Republican": "Republican"}
KINDS: dict[str, dict[str, str]] = json.loads(
    (Path(__file__).resolve().parents[2] / "committee_kinds" / "wa.json").read_text()
)


@dataclass(frozen=True)
class Member:
    member_id: str
    chamber_id: str
    given_name: str
    family_name: str
    party: str
    district: str

    @property
    def full_name(self) -> str:
        return f"{self.given_name} {self.family_name}".strip()

    @property
    def sort_name(self) -> str:
        return f"{self.family_name}, {self.given_name}".strip(", ")


@dataclass(frozen=True)
class Committee:
    source_id: str
    chamber_id: str
    agency: str
    name: str
    acronym: str

    @property
    def kind(self) -> str:
        return KINDS.get(self.chamber_id, {}).get(self.acronym, "policy")


def _text(el: ET.Element, tag: str) -> str:
    return (el.findtext(f"w:{tag}", "", _NS) or "").strip()


def party_name(raw: str) -> str:
    return PARTY.get(raw, raw if raw else "Independent")


def parse_members(xml: bytes, chamber_id: str) -> list[Member]:
    """Members with a name, party, and district. WSLWS leaves a blank record in a chamber for a
    member who moved to the other one; those are skipped."""
    out = []
    for el in ET.fromstring(xml).findall("w:Member", _NS):
        last, district, party = _text(el, "LastName"), _text(el, "District"), _text(el, "Party")
        if not last or not district or not party:
            continue
        out.append(
            Member(
                member_id=_text(el, "Id"),
                chamber_id=chamber_id,
                given_name=_text(el, "FirstName"),
                family_name=last,
                party=party_name(party),
                district=district,
            )
        )
    return out


def parse_committees(xml: bytes, agency: str, chamber_id: str) -> list[Committee]:
    return [
        Committee(_text(el, "Id"), chamber_id, agency, _text(el, "Name"), _text(el, "Acronym"))
        for el in ET.fromstring(xml).findall("w:Committee", _NS)
    ]


def committee_member_names(xml: bytes) -> list[tuple[str, str, str]]:
    """(Id, LastName, FirstName) of each seated member."""
    return [
        (_text(el, "Id"), _text(el, "LastName"), _text(el, "FirstName"))
        for el in ET.fromstring(xml).findall("w:Member", _NS)
        if _text(el, "LastName")
    ]


# The page's officer table: <th>Vice Chair, Operating:</th><td><a ...>Stanford, Derek</a></td>
_OFFICERS = re.compile(
    r"<caption[^>]*>\s*List of ranking members of the committee\s*</caption>(.*?)</table>", re.S
)
_OFFICER = re.compile(r"<th[^>]*>([^<]+)</th>\s*<td>\s*(?:<a[^>]*>)?([^<]+)", re.S)


def parse_committee_titles(page: bytes) -> list[tuple[str, str]]:
    """(role, 'Last, First') for each titled seat in a leg.wa.gov committee page: 'Vice Chair,
    Operating' is a vice chair, 'Assistant Ranking Minority Member' an assistant ranking
    member. A page without the officer table gives none."""
    found = _OFFICERS.search(page.decode("utf-8", "replace"))
    if found is None:
        return []
    out = []
    for title, name in _OFFICER.findall(found.group(1)):
        role = seat_role(html.unescape(title).strip().rstrip(":"))
        name = " ".join(html.unescape(name).split())
        if role != "member" and name:
            out.append((role, name))
    return out


def _fold(text: str) -> str:
    return " ".join(text.lower().replace(".", "").split())


def match_titles(
    titles: list[tuple[str, str]], seated: list[tuple[str, str, str]]
) -> list[tuple[str, str]]:
    """(role, member Id) for each title whose 'Last, First' names one seated member: by last
    and first name, else by a last name only one seated member has."""
    out = []
    for role, name in titles:
        last, _, first = name.partition(",")
        both = [m for m in seated if _fold(m[1]) == _fold(last) and _fold(m[2]) == _fold(first)]
        only = [m for m in seated if _fold(m[1]) == _fold(last)]
        hit = both if len(both) == 1 else only if len(only) == 1 else []
        if hit:
            out.append((role, hit[0][0]))
    return out


# --- fetch ---------------------------------------------------------------------------------


def _get(client: Fetcher, name: str, url: str) -> RawPart:
    resp = client.get(url)
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    return RawPart(name, url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


def _get_page(client: Fetcher, name: str, url: str) -> RawPart | None:
    """A committee page, or None when it cannot be read: its titles are then left as stored."""
    try:
        return _get(client, name, url)
    except Exception:
        return None


def fetch_roster(client: Fetcher, biennium: str) -> RawObject:
    """Both chambers' members and committees, each committee's members, and each committee's
    leg.wa.gov page (its titles): one RawObject."""
    parts: list[RawPart] = []
    for agency, chamber_id in AGENCIES:
        low = agency.lower()
        parts.append(_get(client, f"{low}-members", endpoints.members(biennium, agency)))
        listing = _get(client, f"{low}-committees", endpoints.committees(agency))
        parts.append(listing)
        for c in parse_committees(listing.body, agency, chamber_id):
            parts.append(
                _get(
                    client,
                    f"{low}-committee-{c.acronym}",
                    endpoints.committee_members(agency, c.name),
                )
            )
            page = _get_page(
                client, f"{low}-page-{c.acronym}", endpoints.committee_page(agency, c.acronym)
            )
            if page is not None:
                parts.append(page)
    return RawObject(RawRef(SOURCE, f"{biennium}/roster", {"biennium": biennium}), tuple(parts))


# --- load ----------------------------------------------------------------------------------


def _person(
    cur: Any,
    m: Member,
    start: date,
    raw_id: int | None,
    run_id: int,
    listed: tuple[Member, ...] = (),
) -> str:
    """The member's person. `listed` holds the member's records in both chambers' lists (one
    Id); a person another source made is matched by the seat of any of them, this chamber's
    first, and one with an Open States id before one without."""
    cur.execute(
        "select person_id from core.person_source_ids where source = %s and source_id = %s",
        (SOURCE, m.member_id),
    )
    row = cur.fetchone()
    if row is not None:
        person_id = str(row[0])
        cur.execute(
            "update core.people set full_name = %s, given_name = %s, family_name = %s,"
            " sort_name = %s, raw_object_id = %s, last_run_id = %s, updated_at = now()"
            " where id = %s and ocd_person_id is null and bioguide_id is null"
            " and (full_name, given_name, family_name, sort_name)"
            " is distinct from (%s, %s, %s, %s)",
            (
                m.full_name,
                m.given_name,
                m.family_name,
                m.sort_name,
                raw_id,
                run_id,
                person_id,
                m.full_name,
                m.given_name,
                m.family_name,
                m.sort_name,
            ),
        )
        return person_id
    row = None
    for seat in (m, *(x for x in listed if x.chamber_id != m.chamber_id)):
        cur.execute(
            "select p.id from core.people p join core.person_roles r on r.person_id = p.id"
            " join core.districts d on d.id = r.district_id"
            " where r.chamber_id = %s and d.code = %s and lower(p.family_name) = lower(%s)"
            " and (r.end_date is null or r.end_date > %s)"
            " order by p.ocd_person_id is null, p.id limit 1",
            (seat.chamber_id, seat.district, seat.family_name, start),
        )
        row = cur.fetchone()
        if row is not None:
            break
    if row is None:
        cur.execute(
            "insert into core.people (full_name, given_name, family_name, sort_name,"
            " raw_object_id, last_run_id) values (%s, %s, %s, %s, %s, %s) returning id",
            (m.full_name, m.given_name, m.family_name, m.sort_name, raw_id, run_id),
        )
        row = cur.fetchone()
    person_id = str(row[0])
    cur.execute(
        "insert into core.person_source_ids (source, source_id, person_id) values (%s, %s, %s)",
        (SOURCE, m.member_id, person_id),
    )
    return person_id


def _role(cur: Any, person_id: str, m: Member, start: date) -> None:
    """Open a role for the biennium unless the person already has one in the chamber (from
    this loader or another source). Corrects party and district on this loader's own role."""
    # The plan in effect when the role starts; a plan loaded before it takes effect is not
    # used yet (decision 0085). With no plan in effect then, the newest one.
    cur.execute(
        "select id from core.districts where chamber_id = %s and code = %s"
        " order by (valid_from <= %s and (valid_to is null or valid_to > %s)) desc,"
        " plan_year desc limit 1",
        (m.chamber_id, m.district, start, start),
    )
    row = cur.fetchone()
    district_id = row[0] if row else None
    cur.execute(
        "select id, start_date from core.person_roles where person_id = %s and chamber_id = %s"
        " and (end_date is null or end_date > %s) order by start_date desc limit 1",
        (person_id, m.chamber_id, start),
    )
    existing = cur.fetchone()
    if existing is None:
        cur.execute(
            # Tagged, so a people import that lists only the member's other chamber keeps it
            # (decision 0107).
            "insert into core.person_roles (person_id, chamber_id, district_id, party,"
            " start_date, source) values (%s, %s, %s, %s, %s, %s)",
            (person_id, m.chamber_id, district_id, m.party, start, SOURCE),
        )
    elif existing[1] >= start:
        cur.execute(
            "update core.person_roles set party = %s, district_id = %s where id = %s"
            " and (party, district_id) is distinct from (%s, %s)",
            (m.party, district_id, existing[0], m.party, district_id),
        )


def _committee(cur: Any, c: Committee, raw_id: int | None, run_id: int) -> str:
    return upsert_committee(
        cur, WA, c.chamber_id, c.name, c.acronym, c.kind, committee_key(c.source_id), raw_id, run_id
    )


def committee_key(source_id: str) -> str:
    return f"{SOURCE}:committee:{source_id}"


def _seats(cur: Any, committee_id: str, session_id: str, person_ids: list[str]) -> None:
    """The committee's 'member' rows for the session become exactly these people. Chair and
    other titled rows come from the committee page (_titles) and committee reports
    (wa_wslws.reports)."""
    cur.execute(
        "delete from core.committee_members where committee_id = %s and session_id = %s"
        " and role = 'member' and not (person_id = any(%s::uuid[]))",
        (committee_id, session_id, person_ids),
    )
    for pid in person_ids:
        cur.execute(
            "insert into core.committee_members (committee_id, person_id, session_id, role)"
            " values (%s, %s, %s, 'member') on conflict do nothing",
            (committee_id, pid, session_id),
        )


def _titles(cur: Any, committee_id: str, session_id: str, titled: list[tuple[str, str]]) -> int:
    """The committee's titled rows (chair, vice chair, ranking) for the session become exactly
    these, as the committee page lists them now. Called only with at least one title, so a page
    that changed its layout removes nothing. Returns the rows added."""
    roles = [r for r, _ in titled]
    people = [p for _, p in titled]
    cur.execute(
        "delete from core.committee_members where committee_id = %s and session_id = %s"
        " and role <> 'member' and (person_id, role) not in"
        " (select * from unnest(%s::uuid[], %s::text[]))",
        (committee_id, session_id, people, roles),
    )
    cur.execute(
        "insert into core.committee_members (committee_id, person_id, session_id, role)"
        " select %s, u.p, %s, u.r from unnest(%s::uuid[], %s::text[]) as u(p, r)"
        " on conflict do nothing",
        (committee_id, session_id, people, roles),
    )
    return max(int(cur.rowcount or 0), 0)


def settle_roles(cur: Any, start: date) -> int:
    """End this loader's open roles for members missing from the chamber's latest stored roll
    call, and reopen any it ended for a member who is back in it. Only roles that start in this
    biennium: a past biennium's run leaves the next one's roles alone. Returns the roles changed."""
    changed = 0
    end = date(start.year + 2, 1, 1)
    for chamber_id in (LOWER, UPPER):
        cur.execute(
            "select max(voted_on) from core.votes where chamber_id = %s and record_kind ="
            " 'roll_call' and removed_at is null and voted_on >= %s and voted_on < %s"
            " and source_key like %s",
            (chamber_id, start, end, f"{SOURCE}:%"),
        )
        latest = cur.fetchone()[0]
        if latest is None:
            continue
        present = (
            "select c.person_id from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.chamber_id = %s and v.voted_on = %s and v.removed_at is null"
            " and c.person_id is not null"
        )
        cur.execute(
            "update core.person_roles r set end_reason = 'other', end_date = greatest("
            "   r.start_date + 1, coalesce((select max(v.voted_on) + 1 from core.vote_casts c"
            "     join core.votes v on v.id = c.vote_id where c.person_id = r.person_id"
            "     and v.chamber_id = r.chamber_id and v.voted_on >= r.start_date), %s))"
            " where r.chamber_id = %s and r.end_date is null and r.start_date >= %s"
            " and r.start_date < %s"
            " and r.person_id in (select person_id from core.person_source_ids"
            "   where source = %s)"
            f" and r.person_id not in ({present})",
            (latest, chamber_id, start, end, SOURCE, chamber_id, latest),
        )
        changed += int(cur.rowcount or 0)
        cur.execute(
            "update core.person_roles r set end_date = null, end_reason = null"
            " where r.chamber_id = %s and r.end_date is not null and r.end_reason = 'other'"
            " and r.start_date >= %s and r.start_date < %s"
            f" and r.person_id in ({present})",
            (chamber_id, start, end, chamber_id, latest),
        )
        changed += int(cur.rowcount or 0)
    return changed


def load_roster(conn: Any, raw: RawObject, raw_ids: dict[str, int], run_id: int) -> dict[str, int]:
    """Write the people, roles, committees, and committee seats from one fetch_roster
    payload, then link stored casts and sponsors and settle roles. Commits."""
    biennium = str(raw.ref.params["biennium"])
    ensure_wa(conn, biennium_identifier(biennium))
    start = date(int(biennium[:4]), 1, 1)
    parts = {p.name: p.body for p in raw.parts}
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (WA, biennium_identifier(biennium)),
    )
    session_id = str(cur.fetchone()[0])
    counts = {"members": 0, "committees": 0, "committee_seats": 0, "committee_titles": 0}
    people: dict[str, str] = {}
    members = {
        agency: parse_members(parts[f"{agency.lower()}-members"], chamber_id)
        for agency, chamber_id in AGENCIES
    }
    by_id: dict[str, tuple[Member, ...]] = {}
    for chamber_members in members.values():
        for m in chamber_members:
            by_id[m.member_id] = (*by_id.get(m.member_id, ()), m)
    for agency, _ in AGENCIES:
        low = agency.lower()
        for m in members[agency]:
            pid = _person(cur, m, start, raw_ids.get(f"{low}-members"), run_id, by_id[m.member_id])
            _role(cur, pid, m, start)
            people[m.member_id] = pid
            counts["members"] += 1
    for agency, chamber_id in AGENCIES:
        low = agency.lower()
        listing = raw_ids.get(f"{low}-committees")
        for c in parse_committees(parts[f"{low}-committees"], agency, chamber_id):
            committee_id = _committee(cur, c, listing, run_id)
            counts["committees"] += 1
            seated = committee_member_names(parts[f"{low}-committee-{c.acronym}"])
            seats = [people[m[0]] for m in seated if m[0] in people]
            _seats(cur, committee_id, session_id, seats)
            counts["committee_seats"] += len(seats)
            page = parts.get(f"{low}-page-{c.acronym}")
            titled = [
                (role, people[mid])
                for role, mid in match_titles(parse_committee_titles(page or b""), seated)
                if mid in people
            ]
            if titled:
                _titles(cur, committee_id, session_id, titled)
                counts["committee_titles"] += len(titled)
    counts["casts_linked"] = link_casts(cur, SOURCE)
    counts["roles_settled"] = settle_roles(cur, start)
    # The roster may add the member or committee a stored sponsor or cast names: link the
    # biennium's unlinked rows with the shared matcher in the same transaction (decision 0306).
    # Every vote of the biennium, not only the days of the members it changed (K-710, decision
    # 0691): `_person`, `_role` and `settle_roles` do not report what they changed, and
    # `link_casts` links casts by member id on any vote, which changes who else that vote can
    # take.
    for key, n in relink_chambers(conn, [c for _, c in AGENCIES], start).items():
        counts[key] = counts.get(key, 0) + n
    conn.commit()
    return counts


def run_roster(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    biennium: str | None = None,
    kind: RunKind = "live",
    fetch: Callable[[Fetcher, str], RawObject] = fetch_roster,
) -> dict[str, int]:
    """One logged run: fetch, store every payload raw first (rule 3), then load."""
    biennium = biennium or current_biennium(datetime.now(ZoneInfo(TZ)).date())  # K-685
    run_id = start_run(conn, SOURCE, WA, kind)
    try:
        raw = fetch(client, biennium)
        raw_ids = store_raw(conn, store, run_id, raw)
        counts = load_roster(conn, raw, raw_ids, run_id)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": f"{biennium}/roster", "error": str(e)}])
        raise
    finish_run(conn, run_id, "succeeded", counts, [])
    return counts
