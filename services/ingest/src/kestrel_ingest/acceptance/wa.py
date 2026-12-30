"""K-23 live Washington acceptance check (spec section 13, decision 0140).

    python -m kestrel_ingest.acceptance.wa --report reports/k23/2027-01-11.md [--date 2027-01-11]
        [--sample 50] [--seed N] [--raw-dir DIR]

For one Pacific day (default: yesterday) the command runs three checks and writes a Markdown
report to --report. Exit codes: 0 every check passed on a full sample; 1 a check failed, or
the day had no checkable event (nothing was shown); 3 every check passed but the day had fewer
checkable events than --sample (the shortfall must come from another day, decision 0140); 2 a
usage or setup error.

1. **Events match the Legislature.** A seeded random sample of the day's Washington events from
   live runs (default 50, so 7 days make the spec's 350). Each sampled bill's official record is
   read again from Washington Legislative Web Services through the adapter's own fetch and
   parse code and the shared PoliteClient (robots.txt, 1 request per second per host, the rule
   13 User-Agent). The event's fact must be in that record: bill, action, chamber, and date,
   and the stage, roll call counts, version, sponsor, or hearing where the event type has one.
   Actions and roll calls are also compared with the raw XML by a reader of its own
   (`read_raw`), so the adapter's parser does not grade itself. An event whose fact a later
   event undid (a removed action, a moved hearing) counts only when the run's own archived
   payload had the fact.
2. **No duplicate alerts.** No user gets one fact twice on one channel, and no two events on
   the day say the same thing about one bill (bill key: session and base number).
3. **No alert without a real change.** Every delivery sent on the day is for an event from a
   live run whose source payloads differ from the previous fetch of the same URLs in a
   succeeded run, and whose commit changed the bill's content hash (AGENTS.md rule 4). When the
   bill changed again later, the commit must be shown by a row it wrote; failing that the alert
   is reported as unproven, which fails the check.

The command reads the database only. Its connection is set to read-only transactions, so a bug
in it cannot write core, ingest, app, or ml. Its one write is the shared request pacing:
KESTREL_SHARED_PACING=1 is required, so the PoliteClient reserves its WSLWS slots in
ingest.host_pacing on its own connection and the check never competes with the live runner for
the 1 request per second (decision 0079). The official payloads it reads are saved under
--raw-dir (default: next to the report), not in R2, so a mismatch can be examined again without
a new fetch.

Settings: KESTREL_ACCEPTANCE_DATABASE_URL (else KESTREL_INGEST_DATABASE_URL, the dispatcher's
role, which can read core, ingest, and app.deliveries), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (rule 13), KESTREL_SHARED_PACING=1; the command refuses to start without
them. The archived payloads are read from R2 when R2_ACCOUNT_ID is set (read credentials), else
from KESTREL_RAW_DIR, as the live runner stores them.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wa_wslws.adapter import Fetcher, WashingtonAdapter
from kestrel_ingest.adapters.wa_wslws.parse import SOURCE, TZ, parse_bill
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.normalize import action_hash, clean, normalize
from kestrel_ingest.pipeline.stage import bill_state
from kestrel_ingest.snapshot import BillSnapshot

ZONE = ZoneInfo(TZ)
DEFAULT_SAMPLE = 50  # per day; 7 days make the spec's 350 (section 13)

# Event types whose fact is in the WSLWS bill record. fiscal_note.added comes from OFM and
# amendment.changed from no WSLWS call the adapter reads, so they are not sampled (decision 0140).
CHECKABLE = frozenset(
    {
        "bill.introduced",
        "action.added",
        "action.removed",
        "stage.changed",
        "version.added",
        "sponsor.changed",
        "vote.recorded",
        "hearing.scheduled",
        "hearing.changed",
        "bill.enacted",
        "bill.vetoed",
        "bill.removed",
    }
)
# Types whose event does not come from a change of the bill's own content hash: a hearing
# change is announced to every bill on the agenda, and a fiscal note or amendment is stored
# beside the bill. Their alerts need a changed payload in the run, not a moved changed_at.
NOT_IN_BILL_HASH = frozenset({"hearing.changed", "fiscal_note.added", "amendment.changed"})


@dataclass(frozen=True)
class StoredEvent:
    event_id: int
    bill_id: str
    type: str
    dedupe_key: str
    occurred_on: date | None
    detected_at: datetime
    payload: dict[str, Any]
    run_id: int
    run_kind: str
    identifier: str
    base_number: int
    session_identifier: str
    session_id: str
    changed_at: datetime

    @property
    def biennium(self) -> str:
        """'2025-2026' -> '2025-26', the WSLWS biennium."""
        start = int(self.session_identifier[:4])
        return f"{start}-{(start + 1) % 100:02d}"


@dataclass(frozen=True)
class Delivery:
    id: int
    user_id: str
    channel: str
    rule_id: str
    sent_at: datetime
    event: StoredEvent


@dataclass(frozen=True)
class Finding:
    bill: str
    event_id: int | None
    detail: str
    delivery_id: int | None = None


@dataclass
class Report:
    day: date
    seed: int
    sample_size: int
    events_on_day: int = 0
    population: int = 0  # checkable events from live runs
    not_sampled_types: dict[str, int] = field(default_factory=dict)
    sampled: list[int] = field(default_factory=list)
    matched: int = 0
    superseded: list[Finding] = field(default_factory=list)
    mismatches: list[Finding] = field(default_factory=list)
    unchecked: list[Finding] = field(default_factory=list)
    bills_fetched: int = 0
    deliveries_on_day: int = 0
    duplicate_events: list[Finding] = field(default_factory=list)
    duplicate_deliveries: list[Finding] = field(default_factory=list)
    no_change_alerts: list[Finding] = field(default_factory=list)
    unproven_alerts: list[Finding] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """No checkable event on the day: the day shows nothing, so it cannot pass."""
        return self.population == 0

    @property
    def short(self) -> int:
        """How many events the day's sample is under its target."""
        return max(0, self.sample_size - len(self.sampled))

    @property
    def match_passed(self) -> bool:
        return not self.empty and not self.mismatches and not self.unchecked

    @property
    def duplicates_passed(self) -> bool:
        return not self.duplicate_events and not self.duplicate_deliveries

    @property
    def no_change_passed(self) -> bool:
        return not self.no_change_alerts and not self.unproven_alerts

    @property
    def passed(self) -> bool:
        return self.match_passed and self.duplicates_passed and self.no_change_passed


EXIT_PASS, EXIT_FAIL, EXIT_USAGE, EXIT_SHORT = 0, 1, 2, 3


def exit_code(report: Report) -> int:
    """0 pass on a full sample, 1 fail or an empty day, 3 pass on a short sample."""
    if not report.passed:
        return EXIT_FAIL
    return EXIT_SHORT if report.short else EXIT_PASS


# --- database reads -------------------------------------------------------------------------


def read_only(conn: Any) -> None:
    """Every later transaction on `conn` is read-only, so the server refuses any write."""
    autocommit = conn.autocommit
    conn.autocommit = True
    conn.cursor().execute("set session characteristics as transaction read only")
    conn.autocommit = autocommit


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """The Pacific day as a half-open range of instants (rule 7: the jurisdiction's own day)."""
    start = datetime.combine(day, time(0), ZONE)
    end = datetime.combine(day + timedelta(days=1), time(0), ZONE)
    return start, end


_EVENT_COLUMNS = (
    "e.event_id, e.bill_id::text, e.type, k.dedupe_key, e.occurred_on, e.detected_at,"
    " e.payload, e.run_id, r.kind, b.identifier, b.base_number, s.identifier,"
    " b.session_id::text, b.changed_at"
)
_EVENT_JOINS = (
    " from core.bill_events e"
    " join core.event_keys k on k.id = e.event_id"
    " join core.bills b on b.id = e.bill_id"
    " join core.sessions s on s.id = b.session_id"
    " join ingest.runs r on r.id = e.run_id"
)


def _event(row: Sequence[Any]) -> StoredEvent:
    payload = row[6] if isinstance(row[6], dict) else json.loads(row[6])
    return StoredEvent(
        event_id=int(row[0]),
        bill_id=row[1],
        type=row[2],
        dedupe_key=row[3],
        occurred_on=row[4],
        detected_at=row[5],
        payload=payload,
        run_id=int(row[7]),
        run_kind=row[8],
        identifier=row[9],
        base_number=int(row[10]),
        session_identifier=row[11],
        session_id=row[12],
        changed_at=row[13],
    )


def _rows(conn: Any, sql: str, params: Sequence[Any] = ()) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql, tuple(params))
    return list(cur.fetchall())


def events_on(conn: Any, day: date) -> list[StoredEvent]:
    """Every Washington event detected on the Pacific day, in event order."""
    start, end = day_bounds(day)
    rows = _rows(
        conn,
        f"select {_EVENT_COLUMNS}{_EVENT_JOINS}"
        " where b.jurisdiction_id = %s and e.detected_at >= %s and e.detected_at < %s"
        " order by e.event_id, e.detected_at",
        (WA, start, end),
    )
    return [_event(r) for r in rows]


def events_of_bill_keys(conn: Any, day: date) -> list[StoredEvent]:
    """Every event, of any day, on a bill whose key (session, base number) has an event on the
    day. Two stored bills for one key would be a bill identity bug (rule 6); their events count
    as one bill's."""
    start, end = day_bounds(day)
    rows = _rows(
        conn,
        f"select {_EVENT_COLUMNS}{_EVENT_JOINS}"
        " where (b.session_id, b.base_number) in ("
        "   select b2.session_id, b2.base_number from core.bill_events e2"
        "   join core.bills b2 on b2.id = e2.bill_id"
        "   where b2.jurisdiction_id = %s and e2.detected_at >= %s and e2.detected_at < %s)"
        " order by e.event_id, e.detected_at",
        (WA, start, end),
    )
    return [_event(r) for r in rows]


_DELIVERY_COLUMNS = "d.id, d.user_id::text, d.channel, d.rule_id::text, d.sent_at, "


def deliveries_on(conn: Any, day: date) -> tuple[list[Delivery], list[Delivery]]:
    """(Alerts sent on the day for Washington bills, every alert sent on any day to the same
    user and channel for a bill with the same key.) An alert is a delivery with status 'sent',
    dated by `sent_at`: a digest queued the evening before and sent after midnight belongs to
    the day it went out, and a suppressed, failed, or still pending delivery reached nobody.
    Delegates through `kestrel_ingest.hooks` so open-core runs without the `app` schema."""
    from kestrel_ingest import hooks

    start, end = day_bounds(day)
    today, related = hooks.wa_deliveries_on(
        conn, WA, start, end, _DELIVERY_COLUMNS, _EVENT_COLUMNS, _EVENT_JOINS
    )

    def delivery(r: Sequence[Any]) -> Delivery:
        return Delivery(int(r[0]), r[1], r[2], r[3], r[4], _event(r[5:]))

    return [delivery(r) for r in today], [delivery(r) for r in related]


def _bill_url_pattern(number: int) -> str:
    """A POSIX regex for the WSLWS URLs of one bill's payloads: billNumber=N and namedLike=N
    (legislation, roll calls, hearings, history, documents, reports) and billId=<type> N
    (sponsors)."""
    return rf"[?&](billNumber|namedLike)={number}(&|$)|[?&]billId=[^&]*(\+|%20){number}(&|$)"


# The previous fetch of the same URL by a run that succeeded. A failed or partial run may have
# stopped before it committed what it fetched, so its payload is no baseline: comparing with it
# could hide a change, or invent one (decision 0140).
_PREVIOUS = (
    "(select p.sha256 from ingest.raw_objects p join ingest.runs pr on pr.id = p.run_id"
    " where p.url = r.url and pr.status = 'succeeded' and p.fetched_at < r.fetched_at"
    " order by p.fetched_at desc limit 1)"
)
# The all-bills feed is read on every run with a moving date range, so it differs on every run
# whether or not a bill changed. It never shows a change.
FEED_METHOD = "GetLegislativeStatusChangesByDateRange"


def bill_payloads_changed(conn: Any, run_id: int, biennium: str, number: int) -> bool | None:
    """Whether any payload of the bill fetched in the run differs from the previous fetch of
    the same URL in a succeeded run (a first fetch counts as a change: a new bill). None when
    the run fetched none."""
    rows = _rows(
        conn,
        f"select r.sha256, {_PREVIOUS} from ingest.raw_objects r"
        " where r.run_id = %s and r.source = %s and r.url like %s and r.url ~ %s",
        (run_id, SOURCE, f"%biennium={biennium}%", _bill_url_pattern(number)),
    )
    if not rows:
        return None
    return any(prev is None or bytes(prev) != bytes(sha) for sha, prev in rows)


def run_payloads_changed(conn: Any, run_id: int) -> bool | None:
    """Whether any payload the run fetched differs from its previous fetch in a succeeded run,
    for an event not tied to one bill's payloads (a hearing found by the meeting scan). The
    all-bills feed and URLs fetched for the first time are left out: they differ on every run,
    so they show nothing. None when no payload is left to compare."""
    rows = _rows(
        conn,
        f"select r.sha256, {_PREVIOUS} from ingest.raw_objects r"
        " where r.run_id = %s and position(%s in r.url) = 0",
        (run_id, FEED_METHOD),
    )
    compared = [(sha, prev) for sha, prev in rows if prev is not None]
    if not compared:
        return None
    return any(bytes(prev) != bytes(sha) for sha, prev in compared)


class RawReader(Protocol):
    def get(self, key: str) -> bytes: ...


# WSLWS method -> the adapter's part name, for the payloads a run fetched for one bill.
_PART_OF = (
    ("/GetLegislation?", "legislation"),
    ("/GetSponsors?", "sponsors"),
    ("/GetRollCalls?", "rollcalls"),
    ("/GetHearings?", "hearings"),
    ("/GetDocumentsByClass?", "documents"),
    ("/GetLegislativeStatusChangesByBillNumber?", "history"),
)


def archived_parts(
    conn: Any, store: RawReader | None, run_id: int, biennium: str, number: int
) -> dict[str, bytes] | None:
    """The bill's payloads as the run fetched them, from the raw store (rule 3), by part name.
    None when there is no store, the run fetched none, or a payload cannot be read."""
    if store is None:
        return None
    rows = _rows(
        conn,
        "select r.url, r.object_key from ingest.raw_objects r"
        " where r.run_id = %s and r.source = %s and r.url like %s and r.url ~ %s"
        " order by r.fetched_at, r.id",
        (run_id, SOURCE, f"%biennium={biennium}%", _bill_url_pattern(number)),
    )
    keys: dict[str, str] = {}
    for url, key in rows:
        name = next((n for method, n in _PART_OF if method in url), None)
        if name is not None:
            keys[name] = key
    if not keys:
        return None
    try:
        return {name: store.get(key) for name, key in keys.items()}
    except Exception:
        return None


# --- sampling -------------------------------------------------------------------------------


def default_seed(day: date) -> int:
    """The day as YYYYMMDD, so a day's sample can be drawn again from the date alone."""
    return int(day.strftime("%Y%m%d"))


def draw_sample(event_ids: Iterable[int], size: int, seed: int) -> list[int]:
    """Up to `size` event ids, the same ones for the same ids and seed, in id order."""
    population = sorted(set(event_ids))
    picked = random.Random(seed).sample(population, min(size, len(population)))
    return sorted(picked)


# --- matching against the official record ---------------------------------------------------


@dataclass(frozen=True)
class Problem:
    """What differs between an event and the official record. `explainable` is true when a
    later event can account for it (the fact is gone from the record, or a hearing moved), so
    a later removal or hearing change may supersede it. A present fact with a wrong date,
    chamber, or wording is never explainable."""

    detail: str
    explainable: bool = False


def _action_key(dedupe_key: str) -> tuple[bytes, int]:
    hex_hash, _, occurrence = dedupe_key.partition(":")
    return bytes.fromhex(hex_hash), int(occurrence or 1)


def _norm(text: str | None) -> str:
    return clean(text or "").lower()


def _counts(counts: dict[str, Any]) -> dict[str, int]:
    return {str(k): int(v) for k, v in (counts or {}).items()}


def _hearing_key(ev: StoredEvent) -> str:
    """The hearing's source key: 'wa-wslws:agenda:123'. A hearing.changed key adds ':<hash>'."""
    return ev.dedupe_key.rsplit(":", 1)[0] if ev.type == "hearing.changed" else ev.dedupe_key


def _match_action(ev: StoredEvent, official: BillSnapshot) -> Problem | None:
    want, occurrence = _action_key(ev.dedupe_key)
    desc = ev.payload.get("description")
    chamber = ev.payload.get("chamber_id")
    same = [
        a for a in official.actions if action_hash(a.acted_on, a.chamber_id, a.description) == want
    ]
    if len(same) >= occurrence:
        a = same[occurrence - 1]
        if ev.occurred_on != a.acted_on:
            return Problem(
                f"date: stored {ev.occurred_on}, official {a.acted_on} ({a.description!r})"
            )
        if chamber != a.chamber_id:
            return Problem(
                f"chamber: stored {chamber}, official {a.chamber_id} ({a.description!r})"
            )
        if _norm(desc) != _norm(a.description):
            return Problem(f"action: stored {desc!r}, official {a.description!r}")
        return None
    # Not in the record: name the closest official line, so the report shows what differs.
    near = [a for a in official.actions if _norm(a.description) == _norm(desc)]
    if near:
        found = ", ".join(f"{a.acted_on} {a.chamber_id}" for a in near)
        return Problem(
            f"action {desc!r} stored on {ev.occurred_on} in {chamber}; official has it on {found}",
            explainable=True,
        )
    return Problem(
        f"action {desc!r} on {ev.occurred_on} in {chamber} is not in the official history",
        explainable=True,
    )


def _match_stage(ev: StoredEvent, official: BillSnapshot) -> str | None:
    state = bill_state(official)
    if ev.type == "stage.changed":
        shown = f"{ev.payload.get('from')}>{ev.payload.get('to')}"
        if shown != ev.dedupe_key:
            return f"stage: the alert says {shown}, the event key says {ev.dedupe_key}"
        wanted = [t for t in state.transitions if f"{t.from_stage}>{t.to_stage}" == ev.dedupe_key]
        label = f"stage {ev.dedupe_key}"
    else:
        to = ev.type.removeprefix("bill.")
        wanted = [t for t in state.transitions if t.to_stage == to]
        label = f"stage {to}"
    if not wanted:
        return f"{label} is not reached by the official history (official stage {state.stage})"
    dates = [official.actions[t.action_index].acted_on for t in wanted]
    if ev.occurred_on not in dates:
        return f"{label}: stored {ev.occurred_on}, official {', '.join(map(str, dates))}"
    return None


def _match_vote(ev: StoredEvent, official: BillSnapshot) -> str | None:
    vote = next((v for v in official.votes if v.source_key == ev.dedupe_key), None)
    if vote is None:
        return f"roll call {ev.dedupe_key} is not in the official roll calls"
    if ev.occurred_on != vote.voted_on:
        return f"roll call date: stored {ev.occurred_on}, official {vote.voted_on}"
    if ev.payload.get("chamber_id") != vote.chamber_id:
        return (
            f"roll call chamber: stored {ev.payload.get('chamber_id')}, official {vote.chamber_id}"
        )
    if _norm(ev.payload.get("motion")) != _norm(vote.motion):
        return f"roll call motion: stored {ev.payload.get('motion')!r}, official {vote.motion!r}"
    stored = _counts(ev.payload.get("counts") or {})
    if stored != _counts(vote.reported_counts):
        return f"roll call counts: stored {stored}, official {_counts(vote.reported_counts)}"
    return None


def _match_hearing(ev: StoredEvent, official: BillSnapshot) -> Problem | None:
    """The agenda, its Pacific date, and what the alert shows: start time, room, and status.
    Every difference is explainable, because a hearing can move or be cancelled after the day;
    a later hearing.changed event for the agenda then supersedes it."""
    key = _hearing_key(ev)
    hearing = next((h for h in official.hearings if h.source_key == key), None)
    if hearing is None:
        return Problem(f"hearing {key} is not in the official hearings", explainable=True)
    held_on = legislative_date(hearing.starts_at, TZ)
    if ev.occurred_on != held_on:
        return Problem(
            f"hearing {key} date: stored {ev.occurred_on}, official {held_on}", explainable=True
        )
    p = ev.payload
    if "status" in p and p["status"] != hearing.status:
        return Problem(
            f"hearing {key} status: stored {p['status']}, official {hearing.status}",
            explainable=True,
        )
    if "starts_at" in p and datetime.fromisoformat(p["starts_at"]) != hearing.starts_at:
        return Problem(
            f"hearing {key} time: stored {p['starts_at']}, official"
            f" {hearing.starts_at.isoformat()}",
            explainable=True,
        )
    if "location" in p and _norm(p["location"]) != _norm(hearing.location):
        return Problem(
            f"hearing {key} room: stored {p['location']!r}, official {hearing.location!r}",
            explainable=True,
        )
    return None


def match_event(ev: StoredEvent, official: BillSnapshot | None) -> Problem | None:
    """None when the event's fact is in the official record, else what differs. `official` is
    None when WSLWS no longer lists the bill."""
    if ev.type in {"action.added", "hearing.scheduled", "hearing.changed"} and official:
        if official.identifier != ev.identifier:
            return Problem(f"bill: stored {ev.identifier}, official {official.identifier}")
        if ev.type == "action.added":
            return _match_action(ev, official)
        return _match_hearing(ev, official)
    detail = _match_detail(ev, official)
    return None if detail is None else Problem(detail)


def _match_detail(ev: StoredEvent, official: BillSnapshot | None) -> str | None:
    if ev.type == "bill.removed":
        return None if official is None else "bill removed, but the Legislature still lists it"
    if official is None:
        return "the Legislature does not list the bill"
    if official.identifier != ev.identifier:
        return f"bill: stored {ev.identifier}, official {official.identifier}"
    if ev.type == "bill.introduced":
        if ev.occurred_on != official.introduced_on:
            return f"introduced: stored {ev.occurred_on}, official {official.introduced_on}"
        return None
    if ev.type == "action.removed":
        want, occurrence = _action_key(ev.dedupe_key)
        same = [
            a
            for a in official.actions
            if action_hash(a.acted_on, a.chamber_id, a.description) == want
        ]
        return (
            f"removed action is still in the official history: {same[0].description!r}"
            if (len(same) >= occurrence)
            else None
        )
    if ev.type in {"stage.changed", "bill.enacted", "bill.vetoed"}:
        return _match_stage(ev, official)
    if ev.type == "version.added":
        version = next((v for v in official.versions if v.url == ev.dedupe_key), None)
        if version is None:
            return f"version {ev.dedupe_key} is not in the official documents"
        if ev.occurred_on != version.version_date:
            return f"version date: stored {ev.occurred_on}, official {version.version_date}"
        return None
    if ev.type == "sponsor.changed":
        name = _norm(ev.payload.get("name"))
        listed = any(_norm(s.name_raw) == name for s in official.sponsors)
        if ev.payload.get("change") == "add" and not listed:
            return f"added sponsor {ev.payload.get('name')!r} is not an official sponsor"
        if ev.payload.get("change") == "remove" and listed:
            return f"removed sponsor {ev.payload.get('name')!r} is still an official sponsor"
        return None
    if ev.type == "vote.recorded":
        return _match_vote(ev, official)
    return f"event type {ev.type} is not checked against WSLWS"


def superseded_by(ev: StoredEvent, later: Sequence[StoredEvent]) -> StoredEvent | None:
    """A later event on the same bill that undid this one's fact, so the record read today may
    differ from the day's: a removed action, or a hearing changed again."""
    for other in later:
        if other.bill_id != ev.bill_id or other.event_id == ev.event_id:
            continue
        if other.detected_at <= ev.detected_at:
            continue
        if ev.type == "action.added" and other.type == "action.removed":
            if other.dedupe_key == ev.dedupe_key:
                return other
        if ev.type in {"hearing.scheduled", "hearing.changed"} and other.type == "hearing.changed":
            if _hearing_key(other) == _hearing_key(ev):
                return other
    return None


# --- an independent reader of the raw WSLWS XML ---------------------------------------------
#
# The adapter's parser made the events, so a check through that parser alone would grade
# itself. This reader shares no code with it: it reads the history lines and roll calls
# straight from the XML, and the events are compared with what it reads as well. A history line
# carries no chamber (only BillId, HistoryLine, and ActionDate), so an action's chamber can
# only be checked through the adapter's inference; a roll call's chamber is its Agency.

_WS = "{http://WSLWebServices.leg.wa.gov/}"
_AGENCY = {"House": "wa-lower", "Senate": "wa-upper"}
_TALLY_TAGS = (
    ("YeaVotes", "aye"),
    ("NayVotes", "nay"),
    ("AbsentVotes", "absent"),
    ("ExcusedVotes", "excused"),
)
# Cast positions as the schema allows them (core.vote_casts): stored counts use these keys and
# no others, so a yea, yes, or Y never reaches an alert (rule 9).
CANONICAL_POSITIONS = frozenset(
    {"aye", "nay", "present", "not_voting", "excused", "absent", "paired_aye", "paired_nay"}
)


@dataclass(frozen=True)
class RawLine:
    bill_id: str
    acted_on: date
    text: str


@dataclass(frozen=True)
class RawRollCall:
    agency: str
    sequence: str
    voted_on: date
    motion: str
    counts: dict[str, int]


@dataclass(frozen=True)
class RawRecord:
    history: tuple[RawLine, ...]
    roll_calls: tuple[RawRollCall, ...]

    def lines(self, acted_on: date | None, text: str | None) -> int:
        """How many times one version's history prints the line on the day. The history is
        repeated once per version label (HB 1710, SHB 1710), so the copies are not summed."""
        per_bill: dict[str, int] = defaultdict(int)
        for line in self.history:
            if line.acted_on == acted_on and _norm(line.text) == _norm(text):
                per_bill[line.bill_id] += 1
        return max(per_bill.values(), default=0)


def _child(el: ET.Element, *path: str) -> str:
    found = el.find("/".join(f"{_WS}{p}" for p in path))
    return " ".join((found.text or "").split()) if found is not None else ""


def pacific_date(text: str) -> date:
    """A WSLWS date ('2026-02-12T00:00:00', Pacific local time with no offset) as the Pacific
    calendar date. A value with an offset is converted to Pacific first (rule 7)."""
    moment = datetime.fromisoformat(text.strip())
    return (moment.astimezone(ZONE) if moment.tzinfo else moment).date()


def read_raw(parts: Mapping[str, bytes]) -> RawRecord:
    """History lines and roll calls from the raw `history` and `rollcalls` payloads."""
    history: list[RawLine] = []
    if parts.get("history"):
        for el in ET.fromstring(parts["history"]).iter(f"{_WS}LegislativeStatus"):
            when = _child(el, "ActionDate")
            if when:
                history.append(
                    RawLine(_child(el, "BillId"), pacific_date(when), _child(el, "HistoryLine"))
                )
    rolls: list[RawRollCall] = []
    if parts.get("rollcalls"):
        for el in ET.fromstring(parts["rollcalls"]).iter(f"{_WS}RollCall"):
            counts = {label: int(_child(el, tag, "Count") or 0) for tag, label in _TALLY_TAGS}
            rolls.append(
                RawRollCall(
                    _child(el, "Agency"),
                    _child(el, "SequenceNumber"),
                    pacific_date(_child(el, "VoteDate")),
                    _child(el, "Motion"),
                    counts,
                )
            )
    return RawRecord(tuple(history), tuple(rolls))


def raw_problem(ev: StoredEvent, raw: RawRecord) -> Problem | None:
    """What differs between an action or roll call event and the raw XML, read without the
    adapter. Other event types return None: their facts are checked through the adapter."""
    p = ev.payload
    if ev.type == "action.added":
        desc = p.get("description")
        same_text = [line for line in raw.history if _norm(line.text) == _norm(desc)]
        if not same_text:
            return Problem(f"raw history has no line {desc!r}", explainable=True)
        _, occurrence = _action_key(ev.dedupe_key)
        found = raw.lines(ev.occurred_on, desc)
        if found == 0:
            dates = ", ".join(sorted({str(line.acted_on) for line in same_text}))
            return Problem(f"raw history dates {desc!r} {dates}; stored {ev.occurred_on}")
        if found < occurrence:
            return Problem(
                f"raw history prints {desc!r} {found} time(s) on {ev.occurred_on};"
                f" the event is occurrence {occurrence}",
                explainable=True,
            )
        return None
    if ev.type == "vote.recorded":
        stored = _counts(p.get("counts") or {})
        odd = sorted(set(stored) - CANONICAL_POSITIONS)
        if odd:
            return Problem(f"roll call counts use keys {odd}, not aye and nay (rule 9)")
        fields = ev.dedupe_key.split(":")
        if len(fields) != 5 or fields[0] != SOURCE:
            return Problem(f"roll call {ev.dedupe_key} is not a WSLWS roll call key")
        _, _, agency, sequence, voted = fields
        roll = next(
            (
                r
                for r in raw.roll_calls
                if r.agency == agency and r.sequence == sequence and str(r.voted_on) == voted
            ),
            None,
        )
        if roll is None:
            return Problem(f"raw roll calls have no {agency} roll call {sequence} on {voted}")
        if ev.occurred_on != roll.voted_on:
            return Problem(f"raw roll call date {roll.voted_on}; stored {ev.occurred_on}")
        if p.get("chamber_id") != _AGENCY.get(roll.agency):
            return Problem(
                f"raw roll call Agency {roll.agency}; stored chamber {p.get('chamber_id')}"
            )
        if _norm(p.get("motion")) != _norm(roll.motion):
            return Problem(f"raw roll call motion {roll.motion!r}; stored {p.get('motion')!r}")
        if stored != roll.counts:
            return Problem(f"raw roll call counts {roll.counts}; stored {stored}")
    return None


def check_event(ev: StoredEvent, official: BillSnapshot | None, raw: RawRecord) -> Problem | None:
    """The adapter's reading first, then the independent one. A difference either finds is a
    problem; it is explainable only when every difference found is."""
    first = match_event(ev, official)
    second = raw_problem(ev, raw) if official is not None else None
    if first is None:
        return second
    if second is None or second.explainable == first.explainable:
        return first
    return first if not first.explainable else second


# --- fetching the official record -----------------------------------------------------------


def official_record(
    client: Fetcher, biennium: str, number: int, raw_dir: Path | None
) -> tuple[BillSnapshot | None, dict[str, bytes]]:
    """(The bill as WSLWS publishes it now, through the adapter's own fetch and parse, or None
    when the Legislature does not list it; the raw payloads by part name.) Network and HTTP
    errors raise."""
    adapter = WashingtonAdapter(client, biennium)
    raw = adapter.fetch(adapter.ref(number))
    if raw_dir is not None:
        folder = raw_dir / f"{biennium}-{number}"
        folder.mkdir(parents=True, exist_ok=True)
        lines = []
        for part in raw.parts:
            (folder / f"{part.name}.xml").write_bytes(part.body)
            lines.append(
                f"{part.name}\t{part.fetched_at.isoformat()}\t{part.sha256.hex()}\t{part.url}"
            )
        (folder / "parts.tsv").write_text("\n".join(lines) + "\n")
    snaps = adapter.parse(raw)
    return (normalize(snaps[0]) if snaps else None), {p.name: p.body for p in raw.parts}


def snapshot_of(parts: Mapping[str, bytes], biennium: str) -> BillSnapshot:
    """The bill as archived payloads show it, through the adapter's parse. Raises when the
    payloads are incomplete or not a bill."""
    return normalize(parse_bill(parts, biennium))


# --- duplicates -----------------------------------------------------------------------------

_AYE = ("aye", "ayes", "yea", "yeas", "yes", "y")
_NAY = ("nay", "nays", "no", "n")


def _tally(counts: dict[str, Any], labels: Sequence[str]) -> int | None:
    lowered = {str(k).lower(): v for k, v in (counts or {}).items()}
    for label in labels:
        if label in lowered:
            return int(lowered[label])
    return None


def fact_identity(ev: StoredEvent) -> tuple[Any, ...]:
    """What makes two events the same news about one bill (decision 0140). The bill is its key
    (session and base number), so two stored rows for one bill still collide.

    * action.added: the action hash without the occurrence; `_same_news` then decides which
      occurrences repeat one another.
    * vote.recorded: date, chamber, ayes, nays, and the motion as printed (normalized), from any
      source. A roll call without both tallies keeps its own key, so tallies that cannot be read
      never merge every roll call of a day and chamber.
    * sponsor.changed: the sponsor's name and the change.
    * version.added: the version label and date, so one version under a second URL repeats.
    * bill.introduced, enacted, vetoed, removed: the bill alone."""
    bill = (ev.session_id, ev.base_number, ev.type)
    p = ev.payload
    if ev.type in {"bill.introduced", "bill.enacted", "bill.vetoed", "bill.removed"}:
        return bill
    if ev.type == "action.added":
        return (*bill, ev.dedupe_key.partition(":")[0])
    if ev.type == "vote.recorded":
        counts = p.get("counts") or {}
        ayes, nays = _tally(counts, _AYE), _tally(counts, _NAY)
        if ayes is None or nays is None:
            return (*bill, "key", ev.dedupe_key)
        return (*bill, ev.occurred_on, p.get("chamber_id"), ayes, nays, _norm(p.get("motion")))
    if ev.type == "sponsor.changed":
        return (*bill, _norm(p.get("name")), p.get("change"))
    if ev.type == "version.added":
        return (*bill, _norm(p.get("version_label")), ev.occurred_on)
    return (*bill, ev.dedupe_key)


# How many times the run's own archived history prints an action line on its day; None when
# the archive cannot be read.
LinesThen = Callable[[StoredEvent], int | None]


def _no_archive(ev: StoredEvent) -> int | None:
    return None


def _same_news(a: StoredEvent, b: StoredEvent, lines_then: LinesThen) -> bool:
    """Whether two events of one identity group repeat each other. Every pair does, except two
    occurrences of one action: occurrence n repeats occurrence n-1 when n-1 was announced by an
    earlier run, unless the history the later run read prints the line n times (a second
    identical action on one day, which the source can carry)."""
    if a.type != "action.added":
        return True
    occ_a, occ_b = _action_key(a.dedupe_key)[1], _action_key(b.dedupe_key)[1]
    if occ_a == occ_b:
        return True
    earlier, later = (a, b) if occ_a < occ_b else (b, a)
    n = max(occ_a, occ_b)
    if n - min(occ_a, occ_b) != 1:
        return False
    if earlier.run_id == later.run_id or earlier.detected_at >= later.detected_at:
        return False
    printed = lines_then(later)
    return printed is None or printed < n


def _groups(
    items: Iterable[tuple[tuple[Any, ...], StoredEvent, Any]], lines_then: LinesThen
) -> list[list[Any]]:
    """Sets of two or more distinct events that repeat one another: same identity, joined
    pairwise by `_same_news`, and each connected set reported once."""
    by_key: dict[tuple[Any, ...], list[tuple[StoredEvent, Any]]] = defaultdict(list)
    for key, ev, item in items:
        by_key[key].append((ev, item))
    out = []
    for members in by_key.values():
        if len({ev.event_id for ev, _ in members}) < 2:
            continue
        parent = list(range(len(members)))

        def root(i: int, parent: list[int] = parent) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i][0], members[j][0]
                if a.event_id == b.event_id or _same_news(a, b, lines_then):
                    parent[root(j)] = root(i)
        sets: dict[int, list[tuple[StoredEvent, Any]]] = defaultdict(list)
        for i, m in enumerate(members):
            sets[root(i)].append(m)
        for part in sets.values():
            if len({ev.event_id for ev, _ in part}) >= 2:
                out.append([item for _, item in part])
    return out


def duplicate_events(
    day_events: Sequence[StoredEvent],
    related: Sequence[StoredEvent],
    lines_then: LinesThen = _no_archive,
) -> list[Finding]:
    found: list[Finding] = []
    on_day = {ev.event_id for ev in day_events}
    copies: dict[int, int] = defaultdict(int)
    for ev in day_events:
        copies[ev.event_id] += 1
    for event_id, n in sorted(copies.items()):
        if n > 1:
            ev = next(e for e in day_events if e.event_id == event_id)
            found.append(Finding(ev.identifier, event_id, f"event stored {n} times"))
    seen: dict[int, StoredEvent] = {ev.event_id: ev for ev in related}
    for group in _groups(((fact_identity(ev), ev, ev) for ev in seen.values()), lines_then):
        if not any(ev.event_id in on_day for ev in group):
            continue
        ids = ", ".join(str(ev.event_id) for ev in group)
        first = group[0]
        found.append(
            Finding(
                first.identifier,
                first.event_id,
                f"{len(group)} events say the same {first.type} ({_describe(first)}): {ids}",
            )
        )
    return found


def duplicate_deliveries(
    day: Sequence[Delivery], related: Sequence[Delivery], lines_then: LinesThen = _no_archive
) -> list[Finding]:
    found: list[Finding] = []
    on_day = {d.id for d in day}
    every = {d.id: d for d in [*related, *day]}
    literal: dict[tuple[str, str, int], list[Delivery]] = defaultdict(list)
    for d in every.values():
        literal[(d.user_id, d.channel, d.event.event_id)].append(d)
    for (user, channel, event_id), group in literal.items():
        if len(group) > 1 and any(d.id in on_day for d in group):
            found.append(
                Finding(
                    group[0].event.identifier,
                    event_id,
                    f"event delivered {len(group)} times to user {user} by {channel}",
                    group[0].id,
                )
            )
    keyed = (((d.user_id, d.channel, *fact_identity(d.event)), d.event, d) for d in every.values())
    for group in _groups(keyed, lines_then):
        if not any(d.id in on_day for d in group):
            continue
        first = group[0]
        ids = ", ".join(f"{d.id} (event {d.event.event_id})" for d in group)
        found.append(
            Finding(
                first.event.identifier,
                first.event.event_id,
                f"user {first.user_id} got the same {first.event.type} by {first.channel}"
                f" {len(group)} times ({_describe(first.event)}): deliveries {ids}",
                first.id,
            )
        )
    return found


def _describe(ev: StoredEvent) -> str:
    p = ev.payload
    if ev.type == "action.added":
        return f"{ev.occurred_on} {p.get('chamber_id')} {p.get('description')!r}"
    if ev.type == "vote.recorded":
        return f"{ev.occurred_on} {p.get('chamber_id')} {p.get('motion')!r} {p.get('counts')}"
    return f"{ev.occurred_on} {ev.dedupe_key}"


# --- alerts without a real change -----------------------------------------------------------


def written_by_run(conn: Any, ev: StoredEvent) -> bool:
    """Whether the event's run wrote a row that holds the event's fact: a bill_actions,
    bill_versions, or votes row whose last_run_id is the run. The commit sets last_run_id when
    it inserts or changes the row, so such a row shows the run changed the bill's content.
    An action, roll call, or version event needs its own row; any other event any row of the
    bill."""
    run, bill = ev.run_id, ev.bill_id
    sql: str
    params: tuple[Any, ...]
    if ev.type == "action.added":
        h, occurrence = _action_key(ev.dedupe_key)
        sql = (
            "select 1 from core.bill_actions where bill_id = %s and action_hash = %s"
            " and occurrence = %s and last_run_id = %s"
        )
        params = (bill, h, occurrence, run)
    elif ev.type == "vote.recorded":
        sql = "select 1 from core.votes where source_key = %s and last_run_id = %s"
        params = (ev.dedupe_key, run)
    elif ev.type == "version.added":
        sql = (
            "select 1 from core.bill_versions where bill_id = %s and url = %s and last_run_id = %s"
        )
        params = (bill, ev.dedupe_key, run)
    else:
        sql = (
            "select 1 from core.bill_actions where bill_id = %s and last_run_id = %s"
            " union all select 1 from core.bill_versions where bill_id = %s and last_run_id = %s"
            " union all select 1 from core.votes where bill_id = %s and last_run_id = %s"
        )
        params = (bill, run, bill, run, bill, run)
    return bool(_rows(conn, f"select exists ({sql})", params)[0][0])


def no_change_alerts(
    conn: Any, deliveries: Sequence[Delivery]
) -> tuple[list[Finding], list[Finding]]:
    """(Deliveries whose event does not come from a real change, deliveries whose change cannot
    be shown), decision 0140. A delivery is flagged when

    1. the event's run is not a live run (a backfill or replay must never alert, rule 5);
    2. for an event of the bill's own content, the bill's changed_at is older than the event,
       so the commit that wrote the event did not change the content hash (rule 4);
    3. every payload of the bill that the run fetched equals the previous fetch of the same URL
       in a succeeded run (or, for an event not tied to the bill's payloads, every payload of
       the run with a previous fetch does, leaving out the all-bills feed), so the Legislature
       published nothing new and the event came from our side.

    It passes rule 2 outright only when changed_at equals detected_at: the content hash moved in
    the event's own commit. When the bill changed again later, changed_at proves nothing about
    the event's commit, so a row the run wrote must show it (`written_by_run`); without one the
    delivery is unproven, which fails the check too."""
    found: list[Finding] = []
    unproven: list[Finding] = []
    bill_cache: dict[tuple[int, str, int], bool | None] = {}
    run_cache: dict[int, bool | None] = {}
    for d in deliveries:
        ev = d.event

        def flag(
            detail: str, into: list[Finding] = found, ev: StoredEvent = ev, d: Delivery = d
        ) -> None:
            into.append(Finding(ev.identifier, ev.event_id, f"{ev.type}: {detail}", d.id))

        if ev.run_kind != "live":
            flag(f"alert from a {ev.run_kind} run {ev.run_id}")
            continue
        in_hash = ev.type not in NOT_IN_BILL_HASH
        if in_hash and ev.changed_at < ev.detected_at:
            flag(
                f"bill content hash last changed {ev.changed_at.isoformat()},"
                f" before the event ({ev.detected_at.isoformat()})"
            )
            continue
        key = (ev.run_id, ev.biennium, ev.base_number)
        if key not in bill_cache:
            bill_cache[key] = bill_payloads_changed(conn, *key)
        changed = bill_cache[key]
        if changed is None:
            if ev.run_id not in run_cache:
                run_cache[ev.run_id] = run_payloads_changed(conn, ev.run_id)
            changed = run_cache[ev.run_id]
            if changed is None:
                flag(
                    f"run {ev.run_id} stored no payload with a previous fetch to compare,"
                    " so no change can be shown"
                )
                continue
            if not changed:
                flag(f"no payload of run {ev.run_id} differs from its previous fetch")
                continue
        elif not changed:
            flag(
                f"every payload of the bill in run {ev.run_id} equals its previous fetch:"
                " the Legislature published no change"
            )
            continue
        if in_hash and ev.changed_at != ev.detected_at and not written_by_run(conn, ev):
            flag(
                f"unproven: the bill changed again at {ev.changed_at.isoformat()}, and run"
                f" {ev.run_id} wrote no action, version, or roll call row of the fact",
                unproven,
            )
    return found, unproven


# --- the check ------------------------------------------------------------------------------


def run_check(
    conn: Any,
    client: Fetcher,
    day: date,
    *,
    sample_size: int = DEFAULT_SAMPLE,
    seed: int | None = None,
    raw_dir: Path | None = None,
    raw_store: RawReader | None = None,
) -> Report:
    """All three checks for one Pacific day. Reads the database only; `conn` should already be
    read-only (read_only). `raw_store` holds the payloads the runs archived (rule 3); without
    it a superseded event cannot be shown to have been true, so it stays unchecked."""
    report = Report(
        day=day, seed=default_seed(day) if seed is None else seed, sample_size=sample_size
    )
    day_events = events_on(conn, day)
    report.events_on_day = len({ev.event_id for ev in day_events})
    population: dict[int, StoredEvent] = {}
    skipped: dict[str, int] = defaultdict(int)
    for ev in day_events:
        if ev.run_kind == "live" and ev.type in CHECKABLE:
            population[ev.event_id] = ev
        else:
            skipped[ev.type if ev.run_kind == "live" else f"{ev.type} ({ev.run_kind} run)"] += 1
    report.population = len(population)
    report.not_sampled_types = dict(sorted(skipped.items()))
    report.sampled = draw_sample(population, sample_size, report.seed)
    related = events_of_bill_keys(conn, day)

    archive: dict[tuple[int, str, int], dict[str, bytes] | None] = {}

    def archived(ev: StoredEvent) -> dict[str, bytes] | None:
        key = (ev.run_id, ev.biennium, ev.base_number)
        if key not in archive:
            archive[key] = archived_parts(conn, raw_store, *key)
        return archive[key]

    def lines_then(ev: StoredEvent) -> int | None:
        parts = archived(ev)
        if parts is None or not parts.get("history"):
            return None
        return read_raw(parts).lines(ev.occurred_on, ev.payload.get("description"))

    by_bill: dict[tuple[str, int], list[StoredEvent]] = defaultdict(list)
    for event_id in report.sampled:
        ev = population[event_id]
        by_bill[(ev.biennium, ev.base_number)].append(ev)
    for (biennium, number), events in sorted(by_bill.items()):
        try:
            official, parts = official_record(client, biennium, number, raw_dir)
        except Exception as e:  # a failed read leaves the events unchecked, never matched
            for ev in events:
                report.unchecked.append(Finding(ev.identifier, ev.event_id, f"fetch failed: {e}"))
            continue
        report.bills_fetched += 1
        raw = read_raw(parts)
        for ev in events:
            problem = check_event(ev, official, raw)
            if problem is None:
                report.matched += 1
                continue
            later = superseded_by(ev, related) if problem.explainable else None
            if later is None:
                report.mismatches.append(
                    Finding(ev.identifier, ev.event_id, f"{ev.type}: {problem.detail}")
                )
                continue
            # The record changed after the day. The event counts only if the source published
            # its fact then: the payloads its own run archived must show it.
            note = f"{ev.type}: {problem.detail}; superseded by {later.type} event {later.event_id}"
            then = archived(ev)
            snap: BillSnapshot | None = None
            if then:
                try:
                    snap = snapshot_of(then, ev.biennium)
                except Exception as e:
                    note += f" (archived payloads do not parse: {e})"
            if then is None or snap is None:
                report.unchecked.append(
                    Finding(
                        ev.identifier,
                        ev.event_id,
                        f"{note}, but run {ev.run_id}'s archived payloads cannot be read",
                    )
                )
                continue
            before = check_event(ev, snap, read_raw(then))
            if before is not None:
                report.mismatches.append(
                    Finding(
                        ev.identifier,
                        ev.event_id,
                        f"{note}, and run {ev.run_id}'s own payloads did not have it either:"
                        f" {before.detail}",
                    )
                )
                continue
            report.matched += 1
            report.superseded.append(
                Finding(ev.identifier, ev.event_id, f"{note}; run {ev.run_id}'s payloads had it")
            )

    report.duplicate_events = duplicate_events(day_events, related, lines_then)
    day_deliveries, related_deliveries = deliveries_on(conn, day)
    report.deliveries_on_day = len(day_deliveries)
    report.duplicate_deliveries = duplicate_deliveries(
        day_deliveries, related_deliveries, lines_then
    )
    report.no_change_alerts, report.unproven_alerts = no_change_alerts(conn, day_deliveries)
    conn.rollback()
    return report


# --- the report -----------------------------------------------------------------------------


def _verdict(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def _findings(title: str, items: Sequence[Finding]) -> list[str]:
    if not items:
        return []
    lines = [
        "",
        f"### {title}",
        "",
        "| Bill | Event | Delivery | Detail |",
        "| --- | --- | --- | --- |",
    ]
    for f in items:
        detail = f.detail.replace("|", "\\|")
        lines.append(f"| {f.bill} | {f.event_id or ''} | {f.delivery_id or ''} | {detail} |")
    return lines


WEEK_TARGET, WEEK_DAYS = 350, 7  # spec section 13: 350 events over the 7 days


def shortfall(r: Report) -> str:
    return (
        f"Short sample: {len(r.sampled)} of the day's target {r.sample_size} events, {r.short}"
        f" short. The week needs {WEEK_TARGET} over {WEEK_DAYS} days"
        f" ({WEEK_TARGET // WEEK_DAYS} a day): add {r.short} to a later day's --sample"
        f" (exit {EXIT_SHORT}, decision 0140)."
    )


def render(report: Report, command: str = "") -> str:
    r = report
    lines = [
        f"# K-23 Washington acceptance: {r.day.isoformat()}",
        "",
        f"Overall: **{_verdict(r.passed)}**",
        "",
        f"- Day: {r.day.isoformat()} (Pacific)",
        f"- Seed: {r.seed}",
        f"- Sample target: {r.sample_size}",
        f"- Washington events detected on the day: {r.events_on_day}",
        f"- Checkable events from live runs (the sampling population): {r.population}",
    ]
    if r.not_sampled_types:
        kinds = ", ".join(f"{k} {v}" for k, v in r.not_sampled_types.items())
        lines.append(f"- Not sampled: {kinds}")
    if command:
        lines.append(f"- Run again with: `{command}`")
    lines += [
        "",
        "| Check | Result | Counts |",
        "| --- | --- | --- |",
        f"| Sampled events match the Legislature | {_verdict(r.match_passed)} |"
        f" {r.matched} of {len(r.sampled)} matched ({len(r.superseded)} superseded),"
        f" {len(r.mismatches)} mismatched, {len(r.unchecked)} unchecked;"
        f" {r.bills_fetched} bills read |",
        f"| No duplicate alerts | {_verdict(r.duplicates_passed)} |"
        f" {len(r.duplicate_events)} duplicate events, {len(r.duplicate_deliveries)} duplicate"
        f" deliveries among {r.deliveries_on_day} deliveries |",
        f"| No alert without a real change | {_verdict(r.no_change_passed)} |"
        f" {len(r.no_change_alerts)} without a change, {len(r.unproven_alerts)} unproven, of"
        f" {r.deliveries_on_day} deliveries |",
    ]
    if r.empty:
        lines += [
            "",
            "Empty day: no checkable Washington event from a live run, so the day shows nothing"
            " and does not pass. Check that the live runner ran (decision 0140).",
        ]
    if r.short:
        lines += ["", shortfall(r)]
    lines += _findings("Mismatches", r.mismatches)
    lines += _findings("Unchecked", r.unchecked)
    lines += _findings("Duplicate events", r.duplicate_events)
    lines += _findings("Duplicate deliveries", r.duplicate_deliveries)
    lines += _findings("Alerts without a real change", r.no_change_alerts)
    lines += _findings("Alerts whose change is unproven", r.unproven_alerts)
    lines += _findings("Superseded (counted as matched)", r.superseded)
    lines += ["", "## Sampled event ids", "", ", ".join(map(str, r.sampled)) or "none", ""]
    return "\n".join(lines)


# --- command line ---------------------------------------------------------------------------


def _database_url() -> str:
    for name in ("KESTREL_ACCEPTANCE_DATABASE_URL", "KESTREL_INGEST_DATABASE_URL"):
        url = os.environ.get(name, "").strip()
        if url:
            return url
    raise RuntimeError("set KESTREL_ACCEPTANCE_DATABASE_URL or KESTREL_INGEST_DATABASE_URL")


def parse_args(argv: Sequence[str], today: date | None = None) -> argparse.Namespace:
    yesterday = (today or datetime.now(ZONE).date()) - timedelta(days=1)
    p = argparse.ArgumentParser(
        prog="python -m kestrel_ingest.acceptance.wa", description="K-23 Washington acceptance"
    )
    p.add_argument("--report", required=True, type=Path, help="Markdown report to write")
    p.add_argument("--date", type=date.fromisoformat, default=yesterday, help="Pacific day")
    p.add_argument("--sample", type=int, default=DEFAULT_SAMPLE, help="events to sample")
    p.add_argument("--seed", type=int, default=None, help="default: the day as YYYYMMDD")
    p.add_argument("--raw-dir", type=Path, default=None, help="where official payloads go")
    args = p.parse_args(list(argv))
    if args.sample < 0:
        p.error("--sample must be 0 or more")
    return args


def _require_shared_pacing() -> None:
    """The check fetches from the same host as the live runner, on the same server and maybe on
    the archbox. Only the pacing shared in ingest.host_pacing keeps them all to 1 request per
    second together (rule 12, decision 0079), so the check does not start without it."""
    if os.environ.get("KESTREL_SHARED_PACING") != "1":
        raise RuntimeError(
            "set KESTREL_SHARED_PACING=1 (infra/worker/run.sh does) so WSLWS requests share"
            " the live runner's pacing"
        )


def _raw_store() -> RawReader:
    """Where the runs archived their payloads, as the live runner chooses it."""
    from kestrel_ingest.pipeline.raw_store import LocalRawStore, R2RawStore

    if os.environ.get("R2_ACCOUNT_ID"):
        return R2RawStore.from_env()
    return LocalRawStore(Path(os.environ.get("KESTREL_RAW_DIR", "data/raw")))


def main(argv: Sequence[str]) -> int:
    from kestrel_ingest.db import connect
    from kestrel_ingest.http import PoliteClient, live_user_agent

    try:
        args = parse_args(argv)
    except SystemExit as e:
        return EXIT_USAGE if e.code else EXIT_PASS
    try:
        agent = live_user_agent()  # rule 13
        _require_shared_pacing()
        url = _database_url()
        store = _raw_store()
    except (RuntimeError, KeyError) as e:
        print(f"k23: {e}", file=sys.stderr)
        return EXIT_USAGE
    seed = default_seed(args.date) if args.seed is None else args.seed
    raw_dir = args.raw_dir or args.report.with_suffix(".raw")
    # read_only sets a session characteristic, so keep the session pooler (decision 0340).
    conn = connect(url, session=True)
    try:
        read_only(conn)
        report = run_check(
            conn,
            PoliteClient(agent),
            args.date,
            sample_size=args.sample,
            seed=seed,
            raw_dir=raw_dir,
            raw_store=store,
        )
    finally:
        conn.close()
    command = (
        f"python -m kestrel_ingest.acceptance.wa --date {args.date.isoformat()}"
        f" --sample {args.sample} --seed {seed} --report {args.report}"
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render(report, command))
    print(
        f"k23 {args.date.isoformat()} seed {seed}: {_verdict(report.passed)}"
        f" (matched {report.matched}/{len(report.sampled)}, {len(report.mismatches)} mismatched,"
        f" {len(report.unchecked)} unchecked, {len(report.duplicate_events)} duplicate events,"
        f" {len(report.duplicate_deliveries)} duplicate deliveries,"
        f" {len(report.no_change_alerts)} alerts without a change,"
        f" {len(report.unproven_alerts)} unproven) -> {args.report}"
    )
    if report.empty:
        print("k23: empty day: no checkable event, so the day does not pass", file=sys.stderr)
    if report.short:
        print(f"k23: {shortfall(report)}")
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
