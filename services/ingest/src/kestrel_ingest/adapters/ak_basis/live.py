"""The Alaska fast adapter's live runner (K-136, decision 0240).

    python -m kestrel_ingest.adapters.ak_basis.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). In session it runs at
every start; between sessions, once a day (decision 0149, section 1, rule 6). Each run does one
of:

* **Backfill.** With no cursor, the run lists every bill of the current Legislature (one
  request) and fetches each one (one request each), as a backfill run: no events and no
  deliveries (rule 5). Progress is saved every few bills, so a stopped backfill resumes.
* **Live run.** One request finds what changed: every bill with an action whose journal date is
  on or after the last day read, less `LOOKBACK` days (a line can be entered after its journal
  date). The cursor keeps a digest of each action line it has committed, so a bill is fetched
  only when it has a line the runner has not committed yet. Then one request per changed bill,
  plus bills that failed before (`retry`) and bills whose recent tally line has no roll call yet
  (`votes`: read again every `VOTE_RECHECK` for up to `VOTE_WAIT`).

Once a day the run also reads the Legislature's session dates (one request) into the dated
child sessions that say whether Alaska is in session. From January of an odd year it looks for
the next Legislature; once BASIS knows it, the runner moves to it and reads it live, so its first
bills are news.

Every payload is stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every
bill goes through the shared committer (`pipeline.runner.run_refs`).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ak_basis import basis, hearings
from kestrel_ingest.adapters.ak_basis.basis import BasisError
from kestrel_ingest.adapters.ak_basis.parse import (
    AK,
    SOURCE,
    TZ,
    change_digests,
    legislature,
    listing,
    parse_bill,
    session_dates,
    tally,
)
from kestrel_ingest.adapters.ak_basis.sessions import ensure_ak
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK = timedelta(days=7)  # journal dates a change list reads again
VOTE_RECHECK = timedelta(minutes=10)
VOTE_WAIT = timedelta(days=3)
BACKFILL_CHUNK = 25
_JOINT = ("GOVERNOR VETO",)  # joint-session tallies: two chamber roll calls, one line


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def ref_key(session: int, bill: str) -> str:
    return f"{session}/{bill}"


def waiting_vote(snap: BillSnapshot, today: date) -> date | None:
    """The oldest action line of the last VOTE_WAIT days that prints a tally with no roll
    call of that day and chamber carrying those counts."""
    oldest = None
    for action in snap.actions:
        counts = tally(action.description)
        if counts is None or action.description.startswith(_JOINT):
            continue
        if not today - VOTE_WAIT <= action.acted_on <= today:
            continue
        if not any(
            v.voted_on == action.acted_on
            and v.chamber_id == action.chamber_id
            and v.reported_counts == counts
            for v in snap.votes
        ):
            oldest = action.acted_on if oldest is None else min(oldest, action.acted_on)
    return oldest


class AlaskaAdapter:
    """One bill per ref, one request per bill (`basis.bill_query`)."""

    name = SOURCE
    jurisdictions = [AK]

    def __init__(self, client: basis.Client, session: int, today: date) -> None:
        self.client = client
        self.session = session
        self.today = today
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.parsed: dict[str, BillSnapshot] = {}

    def ref(self, bill: str) -> RawRef:
        return RawRef(SOURCE, ref_key(self.session, bill), {"session": self.session, "bill": bill})

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:  # the runner lists the bills
        return ()

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        session, bill = int(ref.params["session"]), str(ref.params["bill"])
        part = basis.request(
            self.client, "legislation", basis.bills_url(session), basis.bill_query(bill)
        )
        return RawObject(ref, (part,))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        session = int(raw.ref.params["session"])
        snap = parse_bill(
            raw.part("legislation").body,
            session,
            session_ended=session < legislature(self.today),
        )
        if snap.identifier != raw.ref.params["bill"]:
            raise basis.ShapeChanged(f"asked for {raw.ref.params['bill']}, got {snap.identifier}")
        self.parsed[raw.ref.key] = snap
        return [snap]


@dataclass
class State:
    """The cursor in ingest.cursors ('ak-basis', Alaska), as JSON:

    * `session`: the Legislature read ('34'), and `through`: the last journal day polled.
    * `seen`: per bill key ('34/HB 10'), the change list digests already committed.
    * `retry`: per bill key, failed runs and whether the bill failed in the backfill.
    * `votes`: per bill key, a tally line waiting for its roll call.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at` (last finished run) and `daily_on` (last session dates refresh).
    """

    session: int = 0
    through: str | None = None
    seen: dict[str, list[str]] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    votes: dict[str, dict[str, str]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    daily_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            session=int(value.get("session") or 0),
            through=value.get("through"),
            seen={str(k): list(v) for k, v in (value.get("seen") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            votes={str(k): dict(v) for k, v in (value.get("votes") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            daily_on=value.get("daily_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "session": self.session,
            "through": self.through,
            "seen": self.seen,
            "retry": self.retry,
            "votes": self.votes,
            "checked_at": self.checked_at,
            "daily_on": self.daily_on,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def _order(key: str) -> tuple[int, str, int]:
    session, bill = key.split("/")
    bill_type, _, number = bill.partition(" ")
    return int(session), bill_type, int(number)


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)

    def adapter(self) -> AlaskaAdapter:
        return AlaskaAdapter(self.client, self.state.session, self.today)

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, AK, self.state.cursor())

    def commit_refs(self, adapter: AlaskaAdapter, kind: RunKind, keys: Iterable[str]) -> set[str]:
        """Fetch, store, parse, and commit these bills. Returns the keys that failed."""
        refs = []
        for key in sorted(keys, key=_order):
            session, bill = key.split("/")
            refs.append(RawRef(SOURCE, key, {"session": int(session), "bill": bill}))
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.errors.extend(result.errors)
        return {e["ref"] for e in result.errors}

    # --- daily session dates ---------------------------------------------------------------

    def daily(self) -> None:
        state = self.state
        if state.daily_on == self.today.isoformat():
            return
        current = legislature(self.today)
        if state.session < current:
            # A new Legislature: move to it once BASIS knows it. Until then keep the last one.
            try:
                dates = self.read_dates(current)
            except BasisError:
                dates = None
                self.counts["next_legislature_not_open"] += 1
            if dates is not None:
                old = state.session
                state.session = current
                state.seen = {}
                state.votes = {}
                self.counts["legislature_changed"] = current
                ensure_ak(self.conn, current, dates)
                if old:
                    ensure_ak(self.conn, old, self.read_dates(old))
                state.daily_on = self.today.isoformat()
                return
        self.counts.update(ensure_ak(self.conn, state.session, self.read_dates(state.session)))
        state.daily_on = self.today.isoformat()

    def read_dates(self, session: int) -> list[tuple[str, date, date]]:
        part = basis.request(self.client, "sessions", basis.section_url("sessions", session))
        self.sink(RawObject(RawRef(SOURCE, f"{session}/sessions", {}), (part,)))
        return session_dates(part.body)

    # --- backfill ----------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            part = basis.request(self.client, "listing", basis.bills_url(state.session))
            self.sink(RawObject(RawRef(SOURCE, f"{state.session}/listing", {}), (part,)))
            state.through = self.today.isoformat()
            state.backfill = {"bills": listing(part.body), "done": 0}
            self.save()
        adapter = self.adapter()
        todo = [str(b) for b in state.backfill["bills"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = [ref_key(state.session, b) for b in todo[done : done + BACKFILL_CHUNK]]
            for key in self.commit_refs(adapter, "backfill", chunk):
                state.retry[key] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.backfill = None

    # --- live --------------------------------------------------------------------------------

    def live(self) -> None:
        state = self.state
        begin = (date.fromisoformat(state.through) if state.through else self.today) - LOOKBACK
        part = basis.request(
            self.client, "changes", basis.bills_url(state.session), basis.changes_query(begin)
        )
        self.sink(RawObject(RawRef(SOURCE, f"{state.session}/live/{begin}", {}), (part,)))
        feed = {
            ref_key(state.session, bill): digests
            for bill, digests in change_digests(part.body).items()
        }
        wanted = {k for k, d in feed.items() if not set(d) <= set(state.seen.get(k, []))}
        self.counts["bills_in_feed"] = len(feed)
        self.counts["bills_with_new_lines"] = len(wanted)
        wanted |= self.votes_due()
        retry = set(state.retry) - wanted
        silent = {k for k in retry if state.retry[k].get("backfill")}
        self.counts["bills"] = len(wanted | retry)
        adapter = self.adapter()
        failed = self.commit_refs(adapter, "live", wanted | (retry - silent))
        failed |= self.commit_refs(adapter, "backfill", silent)
        for key in (wanted | retry) - failed:
            state.retry.pop(key, None)
        for key in failed:
            entry = state.retry.get(key, {})
            state.retry[key] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}
        # A failed bill keeps its old digests, so its new lines stay new until it commits.
        state.seen = {
            key: state.seen.get(key, []) if key in failed else sorted(set(digests))
            for key, digests in feed.items()
        }
        self.note_votes(adapter, failed)
        state.through = self.today.isoformat()

    def votes_due(self) -> set[str]:
        due = set()
        for key, entry in sorted(self.state.votes.items()):
            if date.fromisoformat(entry["line_on"]) < self.today - VOTE_WAIT:
                self.state.votes.pop(key)
                self.counts["votes_not_posted"] += 1
            elif self.now - datetime.fromisoformat(entry["checked_at"]) >= VOTE_RECHECK:
                due.add(key)
        self.counts["votes_rechecked"] = len(due)
        return due

    def note_votes(self, adapter: AlaskaAdapter, failed: set[str]) -> None:
        for key, snap in adapter.parsed.items():
            if key in failed:
                continue
            line_on = waiting_vote(snap, self.today)
            if line_on is None:
                self.state.votes.pop(key, None)
            else:
                self.state.votes[key] = {
                    "line_on": line_on.isoformat(),
                    "checked_at": self.now.isoformat(),
                }
        self.counts["votes_waiting"] = len(self.state.votes)


def run_live(
    conn: Any, client: basis.Client, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, AK).value
    state = State.load(cursor)
    session = fast.in_session(conn, AK, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ak-basis"),
    )
    if not due:
        return None
    if not cursor:
        state.session = legislature(today)
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    if cursor:
        ensure_ak(conn, state.session)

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
            if not cursor:
                # The first run: the Legislature BASIS has, which the backfill reads.
                try:
                    ensure_ak(conn, state.session, ctx.read_dates(state.session))
                except BasisError:
                    state.session -= 1
                    ensure_ak(conn, state.session, ctx.read_dates(state.session))
                state.daily_on = today.isoformat()
            ctx.run_backfill()
        else:
            ctx.daily()
            ctx.live()
        state.checked_at = now.isoformat()
        ctx.save()
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=AK,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class _QueryClient:
    """A client that sends the BASIS query in its own header, as `basis.request` does. The probe
    reuses `fast.SourceProbe`, which only passes the conditional GET's validators."""

    def __init__(self, client: Any, query: tuple[str, ...]) -> None:
        self.client = client
        self.query = query

    def get(self, url: str, **kw: Any) -> Response:
        headers = dict(kw.pop("headers", None) or {})
        headers[basis.VERSION_HEADER] = basis.VERSION
        headers[basis.QUERY_HEADER] = ",".join(self.query)
        resp: Response = self.client.get(url, headers=headers, **kw)
        return resp


class ChangesProbe:
    """The cheap check of poll mode (K-762, decision 0726): the change list the live run reads
    first, one conditional GET of `bills?session=<legislature>` with the query
    `Actions;startdate=<today - LOOKBACK>` in its header. The API sends no validators, so the
    SHA-256 of the body is what says whether anything changed; a quiet source repeats it. The
    Legislature and the start date come from the adapter's own helpers, never a literal
    (decision 0678)."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = local_today(self._now())
        since = today - LOOKBACK
        query = basis.changes_query(since)
        return self.state.check(_QueryClient(client, query), basis.bills_url(legislature(today)))


def _run_live(conn: Any, client: Any, store: Any) -> Any:
    result = run_live(conn, client, store)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ak_basis.live",
        run=_run_live,
        probe=ChangesProbe(),
        jurisdiction_id=AK,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
