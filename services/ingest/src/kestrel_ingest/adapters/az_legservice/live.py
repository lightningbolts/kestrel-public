"""The Arizona fast adapter's live runner (K-488, decision 0540).

    python -m kestrel_ingest.adapters.az_legservice.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab). Without both credentials
(`ARIZONA_API_USER`, `ARIZONA_API_PASSWORD`, decision 0045) it prints that it skipped Arizona and
writes nothing.

* **The session.** The regular session that covers today ('58th-1st-regular' from December 1,
  2026, when bills for January are being prefiled), mapped to the service's SessionID through
  `Sessions` (read each listing), else through the IDs Open States already knows. A session the
  service does not list yet is counted (`session_unknown`) and the run writes nothing.
* **Backfill.** With no cursor, the run lists every bill (`BillsBySessionID`) and writes each as
  a backfill: no events and no deliveries (rule 5). Progress is saved every few bills, so a
  stopped backfill resumes.
* **Live run**, at every start:
  1. `BillsUpdated` since yesterday, the Legislature's own list of changed bills. A listed bill
     is read again when its listed update stamp moved, or, if the listing gives no stamp, when
     it was last read more than `REREAD` ago. A bill the session listing has not seen yet is
     read at once.
  2. The session listing again every 30 minutes, for bills `BillsUpdated` might not show.
  3. Then a slow rotation: the bills read longest ago, so every bill is read at least once a day
     whatever `BillsUpdated` says.
  A `BillsUpdated` call that fails costs only step 1 (`updated_unavailable`); the rotation goes
  on.

One bill is three calls (`BillInfo`, which also lists the versions, `StandingByBillNum` and
`FloorActionsByBill`). Every response is stored raw before it is parsed (rule 3). A bill whose
three responses are byte for byte those of its last committed read is not stored or committed
again (rule 4; K-290, decision 0368). A refused login fails the run.

Settings: ARIZONA_API_USER and ARIZONA_API_PASSWORD (else the key file),
KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (rule 13).
"""

from __future__ import annotations

import hashlib
import math
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.adapters.az_legservice.parse import (
    AZ,
    BILL_FIELDS,
    SOURCE,
    TZ,
    ShapeChanged,
    bill_numbers,
    canonical,
    parse_bill,
    regular_session,
    rows,
    session_name,
    sessions,
    split_name,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import Response, live_user_agent
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

RUN_EVERY = timedelta(minutes=5)  # the cron cadence
ROTATION = timedelta(hours=24)  # every bill is read at least this often
LISTING_EVERY = timedelta(minutes=30)
REREAD = timedelta(minutes=30)  # a listed bill with no update stamp, at most this often
BACKFILL_CHUNK = 25
UPDATED_BILLS = 200  # bills read from BillsUpdated per start, at most

# The service's SessionIDs Open States already reads (its Arizona session metadata, at the
# pinned scraper commit; read for the numbers only, rule 22). `Sessions` wins when it answers.
KNOWN_SESSION_IDS = {
    "56th-1st-regular": 127,
    "56th-2nd-regular": 128,
    "57th-1st-regular": 129,
    "57th-2nd-regular": 130,
}
_STAMP_FIELDS = ("lastupdated", "updateddate", "lastupdatedate", "modifieddate", "updated")


class Caller(Protocol):
    def call(self, op: str, params: Mapping[str, Any] | None = None) -> Response: ...


def ensure_az(conn: Any, session: str) -> None:
    """Arizona, its chambers and one session, as the Open States backfill writes them (on
    conflict, nothing): whichever source loads the session first creates the rows."""
    ensure_jurisdiction(conn, JURISDICTIONS["az"], {"lower": "House", "upper": "Senate"})
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true) on conflict do nothing",
        (AZ, session, session_name(session)),
    )
    conn.commit()


def call_part(client: Any, name: str, op: str, params: Mapping[str, Any]) -> RawPart:
    resp: Response = client.call(op, params)
    if resp.status != 200:
        raise FetchFailed(f"{resp.url}: HTTP {resp.status}")
    return fast.part_of(name, resp)


def updated_since(day: date) -> str:
    """BillsUpdated's date: ISO (the service answers MMDDYYYY the same; decision 0540)."""
    return day.isoformat()


# --- the adapter ----------------------------------------------------------------------------------


class ArizonaAdapter:
    """Fetches and parses one bill (`run_refs`); the schedule lives in the runner."""

    name = SOURCE
    jurisdictions = [AZ]

    def __init__(self, client: Any, today: date, session_year: int) -> None:
        self.client = client
        self.today = today
        self.session_year = session_year
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.prefetched: dict[str, RawObject] = {}

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    @staticmethod
    def ref(session: str, session_id: int, name: str) -> RawRef:
        return RawRef(
            SOURCE, f"{session}/{name}", {"session": session, "sid": session_id, "name": name}
        )

    def fetch(self, ref: RawRef) -> RawObject:
        held = self.prefetched.pop(ref.key, None)
        return held if held is not None else self.read(ref)

    def read(self, ref: RawRef) -> RawObject:
        params = {"SessionID": int(ref.params["sid"]), "BillNum": str(ref.params["name"])}
        parts = tuple(call_part(self.client, op, op, params) for op in endpoints.PER_BILL)
        return RawObject(ref, parts)

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        snap = parse_bill(
            *(raw.part(op).body for op in endpoints.PER_BILL),
            session=str(raw.ref.params["session"]),
            session_year=self.session_year,
            today=self.today,
        )
        if snap is None:
            self.skipped.append(raw.ref.key)
            return []
        return [snap]


# --- state ----------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('az-legservice', Arizona), as JSON:

    * `session`, `session_id`, `year`: the session followed, its service ID, its calendar year.
    * `bills`: every bill number of the session listing ('HB2001').
    * `listed_at`: when the listing was last read.
    * `stamps`: per bill, the update stamp BillsUpdated last gave it (when it gives one).
    * `read_at`: when each bill was last read and committed.
    * `prints`: per bill, the digest of the responses of its last committed read (K-290).
    * `retry`: per bill, failed runs and whether it failed in the backfill.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at`: the last finished run.
    """

    session: str = ""
    session_id: int = 0
    year: int = 0
    bills: list[str] = field(default_factory=list)
    listed_at: str | None = None
    stamps: dict[str, str] = field(default_factory=dict)
    read_at: dict[str, str] = field(default_factory=dict)
    prints: dict[str, str] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            session=str(value.get("session") or ""),
            session_id=int(value.get("session_id") or 0),
            year=int(value.get("year") or 0),
            bills=[str(b) for b in value.get("bills") or []],
            listed_at=value.get("listed_at"),
            stamps={str(k): str(v) for k, v in (value.get("stamps") or {}).items()},
            read_at={str(k): str(v) for k, v in (value.get("read_at") or {}).items()},
            prints={str(k): str(v) for k, v in (value.get("prints") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "session": self.session,
            "session_id": self.session_id,
            "year": self.year,
            "bills": self.bills,
            "listed_at": self.listed_at,
            "stamps": self.stamps,
            "read_at": self.read_at,
            "prints": self.prints,
            "retry": self.retry,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def payload_print(raw: RawObject, session_ended: bool) -> str:
    """The digest of a bill's responses, in order, and of the one input of `parse_bill` that is
    not in them (whether the session's year is over)."""
    h = hashlib.sha256(b"ended" if session_ended else b"open")
    for part in raw.parts:
        h.update(f"\0{part.name}\0{len(part.body)}\0".encode())
        h.update(part.body)
    return h.hexdigest()[:16]


def _older(stamp: str | None, now: datetime, age: timedelta) -> bool:
    return stamp is None or now - datetime.fromisoformat(stamp) >= age


def _order(name: str) -> tuple[str, int]:
    return split_name(name)


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    # BillsUpdated's stamps this start, saved for the bills that commit.
    _stamps: dict[str, str] = field(default_factory=dict)

    def keep(self, name: str, op: str, params: Mapping[str, Any]) -> RawPart:
        """Call, store raw (rule 3), and return the part."""
        part = call_part(self.client, name, op, params)
        self.sink(RawObject(RawRef(SOURCE, f"{self.state.session}/{name}", {}), (part,)))
        return part

    def resolve_session(self) -> bool:
        """Point the state at the regular session that covers today. False when the service
        has no ID for it yet."""
        state = self.state
        ident, year = regular_session(self.today)
        if (
            state.session == ident
            and state.session_id
            and not _older(state.listed_at, self.now, LISTING_EVERY)
        ):
            return True
        ids = dict(KNOWN_SESSION_IDS)
        try:
            ids.update(sessions(self.keep("sessions", endpoints.SESSIONS, {}).body))
        except (FetchFailed, ShapeChanged) as e:
            self.counts["sessions_unavailable"] += 1
            self.errors.append({"ref": "Sessions", "error": f"{type(e).__name__}: {e}"})
        sid = ids.get(ident)
        if sid is None:
            self.counts["session_unknown"] += 1
            return False
        if state.session != ident:
            # A new session: start it clean. Its bills are news, so the live run reads them.
            state.session, state.session_id, state.year = ident, sid, year
            state.bills, state.stamps, state.read_at, state.prints = [], {}, {}, {}
            state.listed_at = None
            state.retry = {k: v for k, v in state.retry.items() if k.startswith(f"{ident}/")}
        state.session_id = sid
        return True

    def list_bills(self) -> set[str]:
        """Read the session listing. Returns the bills that are new."""
        state = self.state
        part = self.keep(
            "BillsBySessionID", endpoints.BILLS_BY_SESSION, {"SessionID": state.session_id}
        )
        found = bill_numbers(part.body, endpoints.BILLS_BY_SESSION)
        if not found and state.bills:
            # A session's bills do not vanish: an empty listing after a full one keeps the
            # stored list and fails the start, as it did before decision 0550.
            raise ShapeChanged(f"BillsBySessionID: no bills, {len(state.bills)} listed before")
        new = set(found) - set(state.bills)
        state.bills = sorted(found, key=_order)
        keep = set(found)
        for held in (state.read_at, state.prints, state.stamps):
            for name in [k for k in held if k not in keep]:
                held.pop(name)
        state.listed_at = self.now.isoformat()
        self.counts["listed"] = len(found)
        return new

    def updated(self) -> set[str]:
        """The bills BillsUpdated lists since yesterday that are due a read."""
        state = self.state
        since = updated_since(self.today - timedelta(days=1))
        try:
            part = self.keep(
                "BillsUpdated",
                endpoints.BILLS_UPDATED,
                {"SessionID": state.session_id, "UpdatedDate": since},
            )
            listed = rows(part.body, endpoints.BILLS_UPDATED)
            names = bill_numbers(part.body, endpoints.BILLS_UPDATED)
        except (FetchFailed, ShapeChanged, endpoints.SoapFault) as e:
            self.counts["updated_unavailable"] += 1
            self.errors.append({"ref": "BillsUpdated", "error": f"{type(e).__name__}: {e}"})
            return set()
        stamps: dict[str, str] = {}
        for rec in listed:
            number, stamp = rec.get(*BILL_FIELDS), rec.get(*_STAMP_FIELDS)
            if number and stamp:
                try:
                    stamps[canonical(number)] = stamp
                except ShapeChanged:
                    continue
        self.counts["updated_listed"] = len(names)
        due: set[str] = set()
        for name in names:
            stamp = stamps.get(name)
            if name not in state.bills:
                due.add(name)
            elif stamp is not None:
                if state.stamps.get(name) != stamp:
                    due.add(name)
            elif _older(state.read_at.get(name), self.now, REREAD):
                due.add(name)
        self._stamps = stamps
        return set(sorted(due, key=_order)[:UPDATED_BILLS])

    def commit(self, kind: RunKind, names: Iterable[str]) -> set[str]:
        """Fetch, store, parse and commit these bills. Returns the names that failed; the rest
        are marked read."""
        state = self.state
        ordered = sorted(set(names), key=_order)
        if not ordered:
            return set()
        ensure_az(self.conn, state.session)
        adapter = ArizonaAdapter(self.client, self.today, state.year)
        ended = self.today.year > state.year
        stamp = self.now.isoformat()
        refs: list[RawRef] = []
        prints: dict[str, str] = {}
        for name in ordered:
            ref = adapter.ref(state.session, state.session_id, name)
            try:
                raw = adapter.read(ref)
            except endpoints.CredentialsRejected:
                raise
            except endpoints.SoapFault as exc:
                info = endpoints.call_url(
                    endpoints.BILL_INFO, {"SessionID": state.session_id, "BillNum": name}
                )
                if str(exc) == f"{info}: Invalid Bill Number value.":
                    # A reserved number can appear before filing. Keep it in the rotation.
                    state.read_at[name] = stamp
                    self.counts["not_filed"] += 1
                    continue
                refs.append(ref)
                continue
            except Exception:  # run_refs fetches it again and logs the failure its own way
                refs.append(ref)
                continue
            mark = payload_print(raw, ended)
            if state.prints.get(name) == mark:
                self.counts["same_payload"] += 1
                state.read_at[name] = stamp
                continue
            adapter.prefetched[ref.key] = raw
            prints[name] = mark
            refs.append(ref)
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["empty_bills"] += len(adapter.skipped)
        self.errors.extend(result.errors)
        failed = {e["ref"].split("/", 1)[1] for e in result.errors}
        for ref in refs:
            name = str(ref.params["name"])
            if name in failed:
                state.prints.pop(name, None)
                continue
            state.read_at[name] = stamp
            if name in prints:
                state.prints[name] = prints[name]
        return failed

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, AZ, self.state.cursor())

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            if not self.resolve_session():
                return
            self.list_bills()
            state.backfill = {"names": list(state.bills), "done": 0}
            self.save()
        todo = [str(k) for k in state.backfill["names"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for name in self.commit("backfill", chunk):
                state.retry[f"{state.session}/{name}"] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.backfill = None

    # --- live --------------------------------------------------------------------------------

    def live(self) -> None:
        state = self.state
        if not self.resolve_session():
            return
        wanted: set[str] = set()
        if _older(state.listed_at, self.now, LISTING_EVERY) or not state.bills:
            new = self.list_bills()
            self.counts["bills_new"] = len(new)
            wanted |= new
        changed = self.updated()
        self.counts["bills_updated"] = len(changed)
        wanted |= changed
        retry = {k.split("/", 1)[1] for k in state.retry}
        silent = {k.split("/", 1)[1] for k, v in state.retry.items() if v.get("backfill")}
        # This start's share of the daily rotation, longest unread first: the time since the
        # last start over the day, so a start that flock skipped is made up.
        since = RUN_EVERY
        if state.checked_at:
            since = max(RUN_EVERY, self.now - datetime.fromisoformat(state.checked_at))
        share = min(len(state.bills), math.ceil(len(state.bills) * (since / ROTATION)))
        taken = wanted | retry
        stale = sorted(
            (n for n in state.bills if n not in taken),
            key=lambda n: (state.read_at.get(n, ""), _order(n)),
        )
        rotation = [n for n in stale[:share] if _older(state.read_at.get(n), self.now, REREAD)]
        self.counts["bills_rotation"] = len(rotation)
        live_names = wanted | set(rotation) | (retry - silent)
        self.counts["bills"] = len(live_names | silent)
        failed = self.commit("live", live_names)
        failed |= self.commit("backfill", silent)
        for name in (live_names | silent) - failed:
            state.retry.pop(f"{state.session}/{name}", None)
            if name in self._stamps:
                state.stamps[name] = self._stamps[name]
        for name in failed:
            key = f"{state.session}/{name}"
            entry = state.retry.get(key, {})
            state.retry[key] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, AZ, today)


class UpdatedProbe:
    """The cheap check of poll mode (decision 0772): one SOAP `BillsUpdated` call for the
    active session since yesterday, fingerprinted by its (bill, stamp) rows. Reuses one
    `AzLegHttp` client; credentials stay out of errors. The first sight of a session/day is its
    baseline."""

    def __init__(
        self,
        caller: Caller,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.caller = caller
        self._now = now
        self.session_id: int | None = None
        self.key: tuple[int, str] | None = None
        self.seen: tuple[tuple[str, str], ...] | None = None

    def note(self, session_id: int | None) -> None:
        if session_id != self.session_id:
            self.session_id = session_id
            self.key = None
            self.seen = None

    def __call__(self, _client: Any) -> bool:
        if self.session_id is None:
            return False
        today = fast.local_today(self._now(), TZ)
        since = updated_since(today - timedelta(days=1))
        resp = self.caller.call(
            endpoints.BILLS_UPDATED,
            {"SessionID": self.session_id, "UpdatedDate": since},
        )
        if resp.status != 200:
            raise FetchFailed(f"{resp.url}: HTTP {resp.status}")
        listed = rows(resp.body, endpoints.BILLS_UPDATED)
        digest = tuple(
            sorted((rec.get(*BILL_FIELDS) or "", rec.get(*_STAMP_FIELDS) or "") for rec in listed)
        )
        key = (self.session_id, since)
        before_key, before = self.key, self.seen
        self.key, self.seen = key, digest
        if before_key != key or before is None:
            return False
        return before != digest


def run_live(
    conn: Any,
    client: Caller,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[int | None], None] | None = None,
) -> RunResult | None:
    """One cron start. `client` is an `AzLegHttp` (or a test's replay of one). Returns None
    when no run is due (out of session, checked within the idle pace)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, AZ).value
    state = State.load(cursor)
    if note is not None and state.session_id is not None:
        note(state.session_id)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("az-legservice"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"

    def make_context(
        conn: Any,
        client: CountingClient,
        store: RawStore,
        run_id: int,
        kind: RunKind,
        now: datetime,
        today: date,
        session: bool,
    ) -> _Run:
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        ctx.save()
        if note is not None:
            note(state.session_id)
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=AZ,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


# --- command line ---------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    creds = endpoints.credentials()
    if creds is None:
        # Decision 0045: a source whose credentials are missing is skipped, not failed.
        print(f"{SOURCE}: skipped: no credentials ({endpoints.USER_VAR}, {endpoints.PASSWORD_VAR})")
        return 0
    caller = endpoints.AzLegHttp(live_user_agent(), *creds)
    probe = UpdatedProbe(caller)
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.az_legservice.live",
        run=lambda conn, _client, store: run_live(conn, caller, store, note=probe.note),
        probe=probe,
        jurisdiction_id=AZ,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
