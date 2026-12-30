"""The Legislature's documented REST API, "ALISON 3rd Party Access" (K-432, decision 0490).

On 2026-12-03 the Alabama Legislature answered the owner's question about the GraphQL API with
"The endpoints can be found here: https://alaleg.gov/api". That is an OpenAPI 3 document served
by Swagger UI at `https://alaleg.gov/api/docs/`, server `/api`: every endpoint a keyless GET that
answers JSON. The adapter reads from it everything it serves:

- `/sessions`: the session list, with names, abbreviations, dates, `current` and `ended`.
- `/instruments/{session}`: every instrument of a session. It is the backfill's bill list, the
  daily sweep's field digests, and the bills' own fields when a run reads many.
- `/instruments/{session}/{number}`: one instrument's fields (title, subject, type, chamber,
  dates, act, companion, file URLs).
- `/meetings` and `/agendas`: the recent and upcoming meetings, and their agenda items.

What it does not serve stays on GraphQL (`queries`, decision 0459): a bill's history rows (every
`/histories` form answered 500 on 2026-12-03), each roll call's member votes, and the sponsor
and cosponsors with their member ids. Decision 0490 lists those fields.

Each GET goes through `PoliteClient` (robots, the rule 13 User-Agent, one request a second) with
no extra header, and its response is stored raw before it is parsed (rule 3); the stored URL
says what was asked. Every answer is checked before use; a shape this module does not know
raises `ShapeChanged` (decision 0149, section 1, rule 9).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Protocol
from urllib.parse import quote
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison.queries import FetchFailed
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import RawPart

BASE = "https://alaleg.gov/api"
# An instrument the API does not hold answers 204 with no body.
NO_CONTENT = 204


class Getter(Protocol):
    def get(self, url: str) -> Response: ...


def url(path: str) -> str:
    """The full URL of an API path such as `instruments/2026RS/HB1`."""
    return f"{BASE}/{'/'.join(quote(s, safe='') for s in path.split('/'))}"


def sessions_path() -> str:
    return "sessions"


def session_path(session: str) -> str:
    return f"instruments/{session}"


def instrument_path(session: str, number: str) -> str:
    return f"instruments/{session}/{number}"


MEETINGS_PATH, AGENDAS_PATH = "meetings", "agendas"


def get(client: Getter, path: str) -> RawPart:
    """One GET, as a raw part: a 200 with its body, or a 204, which is how the API says it holds
    no such instrument. Any other status raises FetchFailed."""
    target = url(path)
    resp = client.get(target)
    if resp.status not in (200, NO_CONTENT):
        raise FetchFailed(f"GET /{path}: HTTP {resp.status}")
    return RawPart("response", target, datetime.now(UTC), resp.status, resp.media_type, resp.body)


# --- shape checks --------------------------------------------------------------------------------


def _json(body: bytes, what: str) -> Any:
    try:
        return json.loads(body)
    except ValueError as e:
        raise p.ShapeChanged(f"{what}: the response is not JSON ({e})") from e


def _list(body: bytes, what: str) -> list[dict[str, Any]]:
    doc = _json(body, what)
    if not isinstance(doc, list):
        raise p.ShapeChanged(f"{what}: the response is not a list")
    for row in doc:
        if not isinstance(row, dict):
            raise p.ShapeChanged(f"{what}: a row is not an object")
    return doc


_INT, _OPT_INT, _STR, _OPT_STR = "int", "int?", "str", "str?"
_BOOL, _OPT_BOOL = "bool", "bool?"


def _check(row: Mapping[str, Any], spec: Mapping[str, str], what: str) -> None:
    """Like `parse._check`, with one difference: a field whose kind ends in `?` may also be left
    out, because the REST API leaves a null field out of some answers (an instrument's file URL,
    a meeting's `agendaUrl`). A field left out reads as null."""
    for key, kind in spec.items():
        if key not in row:
            if kind.endswith("?"):
                continue
            raise p.ShapeChanged(f"{what}: the field `{key}` is missing")
        value = row[key]
        if value is None and kind.endswith("?"):
            continue
        ok = {
            "str": isinstance(value, str),
            "int": isinstance(value, int) and not isinstance(value, bool),
            "bool": isinstance(value, bool),
        }[kind.rstrip("?")]
        if not ok:
            raise p.ShapeChanged(f"{what}: `{key}` is {type(value).__name__}, not {kind}")


# --- sessions ------------------------------------------------------------------------------------

SESSION_SPEC = {
    "id": _INT,
    "name": _STR,
    "abbreviation": _STR,
    "startDate": _OPT_STR,
    "endDate": _OPT_STR,
    "current": _OPT_BOOL,
    "ended": _OPT_BOOL,
    "updatedAt": _OPT_STR,
}


def parse_sessions(body: bytes, today: date) -> list[p.AlSession]:
    """`/sessions`, as `parse.parse_sessions` read GraphQL's list. The REST list has no `prefile`
    flag; it has `ended`, so a session that has not ended and starts after `today` is the one
    taking prefiled bills, and it is flagged `prefile` (decision 0490). Test and organizational
    sessions are left out, as before."""
    out: list[p.AlSession] = []
    for r in _list(body, "GET /sessions"):
        _check(r, SESSION_SPEC, "a session")
        identifier = p.core_identifier(r["abbreviation"], r["name"])
        if identifier is None:
            continue
        start, end = p.central_day(r.get("startDate")), p.central_day(r.get("endDate"))
        out.append(
            p.AlSession(
                abbreviation=r["abbreviation"],
                identifier=identifier,
                name=r["name"],
                kind="regular" if identifier.endswith("rs") else "special",
                start=start,
                end=end,
                current=bool(r.get("current")),
                prefile=r.get("ended") is False and start is not None and start > today,
            )
        )
    return out


# --- instruments ---------------------------------------------------------------------------------

# The instrument fields the adapter reads from REST: every field of GraphQL's instrument it
# used, but the sponsors and the history (`parse.INSTRUMENT_SPEC`). The API leaves a null file
# URL out of the answer.
INSTRUMENT_SPEC = {
    "id": _INT,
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
    "lastActionDate": _OPT_STR,
    "updatedAt": _OPT_STR,
}
# The file URLs the API leaves out of an instrument when they are null.
OMITTED = frozenset({"introducedFileUrl", "engrossedFileUrl", "enrolledFileUrl"})
# The fields a bill is written from; the daily sweep digests them (`fields_digest`).
BILL_FIELDS = tuple(k for k in INSTRUMENT_SPEC if k not in ("lastActionDate", "updatedAt"))


def fields(row: Mapping[str, Any]) -> dict[str, Any]:
    """One REST instrument as the bill fields GraphQL served: the id as a string, a file URL the
    answer left out as None."""
    out = {k: row.get(k) for k in BILL_FIELDS}
    out["id"] = str(row["id"])
    return out


def _instrument(row: dict[str, Any]) -> dict[str, Any]:
    _check(row, INSTRUMENT_SPEC, f"instrument {row.get('instrumentNbr')!r}")
    return row


def parse_instruments(body: bytes, session: str) -> dict[str, dict[str, Any]]:
    """`/instruments/{session}`: every instrument of the session, checked, by number. A row of
    another session, or a number listed twice, stops the run."""
    out: dict[str, dict[str, Any]] = {}
    for row in _list(body, f"GET /instruments/{session}"):
        _instrument(row)
        if row["sessionAbbreviation"] != session:
            raise p.ShapeChanged(
                f"GET /instruments/{session}: {row['instrumentNbr']} is of"
                f" {row['sessionAbbreviation']}"
            )
        if row["instrumentNbr"] in out:
            raise p.ShapeChanged(f"GET /instruments/{session}: {row['instrumentNbr']} twice")
        out[row["instrumentNbr"]] = row
    return out


def parse_instrument(body: bytes, session: str, number: str) -> dict[str, Any]:
    """`/instruments/{session}/{number}`: the one instrument."""
    what = f"GET /instruments/{session}/{number}"
    doc = _json(body, what)
    if not isinstance(doc, dict):
        raise p.ShapeChanged(f"{what}: the response is not an object")
    _instrument(doc)
    if (doc["sessionAbbreviation"], doc["instrumentNbr"].upper()) != (session, number.upper()):
        raise p.ShapeChanged(
            f"{what}: the answer is {doc['sessionAbbreviation']} {doc['instrumentNbr']}"
        )
    return doc


def bill_ids(instruments: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, str]]:
    """(instrument id, number) in id order, as GraphQL's bill list gave them."""
    pairs = [(str(r["id"]), n) for n, r in instruments.items()]
    return sorted(pairs, key=lambda pair: p.id_order(pair[0]))


def fields_digest(row: Mapping[str, Any]) -> str:
    """One instrument's bill fields, file URLs on the old host (as `parse.history_digest`)."""
    values = fields(row)
    return p.digest([p.old_host(values[k]) for k in BILL_FIELDS])


def merge(rest: Mapping[str, Any], parts: Mapping[str, Any]) -> dict[str, Any]:
    """The instrument the parser has always read (`parse.INSTRUMENT_SPEC`): the bill's fields
    from REST, and its sponsor, cosponsors and history from GraphQL's `alBillParts`."""
    out = fields(rest)
    if out["id"] != parts["id"]:
        raise p.ShapeChanged(
            f"{out['instrumentNbr']}: REST id {out['id']} is not GraphQL's {parts['id']}"
        )
    for key in ("sponsor", "cosponsors", "history"):
        out[key] = parts[key]
    return out


# --- meetings and agendas ------------------------------------------------------------------------

MEETING_SPEC = {
    "id": _INT,
    "linxId": _OPT_INT,
    "title": _OPT_STR,
    "startDate": _STR,
    "body": _OPT_STR,
    "committeeName": _OPT_STR,
    "locationName": _OPT_STR,
    "agendaUrl": _OPT_STR,
}
AGENDA_SPEC = {
    "id": _INT,
    "meetingId": _INT,
    "sessionAbbreviation": _OPT_STR,
    "instrumentNbr": _OPT_STR,
    "hasPublicHearing": _OPT_BOOL,
}


@dataclass(frozen=True)
class Meetings:
    meetings: list[p.Meeting]  # from the day asked for on, synced with LINX
    custom: int  # meetings with no `linxId`, not read (decision 0459)


def midnight(day: date) -> datetime:
    """Midnight Central of `day`, as an instant: GraphQL read a day given as `DateTime` so."""
    return datetime.combine(day, time(0), ZoneInfo(p.TZ)).astimezone(UTC)


def parse_meetings(body: bytes, today: date) -> Meetings:
    """`/meetings`: the recent and upcoming meetings. The ones from midnight Central of `today` on
    are kept, as GraphQL's `startDate gte` gave them, keyed by `linxId` (decision 0459). A meeting
    with no `linxId` was made on the site, not synced from the Legislature's system; it is not
    read, as before."""
    rows = _list(body, "GET /meetings")
    for r in rows:
        _check(r, MEETING_SPEC, "a meeting")
    out, custom = [], 0
    since = midnight(today)
    for r in rows:
        if r["linxId"] is None:
            custom += 1
            continue
        values = {k: r.get(k) for k in MEETING_SPEC}
        m = p.meeting_of({**values, "id": str(r["id"]), "linxId": str(r["linxId"])})
        if m.starts_at >= since:
            out.append(m)
    return Meetings(sorted(out, key=lambda m: p.id_order(m.site_id or m.id)), custom)


def parse_agendas(body: bytes, meetings: Iterable[str] | None = None) -> list[p.AgendaItem]:
    """`/agendas`: the agenda items of the given meetings (by `linxId`), or of every meeting with
    None. An item names its meeting by `linxId`, as GraphQL's did (decision 0459); an item listed
    twice counts once."""
    wanted = None if meetings is None else set(meetings)
    seen: set[int] = set()
    out: list[p.AgendaItem] = []
    for r in _list(body, "GET /agendas"):
        _check(r, AGENDA_SPEC, "an agenda item")
        meeting = str(r["meetingId"])
        if (wanted is not None and meeting not in wanted) or r["id"] in seen:
            continue
        seen.add(r["id"])
        out.append(
            p.AgendaItem(
                meeting,
                r.get("sessionAbbreviation"),
                r.get("instrumentNbr"),
                bool(r.get("hasPublicHearing")),
            )
        )
    return out
