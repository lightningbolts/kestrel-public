"""Parse ALISON GraphQL responses into Kestrel's models (K-120, K-400; decisions 0236, 0459).

The API is undocumented (decision 0149, section 1, rule 9), so every response is checked before
it is used: a GraphQL error, a missing list, a row without a field this module reads, a value of
the wrong type, or a list shorter than its own `count` raises `ShapeChanged`, and the run stops
with that message instead of writing bad rows.

Identity (AGENTS.md rule 6): a bill is its session and its number. ALISON names sessions
`2026RS` and `2026SS1`; Open States names the same ones `2026rs` and `2026s1`, so the core
session identifiers here are Open States's and the two sources meet on one bill. Alabama
numbers bills anew in each regular and special session. The site's test sessions are never
read (decision 0459).

Dates (rule 7): history rows carry a date only (`2026-05-08`), which is already the Alabama
legislative day. Meeting times and session bounds come as UTC instants; a session's first and
last days are read in Central time.

History rows (decision 0459) come inside each instrument. `history_of` turns them into the flat
rows the adapter has always compared (`HISTORY_SPEC`): the instrument's number and session, and
the roll call's yeas and nays from its `voteSummary`. A file URL on the new host is digested as
it was on the old one, so a stored digest still says whether the row changed.

Sponsors (K-347, decision 0418; decision 0459): the prime sponsor and the cosponsors come inside
the instrument, each with its ALISON member id, full name and chamber. A bill stores its prime
sponsor under the printed name (`lastNameFirstInitial`, the form the old `sponsor` field held),
or under the name stored already when that is a printed form of the same member, and one
cosponsor per id in the source's order under the member's full name. Both carry the member id as
`source_member_id`; the committer then matches a person by name in the chamber the member sits
in (decision 0102).

Votes (rule 9): each roll call's totals and every member's vote come inside its history row
(`voteSummary`). ALISON prints Y, N, A (abstain) and P (pass, meaning not voting). Y is aye, N is
nay, A is present, P is not voting. A House roll call can count a member it does not list; the
member is added when the session's later roll calls prove who it is (`fill_unlisted`, K-361,
decision 0432). `parse_roll_call` still reads the `alRollCall` responses stored before the move,
for the recount.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.congress.votes import direction
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "al-alison"
VOTES_SOURCE = "al-alison-votes"  # the roll calls' raw objects (decision 0236, section 4)
AL = jurisdiction_id(BY_ABBR["al"])
TZ = "America/Chicago"
CHAMBERS = {"House": "al-lower", "Senate": "al-upper"}
POSITIONS: dict[str, CastPosition] = {
    "Y": "aye",
    "N": "nay",
    "A": "present",
    "P": "not_voting",
}
# The site's file host before and after the move (decision 0459).
OLD_FILES = "https://alison.legislature.state.al.us/"
NEW_FILES = "https://alaleg.gov/"


class ShapeChanged(Exception):
    """ALISON answered with a shape this module does not know. The run stops (rule 9 of
    decision 0149, section 1)."""


# --- shape checks --------------------------------------------------------------------------------


def _data(body: bytes, operation: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"{operation}: the response is not JSON ({e})") from e
    if not isinstance(doc, dict):
        raise ShapeChanged(f"{operation}: the response is not a JSON object")
    if doc.get("errors"):
        messages = "; ".join(str(e.get("message", e)) for e in doc["errors"][:3])
        raise ShapeChanged(f"{operation}: GraphQL errors: {messages}")
    data = doc.get("data")
    if not isinstance(data, dict):
        raise ShapeChanged(f"{operation}: no data in the response")
    return data


def _rows(data: Mapping[str, Any], field: str, operation: str) -> list[dict[str, Any]]:
    """A `{data: [...], count}` list. A list shorter than its count was cut off by the server:
    reading it as whole would drop rows, so it stops the run too."""
    found = data.get(field)
    if not isinstance(found, dict) or not isinstance(found.get("data"), list):
        raise ShapeChanged(f"{operation}: `{field}` is not a list of rows")
    rows: list[dict[str, Any]] = found["data"]
    count = found.get("count")
    if count is not None and count != len(rows):
        raise ShapeChanged(f"{operation}: `{field}` gave {len(rows)} of {count} rows")
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged(f"{operation}: a `{field}` row is not an object")
    return rows


def _page(
    data: Mapping[str, Any], field: str, operation: str, offset: int, limit: int
) -> tuple[list[dict[str, Any]], int]:
    """One page of a list asked for with `limit` and `offset` (K-268): (rows, count). A page
    holds every row from `offset` up to `limit` of them; one shorter than that was cut off by the
    server, so it stops the run as `_rows` does."""
    found = data.get(field)
    if not isinstance(found, dict) or not isinstance(found.get("data"), list):
        raise ShapeChanged(f"{operation}: `{field}` is not a list of rows")
    rows: list[dict[str, Any]] = found["data"]
    count = found.get("count")
    if not isinstance(count, int) or isinstance(count, bool):
        raise ShapeChanged(f"{operation}: `{field}` has no count")
    want = max(0, min(limit, count - offset))
    if len(rows) != want:
        raise ShapeChanged(
            f"{operation}: `{field}` gave {len(rows)} of {want} rows from row {offset}"
            f" ({count} in all)"
        )
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged(f"{operation}: a `{field}` row is not an object")
    return rows, count


def parse_page(
    body: bytes, operation: str, field: str, offset: int, limit: int
) -> tuple[list[dict[str, Any]], int]:
    """One page of any paged list (K-313): (its rows, how many match in all). The caller checks
    the rows' fields with `changed_histories`, `bill_ids`, `meetings_of` or `agenda_of`."""
    return _page(_data(body, operation), field, operation, offset, limit)


def whole(rows: Sequence[Any], count: int, what: str) -> None:
    """Every page read: the rows gathered must be all `count` of them (K-268)."""
    if len(rows) != count:
        raise ShapeChanged(f"{what}: the pages gave {len(rows)} of {count} rows")


_STR, _OPT_STR, _INT, _OPT_INT, _OPT_BOOL = "str", "str?", "int", "int?", "bool?"
_LIST, _OPT_OBJ = "list", "obj?"


def _check(row: Mapping[str, Any], spec: Mapping[str, str], what: str) -> None:
    for key, kind in spec.items():
        if key not in row:
            raise ShapeChanged(f"{what}: the field `{key}` is missing")
        value = row[key]
        if value is None and kind.endswith("?"):
            continue
        ok = {
            "str": isinstance(value, str),
            "int": isinstance(value, int) and not isinstance(value, bool),
            "bool": isinstance(value, bool),
            "list": isinstance(value, list),
            "obj": isinstance(value, dict),
        }[kind.rstrip("?")]
        if not ok:
            raise ShapeChanged(f"{what}: `{key}` is {type(value).__name__}, not {kind}")


# The flat history row the adapter compares and writes from: the fields the old API served on
# each row. `history_of` makes it from the instrument's own `history`.
HISTORY_SPEC = {
    "instrumentNbr": _STR,
    "sessionAbbreviation": _STR,
    "calendarDate": _STR,
    "body": _OPT_STR,
    "matter": _OPT_STR,
    "amdSub": _OPT_STR,
    "amdSubFileUrl": _OPT_STR,
    "committee": _OPT_STR,
    "voteType": _OPT_STR,
    "rollCallNbr": _OPT_INT,
    "yeas": _OPT_INT,
    "nays": _OPT_INT,
}
# One row of an instrument's `history`, as the API serves it.
HISTORY_ROW_SPEC = {
    "calendarDate": _STR,
    "body": _OPT_STR,
    "matter": _OPT_STR,
    "amdSub": _OPT_STR,
    "amdSubFileUrl": _OPT_STR,
    "committee": _OPT_STR,
    "voteType": _OPT_STR,
    "rollCallNbr": _OPT_INT,
    "voteSummary": _OPT_OBJ,
}
VOTE_SUMMARY_SPEC = {"yeas": _INT, "nays": _INT, "abstains": _OPT_INT, "passes": _OPT_INT}
INSTRUMENT_SPEC = {
    "id": _STR,
    "sessionAbbreviation": _STR,
    "instrumentNbr": _STR,
    "instrumentType": _STR,
    "body": _STR,
    "subject": _OPT_STR,
    "shortTitle": _OPT_STR,
    "prefiledDate": _OPT_STR,
    "firstReadDate": _OPT_STR,
    "actNbr": _OPT_STR,
    "effectiveDateCertain": _OPT_STR,
    "companionInstrumentNbr": _OPT_STR,
    "introducedFileUrl": _OPT_STR,
    "engrossedFileUrl": _OPT_STR,
    "enrolledFileUrl": _OPT_STR,
    "sponsor": _OPT_OBJ,
    "cosponsors": _LIST,
    "history": _LIST,
}
# What GraphQL's `alBillParts` gives of an instrument (decision 0490): what REST does not serve.
# An `alBills` answer stored before K-432 holds these fields and the rest of INSTRUMENT_SPEC.
PARTS_SPEC = {
    "id": _STR,
    "sessionAbbreviation": _STR,
    "instrumentNbr": _STR,
    "sponsor": _OPT_OBJ,
    "cosponsors": _LIST,
    "history": _LIST,
}
CHANGED_SPEC = {"id": _STR, "instrumentNbr": _STR, "history": _LIST}
NEW_BILL_SPEC = {"id": _STR, "instrumentNbr": _STR}
# A sponsor or cosponsor: an ALISON member, by its numeric id (K-347, decision 0418).
SPONSOR_SPEC = {
    "id": _INT,
    "fullName": _OPT_STR,
    "lastNameFirstInitial": _OPT_STR,
    "body": _OPT_STR,
}
COSPONSOR_SPEC = {"id": _INT, "fullName": _OPT_STR, "body": _OPT_STR}


def _checked(
    rows: list[dict[str, Any]], spec: Mapping[str, str], what: str
) -> list[dict[str, Any]]:
    for row in rows:
        _check(row, spec, what)
    return rows


# --- sessions ------------------------------------------------------------------------------------

_YEAR = re.compile(r"^(?P<year>(19|20)\d{2})")
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth")
_SPECIAL = re.compile(r"\b(?:(?P<ordinal>" + "|".join(_ORDINALS) + r")\s+)?special session\b")
# A numbered organizational session ('2026OS2'): the Legislature holds one a term, never two.
_NUMBERED_OS = re.compile(r"^\d{4}OS\d+$")


@dataclass(frozen=True)
class AlSession:
    abbreviation: str  # ALISON's: '2026RS', '2026SS1'
    identifier: str  # core.sessions.identifier, as Open States names it: '2026rs', '2026s1'
    name: str
    kind: str  # 'regular' or 'special'
    start: date | None
    end: date | None
    current: bool
    prefile: bool


def is_test_session(abbreviation: str, name: str) -> bool:
    """One of the site's test sessions (decision 0459): a name that says "test" in any case
    ('Orgtest', '**Orgs Test**'), or a numbered organizational session ('2026OS2'). Neither is
    ever read, and neither makes a core.sessions row."""
    return "test" in name.lower() or bool(_NUMBERED_OS.match(abbreviation.strip()))


def core_identifier(abbreviation: str, name: str) -> str | None:
    """The Open States identifier: '2026rs' for a regular session, '2026s1' for the first
    special one. It is read from the session's name, because ALISON's abbreviations changed over
    the years: '2021SS' was the Second Special Session of 2021, '2023SS' the First of 2023, and
    '2026SS1' is the First of 2026. None for anything else: organizational sessions ('2027OS'),
    which pass no bills, and the site's test sessions ('2026OS', '2026OS2')."""
    if is_test_session(abbreviation, name):
        return None
    year = _YEAR.match(abbreviation)
    if year is None:
        return None
    n = " ".join(name.split()).lower()
    if re.search(r"\bregular session\b", n):
        return f"{year['year']}rs"
    special = _SPECIAL.search(n)
    if special is None:
        return None
    ordinal = _ORDINALS.index(special["ordinal"]) + 1 if special["ordinal"] else 1
    return f"{year['year']}s{ordinal}"


def _central_day(instant: str | None) -> date | None:
    if not instant:
        return None
    at = datetime.fromisoformat(instant.replace("Z", "+00:00"))
    return at.astimezone(ZoneInfo(TZ)).date()


central_day = _central_day


def watched(sessions: Iterable[AlSession], today: date) -> list[AlSession]:
    """The sessions to poll: the site's current and prefile sessions, and any session whose
    dates cover today. A new special session is picked up on the day it convenes."""
    out = [
        s
        for s in sessions
        if s.current
        or s.prefile
        or (s.start is not None and s.start <= today and (s.end is None or today <= s.end))
    ]
    return sorted(out, key=lambda s: s.abbreviation)


# --- history rows --------------------------------------------------------------------------------


def _vote_summary(summary: Any, what: str) -> dict[str, Any] | None:
    if summary is None:
        return None
    if not isinstance(summary, dict):
        raise ShapeChanged(f"{what}: `voteSummary` is not an object")
    _check(summary, VOTE_SUMMARY_SPEC, what)
    return summary


def history_of(instrument: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The instrument's history as flat rows (`HISTORY_SPEC`), in the source's order, each with
    its `voteSummary` kept for the roll call. Checks every row."""
    number, session = instrument["instrumentNbr"], instrument["sessionAbbreviation"]
    out: list[dict[str, Any]] = []
    for raw in instrument["history"]:
        what = f"{number}: a history row"
        if not isinstance(raw, dict):
            raise ShapeChanged(f"{what} is not an object")
        _check(raw, HISTORY_ROW_SPEC, what)
        summary = _vote_summary(raw["voteSummary"], what)
        out.append(
            {
                "instrumentNbr": number,
                "sessionAbbreviation": session,
                "calendarDate": raw["calendarDate"],
                "body": raw["body"],
                "matter": raw["matter"],
                "amdSub": raw["amdSub"],
                "amdSubFileUrl": raw["amdSubFileUrl"],
                "committee": raw["committee"],
                "voteType": raw["voteType"],
                "rollCallNbr": raw["rollCallNbr"],
                "yeas": summary["yeas"] if summary else None,
                "nays": summary["nays"] if summary else None,
                "voteSummary": summary,
            }
        )
    return out


# --- the change list -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Meeting:
    id: str  # the meeting's `linxId`: the id the old site used, and the one agenda items name
    title: str | None
    starts_at: datetime
    body: str | None
    committee: str | None
    location: str | None
    agenda_url: str | None
    site_id: str | None = None  # the meeting's `id` on the new site (decision 0459)

    def digest(self) -> str:
        return _digest([self.title, self.starts_at.isoformat(), self.location, self.agenda_url])


@dataclass(frozen=True)
class AgendaItem:
    meeting_id: str  # the meeting's `linxId`
    session: str | None
    bill: str | None
    public_hearing: bool


@dataclass(frozen=True)
class Changes:
    """The change list. With a limit, each list holds its first page, and its count says how
    many rows match in all (K-268, K-313)."""

    changed_rows: list[dict[str, Any]]  # checked `{id, instrumentNbr, history}` rows
    changed_count: int  # how many bills have an action on or after the day asked for
    new_bill_rows: list[dict[str, Any]]  # checked `{id, instrumentNbr}` rows
    new_bills_count: int

    @property
    def new_bills(self) -> list[tuple[str, str]]:  # (instrument id, number)
        return bill_ids(self.new_bill_rows, "a new bill")

    def histories(self, session: str, since: str) -> list[dict[str, Any]]:
        """The first page's history rows dated on or after `since`."""
        return changed_histories(self.changed_rows, session, since)


def _meeting(r: Mapping[str, Any]) -> Meeting:
    starts = datetime.fromisoformat(r["startDate"].replace("Z", "+00:00"))
    if starts.tzinfo is None:
        raise ShapeChanged(f"meeting {r['id']}: startDate {r['startDate']!r} has no time zone")
    return Meeting(
        r["linxId"],
        r["title"],
        starts.astimezone(UTC),
        r["body"],
        r["committeeName"],
        r["locationName"],
        r["agendaUrl"],
        r["id"],
    )


meeting_of = _meeting


def parse_changes(body: bytes, limit: int | None = None) -> Changes:
    """The change list. With `limit`, each of its two lists is its first page (K-268, K-313); the
    rest come from `alHistories` and `alNewBills`. Without it, the response must hold every row.
    The meetings come from REST since K-432 (decision 0490)."""
    data = _data(body, "alChanges")

    def first(field: str) -> tuple[list[dict[str, Any]], int]:
        if limit is None:
            rows = _rows(data, field, "alChanges")
            return rows, len(rows)
        return _page(data, field, "alChanges", 0, limit)

    changed, changed_count = first("changed")
    new_bills, new_bills_count = first("newBills")
    return Changes(
        changed_rows=changed_bills(changed),
        changed_count=changed_count,
        new_bill_rows=_checked(new_bills, NEW_BILL_SPEC, "a new bill"),
        new_bills_count=new_bills_count,
    )


def changed_bills(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`{id, instrumentNbr, history}` rows of the change list, with every history row checked."""
    for r in _checked(rows, CHANGED_SPEC, "a changed bill"):
        history_of({**r, "sessionAbbreviation": ""})
    return rows


def changed_histories(
    rows: Iterable[Mapping[str, Any]], session: str, since: str
) -> list[dict[str, Any]]:
    """The change list's bills as flat history rows dated on or after `since`: the rows the old
    API's `instrumentHistories` gave for the same filter (decision 0459)."""
    out: list[dict[str, Any]] = []
    for r in rows:
        bill = {**r, "sessionAbbreviation": session}
        out += [h for h in history_of(bill) if h["calendarDate"] >= since]
    return out


def history_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _checked(rows, HISTORY_SPEC, "a history row")


def bill_ids(rows: list[dict[str, Any]], what: str = "a bill") -> list[tuple[str, str]]:
    """`{id, instrumentNbr}` rows: (instrument id, number)."""
    return [(r["id"], r["instrumentNbr"]) for r in _checked(rows, NEW_BILL_SPEC, what)]


def id_order(value: str) -> tuple[int, str]:
    """Numeric order for ids written as digits, without failing on one that is not."""
    return len(value), value


def parse_history_page(
    body: bytes, session: str, since: str, offset: int, limit: int
) -> tuple[list[dict[str, Any]], int]:
    """One `alHistories` page: (its history rows dated on or after `since`, how many bills match
    in all)."""
    data = _data(body, "alHistories")
    rows, count = _page(data, "changed", "alHistories", offset, limit)
    return changed_histories(changed_bills(rows), session, since), count


@dataclass(frozen=True)
class Batch:
    instruments: dict[str, dict[str, Any]]  # by number
    histories: dict[str, list[dict[str, Any]]]  # by number, flat rows in the source's order
    agenda: dict[str, list[AgendaItem]]  # by number (filled by the runner, decision 0459)


def parse_bills(body: bytes) -> Batch:
    """`alBillParts` (or an `alBills` answer stored before K-432): each bill's sponsors, history
    rows and every roll call's votes, all checked before anything is written. `instruments`
    holds GraphQL's part of each bill; `rest.merge` adds the bill's own fields (decision
    0490)."""
    data = _data(body, "alBillParts")
    parts = _checked(_rows(data, "instruments", "alBillParts"), PARTS_SPEC, "a bill")
    out = Batch({}, {}, {})
    for r in parts:
        sponsor_ids(r)  # an id that is not a number stops the parser here
        rows = history_of(r)
        for row in roll_call_rows(rows):
            roll_of(row)  # an unknown vote code stops the parser here
        out.instruments[r["instrumentNbr"]] = r
        out.histories[r["instrumentNbr"]] = rows
    return out


def check_instrument(instrument: Mapping[str, Any]) -> None:
    """A whole instrument, as `bill_snapshot` reads it (`INSTRUMENT_SPEC`)."""
    _check(instrument, INSTRUMENT_SPEC, f"bill {instrument.get('instrumentNbr')!r}")


def agenda_by_bill(items: Iterable[AgendaItem], session: str) -> dict[str, list[AgendaItem]]:
    """The agenda items of one session's bills, by number."""
    out: dict[str, list[AgendaItem]] = {}
    for a in items:
        if a.bill and a.session == session:
            out.setdefault(a.bill, []).append(a)
    return out


def _digest(values: Sequence[Any]) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:16]


def _old_host(value: Any) -> Any:
    """A file URL on the new host, written as it was on the old one, for the digest only: the
    move changed every file's host and nothing else (decision 0459)."""
    if isinstance(value, str) and value.startswith(NEW_FILES):
        return OLD_FILES + value[len(NEW_FILES) :]
    return value


digest, old_host = _digest, _old_host


def history_digest(rows: Iterable[Mapping[str, Any]]) -> str:
    """One bill's history rows: any edit, insert, or removal changes it. The rows are sorted
    first, because ALISON does not promise one order from one request to the next. File URLs
    are digested on the old host, so a digest stored before the move still matches."""
    return _digest(
        sorted([[_old_host(r.get(k)) for k in HISTORY_SPEC] for r in rows], key=json.dumps)
    )


def by_bill(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    out: dict[str, list[Mapping[str, Any]]] = {}
    for r in rows:
        out.setdefault(str(r["instrumentNbr"]), []).append(r)
    return out


# --- bills ---------------------------------------------------------------------------------------

_NUMBER = re.compile(r"^(?P<type>HB|SB|HJR|SJR|HR|SR)(?P<num>[1-9]\d*)$")


@dataclass(frozen=True)
class BillNumber:
    bill_type: str  # 'HB', 'SJR'
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"


# ALISON's instrument types that Kestrel tracks: B (bill) and R (resolution, joint or simple).
# Every other type, such as CF (a Senate confirmation of an appointee, numbered SCF13), is not a
# bill and is skipped before parsing (decision 0285).
BILL_TYPES = ("B", "R")


def is_bill(instrument: Mapping[str, Any]) -> bool:
    return instrument["instrumentType"] in BILL_TYPES


def bill_number(raw: str) -> BillNumber:
    m = _NUMBER.match(raw.strip())
    if m is None:
        raise ShapeChanged(f"unknown Alabama bill number {raw!r}")
    return BillNumber(m["type"], int(m["num"]))


def source_key(session: str, number: str) -> str:
    """The bill's key in core.bill_source_ids: '2026RS/HB1'."""
    return f"{session}/{number}"


# Each history wording and its Open Civic Data classes, first match wins. Read from the 2026
# Regular and First Special Session histories (decision 0236, section 3).
_REFERRED: tuple[ActionClass, ...] = ("introduction", "reading-1", "referral-committee")
_RULES: list[tuple[re.Pattern[str], tuple[ActionClass, ...]]] = [
    (re.compile(r"^read for the first time and referred to"), _REFERRED),
    (re.compile(r"^read for the first time"), ("introduction", "reading-1")),
    (re.compile(r"^introduced\b"), ("introduction",)),
    (
        re.compile(r"^received in the (house|senate) and referred"),
        ("receipt", "referral-committee"),
    ),
    (re.compile(r"^re-?referred to committee"), ("referral-committee",)),
    (re.compile(r"^pending committee action"), ("referral-committee",)),
    (re.compile(r"^reported (out of committee|from)\b"), ("committee-passage",)),
    (re.compile(r"^read for the second time"), ("reading-2",)),
    (re.compile(r"^third reading in"), ("reading-3",)),
    (re.compile(r"motion to read a third time and pass.* - adopted"), ("reading-3", "passage")),
    (re.compile(r"motion to read a third time and pass.* - lost"), ("reading-3", "failure")),
    (re.compile(r"^passed by house of origin"), ("passage",)),
    (re.compile(r"(substitute|amendment) offered$"), ("amendment-introduction",)),
    (re.compile(r"\bnon-concur\b"), ()),
    (re.compile(r"\bconcurs? in\b.* - adopted|concurs in conference committee"), ("concurrence",)),
    (re.compile(r"^delivered to governor"), ("executive-receipt",)),
    (re.compile(r"^signed by governor"), ("executive-signature",)),
    (re.compile(r"^(vetoed by governor|pocket vote)"), ("executive-veto",)),
    (re.compile(r"^enacted$"), ("became-law",)),
    (re.compile(r"indefinitely postponed"), ("failure",)),
]
_ADOPT = re.compile(r"motion to adopt - (?P<result>adopted|lost)")
_CONCUR_ADOPT = re.compile(r"concur in and adopt - adopted")  # a resolution the second house adopts
_EXECUTIVE = re.compile(r"governor|^pocket vote|^enacted$")


def classify(matter: str, instrument_type: str, amendment: str | None) -> tuple[ActionClass, ...]:
    """The Open Civic Data classes of one history row. "Motion to Adopt" adopts (or fails) an
    amendment when the row names one, and else a resolution. A resolution the second house
    "concurs in and adopts", with no amendment named, passes there."""
    m = " ".join(matter.split()).lower()
    adopt = _ADOPT.search(m)
    if adopt:
        passed = adopt["result"] == "adopted"
        if amendment:
            return ("amendment-passage",) if passed else ("amendment-failure",)
        if instrument_type == "R":
            return ("passage",) if passed else ("failure",)
        return ()
    if instrument_type == "R" and not amendment and _CONCUR_ADOPT.search(m):
        return ("passage",)
    for pattern, classes in _RULES:
        if pattern.search(m):
            return classes
    return ()


def description(row: Mapping[str, Any]) -> str:
    """The matter, with the committee in parentheses when the row names one, as Open States
    writes it: the action hash (rule 8) then matches across the two sources."""
    matter = str(row["matter"]).strip()
    committee = (row.get("committee") or "").strip()
    return f"{matter} ({committee})" if committee else matter


def _day(text: str | None, what: str) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError as e:
        raise ShapeChanged(f"{what}: {text!r} is not a date") from e


def actions(
    instrument: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]
) -> tuple[ActionSnap, ...]:
    """History rows, oldest first. ALISON lists a bill's rows newest first, so the list is
    reversed, then sorted by date (stable, so one day's rows keep their order); a prefiled bill
    also gets the "Filed" action Open States gives it on its prefile date."""
    out: list[ActionSnap] = []
    origin = CHAMBERS.get(instrument["body"])
    prefiled = _day(instrument.get("prefiledDate"), "prefiledDate")
    if prefiled is not None:
        out.append(
            ActionSnap(
                acted_on=prefiled,
                chamber_id=origin,
                description="Filed",
                classification=("filing",),
            )
        )
    for r in sorted(reversed(rows), key=lambda r: str(r["calendarDate"])):
        matter = (r.get("matter") or "").strip()
        if not matter or not r.get("body"):
            continue  # Open States skips these too: no text, or no chamber
        chamber = CHAMBERS.get(r["body"])
        if chamber is None:
            raise ShapeChanged(f"history row body {r['body']!r} is not House or Senate")
        acted_on = _day(r["calendarDate"], "calendarDate")
        assert acted_on is not None
        m = " ".join(matter.split()).lower()
        committee = (r.get("committee") or "").strip() or None
        out.append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber,
                actor="executive"
                if _EXECUTIVE.search(m)
                else ("committee" if m.startswith("reported") else "chamber"),
                description=description(r),
                classification=classify(matter, instrument["instrumentType"], r.get("amdSub")),
                committee_ref=None if (committee or "").startswith("Conference") else committee,
            )
        )
    return tuple(out)


def versions(instrument: Mapping[str, Any]) -> tuple[VersionSnap, ...]:
    labels = (
        ("introducedFileUrl", "int", "Introduced"),
        ("engrossedFileUrl", "eng", "Engrossed"),
        ("enrolledFileUrl", "enr", "Enrolled"),
    )
    return tuple(
        VersionSnap(
            source_version_key=key,
            version_label=label,
            url=instrument[field],
            media_type="application/pdf",
        )
        for field, key, label in labels
        if instrument.get(field)
    )


def hearings(
    items: Sequence[AgendaItem], meetings: Mapping[str, Meeting]
) -> tuple[HearingSnap, ...]:
    """The committee meetings whose agenda lists the bill. A meeting the agenda names but the
    meetings list did not return is left out."""
    out: dict[str, HearingSnap] = {}
    for item in items:
        m = meetings.get(item.meeting_id)
        if m is None or m.id in out:
            continue
        committee = (m.committee or "").strip()
        out[m.id] = HearingSnap(
            source_key=f"{SOURCE}/meeting/{m.id}",
            chamber_id=CHAMBERS.get(m.body or ""),
            committee_name=re.sub(r"\s*\((House|Senate)\)$", "", committee) or None,
            kind="committee",
            starts_at=m.starts_at,
            location=m.location,
            agenda_url=m.agenda_url,
            items=(
                HearingItemSnap(item_kind="public_hearing" if item.public_hearing else "other"),
            ),
        )
    return tuple(out.values())


@dataclass(frozen=True)
class Member:
    """One ALISON member, as a bill names it (K-347)."""

    id: str
    body: str | None
    full_name: str


_MEMBER_ID = re.compile(r"^[1-9]\d*$")


def _member_id(raw: Any, number: str, what: str) -> str:
    if not isinstance(raw, int) or isinstance(raw, bool) or not _MEMBER_ID.match(str(raw)):
        raise ShapeChanged(f"{number}: {what} id {raw!r}")
    return str(raw)


def _cosponsor_rows(instrument: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = instrument.get("cosponsors") or []
    for r in rows:
        if not isinstance(r, dict):
            raise ShapeChanged(f"{instrument['instrumentNbr']}: a cosponsor is not an object")
    return _checked(list(rows), COSPONSOR_SPEC, f"{instrument['instrumentNbr']}: a cosponsor")


def sponsor_ids(instrument: Mapping[str, Any]) -> tuple[str | None, list[str]]:
    """(the prime sponsor's member id, the cosponsors' member ids in the source's order). A
    cosponsor id repeated, or the prime sponsor's own, is listed once, as the prime sponsor."""
    number = instrument["instrumentNbr"]
    sponsor = instrument.get("sponsor")
    primary = None
    if sponsor is not None:
        _check(sponsor, SPONSOR_SPEC, f"{number}: the sponsor")
        primary = _member_id(sponsor["id"], number, "sponsor")
    out: list[str] = []
    for r in _cosponsor_rows(instrument):
        member = _member_id(r["id"], number, "cosponsor")
        if member != primary and member not in out:
            out.append(member)
    return primary, out


def members_of(instrument: Mapping[str, Any]) -> dict[str, Member]:
    """The bill's cosponsors by member id. A member with no name (ALISON keeps empty rows for
    vacant seats) is left out, so the bill counts it as unknown."""
    out: dict[str, Member] = {}
    for r in _cosponsor_rows(instrument):
        name = " ".join((r["fullName"] or "").split())
        if name:
            out.setdefault(str(r["id"]), Member(str(r["id"]), r["body"], name))
    return out


def unknown_cosponsors(instrument: Mapping[str, Any]) -> list[str]:
    """The cosponsor ids ALISON gives no name for. Their rows cannot be written (there is no
    name to store), so the runner counts them instead of dropping them unseen."""
    known = members_of(instrument)
    return [m for m in sponsor_ids(instrument)[1] if m not in known]


def printed_forms(sponsor: Mapping[str, Any]) -> set[str]:
    """The ways ALISON has printed one member as a prime sponsor: 'Boyd (B)', 'Boyd' and
    'Barbara Boyd', compared without case or spacing."""
    forms: set[str] = set()
    for value in (sponsor.get("lastNameFirstInitial"), sponsor.get("fullName")):
        text = " ".join((value or "").split())
        if text:
            forms.add(text.casefold())
            forms.add(re.sub(r"\s*\([^)]*\)$", "", text).casefold())
    return forms


def sponsors(
    instrument: Mapping[str, Any], stored_primary: str | None = None
) -> tuple[SponsorSnap, ...]:
    """The prime sponsor under ALISON's printed name, then one cosponsor per member id under
    the member's full name. When the bill's stored prime sponsor is a printed form of the same
    member ('Boyd' for 'Boyd (B)'), it keeps that name, so the stored row stays as it is: the
    move to the new site changed how some names print (decision 0459)."""
    origin = CHAMBERS.get(instrument["body"])
    primary_id, cosponsor_ids = sponsor_ids(instrument)
    sponsor = instrument.get("sponsor") or {}
    name = " ".join((sponsor.get("lastNameFirstInitial") or "").split()) or " ".join(
        (sponsor.get("fullName") or "").split()
    )
    if name and stored_primary and stored_primary.strip().casefold() in printed_forms(sponsor):
        name = stored_primary.strip()
    out: list[SponsorSnap] = []
    if name:
        out.append(
            SponsorSnap(
                name_raw=name,
                kind="primary",
                ordinal=0,
                chamber_id=origin,
                source_member_id=primary_id,
            )
        )
    members = members_of(instrument)
    for member_id in cosponsor_ids:
        member = members.get(member_id)
        if member is None:
            continue
        out.append(
            SponsorSnap(
                name_raw=member.full_name,
                kind="cosponsor",
                ordinal=len(out),
                chamber_id=CHAMBERS.get(member.body or "") or origin,
                source_member_id=member_id,
            )
        )
    return tuple(out)


def bill_snapshot(
    session: AlSession,
    instrument: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    items: Sequence[AgendaItem],
    meetings: Mapping[str, Meeting],
    today: date,
    stored_primary: str | None = None,
) -> BillSnapshot:
    number = bill_number(instrument["instrumentNbr"])
    origin = CHAMBERS.get(instrument["body"])
    if origin is None:
        raise ShapeChanged(f"{instrument['instrumentNbr']}: body {instrument['body']!r}")
    if not is_bill(instrument):
        raise ShapeChanged(f"instrumentType {instrument['instrumentType']!r} is not B or R")
    subject = (instrument.get("subject") or "").strip()
    title = (instrument.get("shortTitle") or "").strip() or subject
    resolution = instrument["instrumentType"] == "R"
    return BillSnapshot(
        source=SOURCE,
        source_key=source_key(session.abbreviation, instrument["instrumentNbr"]),
        jurisdiction_id=AL,
        session_identifier=session.identifier,
        bill_type=number.bill_type,
        base_number=number.base_number,
        identifier=number.identifier,
        origin_chamber_id=origin,
        title=title or number.identifier,
        description=subject or None,
        classification=("resolution",) if resolution else ("bill",),
        introduced_on=_day(instrument.get("firstReadDate"), "firstReadDate")
        or _day(instrument.get("prefiledDate"), "prefiledDate"),
        effective_on=_day(instrument.get("effectiveDateCertain"), "effectiveDateCertain"),
        session_law_cite=f"Act {instrument['actNbr']}" if instrument.get("actNbr") else None,
        actions=actions(instrument, rows),
        versions=versions(instrument),
        sponsors=sponsors(instrument, stored_primary),
        hearings=hearings(items, meetings),
        # A joint resolution goes to both houses; a simple one (HR, SR) is one house's own.
        simple_resolution=number.bill_type in ("HR", "SR"),
        session_ended=session.end is not None and today > session.end,
    )


# --- roll calls ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class RollCall:
    counts: dict[str, int]
    casts: tuple[tuple[str, CastPosition], ...]


def _position(code: Any, what: str) -> CastPosition:
    position = POSITIONS.get(code.strip().upper()) if isinstance(code, str) else None
    if position is None:
        raise ShapeChanged(f"{what}: unknown vote code {code!r}")
    return position


def _counts(summary: Mapping[str, Any]) -> dict[str, int]:
    # Keyed by position, as core.vote_tallies compares them with the casts.
    return {
        "aye": summary["yeas"],
        "nay": summary["nays"],
        "present": summary.get("abstains") or 0,
        "not_voting": summary.get("passes") or 0,
    }


def roll_of(row: Mapping[str, Any]) -> RollCall | None:
    """The roll call a history row names, from its `voteSummary`: None when the row carries no
    member votes (ALISON holds no such roll call)."""
    summary = row.get("voteSummary")
    what = f"roll call {row.get('body')} {row.get('rollCallNbr')}"
    if summary is None or summary.get("votes") is None:
        return None
    votes = summary["votes"]
    if not isinstance(votes, list):
        raise ShapeChanged(f"{what}: `votes` is not a list")
    casts: list[tuple[str, CastPosition]] = []
    for v in votes:
        if not isinstance(v, dict) or not isinstance(v.get("member"), dict):
            raise ShapeChanged(f"{what}: a vote is not an object with a member")
        _check(v, {"vote": "str"}, f"{what}: a member's vote")
        _check(v["member"], {"id": _INT, "fullName": _STR}, f"{what}: a member")
        casts.append((" ".join(v["member"]["fullName"].split()), _position(v["vote"], what)))
    return RollCall(_counts(summary), tuple(casts))


def parse_roll_call(body: bytes) -> RollCall | None:
    """An `alRollCall` response stored before the move (decision 0459): the recount reads them
    again. None when ALISON had no such roll call (the field is null)."""
    data = _data(body, "alRollCall")
    if "rollCallVotes" not in data:
        raise ShapeChanged("alRollCall: `rollCallVotes` is missing")
    roll = data["rollCallVotes"]
    if roll is None:
        return None
    if not isinstance(roll, dict):
        raise ShapeChanged("alRollCall: `rollCallVotes` is not an object")
    _check(roll, {"yeas": "int", "nays": "int", "abstains": "int?", "passes": "int?"}, "roll")
    votes = roll.get("votes")
    if not isinstance(votes, list):
        raise ShapeChanged("alRollCall: `votes` is not a list")
    casts: list[tuple[str, CastPosition]] = []
    for v in votes:
        if not isinstance(v, dict):
            raise ShapeChanged("alRollCall: a vote is not an object")
        _check(v, {"memberName": "str", "vote": "str"}, "a member's vote")
        casts.append((v["memberName"].strip(), _position(v["vote"], "alRollCall")))
    return RollCall(_counts(roll), tuple(casts))


def stored_roll_call(body: bytes, chamber: str, number: int, bill: str) -> RollCall | None:
    """A roll call from a stored `al-alison-votes` payload of either shape: an `alRollCall`
    response stored before the move, or an `alBills` response since (decision 0459), where it
    is the bill's history row with that chamber and roll call number."""
    data = _data(body, "a stored roll call")
    if "rollCallVotes" in data:
        return parse_roll_call(body)
    batch = parse_bills(body)
    for row in roll_call_rows(batch.histories.get(bill, [])):
        if row["body"] == chamber and int(row["rollCallNbr"]) == number:
            return roll_of(row)
    return None


def fill_unlisted(roll: RollCall, number: int, last_listed: Mapping[str, int]) -> RollCall:
    """The roll call with the one member ALISON counted and did not list (K-361, decision 0432).

    ALISON's House roll call 300 of 2026RS reports 96 yeas, 0 nays, 6 abstains and 3 passes and
    lists 104 members, 95 of them Y: Kristin Nelson is counted and not listed, and the later roll
    calls list her. The member is added, in the one position that is short, only when the roll
    proves who it is:

    * the listed casts are short of the reported counts by exactly one, in one position, and no
      position has more casts than it reported;
    * no name is listed twice; and
    * exactly one member listed on a later roll call of the same chamber and session
      (`last_listed`: each printed name's highest roll call number) is not on this one.

    Otherwise the roll is returned as printed, and its vote stays flagged."""
    printed: Counter[str] = Counter(pos for _, pos in roll.casts)
    if any(pos not in roll.counts for pos in printed):
        return roll
    short = {pos: n - printed.get(pos, 0) for pos, n in roll.counts.items()}
    missing = [pos for pos, n in short.items() if n != 0]
    if len(missing) != 1 or short[missing[0]] != 1:
        return roll
    names = {name for name, _ in roll.casts}
    if len(names) != len(roll.casts):
        return roll
    found = {name for name, last in last_listed.items() if last > number and name not in names}
    if len(found) != 1:
        return roll
    position = next(v for v in POSITIONS.values() if v == missing[0])
    return RollCall(roll.counts, (*roll.casts, (found.pop(), position)))


def roll_call_rows(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """History rows that name a recorded roll call (voteType R). A voice vote (V) has none."""
    return [r for r in rows if r.get("rollCallNbr") and r.get("voteType") == "R" and r.get("body")]


def vote_key(session: str, body: str, roll_call: int, number: str) -> str:
    return f"{SOURCE}:{session}:{body}:{roll_call}:{number}"


def motion_kind(matter: str, amendment: str | None) -> str:
    m = matter.lower()
    if "third time and pass" in m:
        return "passage"
    if re.search(r"\bconcur\b", m) or "accede" in m:
        return "concurrence"
    if "override" in m:
        return "override"
    if "table" in m or "reconsider" in m or "postpone" in m or "carry over" in m:
        return "procedural"
    if amendment or "amendment" in m or "substitute" in m:
        return "amendment"
    if "motion to adopt" in m or "resolution" in m:
        return "passage"
    return "other"


def vote_result(matter: str) -> str | None:
    m = matter.lower()
    if re.search(r"- (adopted|passed)\b", m):
        return "pass"
    if re.search(r"- (lost|failed)\b", m):
        return "fail"
    return None


def vote_snap(
    session: str, row: Mapping[str, Any], roll: RollCall, instrument_type: str
) -> VoteSnap:
    """One roll call. The row's own yeas and nays must match the roll call's: when the history
    and the roll call disagree, the roll call is logged as an error and read again next run.
    (Since the move both come from one `voteSummary`, so they agree unless the row was made
    elsewhere.)"""
    matter = str(row["matter"]).strip()
    said = (row.get("yeas"), row.get("nays"))
    if said not in ((None, None), (roll.counts["aye"], roll.counts["nay"])):
        raise ValueError(
            f"roll call {row['body']} {row['rollCallNbr']}: history says {row['yeas']}-"
            f"{row['nays']}, the roll call {roll.counts['aye']}-{roll.counts['nay']}"
        )
    kind = motion_kind(matter, row.get("amdSub"))
    voted_on = _day(row["calendarDate"], "calendarDate")
    assert voted_on is not None
    return VoteSnap(
        source_key=vote_key(session, row["body"], int(row["rollCallNbr"]), row["instrumentNbr"]),
        chamber_id=CHAMBERS[row["body"]],
        day_seq=int(row["rollCallNbr"]),
        voted_on=voted_on,
        motion=matter[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, matter),  # type: ignore[arg-type]
        # The history does not say what a vote needed (a majority of those voting, of the
        # elected members, or three-fifths for a budget isolation resolution), so it is 'other'.
        threshold="other",
        record_kind="roll_call",
        result=vote_result(matter),  # type: ignore[arg-type]
        reported_counts=dict(roll.counts),
        casts=tuple(CastSnap(name_raw=name, position=pos) for name, pos in roll.casts),
    )
