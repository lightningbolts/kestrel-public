"""The Massachusetts bill action runner (K-121, decision 0237).

    python -m kestrel_ingest.adapters.ma_malegislature.bills_live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab, off until the owner says
so). The roll call runner (`live.py`, decision 0095) is separate and unchanged: it still owns
Massachusetts roll calls (`precedence.ROLL_CALL_SOURCE`). This runner owns the bills and their
actions (`fast.registry`), so Open States only fills what it lacks (decision 0014).

The API has no change list (decision 0362 checked its whole swagger spec: no change date, no
ETag, no recent-actions call), so a run reads bill histories in tiers (decisions 0151, 0362):

1. **Queued**: bills new on the daily Documents list or whose title or sponsors changed there,
   and bills that failed before (up to `RETRY_PER_RUN` of those, fewest tries first).
2. **Hot**, every run: the bills on the House and Senate calendars when that branch sits today
   (the court's Sessions list, or the calendar's own date), with a roll call from today or
   yesterday (the roll call runner's rows in core.votes), and on the agendas of hearings first
   seen this run. The agendas of today's hearings are read again every `AGENDA_EVERY`, not every
   run. Up to `HOT_PER_RUN`; a longer list rotates.
3. **Warm**, in rotation: open bills acted on in the last `WARM_DAYS` days, `WARM_PER_RUN` a run.
4. **Active**, in rotation: the other open bills past committee or acted on in the last
   `ACTIVE_DAYS` days, `ACTIVE_PER_RUN` a run.
5. **Backstop**, in rotation: every other bill of the court, `BACKSTOP_PER_RUN` a run. The
   backstop ignores the fingerprints below and compares with core, so whatever they miss is
   caught when the rotation comes round.

Reading a bill costs one request (its history). A history whose SHA-256 is the one this source
last committed or checked for the bill (the `prints` cursor) is the same bill: it costs nothing
more, no raw object and no statement (decision 0362, like Kansas in 0343). Any other history is
stored raw and compared by the rule 8 action keys with the actions this source stored. Only one
that differs, or a bill this source has not written yet, needs the document page, read back
from the raw store when this source stored it in the last `REUSE_DAYS` days, and is committed
through the shared committer.

* **Backfill.** With no cursor, or when a new General Court appears in core, the run reads the
  Documents list and every document's history, and writes them as a backfill run: no events
  (rule 5). Progress is saved every `BACKFILL_CHUNK` bills, so a stopped backfill resumes.
* **Taking over from Open States.** A bill Open States wrote first, which this source has not
  written yet, is written silently (as a backfill) the first time: Open States announced it
  already, and the takeover only re-keys its rows (decision 0014). A bill new to core alerts.
* Once a local day the run also reads the Documents list (new bills and changed sponsors), the
  court's sittings, and the agendas of upcoming hearings again. A changed title or sponsor list
  queues the bill, and a queued bill always reads its document page fresh.
* **Idle starts** (K-420, decision 0478). Between sessions (`fast.is_due` at the 5-minute idle
  pace, decision 0461) a start is the cheap check: the two floor calendars and the hearings list
  (3 requests), the agendas of hearings first seen and of today's hearings (every
  `AGENDA_EVERY`), and the roll call runner's votes in core (no request). A calendar, the
  hearings list or an agenda whose bytes have the SHA-256 kept in `State.pages` was stored
  before and is not stored again (rule 4). Only the hot bills and the new or changed bills the
  daily list queued are read; the warm, active and backstop rotations and the retries of failed
  bills wait for the first start of an Eastern day (`State.swept_on`), which also reads the
  daily list. In session every start is unchanged.

Every payload is stored with an `ingest.raw_objects` row before it is parsed (rule 3). A
history with a known fingerprint is the same bytes as one already stored, so it is not stored
again.
Requests go through PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second
per host (decision 0079).
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ma_malegislature import hearings as H
from kestrel_ingest.adapters.ma_malegislature.bills import (
    CALENDAR_URL,
    HEARINGS_URL,
    MA,
    ORIGIN,
    SOURCE,
    document_of,
    document_url,
    documents_url,
    entry_digest,
    hearing_snap,
    hearing_url,
    history_url,
    keyed,
    parse_calendar,
    parse_document,
    parse_documents,
    parse_hearing,
    parse_hearing_ids,
    parse_history,
    parse_sittings,
    sessions_url,
    snapshot,
    split_key,
)
from kestrel_ingest.adapters.ma_malegislature.live import _courts
from kestrel_ingest.adapters.ma_malegislature.parse import TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.agenda import HotBills, Rotation, Tier, budgeted
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.ma_malegislature.bills_live"
LIST_CURSOR = f"{SOURCE}:list"  # the daily list's digests, saved once a day, not every run
PRINTS_CURSOR = f"{SOURCE}:prints"  # each bill's last good history SHA-256, saved when it moves
PRINT_VERSION = 1  # raise when the history parser or the snapshot changes: every print is dropped
PRINT_CHARS = 16  # hex characters of the SHA-256 kept per bill
HOT_PER_RUN = 150
QUEUE_PER_RUN = 40
RETRY_PER_RUN = 10  # failed bills retried a run, fewest tries first; the rest wait
WARM_PER_RUN = 25
ACTIVE_PER_RUN = 10
BACKSTOP_PER_RUN = 15  # about 10,500 other bills: the whole court in about a day of 2 minute runs
BUDGET = 90.0  # seconds; the rotations start no bill after this, so that a run ends inside its
# 2 minute cron slot and flock does not skip the next one
NEW_HEARINGS_PER_RUN = 30
AGENDA_EVERY = timedelta(minutes=30)  # today's hearings and their agenda bills, read again
WARM_DAYS = 7
ACTIVE_DAYS = 45
VOTE_DAYS = 1  # roll calls from today and yesterday make a bill hot
REUSE_DAYS = 7  # a document page stored this recently is read back, not fetched
BACKFILL_CHUNK = 25
MAX_ATTEMPTS = 12


def key_of(bill_type: str, number: int) -> str:
    return f"{bill_type}{number}"


# --- the cursor --------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor.

    * `court`: the General Court read; a newer one in core starts a backfill.
    * `backfill`: {"keys": [...], "done": n} until the backfill finishes.
    * `silent`: bills a backfill could not read; they are written silently when they succeed.
    * `queue`: bills to read with their document page; `retry`: failures per bill.
    * The history fingerprints are not here but in their own cursor row (`PRINTS_CURSOR`),
      saved only when one moves, so that this one stays small.
    * `hearing_max`: the highest hearing id seen; `upcoming`: hearings from today on, by id,
      with their day, agenda, and the time they were last read (`read_at`).
    * `sittings`: the days each branch sits, from the court's Sessions list.
    * `at`: each rotation's offset. `list_on` and `checked_at`: the daily work's day, the last
      run's time.
    * `swept_on`: the local day of the last out-of-session start that read the rotations and
      the retries (once a day between sessions, K-420).
    * `pages`: the SHA-256 of the last stored calendars, hearings list and upcoming agendas, by
      raw key. Between sessions a payload with the same SHA-256 is not stored again (K-420).
    """

    court: int | None = None
    backfill: dict[str, Any] | None = None
    silent: list[str] = field(default_factory=list)
    queue: list[str] = field(default_factory=list)
    retry: dict[str, int] = field(default_factory=dict)
    hearing_max: int = 0
    upcoming: dict[str, dict[str, Any]] = field(default_factory=dict)
    sittings: dict[str, list[str]] = field(default_factory=dict)
    at: dict[str, int] = field(default_factory=dict)
    list_on: str | None = None
    checked_at: str | None = None
    swept_on: str | None = None
    pages: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            court=value.get("court"),
            backfill=value.get("backfill"),
            silent=list(value.get("silent") or []),
            queue=list(value.get("queue") or []),
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            hearing_max=int(value.get("hearing_max") or 0),
            upcoming={str(k): dict(v) for k, v in (value.get("upcoming") or {}).items()},
            sittings={str(k): list(v) for k, v in (value.get("sittings") or {}).items()},
            at={str(k): int(v) for k, v in (value.get("at") or {}).items()},
            list_on=value.get("list_on"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
            pages={str(k): str(v) for k, v in (value.get("pages") or {}).items()},
        )

    def value(self) -> dict[str, Any]:
        return {
            "court": self.court,
            "backfill": self.backfill,
            "silent": sorted(set(self.silent)),
            "queue": self.queue,
            "retry": self.retry,
            "hearing_max": self.hearing_max,
            "upcoming": self.upcoming,
            "sittings": self.sittings,
            "at": self.at,
            "list_on": self.list_on,
            "checked_at": self.checked_at,
            "swept_on": self.swept_on,
            "pages": self.pages,
        }


# --- the adapter, for run_refs -----------------------------------------------------------------


class BillsAdapter:
    """Fetch and parse one bill. A ref's mode says what to fetch:

    * 'list' (the backfill): the history; the fields come from the list entry in the ref.
    * 'force': the history and the document page.
    * 'check': the history. A history whose fingerprint is in `prints` ends in `prefetch`,
      before the committer, with nothing stored. Otherwise the document page too, but only when
      the history differs from the actions this source stored, or this source has not written
      the bill.
    * 'sweep': as 'check', but it ignores `prints` and always compares with core.
    """

    name = SOURCE
    jurisdictions = [MA]

    def __init__(self, conn: Any, client: Any, court: int, session_identifier: str) -> None:
        self.conn = conn
        self.client = client
        self.court = court
        self.session_identifier = session_identifier
        self.session_id = _session_id(conn, session_identifier)
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self.unchanged = 0
        self.store: RawStore | None = None  # for document pages read back (live runs only)
        self.prints: dict[str, str] = {}  # the fingerprints a 'check' may end on
        self.digests: dict[str, str] = {}  # this run's history fingerprints, by key
        self.same = 0  # histories that matched their print
        self.reused: dict[str, bytes] = {}  # document pages read back this run, by key
        self.pending: dict[str, Response | Exception] = {}  # histories read by `prefetch`

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, key: str, mode: str, entry: dict[str, Any] | None = None) -> RawRef:
        params: dict[str, Any] = {"key": key, "mode": mode}
        if entry is not None:
            params["entry"] = entry
        return RawRef(SOURCE, f"{self.court}/{key}", params)

    def prefetch(self, key: str, mode: str) -> bool:
        """Read the history before the committer sees the bill. False when it matched its print:
        the bytes this source last committed or checked, already stored (rule 3), on which the
        committer would write nothing (rule 4). Such a bill costs no raw object and no
        statement. A failed read is kept for `fetch` to raise inside the committer's loop."""
        try:
            resp = self.client.get(history_url(self.court, key))
        except Exception as e:
            self.pending[key] = e
            return True
        if mode == "check" and resp.status == 200:
            digest = _print(resp.body)
            if self.prints.get(key) == digest:
                self.digests[key] = digest
                self.same += 1
                return False
        self.pending[key] = resp
        return True

    def fetch(self, ref: RawRef) -> RawObject:
        key, mode = ref.params["key"], ref.params["mode"]
        got = self.pending.pop(key, None)
        if isinstance(got, Exception):
            raise got
        resp = got if got is not None else self.client.get(history_url(self.court, key))
        history = fast.part_of("history", resp)
        if resp.status == 404:  # a calendar names a document the API does not have
            return RawObject(ref, (history,))
        if resp.status != 200:
            raise fast.FetchFailed(f"{resp.url}: HTTP {resp.status}")
        if mode != "list":
            self.digests[key] = _print(history.body)
        parts: list[RawPart] = [history]
        if mode == "force":
            parts.append(fast.get_part(self.client, "legislation", document_url(self.court, key)))
        elif mode in ("check", "sweep"):
            if not self.differs(key, history.body):
                self.unchanged += 1
            elif (body := self.stored_document(key)) is not None:
                self.reused[key] = body  # stored when fetched; not stored again
            else:
                url = document_url(self.court, key)
                parts.append(fast.get_part(self.client, "legislation", url))
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        if raw.part("history").http_status == 404:
            self.skipped.append(raw.ref.key)
            return []
        actions = parse_history(raw.part("history").body)
        key = raw.ref.params["key"]
        if raw.ref.params["mode"] == "list":
            doc = document_of(raw.ref.params["entry"])
        elif any(p.name == "legislation" for p in raw.parts):
            doc = document_of(parse_document(raw.part("legislation").body))
        elif key in self.reused:
            doc = document_of(parse_document(self.reused[key]))
        else:
            return []  # the history is what this source already stored
        if doc is None:
            self.skipped.append(raw.ref.key)
            return []
        return [snapshot(self.court, self.session_identifier, doc, actions)]

    def stored_document(self, key: str) -> bytes | None:
        """The document page this source stored for the bill in the last `REUSE_DAYS`, read
        back from the raw store and checked against its SHA-256; None when there is none, so
        the page is fetched. The title and sponsors it carries are checked once a day by the
        Documents list, which queues a changed bill for a fresh read."""
        if self.store is None:
            return None
        cur = self.conn.cursor()
        cur.execute(
            "select sha256, object_key from ingest.raw_objects"
            " where url = %s and source = %s and http_status = 200 and fetched_at > %s"
            " order by fetched_at desc limit 1",
            # fetched_at is the wall clock's (fast.part_of), so the window is too
            (document_url(self.court, key), SOURCE, datetime.now(UTC) - timedelta(REUSE_DAYS)),
        )
        row = cur.fetchone()
        self.conn.commit()
        if row is None:
            return None
        try:
            body = self.store.get(str(row[1]))
        except Exception:  # missing from the store: fetch it again
            return None
        return body if hashlib.sha256(body).digest() == bytes(row[0]) else None

    def held(self, bill_type: str, number: int) -> tuple[Any, bool] | None:
        """(bill id, written by this source) of a stored bill, else None."""
        cur = self.conn.cursor()
        cur.execute(
            "select b.id, exists (select 1 from core.bill_source_ids k where k.bill_id = b.id"
            " and k.source = %s) from core.bills b"
            " where b.session_id = %s and b.bill_type = %s and b.base_number = %s",
            (SOURCE, self.session_id, bill_type, number),
        )
        row = cur.fetchone()
        self.conn.commit()
        return None if row is None else (row[0], bool(row[1]))

    def differs(self, key: str, history: bytes) -> bool:
        """The history holds an action this source has not stored, or lacks one it has, or this
        source has not written the bill."""
        parts = split_key(key)
        if parts is None:
            return False
        held = self.held(*parts)
        if held is None or not held[1]:
            return True
        cur = self.conn.cursor()
        cur.execute(
            "select a.action_hash, a.occurrence from core.bill_actions a"
            " join ingest.raw_objects r on r.id = a.raw_object_id"
            " where a.bill_id = %s and a.removed_at is null and r.source = %s",
            (held[0], SOURCE),
        )
        stored = {(bytes(h), int(o)) for h, o in cur.fetchall()}
        self.conn.commit()
        return set(keyed(parse_history(history))) != stored


def _session_id(conn: Any, identifier: str) -> Any:
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (MA, identifier),
    )
    row = cur.fetchone()
    conn.commit()
    if row is None:
        raise LookupError(f"no core.sessions row {MA} {identifier}")
    return row[0]


# --- one run -----------------------------------------------------------------------------------


@dataclass
class _Work:
    conn: Any
    state: State
    court: int
    adapter: BillsAdapter
    clock: Callable[[], float]
    started: float = 0.0
    idle: bool = False  # an out-of-session live start: unchanged check payloads are not stored
    last_ids: dict[str, int] = field(default_factory=dict)  # ids of the last payload stored

    def sink(self, ctx: RunContext, name: str, key: str, part: RawPart) -> RawPart:
        self.last_ids = ctx.sink(RawObject(RawRef(SOURCE, key), (part,)))
        ctx.counts["fetched"] += 1
        return part

    def get(self, ctx: RunContext, name: str, key: str, url: str) -> bytes:
        return self.sink(ctx, name, key, fast.get_part(ctx.client, name, url)).body

    def checked(self, ctx: RunContext, name: str, key: str, url: str) -> bytes:
        """A calendar, the hearings list or an agenda. Between sessions, bytes with the SHA-256
        last stored under the key are not stored again (rule 4: they were stored when first
        read, rule 3)."""
        part = fast.get_part(ctx.client, name, url)
        digest = hashlib.sha256(part.body).hexdigest()
        if self.idle and self.state.pages.get(key) == digest:
            ctx.counts["lists_unchanged"] += 1
            self.last_ids = {}
            return part.body
        self.sink(ctx, name, key, part)
        self.state.pages[key] = digest
        return part.body

    def save(self, now: datetime) -> None:
        self.state.checked_at = now.isoformat()
        save_cursor(self.conn, SOURCE, MA, Cursor(self.state.value()))
        self.conn.commit()

    def kind_of(self, run_kind: RunKind) -> Callable[[BillSnapshot], RunKind]:
        silent = set(self.state.silent)

        def pick(snap: BillSnapshot) -> RunKind:
            key = key_of(snap.bill_type, snap.base_number)
            if run_kind == "backfill" or key in silent:
                return "backfill"
            held = self.adapter.held(snap.bill_type, snap.base_number)
            return "backfill" if held is not None and not held[1] else run_kind

        return pick

    def commit(self, ctx: RunContext, refs: Iterator[RawRef] | list[RawRef]) -> set[str]:
        """Run the refs through the shared committer. Returns the keys that failed."""
        result = run_refs(
            self.conn,
            self.adapter,
            ctx.store,
            ctx.run_id,
            ctx.kind,
            refs,
            timezone=TZ,
            kind_of=self.kind_of(ctx.kind),
        )
        ctx.counts.update(result.counts)
        ctx.errors.extend(result.errors)
        return {e["ref"].split("/", 1)[1] for e in result.errors if "/" in e["ref"]}

    # --- backfill ------------------------------------------------------------------------------

    def backfill(self, ctx: RunContext) -> None:
        state = self.state
        listed = parse_documents(
            self.get(ctx, "list", f"list/{self.court}", documents_url(self.court))
        )
        if state.backfill is None:
            state.backfill = {"keys": sorted(listed), "done": 0}
            state.court = self.court
            state.silent, state.queue, state.retry, state.at = [], [], {}, {}
            save_cursor(self.conn, LIST_CURSOR, MA, Cursor(_digests(listed, ctx.today)))
            ids = parse_hearing_ids(self.get(ctx, "hearings", "hearings", HEARINGS_URL))
            state.hearing_max = max(ids, default=0)
            state.upcoming = {}
            self.sittings(ctx)
            state.list_on = ctx.today.isoformat()
            self.save(ctx.now)
        keys = [str(k) for k in state.backfill["keys"]]
        done = int(state.backfill["done"])
        while done < len(keys):
            chunk = keys[done : done + BACKFILL_CHUNK]
            refs = [
                self.adapter.ref(k, "list", listed[k])
                if k in listed
                else self.adapter.ref(k, "force")
                for k in chunk
            ]
            failed = self.commit(ctx, refs)
            state.silent.extend(sorted(failed))  # read later, still silently
            state.queue.extend(k for k in sorted(failed) if k not in state.queue)
            done += len(chunk)
            state.backfill["done"] = done
            self.save(ctx.now)
        state.backfill = None
        self.save(ctx.now)

    # --- live ----------------------------------------------------------------------------------

    def sittings(self, ctx: RunContext) -> None:
        body = self.get(ctx, "sessions", f"sessions/{self.court}", sessions_url(self.court))
        floor = (ctx.today - timedelta(days=1)).isoformat()
        self.state.sittings = {
            c: [d for d in v if d >= floor] for c, v in parse_sittings(body).items()
        }

    def daily(self, ctx: RunContext, hot: HotBills) -> None:
        """The Documents list (new bills, changed titles or sponsors), the sittings, and the
        agendas of upcoming hearings, once a local day."""
        state = self.state
        listed = parse_documents(
            self.get(ctx, "list", f"list/{self.court}", documents_url(self.court))
        )
        old = load_cursor(self.conn, LIST_CURSOR, MA).value.get("digests") or {}
        fresh = _digests(listed, ctx.today)
        if old:  # with no saved digests every bill would look new; the backstop covers them
            changed = [k for k, d in fresh["digests"].items() if old.get(k) != d]
            ctx.counts["list_changed"] += len(changed)
            state.queue.extend(k for k in changed if k not in state.queue)
        save_cursor(self.conn, LIST_CURSOR, MA, Cursor(fresh))
        self.sittings(ctx)
        today = ctx.today.isoformat()
        for event_id, h in sorted(state.upcoming.items()):
            if str(h.get("on")) > today:
                self.hearing(ctx, int(event_id), hot, new=False)
        state.list_on = today

    def hearing(self, ctx: RunContext, event_id: int, hot: HotBills, *, new: bool) -> None:
        body = self.checked(ctx, "hearing", f"hearing/{event_id}", hearing_url(event_id))
        raw_id = self.last_ids.get("hearing")
        h = parse_hearing(body, self.court)
        item = hearing_snap(h)
        if item is not None:
            cur = self.conn.cursor()
            for key in sorted(h.bills):
                bill = H.bill_id(cur, self.adapter.session_identifier, key)
                if bill is None:
                    continue
                ctx.counts["events"] += H.write(
                    cur, item, bill, self.adapter.session_id, raw_id, ctx.run_id, key, ctx.kind
                )
                ctx.counts["hearing_items"] += 1
            self.conn.commit()
        today = ctx.today.isoformat()
        on = h.on.isoformat() if h.on else None
        before = set(self.state.upcoming.get(str(event_id), {}).get("bills", []))
        if new or on == today:
            hot.add("agenda", h.bills)
        else:
            hot.add("agenda", h.bills - before)  # bills added to an upcoming agenda
        if on is not None and on >= today and not h.status.lower().startswith("cancel"):
            self.state.upcoming[str(event_id)] = {
                "on": on,
                "bills": sorted(h.bills),
                "read_at": ctx.now.isoformat(),
            }
        else:
            self.state.upcoming.pop(str(event_id), None)

    def hot(self, ctx: RunContext) -> HotBills:
        state = self.state
        hot = HotBills()
        today = ctx.today.isoformat()
        if state.list_on != today:
            self.daily(ctx, hot)
        for chamber, url in CALENDAR_URL.items():
            cal = parse_calendar(self.checked(ctx, "calendar", f"calendar/{chamber}", url))
            if today in state.sittings.get(chamber, []) or cal.on == ctx.today:
                hot.add(f"calendar_{chamber.lower()}", cal.bills)
        state.upcoming = {k: v for k, v in state.upcoming.items() if str(v.get("on")) >= today}
        ids = parse_hearing_ids(self.checked(ctx, "hearings", "hearings", HEARINGS_URL))
        new = sorted(i for i in ids if i > state.hearing_max)[:NEW_HEARINGS_PER_RUN]
        # Today's hearings, and so their agenda bills, every `AGENDA_EVERY`: a bill's history
        # names its hearing when the hearing is scheduled (read when first seen), and seldom
        # changes on the day itself. The floor calendars and roll calls stay hot every run.
        todays = sorted(
            int(k)
            for k, v in state.upcoming.items()
            if v.get("on") == today and _due(v.get("read_at"), ctx.now)
        )
        for event_id in sorted(set(new) | set(todays)):
            self.hearing(ctx, event_id, hot, new=event_id in new)
        if new:
            state.hearing_max = max(new)
        keep = {"hearings", *(f"calendar/{c}" for c in CALENDAR_URL)}
        keep |= {f"hearing/{k}" for k in state.upcoming}
        state.pages = {k: v for k, v in state.pages.items() if k in keep}
        hot.add("roll_call", self.voted(ctx.today - timedelta(days=VOTE_DAYS)))
        return hot

    def voted(self, since: date) -> list[str]:
        cur = self.conn.cursor()
        cur.execute(
            "select distinct b.bill_type, b.base_number from core.votes v"
            " join core.bills b on b.id = v.bill_id"
            " where b.session_id = %s and v.voted_on >= %s and v.removed_at is null",
            (self.adapter.session_id, since),
        )
        keys = [key_of(str(t), int(n)) for t, n in cur.fetchall()]
        self.conn.commit()
        return keys

    def bills(self, today: date) -> tuple[list[str], list[str], list[str]]:
        """(warm, other active, every other) bill of the court in core, each sorted. Warm is an
        open bill acted on in the last `WARM_DAYS` days; active is an open bill past committee
        or acted on in the last `ACTIVE_DAYS` days."""
        cur = self.conn.cursor()
        cur.execute(
            "select bill_type, base_number,"
            " case when stage in ('enacted', 'vetoed', 'dead') then 2"
            " when last_action_on >= %s then 0"
            " when stage not in ('introduced', 'in_committee') or last_action_on >= %s then 1"
            " else 2 end"
            " from core.bills where session_id = %s and removed_at is null"
            " and bill_type = any(%s) order by bill_type, base_number",
            (
                today - timedelta(days=WARM_DAYS),
                today - timedelta(days=ACTIVE_DAYS),
                self.adapter.session_id,
                list(ORIGIN),
            ),
        )
        out: tuple[list[str], list[str], list[str]] = ([], [], [])
        for t, n, tier in cur.fetchall():
            out[int(tier)].append(key_of(str(t), int(n)))
        self.conn.commit()
        return out

    def queued(self, ctx: RunContext, *, retries: bool = True) -> tuple[list[str], set[str]]:
        """(the queue to read this run, the failed bills that wait). The queue is up to
        `QUEUE_PER_RUN` new or changed bills, then up to `RETRY_PER_RUN` failed ones, fewest
        tries first (none with `retries` false: an idle check start). A failed bill that waits
        is read by no other tier this run either; a new one past the cap stays queued for the
        next run."""
        state = self.state
        full = list(dict.fromkeys(state.queue))
        fresh = [k for k in full if k not in state.retry]
        failed = sorted((k for k in full if k in state.retry), key=lambda k: (state.retry[k], k))
        cap = RETRY_PER_RUN if retries else 0
        if len(failed) > cap:
            ctx.counts["retries_waiting"] += len(failed) - cap
        return fresh[:QUEUE_PER_RUN] + failed[:cap], set(failed[cap:])

    def load_prints(self) -> dict[str, str]:
        value = load_cursor(self.conn, PRINTS_CURSOR, MA).value
        if value.get("v") != PRINT_VERSION or value.get("court") != self.court:
            return {}
        return {str(k): str(v) for k, v in (value.get("prints") or {}).items()}

    def save_prints(self, prints: dict[str, str]) -> None:
        value = {"v": PRINT_VERSION, "court": self.court, "prints": prints}
        save_cursor(self.conn, PRINTS_CURSOR, MA, Cursor(value))
        self.conn.commit()

    def live(self, ctx: RunContext) -> None:
        state = self.state
        adapter = self.adapter
        adapter.store = ctx.store
        adapter.prints = self.load_prints()
        self.idle = not ctx.session
        hot = self.hot(ctx)
        ctx.counts.update({f"hot_{r}": n for r, n in hot.reasons.items()})
        # Between sessions the rotations and the retries run on the day's first start only
        # (K-420); the other idle starts read just what the check made hot or the list queued.
        sweep = ctx.session or state.swept_on != ctx.today.isoformat()
        if not ctx.session and sweep:
            state.swept_on = ctx.today.isoformat()
            ctx.counts["swept"] += 1
        rotations = {"hot": Rotation(hot.keys, state.at.get("hot", 0))}
        if sweep:
            warm, active, rest = self.bills(ctx.today)
            rotations["warm"] = Rotation(warm, state.at.get("warm", 0))
            rotations["active"] = Rotation(active, state.at.get("active", 0))
            rotations["backstop"] = Rotation(rest, state.at.get("backstop", 0))
        queued, waiting = self.queued(ctx, retries=sweep)
        tiers = [
            Tier("queue", queued, QUEUE_PER_RUN + RETRY_PER_RUN, budgeted=False),
            Tier("hot", rotations["hot"], HOT_PER_RUN, budgeted=False),
        ]
        if sweep:
            tiers += [
                Tier("warm", rotations["warm"], WARM_PER_RUN),
                Tier("active", rotations["active"], ACTIVE_PER_RUN),
                Tier("backstop", rotations["backstop"], BACKSTOP_PER_RUN),
            ]
        mode = {"queue": "force", "backstop": "sweep"}
        read: list[tuple[str, str]] = []

        def refs() -> Iterator[RawRef]:
            for tier, key in budgeted(
                tiers,
                clock=self.clock,
                deadline=self.started + BUDGET,
                skip=waiting,
                counts=ctx.counts,
            ):
                read.append((tier, key))
                if adapter.prefetch(key, mode.get(tier, "check")):
                    yield adapter.ref(key, mode.get(tier, "check"))

        failed = self.commit(ctx, refs())
        ctx.counts["unchanged"] += adapter.unchanged + adapter.same
        if adapter.same:
            ctx.counts["history_same"] += adapter.same
        if adapter.reused:
            ctx.counts["documents_reused"] += len(adapter.reused)
        done_queue = {k for t, k in read if t == "queue"}
        state.queue = [k for k in dict.fromkeys(state.queue) if k not in done_queue]
        prints = dict(adapter.prints)
        for _, key in read:
            if key in failed:
                prints.pop(key, None)
                attempts = state.retry.get(key, 0) + 1
                if attempts >= MAX_ATTEMPTS:
                    state.retry.pop(key, None)
                    ctx.errors.append({"ref": key, "error": f"gave up after {attempts} runs"})
                    continue
                state.retry[key] = attempts
                if key not in state.queue:
                    state.queue.append(key)
            else:
                state.retry.pop(key, None)
                if key in state.silent:
                    state.silent.remove(key)
                if key in adapter.digests:  # committed or checked: the next same bytes end here
                    prints[key] = adapter.digests[key]
        for name, rotation in rotations.items():
            state.at[name] = rotation.next_offset
        if prints != adapter.prints:
            self.save_prints(prints)
        self.save(ctx.now)


def _print(history: bytes) -> str:
    return hashlib.sha256(history).hexdigest()[:PRINT_CHARS]


def _due(read_at: Any, now: datetime) -> bool:
    if not isinstance(read_at, str):
        return True
    try:
        return now - datetime.fromisoformat(read_at) >= AGENDA_EVERY
    except (TypeError, ValueError):
        return True


def _digests(listed: dict[str, dict[str, Any]], today: date) -> dict[str, Any]:
    return {"on": today.isoformat(), "digests": {k: entry_digest(e) for k, e in listed.items()}}


def ensure_joint(conn: Any) -> None:
    """The ma-joint chamber that Joint history lines name. The Open States loader creates it
    with the state; this covers a database where it has not run (decision 0237)."""
    conn.cursor().execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
        " values ('ma-joint', %s, 'joint', 'Joint Session', 'Legislator') on conflict do nothing",
        (MA,),
    )
    conn.commit()


def run_bills(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunResult | None:
    """One cron start. None when not due (out of session and checked within the idle pace), or when
    core holds no Massachusetts General Court yet (the Open States load creates it)."""
    now = now or datetime.now().astimezone()
    today = fast.local_today(now, TZ)
    courts = _courts(conn)
    if not courts:
        return None
    court = max(courts)
    state = State.load(load_cursor(conn, SOURCE, MA).value)
    if state.court is not None and state.court != court and state.backfill is None:
        state = State(checked_at=state.checked_at)  # a new General Court: read it all first
    session = fast.in_session(conn, MA, today)
    if not fast.is_due(
        has_cursor=state.court is not None,
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ma-malegislature-bills"),
    ):
        return None
    kind: RunKind = "backfill" if state.court is None or state.backfill is not None else "live"
    ensure_joint(conn)
    adapter = BillsAdapter(conn, None, court, courts[court])
    work = _Work(conn, state, court, adapter, clock, clock())

    def run(ctx: RunContext) -> None:
        adapter.client = ctx.client
        if kind == "backfill":
            work.backfill(ctx)
        else:
            work.live(ctx)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=SOURCE,
        jurisdiction_id=MA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=run,
    )


# K-900 (decision 0803): poll the House calendar. The page carries a per-request
# __RequestVerificationToken, so the probe hashes it with only that value removed; the run's own
# two-minute sweep still reads the calendars, agendas and a rotation of every active bill.
_TOKEN = re.compile(rb'(<input\b[^>]*\bname="__RequestVerificationToken"[^>]*\bvalue=")[^"]*"')


def calendar_digest(body: bytes) -> str:
    return hashlib.sha256(_TOKEN.sub(rb'\1"', body)).hexdigest()


class CalendarProbe:
    """True when the House calendar changed since the last probe, ignoring the token."""

    def __init__(self) -> None:
        self.probe = fast.SourceProbe()

    def __call__(self, client: Any) -> bool:
        return self.probe.check(client, CALENDAR_URL["House"], digest=calendar_digest)


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        probe=CalendarProbe(),
        jurisdiction_id=MA,
        timezone=TZ,
        # Full cycles every two minutes start to start, as the */2 cron line ran them (K-900).
        sweep_from_start=True,
        run=lambda conn, client, store: run_bills(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
