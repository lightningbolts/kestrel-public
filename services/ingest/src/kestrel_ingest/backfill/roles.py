"""Shared role writing for the two people importers.

core.person_roles holds one row per stretch of service: a party switch or a new seat starts a
new row (schema.sql). A role still being served has end_date null. A current role links to the
district that is in effect on the import date; an ended role keeps district_id null, because
the maps it was served under are not loaded (decision 0005).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS

# Party names as stored (schema.sql: 'Democratic', 'Republican', 'Independent', ...).
PARTY_NAMES = {"Democrat": "Democratic", "Democratic-Farmer-Labor": "Democratic"}


def party_name(raw: str) -> str:
    text = " ".join(raw.split())
    return PARTY_NAMES.get(text, text)


@dataclass(frozen=True)
class Role:
    chamber_id: str
    district_code: str | None  # matched against core.districts.code when the role is current
    seat_label: str | None
    party: str
    title: str | None
    start_date: date
    end_date: date | None
    end_reason: str | None
    # False when the source gave no start date and the import set one (decision 0334).
    start_known: bool = True


def merge_stretches(roles: list[Role], gap_days: int = 7) -> list[Role]:
    """Merges back-to-back roles in one chamber that keep the same seat and party.

    A gap of up to `gap_days` still counts as one stretch, because older records use the day a
    Congress convened instead of January 3. An overlap is clipped, so the exclusion constraint
    on (person, chamber, dates) holds. A role cut short by the next one in the same chamber
    ends with 'party_change' when the party differs. Unbroken service that moves to a new seat
    in the same chamber and party ends the old role with 'redistricting'.
    """
    by_chamber: dict[str, list[Role]] = {}
    for r in sorted(roles, key=lambda r: (r.chamber_id, r.start_date)):
        out = by_chamber.setdefault(r.chamber_id, [])
        prev = out[-1] if out else None
        if prev is None:
            out.append(r)
            continue
        same_seat = (prev.district_code, prev.seat_label, prev.party) == (
            r.district_code,
            r.seat_label,
            r.party,
        )
        reach = None if prev.end_date is None else prev.end_date + timedelta(days=gap_days)
        if same_seat and (reach is None or r.start_date <= reach):
            if prev.end_date is None or r.end_date is None:
                end, reason = None, None
            elif r.end_date >= prev.end_date:
                end, reason = r.end_date, r.end_reason
            else:
                end, reason = prev.end_date, prev.end_reason
            out[-1] = replace(prev, title=r.title or prev.title, end_date=end, end_reason=reason)
            continue
        if prev.end_date is None or prev.end_date > r.start_date:
            if r.start_date <= prev.start_date:
                out.pop()  # a bad record: the later role covers the earlier one
            else:
                reason = "party_change" if prev.party != r.party else (prev.end_reason or "other")
                out[-1] = replace(prev, end_date=r.start_date, end_reason=reason)
        elif reach is not None and r.start_date <= reach:
            # Service goes on without a break: in a new seat of the same chamber, or in the
            # same seat under another party.
            reason = "redistricting" if prev.party == r.party else "party_change"
            out[-1] = replace(prev, end_reason=reason)
        out.append(r)
    return [r for chamber in sorted(by_chamber) for r in by_chamber[chamber]]


def close_current(roles: list[Role], today: date) -> list[Role]:
    """A role whose end is still ahead is current: its end_date and end_reason become null.
    A role that has not started yet is left out."""
    return [
        replace(r, end_date=None, end_reason=None)
        if r.end_date is None or r.end_date > today
        else r
        for r in roles
        if r.start_date <= today
    ]


_ROLE_FIELDS = (
    "chamber_id, district_id, seat_label, party, title, start_date, end_date, end_reason, voting,"
    " start_known"
)

# Seats that sit in a chamber without a vote on the floor (decision 0263): the U.S. House's
# delegates from D.C., Guam, the Virgin Islands, American Samoa, and the Northern Marianas and
# Puerto Rico's resident commissioner (2 U.S.C. 25a, 48 U.S.C. 891, 1711, 1751, 1731), and the
# Maine House's tribal representatives (3 M.R.S. sec. 1, 2). They are shown apart from the seats.
_NONVOTING_HOUSE = re.compile(r"^(AS|DC|GU|MP|PR|VI)-")
_TRIBAL = re.compile(r"\b(tribe|nation|band|maliseet|passamaquoddy|penobscot|micmac)\b", re.I)


def votes(chamber_id: str, district_code: str | None) -> bool:
    """Whether a seat in this chamber and district has a vote on the floor."""
    code = district_code or ""
    if chamber_id == "us-lower":
        return not _NONVOTING_HOUSE.match(code.upper())
    if chamber_id == "me-lower":
        return not _TRIBAL.search(code)
    return True


DistrictCache = dict[tuple[str, date], list[tuple[str, str, str]]]


def resolve_roles(
    cur: Any,
    roles: list[Role],
    today: date,
    district_cache: DistrictCache | None = None,
) -> list[tuple[Any, ...]]:
    resolved = []
    for r in roles:
        district_id, seat = None, r.seat_label
        if r.end_date is None and r.district_code is not None:
            district_id, found_seat = resolve_district(
                cur, r.chamber_id, r.district_code, today, district_cache=district_cache
            )
            seat = seat or found_seat
        resolved.append(
            (
                r.chamber_id,
                district_id,
                seat,
                r.party,
                r.title,
                r.start_date,
                r.end_date,
                r.end_reason,
                votes(r.chamber_id, r.district_code),
                r.start_known,
            )
        )
    return resolved


def roles_unchanged(
    resolved: list[tuple[Any, ...]],
    stored: list[tuple[Any, ...]],
    others: list[tuple[Any, ...]],
) -> bool:
    superseded = [o for o in others if any(_overlaps(o, (r[0], r[5], r[6])) for r in resolved)]
    return not superseded and sorted(stored, key=_sort) == sorted(resolved, key=_sort)


def replace_roles(
    conn: Any,
    person_id: str,
    chambers: list[str],
    roles: list[Role],
    today: date,
    district_cache: DistrictCache | None = None,
    seats: list[tuple[str, date, date | None, bool]] | None = None,
) -> bool:
    """Makes the person's roles in these chambers equal to `roles`. Returns True on a change.

    Only the roles a people import wrote (source null) are replaced. A role another importer
    wrote (source 'wa-wslws', the Washington roster) stays, unless it overlaps one of `roles` in
    the same chamber, which supersedes it: Open States may list a member's Senate seat only,
    while WSLWS also lists the House service before it (decision 0107).

    Nothing is written when the stored roles already match (rule 4 in spirit).

    `seats`, when given, gets (chamber, start, end, start known) for each of the person's
    roles in these chambers as stored before the call, then for each of `roles`, changed or
    not: the days a change to this person can move a cast's match (`legislators.role_spans`,
    K-710, decision 0691). It costs no statement.
    """
    cur = conn.cursor()
    resolved = resolve_roles(cur, roles, today, district_cache=district_cache)
    cur.execute(
        f"select {_ROLE_FIELDS} from core.person_roles where person_id = %s"
        " and chamber_id = any(%s) and source is null order by chamber_id, start_date",
        (person_id, chambers),
    )
    stored = [(r[0], str(r[1]) if r[1] else None, *r[2:]) for r in cur.fetchall()]
    cur.execute(
        "select chamber_id, start_date, end_date, start_known from core.person_roles"
        " where person_id = %s and chamber_id = any(%s) and source is not null",
        (person_id, chambers),
    )
    others = [tuple(r) for r in cur.fetchall()]
    if seats is not None:
        seats.extend((r[0], r[5], r[6], r[9]) for r in stored)
        seats.extend((o[0], o[1], o[2], o[3]) for o in others)
        seats.extend((r[0], r[5], r[6], r[9]) for r in resolved)
    superseded = [o for o in others if any(_overlaps(o, (r[0], r[5], r[6])) for r in resolved)]
    if not superseded and sorted(stored, key=_sort) == sorted(resolved, key=_sort):
        return False
    cur.execute(
        "delete from core.person_roles where person_id = %s and chamber_id = any(%s)"
        " and source is null",
        (person_id, chambers),
    )
    for chamber_id, start, *_ in superseded:
        cur.execute(
            "delete from core.person_roles where person_id = %s and chamber_id = %s"
            " and start_date = %s and source is not null",
            (person_id, chamber_id, start),
        )
    for row in resolved:
        cur.execute(
            f"insert into core.person_roles (person_id, {_ROLE_FIELDS})"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (person_id, *row),
        )
    return True


def _overlaps(a: tuple[Any, ...], b: tuple[Any, ...]) -> bool:
    """Two (chamber, start, end) stretches of service in one chamber that share a day. An end
    is the first day off, and None is still serving."""
    return bool(a[0] == b[0] and (b[2] is None or a[1] < b[2]) and (a[2] is None or b[1] < a[2]))


_IN_EFFECT = (
    "select distinct on (code) id, code, name from core.districts where chamber_id = %s"
    " and valid_from <= %s and (valid_to is null or valid_to > %s) order by code, valid_from desc"
)
# Words in a Census district name around the part a legislature uses as the district's label.
_NAME_WORDS = re.compile(
    r"\b(state (house|senate|assembly|legislative)|house|senatorial|assembly|district|and)\b"
)
# A label of a district number and a seat letter, where the district map has the number only.
_SEAT = re.compile(r"^(\d+)([A-Za-z])$")


def district_key(text: str) -> str:
    """The label without case, punctuation, spaces, 'and', or leading zeros, so that "1A" and
    "01A", "Belknap 1" and "Belknap 01", or "Chittenden Southeast" and "Chittenden South East"
    give the same key."""
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return "".join(w.lstrip("0") or "0" for w in words if w != "and")


def name_key(name: str, chamber_id: str) -> str:
    """The key of a Census district name, without the state's name and the words around the
    label: "Massachusetts 1st Barnstable District" gives the key of "1st Barnstable"."""
    j = JURISDICTIONS.get(chamber_id.split("-")[0])
    text = name.lower()
    if j and text.startswith(j.name.lower()):
        text = text[len(j.name) :]
    return district_key(_NAME_WORDS.sub(" ", re.sub(r"[^a-z0-9]+", " ", text)))


def resolve_district(
    cur: Any,
    chamber_id: str,
    label: str,
    today: date,
    district_cache: DistrictCache | None = None,
) -> tuple[str | None, str | None]:
    """The district in effect today that a source's label names, and the seat letter when the
    label carries one the map does not (Idaho's 10A is seat A of district 10).

    Open States labels differ from Census codes in several states (Minnesota 1A against 01A,
    Alaska A against 00A, and New Hampshire, Massachusetts, Vermont, and the District of
    Columbia by name). In order: the code itself, the code's key, the name's key, then the
    number of a number-and-letter label. A key two districts share matches neither."""
    cache_key = (chamber_id, today)
    if district_cache is not None and cache_key in district_cache:
        rows = district_cache[cache_key]
    else:
        cur.execute(_IN_EFFECT, (chamber_id, today, today))
        rows = [(str(i), str(c), str(n or "")) for i, c, n in cur.fetchall()]
        if district_cache is not None:
            district_cache[cache_key] = rows
    for i, c, _ in rows:
        if c == label:
            return i, None
    key = district_key(label)
    for keyed in (
        [(district_key(c), i) for i, c, _ in rows],
        [(name_key(n, chamber_id), i) for i, _, n in rows],
    ):
        hits = {i for k, i in keyed if k == key}
        if len(hits) == 1:
            return hits.pop(), None
    seat = _SEAT.match(label.strip())
    if seat:
        hits = {i for i, c, _ in rows if district_key(c) == district_key(seat.group(1))}
        if len(hits) == 1:
            return hits.pop(), seat.group(2).upper()
    return None, None


def _sort(row: tuple[Any, ...]) -> tuple[str, date]:
    return (row[0], row[5])


def jsonb(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))
