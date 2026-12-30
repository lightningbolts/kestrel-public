"""New Hampshire committee hearings from the General Court's meeting calendar (K-548).

The House and Senate daily-schedule pages both read the same keyless calendar service:

    POST https://gc.nh.gov/house/schedule/CalendarWS.asmx
    POST https://gc.nh.gov/senate/schedule/CalendarWS.asmx

Its one SOAP operation, `GetEvents`, takes no parameters and answers with a JSON array of every
current and future event: `title` ("COMMITTEE : location"), `start`, `end`, `backgroundColor`
(the page's legend: blue hearing, green meeting, orange executive session, red committee of
conference), and a relative `url` to the event's details page. The feed keeps no archive.

Each event's details page names the committee, date, time, building, room and, when bills are
assigned, a grid of `HB212`-style links. Only the committee events are kept: a hearing, an
executive session or a committee of conference. A floor session or a non-committee meeting is
skipped. A bill is linked by the General Court's own identity (`parse.bill_id`), never by title;
no individual's name is stored (rule 11).

The two answers together give the chamber: an event only the House feed lists is `nh-lower`,
only the Senate feed `nh-upper`, and one both list is a joint meeting with no chamber
(`joint_committee`), as the repository stores every joint committee. A committee of conference
is joint whichever feed lists it.

The live step reads both answers, then each kept event's details page, commits every meeting
through `pipeline.commit.commit_meeting`, and cancels a future meeting that left the answer.
The first run (no cursor) is a silent backfill (rule 5). The backfill command reads the same
answer, past events included, and writes nothing to the alert tables; New Hampshire's stored
history therefore starts at the feed's earliest date, because the source keeps no archive.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nh_gencourt.parse import NH, SOURCE, TZ, BillId, bill_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.numbering import year_key_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
HOUSE = "https://gc.nh.gov/house/schedule/"
SENATE = "https://gc.nh.gov/senate/schedule/"
EVENTS = "CalendarWS.asmx"
SOAP_ACTION = '"https://www.gencourt.state.nh.us/GetEvents"'
SOAP_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
    b' xmlns:xsd="http://www.w3.org/2001/XMLSchema"'
    b' xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
    b'<soap:Body><GetEvents xmlns="https://www.gencourt.state.nh.us/" />'
    b"</soap:Body></soap:Envelope>"
)
# The page's legend (see docs/decisions/0601-nh-committee-hearings.md).
HEARING = "#2980B9"
EXECUTIVE = "#D68100"
CONFERENCE = "#FF3333"
KEPT_COLOURS = {HEARING, EXECUTIVE, CONFERENCE}
LOWER, UPPER = "nh-lower", "nh-upper"

_MARKER = re.compile(r"==\s*([A-Za-z ]+?)\s*==")
_CANCELLED = re.compile(r"\bCANCEL(?:LED|ED)\b", re.I)
_CHANGED = re.compile(
    r"\b(?:REVISED|CHANGED|RESCHEDULED|ROOM CHANGE|TIME CHANGE|LOCATION CHANGE)\b", re.I
)
_FLOOR = re.compile(r"^(?:HOUSE |SENATE |FULL )?(?:FLOOR )?SESSION\b", re.I)
_NON_LEGISLATIVE = re.compile(r"\bNON-LEGISLATIVE\b", re.I)
_BILL = re.compile(r"^([A-Z]+)(\d+)$")
_LABEL = r'id="pageBody_lbl{}\">\s*([^<]*?)\s*<'
_GRID = re.compile(r'id="pageBody_gvDetails".*?</table>', re.S)
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_TAG = re.compile(r"<[^>]+>")


class ShapeChanged(ValueError):
    """A feed or details page no longer has the shape this parser reads."""


@dataclass(frozen=True)
class EventRef:
    event_id: int
    title: str
    committee: str
    starts_at: datetime
    ends_at: datetime | None
    colour: str
    feed_location: str | None
    agenda_url: str
    chamber_id: str | None
    status: str


@dataclass(frozen=True)
class Details:
    committee: str | None
    location: str | None
    bills: tuple[BillId, ...]


@dataclass(frozen=True)
class Item:
    bill: BillId
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    source_key: str
    session_identifier: str
    chamber_id: str | None
    committee_code: str | None
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


def _marker(text: str) -> str:
    return " ".join(m.group(1).upper() for m in _MARKER.finditer(text))


def _without_markers(text: str) -> str:
    return _clean(_MARKER.sub(" ", text))


def _status(title: str, starts_at: datetime, now: datetime) -> str:
    markers = _marker(title)
    if _CANCELLED.search(markers) or _CANCELLED.search(title):
        return "cancelled"
    if _CHANGED.search(markers) or _CHANGED.search(title):
        return "changed"
    return "held" if starts_at < now else "scheduled"


def _skip(title: str) -> bool:
    text = _without_markers(title)
    return bool(_FLOOR.match(text) or _NON_LEGISLATIVE.search(title))


def _event_id(url: str) -> int:
    query = parse_qs(urlsplit(url).query)
    try:
        return int((query.get("event") or [""])[0])
    except ValueError as e:
        raise ShapeChanged(f"event url has no event id: {url!r}") from e


def _json(body: bytes) -> list[dict[str, Any]]:
    """The JSON array in the SOAP answer's `GetEventsResult` string."""
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError as e:
        raise ShapeChanged(f"not SOAP XML: {e}") from e
    found = next(
        (node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "GetEventsResult"), None
    )
    if found is None or not found.text:
        return []
    try:
        rows = json.loads(found.text)
    except ValueError as e:
        raise ShapeChanged(f"GetEventsResult is not JSON: {e}") from e
    if not isinstance(rows, list):
        raise ShapeChanged("GetEventsResult is not a list")
    return rows


def parse_events(body: bytes, base: str, now: datetime) -> list[EventRef]:
    """The committee events in one House or Senate answer, before its details pages."""
    out: list[EventRef] = []
    for row in _json(body):
        if not isinstance(row, dict):
            raise ShapeChanged("an event is not an object")
        url = str(row.get("url") or "")
        if not url:
            continue
        try:
            starts_at = datetime.fromisoformat(str(row["start"])).replace(tzinfo=ZONE)
            ends_at = (
                datetime.fromisoformat(str(row["end"])).replace(tzinfo=ZONE)
                if row.get("end")
                else None
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ShapeChanged(f"an event has no readable start or end: {row!r}") from e
        title = _clean(str(row.get("title") or ""))
        colour = str(row.get("backgroundColor") or "").upper()
        if colour not in KEPT_COLOURS or _skip(title):
            continue
        head, _, tail = title.partition(" : ")
        out.append(
            EventRef(
                event_id=_event_id(url),
                title=title,
                committee=_without_markers(head) or _without_markers(title),
                starts_at=starts_at,
                ends_at=ends_at,
                colour=colour,
                feed_location=_clean(tail) or None,
                agenda_url=urljoin(base, url),
                chamber_id=None,
                status=_status(title, starts_at, now),
            )
        )
    return out


def _label(body: str, name: str) -> str | None:
    m = re.search(_LABEL.format(name), body)
    return _clean(html.unescape(m.group(1))) if m else None


def _cell_text(cell: str) -> str:
    return _clean(html.unescape(_TAG.sub(" ", cell)))


def parse_details(body: bytes) -> Details:
    """A details page's committee, building and room, and its assigned bills."""
    text = body.decode("utf-8", "replace")
    building = _label(text, "Building")
    room = _label(text, "Room")
    location = None
    if building and room:
        location = f"{building}, Room {room}"
    elif building or room:
        location = building or room
    bills: dict[str, BillId] = {}
    grid = _GRID.search(text)
    if grid is not None:
        for row in _ROW.findall(grid.group(0)):
            cells = _CELL.findall(row)
            if len(cells) < 2:
                continue
            code = _cell_text(cells[1]).replace(" ", "")
            m = _BILL.match(code)
            if m is None:
                continue
            bill = bill_id(code)
            if bill is not None:
                bills.setdefault(bill.identifier, bill)
    return Details(
        committee=_without_markers(_label(text, "Event") or "") or None,
        location=location,
        bills=tuple(bills.values()),
    )


def combine(house: list[EventRef], senate: list[EventRef]) -> list[EventRef]:
    """The kept events of both feeds, each with the chamber the two answers imply.

    An event in one answer belongs to that chamber; an event in both is joint. A committee of
    conference is joint whichever answer lists it.
    """
    found: dict[int, EventRef] = {}
    for ref in house:
        found[ref.event_id] = replace(ref, chamber_id=LOWER)
    for ref in senate:
        chamber = None if ref.event_id in found else UPPER
        found[ref.event_id] = replace(ref, chamber_id=chamber)
    return [
        replace(ref, chamber_id=None if ref.colour == CONFERENCE else ref.chamber_id)
        for ref in sorted(found.values(), key=lambda r: (r.starts_at, r.event_id))
    ]


def _meeting(ref: EventRef, details: Details, now: datetime) -> Meeting:
    committee = details.committee or ref.committee
    return Meeting(
        source_key=f"{PREFIX}{ref.event_id}",
        session_identifier=year_key_session("nh", ref.starts_at.year, "HB"),
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=committee,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=details.location or ref.feed_location,
        status=ref.status,
        agenda_url=ref.agenda_url,
        title=_without_markers(ref.title) or committee,
        items=tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier)
            for b in details.bills
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw": dict(value.get("raw") or {}),
        "seen": dict(value.get("seen") or {}),
        "checked_at": value.get("checked_at"),
    }


def _read_feed(ctx: RunContext, state: dict[str, Any], name: str, base: str) -> bytes | None:
    url = urljoin(base, EVENTS)
    try:
        response = ctx.client.post(
            url,
            SOAP_BODY,
            "text/xml; charset=utf-8",
            headers={"SOAPAction": SOAP_ACTION},
        )
    except Exception as e:  # noqa: BLE001 - one feed failing is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": name, "error": f"{type(e).__name__}: {e}"})
        return None
    if response.status != 200:
        ctx.conn.rollback()
        ctx.errors.append({"ref": name, "error": f"{url}: HTTP {response.status}"})
        return None
    part = fast.part_of(name, response)
    sha = part.sha256.hex()
    if state["raw"].get(name) != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, name), (part,)))
        state["raw"][name] = sha
    return part.body


def _read_details(
    ctx: RunContext, state: dict[str, Any], ref: EventRef
) -> tuple[Details | None, int | None]:
    name = f"event/{ref.event_id}"
    try:
        part = fast.get_part(ctx.client, name, ref.agenda_url)
    except Exception as e:  # noqa: BLE001 - one bad details page is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.agenda_url, "error": f"{type(e).__name__}: {e}"})
        return None, None
    sha = part.sha256.hex()
    held = state["raw"].get(name) or {}
    raw_id = held.get("raw_id")
    if held.get("sha") != sha:
        ids = ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, name), (part,)))
        raw_id = ids[name]
        state["raw"][name] = {"sha": sha, "raw_id": raw_id}
    try:
        return parse_details(part.body), raw_id
    except (ShapeChanged, ValueError) as e:
        ctx.errors.append({"ref": ref.agenda_url, "error": f"{type(e).__name__}: {e}"})
        return None, raw_id


def _commit(
    ctx: RunContext, ref: EventRef, details: Details, raw_id: int | None, *, live: bool
) -> None:
    counts = commit_meeting(
        ctx.conn.cursor(),
        _meeting(ref, details, ctx.now),
        jurisdiction_id=NH,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _held(ctx: RunContext, state: dict[str, Any], found: set[int]) -> None:
    """A meeting that has dropped off the answer and is now past, kept as `held` from the
    detail page already stored. The live and backfill steps share the cursor's record."""
    for key, held in state["seen"].items():
        if int(key) in found or held.get("starts_at") is None:
            continue
        starts_at = datetime.fromisoformat(str(held["starts_at"]))
        if starts_at >= ctx.now or held.get("status") in ("cancelled", "held"):
            continue
        ref = EventRef(
            event_id=int(key),
            title=str(held.get("title") or ""),
            committee=str(held.get("committee") or ""),
            starts_at=starts_at,
            ends_at=None,
            colour=HEARING,
            feed_location=held.get("location"),
            agenda_url=str(held.get("agenda_url") or ""),
            chamber_id=held.get("chamber_id"),
            status="held",
        )
        bills: list[BillId] = []
        for code in held.get("bills") or []:
            parsed = bill_id(str(code).replace(" ", ""))
            if parsed is not None:
                bills.append(parsed)
        details = Details(
            committee=ref.committee, location=held.get("location"), bills=tuple(bills)
        )
        raw_id = (state["raw"].get(f"event/{key}") or {}).get("raw_id")
        try:
            _commit(ctx, ref, details, raw_id, live=False)
        except Exception as e:  # noqa: BLE001 - one bad meeting is a partial run
            ctx.conn.rollback()
            ctx.errors.append({"ref": ref.agenda_url, "error": f"{type(e).__name__}: {e}"})
            continue
        held["status"] = "held"


def _remember(state: dict[str, Any], ref: EventRef, details: Details) -> None:
    state["seen"][str(ref.event_id)] = {
        "title": ref.title,
        "committee": details.committee or ref.committee,
        "starts_at": ref.starts_at.isoformat(),
        "location": details.location or ref.feed_location,
        "agenda_url": ref.agenda_url,
        "chamber_id": ref.chamber_id,
        "status": ref.status,
        "bills": [b.identifier for b in details.bills],
    }


def run(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    house_body = _read_feed(ctx, state, "events/house", HOUSE)
    senate_body = _read_feed(ctx, state, "events/senate", SENATE)
    if house_body is None or senate_body is None:
        _save(ctx, state)
        return
    try:
        found = combine(
            parse_events(house_body, HOUSE, ctx.now),
            parse_events(senate_body, SENATE, ctx.now),
        )
    except ShapeChanged as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "events", "error": f"{type(e).__name__}: {e}"})
        _save(ctx, state)
        return

    present = {ref.event_id for ref in found}
    for ref in found:
        details, raw_id = _read_details(ctx, state, ref)
        if details is None:
            continue
        try:
            _commit(ctx, ref, details, raw_id, live=live and ref.starts_at >= ctx.now)
        except Exception as e:  # noqa: BLE001 - one bad meeting is a partial run
            ctx.conn.rollback()
            ctx.errors.append({"ref": ref.agenda_url, "error": f"{type(e).__name__}: {e}"})
            continue
        _remember(state, ref, details)

    if live:
        _held(ctx, state, present)
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present={f"{PREFIX}{event_id}" for event_id in present},
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=True,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()
    for key in list(state["seen"]):
        held = state["seen"][key]
        starts_at = held.get("starts_at")
        if starts_at is not None and datetime.fromisoformat(starts_at) < ctx.now - timedelta(
            days=2
        ):
            state["seen"].pop(key, None)
    for name in list(state["raw"]):
        if name.startswith("event/") and name.split("/", 1)[1] not in state["seen"]:
            state["raw"].pop(name, None)
    _save(ctx, state)


def _save(ctx: RunContext, state: dict[str, Any]) -> None:
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, NH, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, NH).value)

    def work(ctx: RunContext) -> None:
        run(ctx, state)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=NH,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, NH).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, NH, today),
        now=now,
        idle_every=idle_every(SOURCE),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    return run_cycle(conn, client, store, kind=kind, now=now, today=today)


def run_hearings_backfill(
    conn: Any, client: Any, store: Any, *, now: datetime | None = None
) -> Any:
    now = now or datetime.now(UTC)
    today = now.astimezone(ZONE).date()
    return run_cycle(conn, client, store, kind="backfill", now=now, today=today)
