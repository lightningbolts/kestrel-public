"""The Arkansas bill action runner (K-140, decision 0258).

    python -m kestrel_ingest.adapters.ar_arkleg.bills_live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab, off until the owner says
so), for a 15 minute freshness target. The roll call runner (`live.py`, decision 0094) is
separate and unchanged: it still owns Arkansas roll calls (`precedence.ROLL_CALL_SOURCE`). This
runner owns the bills and their actions (`fast.registry`), so Open States only fills what it
lacks (decision 0014).

* **Backfill.** With no cursor, or when core gains a session of the newest biennium this runner
  has not read, the run reads every bill page of those sessions (the bills in core, which the
  Open States loader wrote, plus bills the change list named before core had their session) and
  writes them as a backfill run: no events (rule 5). Progress is saved every `BACKFILL_CHUNK`
  bills, so a stopped backfill resumes.
* **Live.** Each run reads `/Bills/RecentActivities?date=` for today, and for the days since the
  last poll (at most `DAYS_BACK` back, so a line posted late on the previous day is not missed).
  A bill whose lines on the list differ from the last poll's is queued, and its bill page is
  read and committed through the shared committer (one request per bill). An unchanged page
  writes nothing (rule 4).
* **A page behind its list.** When the bill page does not yet show a line the list named, the
  bill stays queued and is read again next run, up to `MAX_BEHIND` runs.
* **Taking over from Open States.** A bill Open States wrote first, which this source has not
  written yet, is written silently (as a backfill) the first time: Open States announced it
  already, and the takeover re-keys its rows (decision 0014). A bill new to core alerts.
* A start of new work stops after `BUDGET` seconds; what is left stays queued for the next run.

Every page is stored with an `ingest.raw_objects` row before it is parsed (rule 3). A day's list
whose print (`page_print`: its bytes without the form token) matches the one last stored for
that day is parsed without being stored again (decision 0368). Requests go
through PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second per host
(decision 0079).
"""

from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ar_arkleg.bills import (
    AR,
    SOURCE,
    Activity,
    PageChanged,
    changed_refs,
    detail_url,
    parse_detail,
    parse_recent,
    recent_url,
    snapshot,
)
from kestrel_ingest.adapters.ar_arkleg.parse import TZ, page_print, session_code
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.ar_arkleg.bills_live"
BACKFILL_CHUNK = 25
BUDGET = 240.0  # seconds; no new bill starts after this, so a run ends inside its 5 minute slot
DAYS_BACK = 2  # the list days a run may read behind today
MAX_ATTEMPTS = 12  # runs a failing bill is retried before it is reported and dropped
MAX_BEHIND = 6  # runs a bill page may lag its list line before the runner stops waiting


@dataclass
class State:
    """The cursor.

    * `sessions`: the site session codes read in full ('2025/2025R').
    * `backfill`: {"codes": [...], "keys": [...], "done": n} until the backfill finishes.
    * `waiting`: refs the list named whose session core does not hold yet.
    * `seen`: each recent list day's digest per ref, to diff the next poll against.
    * `queue`: refs to read; `expect`: the list lines each queued ref's page must show;
      `retry` and `behind`: attempts per ref; `silent`: refs written silently when they succeed.
    * `polled_on`: the last list day read; `checked_at`: the last run's time.
    * `printed`: each recent list day's print of the page last stored.
    """

    sessions: list[str] = field(default_factory=list)
    backfill: dict[str, Any] | None = None
    waiting: list[str] = field(default_factory=list)
    seen: dict[str, dict[str, str]] = field(default_factory=dict)
    queue: list[str] = field(default_factory=list)
    expect: dict[str, list[str]] = field(default_factory=dict)
    retry: dict[str, int] = field(default_factory=dict)
    behind: dict[str, int] = field(default_factory=dict)
    silent: list[str] = field(default_factory=list)
    polled_on: str | None = None
    checked_at: str | None = None
    printed: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            sessions=list(value.get("sessions") or []),
            backfill=value.get("backfill"),
            waiting=list(value.get("waiting") or []),
            seen={str(k): dict(v) for k, v in (value.get("seen") or {}).items()},
            queue=list(value.get("queue") or []),
            expect={str(k): list(v) for k, v in (value.get("expect") or {}).items()},
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            behind={str(k): int(v) for k, v in (value.get("behind") or {}).items()},
            silent=list(value.get("silent") or []),
            polled_on=value.get("polled_on"),
            checked_at=value.get("checked_at"),
            printed={str(k): str(v) for k, v in (value.get("printed") or {}).items()},
        )

    def value(self) -> dict[str, Any]:
        return {
            "sessions": sorted(set(self.sessions)),
            "backfill": self.backfill,
            "waiting": sorted(set(self.waiting)),
            "seen": self.seen,
            "queue": self.queue,
            "expect": {k: v for k, v in self.expect.items() if k in set(self.queue)},
            "retry": self.retry,
            "behind": self.behind,
            "silent": sorted(set(self.silent)),
            "polled_on": self.polled_on,
            "checked_at": self.checked_at,
            "printed": self.printed,
        }


def split_ref(ref: str) -> tuple[str, str]:
    """'2025/2025R/HB1220' -> ('2025/2025R', 'HB1220')."""
    code, _, bill = ref.rpartition("/")
    return code, bill


def _digest(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16]


# --- what core holds ---------------------------------------------------------------------------


def core_sessions(conn: Any) -> dict[str, str]:
    """Site session code -> core.sessions.identifier, for the Arkansas sessions in core."""
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (AR,))
    out: dict[str, str] = {}
    for (identifier,) in cur.fetchall():
        try:
            out[session_code(str(identifier))] = str(identifier)
        except ValueError:
            continue  # not a session form the site uses
    conn.commit()
    return out


def newest_biennium(codes: list[str]) -> list[str]:
    """The codes of the newest biennium: '2025/2025R' and '2025/2026F' over '2023/2024F'."""
    if not codes:
        return []
    top = max(c.split("/", 1)[0] for c in codes)
    return sorted(c for c in codes if c.split("/", 1)[0] == top)


def core_refs(conn: Any, sessions: dict[str, str], codes: list[str]) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select s.identifier, b.bill_type, b.base_number from core.bills b"
        " join core.sessions s on s.id = b.session_id where b.jurisdiction_id = %s"
        " and s.identifier = any(%s) and b.removed_at is null",
        (AR, [sessions[c] for c in codes]),
    )
    by_identifier = {v: k for k, v in sessions.items()}
    refs = sorted(f"{by_identifier[str(s)]}/{t}{int(n)}" for s, t, n in cur.fetchall())
    conn.commit()
    return refs


# --- the adapter, for run_refs -----------------------------------------------------------------


class BillsAdapter:
    """Fetch and parse one bill page. Notes a page that lacks a line the list named."""

    name = SOURCE
    jurisdictions = [AR]

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.client: Any = None
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self.expect: dict[str, list[str]] = {}
        self.behind: set[str] = set()

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, key: str) -> RawRef:
        code, bill = split_ref(key)
        return RawRef(SOURCE, key, {"code": code, "bill": bill})

    def fetch(self, ref: RawRef) -> RawObject:
        url = detail_url(ref.params["bill"], ref.params["code"])
        return RawObject(ref, (fast.get_part(self.client, "bill", url),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        page = parse_detail(raw.part("bill").body)
        if page.bill != raw.ref.params["bill"]:
            raise PageChanged(f"asked for {raw.ref.params['bill']}, the page is {page.bill}")
        shown = {f"{h.chamber}|{h.acted_at.isoformat()}|{h.action}" for h in page.history}
        if not set(self.expect.get(raw.ref.key, [])) <= shown:
            self.behind.add(raw.ref.key)
        return [snapshot(page, raw.ref.params["code"])]

    def held(self, snap: BillSnapshot) -> tuple[Any, bool] | None:
        """(bill id, written by this source) of a stored bill, else None."""
        cur = self.conn.cursor()
        cur.execute(
            "select b.id, exists (select 1 from core.bill_source_ids k where k.bill_id = b.id"
            " and k.source = %s) from core.bills b join core.sessions s on s.id = b.session_id"
            " where b.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
            " and b.base_number = %s",
            (SOURCE, AR, snap.session_identifier, snap.bill_type, snap.base_number),
        )
        row = cur.fetchone()
        self.conn.commit()
        return None if row is None else (row[0], bool(row[1]))


# --- one run -----------------------------------------------------------------------------------


@dataclass
class _Work:
    conn: Any
    state: State
    adapter: BillsAdapter
    clock: Callable[[], float]
    started: float = 0.0

    def save(self, now: datetime) -> None:
        self.state.checked_at = now.isoformat()
        save_cursor(self.conn, SOURCE, AR, Cursor(self.state.value()))
        self.conn.commit()

    def kind_of(self, run_kind: RunKind) -> Callable[[BillSnapshot], RunKind]:
        silent = set(self.state.silent)

        def pick(snap: BillSnapshot) -> RunKind:
            if run_kind == "backfill" or snap.source_key in silent:
                return "backfill"
            held = self.adapter.held(snap)
            return "backfill" if held is not None and not held[1] else run_kind

        return pick

    def commit(self, ctx: RunContext, refs: Iterator[RawRef] | list[RawRef]) -> set[str]:
        """Run the refs through the shared committer. Returns the refs that failed."""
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
        return {e["ref"] for e in result.errors}

    # --- backfill ------------------------------------------------------------------------------

    def backfill(self, ctx: RunContext, sessions: dict[str, str], codes: list[str]) -> None:
        state = self.state
        if state.backfill is None:
            wanted = set(core_refs(self.conn, sessions, codes))
            wanted |= {r for r in state.waiting if split_ref(r)[0] in codes}
            state.backfill = {"codes": codes, "keys": sorted(wanted), "done": 0}
            state.waiting = [r for r in state.waiting if split_ref(r)[0] not in codes]
            self.save(ctx.now)
        keys = [str(k) for k in state.backfill["keys"]]
        done = int(state.backfill["done"])
        while done < len(keys):
            chunk = keys[done : done + BACKFILL_CHUNK]
            failed = self.commit(ctx, [self.adapter.ref(k) for k in chunk])
            state.silent.extend(sorted(failed))  # read later, still silently
            state.queue.extend(k for k in sorted(failed) if k not in state.queue)
            done += len(chunk)
            state.backfill["done"] = done
            self.save(ctx.now)
        state.sessions = sorted({*state.sessions, *state.backfill["codes"]})
        state.backfill = None
        if state.polled_on is None:
            state.polled_on = ctx.today.isoformat()
        self.save(ctx.now)

    # --- live ----------------------------------------------------------------------------------

    def poll(self, ctx: RunContext, sessions: dict[str, str]) -> None:
        """Read the list for each day from the last poll to today and queue what changed."""
        state = self.state
        first = ctx.today - timedelta(days=DAYS_BACK)
        if state.polled_on is not None:
            first = max(first, date.fromisoformat(state.polled_on))
        day = first
        while day <= ctx.today:
            key = f"recent/{day.isoformat()}"
            part = fast.get_part(ctx.client, "recent", recent_url(day))
            printed = page_print(part.body)
            if state.printed.get(day.isoformat()) == printed:
                ctx.counts["lists_not_stored"] += 1  # stored already (rule 3)
            else:
                ctx.sink(RawObject(RawRef(SOURCE, key), (part,)))
                state.printed[day.isoformat()] = printed
            ctx.counts["lists_read"] += 1
            self.queue_changes(ctx, day, parse_recent(part.body), sessions)
            day += timedelta(days=1)
        state.polled_on = ctx.today.isoformat()
        floor = (ctx.today - timedelta(days=1)).isoformat()
        state.seen = {d: v for d, v in state.seen.items() if d >= floor}
        state.printed = {d: v for d, v in state.printed.items() if d >= floor}

    def queue_changes(
        self, ctx: RunContext, day: date, rows: list[Activity], sessions: dict[str, str]
    ) -> None:
        state = self.state
        before = state.seen.get(day.isoformat(), {})
        lines = changed_refs(rows)
        now = {ref: _digest(v) for ref, v in lines.items()}
        for ref, digest in sorted(now.items()):
            if before.get(ref) == digest:
                continue
            ctx.counts["list_changed"] += 1
            code, _ = split_ref(ref)
            if code not in sessions:
                ctx.counts["session_not_in_core"] += 1
                if ref not in state.waiting:
                    state.waiting.append(ref)
                continue
            if code not in state.sessions:
                ctx.counts["session_not_followed"] += 1
                continue
            if ref not in state.queue:
                state.queue.append(ref)
            state.expect[ref] = sorted({*state.expect.get(ref, []), *lines[ref]})
        state.seen[day.isoformat()] = now

    def budgeted(self, ctx: RunContext, keys: list[str], read: list[str]) -> Iterator[RawRef]:
        for key in keys:
            if self.clock() - self.started > BUDGET:
                ctx.counts["left_queued"] += len(keys) - len(read)
                return
            read.append(key)
            yield self.adapter.ref(key)

    def live(self, ctx: RunContext, sessions: dict[str, str]) -> None:
        state = self.state
        self.poll(ctx, sessions)
        self.save(ctx.now)  # the list is read: a stopped run still keeps its queue
        queued = list(dict.fromkeys(state.queue))
        self.adapter.expect = dict(state.expect)
        read: list[str] = []
        failed = self.commit(ctx, self.budgeted(ctx, queued, read))
        done = set(read)
        state.queue = [k for k in queued if k not in done]
        for key in read:
            if key in failed:
                attempts = state.retry.get(key, 0) + 1
                if attempts >= MAX_ATTEMPTS:
                    state.retry.pop(key, None)
                    state.expect.pop(key, None)
                    ctx.errors.append({"ref": key, "error": f"gave up after {attempts} runs"})
                    continue
                state.retry[key] = attempts
                state.queue.append(key)
                continue
            state.retry.pop(key, None)
            if key in state.silent:
                state.silent.remove(key)
            if key in self.adapter.behind:
                lag = state.behind.get(key, 0) + 1
                ctx.counts["page_behind"] += 1
                if lag < MAX_BEHIND:
                    state.behind[key] = lag
                    state.queue.append(key)
                    continue
                ctx.errors.append(
                    {"ref": key, "error": f"bill page behind its list for {lag} runs"}
                )
            state.behind.pop(key, None)
            state.expect.pop(key, None)
        self.save(ctx.now)


def run_bills(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunResult | None:
    """One cron start. None when not due (out of session, checked within a day, and no queued
    bill that has not failed yet), or when core holds no Arkansas session yet (the Open States
    load creates them)."""
    now = now or datetime.now().astimezone()
    today = fast.local_today(now, TZ)
    sessions = core_sessions(conn)
    codes = newest_biennium(list(sessions))
    if not codes:
        return None
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    unread = [c for c in codes if c not in state.sessions]
    session = fast.in_session(conn, AR, today)
    # A queue the time budget left keeps the runner due out of session too, so it drains every
    # 5 minutes instead of about 70 bills a day. Bills that only wait to be retried keep the
    # daily pace, so a long site outage does not spend their attempts (decision 0348).
    backlog = any(ref not in state.retry for ref in state.queue)
    if not backlog and not fast.is_due(
        has_cursor=bool(state.sessions),
        backfill_open=state.backfill is not None or bool(unread),
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ar-arkleg-bills"),
    ):
        return None
    kind: RunKind = "backfill" if state.backfill is not None or unread else "live"
    adapter = BillsAdapter(conn)
    work = _Work(conn, state, adapter, clock, clock())

    def run(ctx: RunContext) -> None:
        adapter.client = ctx.client
        if kind == "backfill":
            target = list(state.backfill["codes"]) if state.backfill is not None else unread
            work.backfill(ctx, sessions, target)
        else:
            work.live(ctx, sessions)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=SOURCE,
        jurisdiction_id=AR,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=run,
    )


class _Printed:
    """A client whose bodies are the page's print: its bytes without the form token the site
    sets anew on every request (`parse.page_print`, decision 0368). `fast.SourceProbe` hashes the
    body it is given, so the token no longer looks like a change."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def get(self, url: str, **kw: Any) -> Response:
        resp: Response = self.client.get(url, **kw)
        return replace(resp, body=page_print(resp.body).encode())


class RecentProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the Recent
    Activities page the live run reads first, compared by its print so the per-request form token
    is not a change. A new local day's page is a change even before it has a line, so the poller
    does not wait for the bytes to differ (the run then reads the days since its last poll)."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        url = recent_url(today)
        if self.day is None:
            self.day = today
            self.state.check(_Printed(client), url)  # the start run just read it: a baseline
            return False
        changed = today != self.day
        self.day = today
        return self.state.changed(_Printed(client), [url]) or changed


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: run_bills(conn, client, store),
        probe=RecentProbe(),
        jurisdiction_id=AR,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
