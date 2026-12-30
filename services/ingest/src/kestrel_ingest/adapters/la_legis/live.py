"""The Louisiana fast adapter's live runner (K-134, spec sections 2 and 5, decision 0149).

    python -m kestrel_ingest.adapters.la_legis.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab). It reads the Louisiana
Legislature's own pages (`endpoints`) and is Louisiana's primary source; the Open States runner
stays as the backstop and only fills what this adapter lacks (decision 0014).

Louisiana has no change feed. The Daily Legislative Actions PDF of each chamber names every bill
the chamber acted on that day, but it is written once, when the chamber adjourns, and not
during the day (the K-134 decision file). So a live run does three things, in this order, until
it has made `RUN_REQUESTS` requests (about 4.5 minutes at 1 request per second):

1. **Daily PDFs.** A conditional GET of today's and yesterday's PDF of each chamber, for each
   session in progress. A 404 is a PDF not posted yet; a 304 costs no body. A new or rewritten
   PDF is stored raw, and the bills it names join the front of the queue.
2. **The bill list.** `BillSearch.aspx` gives each bill type's highest number, so one request
   lists every bill of a session. A bill not seen before joins the queue.
3. **The rotation.** Every bill page of the sessions in progress, in turn, from where the last
   run stopped. Bills whose history has ended (an Act, a veto, withdrawn) leave the rotation;
   a daily PDF that names one brings it back. At 12 runs an hour a full turn of about 2,600
   bills takes under an hour, which is the freshness target.

Each bill page is compared with the last copy by SHA-256. The same bytes are already stored (in
R2 under the same key, with their `ingest.raw_objects` row), so an unchanged page stores and
parses nothing (rule 4), like a 304. A changed page is stored raw (rule 3); then the full
document lists it cut short are fetched and stored, and the bill goes through the shared
committer (`pipeline.commit.commit_snapshot`). Its floor vote PDFs are fetched and stored the
first time; a roll call does not change once taken, so a PDF this source stored in the last
`REUSE_DAYS` is read back from the raw store instead (K-290, decision 0368).

* **Backfill.** With no cursor, the run lists every bill of the tracked sessions and writes them
  as a backfill run: no events and no deliveries (AGENTS.md rule 5). Progress is saved after
  each chunk, so a stopped backfill resumes. A bill that fails in the backfill is retried as a
  backfill, so its history stays silent.
* **Out of session** it runs at the idle pace (5 minutes, `fast.is_due`, decision 0461), and
  each idle start is split in two (K-420, decision 0478):

  - **the cheap check**, at every idle start: the conditional GETs of the daily PDFs (none is
    asked for once no session covers today or yesterday) and the bill list of each session not
    yet over (`open_sessions`: no end date, or one from yesterday on; the next regular session
    while bills are prefiled). An unchanged list is not stored (`lists_unchanged`). A bill the
    list names for the first time, or one still queued, is read at once. With nothing new that
    is one request a session not yet over, about 1 to 2 seconds, and it writes nothing but the
    run log (rule 4).
  - **the sweep**, on the first live start of each Central day only (`swept_on`): every tracked
    session's bill list, the retries of failed bills, and the rotation through the bill pages
    with the same request budget, as the once-a-day run did before.

The tracked sessions are Louisiana's `core.sessions` rows with an Open States identifier the
site has a code for ('2026' is '26RS', '2025s1' is '251ES') from this year or last year. The
Open States backstop creates each session row with its dates.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.la_legis import endpoints, hearings
from kestrel_ingest.adapters.la_legis.parse import (
    LA,
    SOURCE,
    TZ,
    NotABill,
    bill_numbers,
    daily_bills,
    floor_vote_urls,
    needed_docs,
    parse_bill,
    parse_bill_page,
    settled,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

RUN_REQUESTS = 270  # a live run's request budget: about 4.5 minutes of a 5-minute cron slot
BACKFILL_CHUNK = 25  # bills between two cursor saves in a backfill
RETRY_LIMIT = 10  # runs a failing bill is retried before the run reports it and drops it
REUSE_DAYS = 30  # a floor vote PDF stored this recently is read back, not fetched again
CHAMBER_FILES = ("h", "s")  # the daily PDF of the House and of the Senate


def bill_key(session: str, bill: str) -> str:
    """'2026/HB1': the session's `core.sessions` identifier and the site's bill id."""
    return f"{session}/{bill}"


def split_key(key: str) -> tuple[str, str]:
    session, bill = key.split("/", 1)
    return session, bill


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:16]


@dataclass(frozen=True)
class Session:
    identifier: str  # core.sessions.identifier: '2026'
    code: str  # the site's code: '26RS'
    start: date | None
    end: date | None

    def covers(self, day: date) -> bool:
        return (
            self.start is not None and self.start <= day and (self.end is None or day <= self.end)
        )


@dataclass
class State:
    """The cursor (ingest.cursors), as one object."""

    seen: dict[str, str] = field(default_factory=dict)  # bill key -> digest of its last page
    settled: list[str] = field(default_factory=list)  # bills out of the rotation
    queue: list[str] = field(default_factory=list)  # bills to fetch before the rotation
    rotation: dict[str, str] = field(default_factory=dict)  # session -> last bill rotated
    search: dict[str, str] = field(default_factory=dict)  # session -> digest of BillSearch
    pdfs: dict[str, dict[str, str]] = field(default_factory=dict)  # URL -> its validators
    retry: dict[str, int] = field(default_factory=dict)  # bill key -> failed runs
    quiet: dict[str, int] = field(default_factory=dict)  # failed in the backfill: stays silent
    backfill: dict[str, Any] | None = None  # {'bills': [keys], 'done': n}
    checked_at: str | None = None
    swept_on: str | None = None  # the Central day of the last out-of-session sweep (K-420)

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            seen=dict(value.get("seen") or {}),
            settled=list(value.get("settled") or []),
            queue=list(value.get("queue") or []),
            rotation={k: str(v) for k, v in (value.get("rotation") or {}).items()},
            search=dict(value.get("search") or {}),
            pdfs={k: dict(v) for k, v in (value.get("pdfs") or {}).items()},
            retry={k: int(v) for k, v in (value.get("retry") or {}).items()},
            quiet={k: int(v) for k, v in (value.get("quiet") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "seen": self.seen,
                "settled": sorted(self.settled),
                "queue": self.queue,
                "rotation": self.rotation,
                "search": self.search,
                "pdfs": self.pdfs,
                "retry": self.retry,
                "quiet": self.quiet,
                "backfill": self.backfill,
                "checked_at": self.checked_at,
                "swept_on": self.swept_on,
            }
        )

    def enqueue(self, keys: Iterable[str], *, front: bool = False) -> None:
        new = [k for k in dict.fromkeys(keys) if k not in self.queue]
        self.queue = new + self.queue if front else self.queue + new


def tracked_sessions(conn: Any, today: date) -> list[Session]:
    """Louisiana's core.sessions rows the site has a code for, from this year or last year."""
    cur = conn.cursor()
    cur.execute(
        "select identifier, start_date, end_date from core.sessions where jurisdiction_id = %s",
        (LA,),
    )
    rows = cur.fetchall()
    conn.commit()
    out = []
    for identifier, start, end in rows:
        code = endpoints.session_code(str(identifier))
        if code is None or endpoints.session_year(str(identifier)) < today.year - 1:
            continue
        out.append(Session(str(identifier), code, start, end))
    return sorted(out, key=lambda s: (s.start or date.min, s.identifier))


@dataclass
class _Run(RunContext):
    """The shared run context with Louisiana's cursor."""

    state: State = field(default_factory=State)
    sessions: list[Session] = field(default_factory=list)
    fetched: set[str] = field(default_factory=set)  # bills this run has already read

    # --- fetching ---------------------------------------------------------------------------

    def _part(self, name: str, url: str) -> RawPart:
        return fast.get_part(self.client, name, url)

    def _store(self, key: str, *parts: RawPart) -> dict[str, int]:
        return self.sink(RawObject(RawRef(SOURCE, key), tuple(parts)))

    def stored(self, urls: list[str]) -> dict[str, bytes]:
        """The bodies the raw store holds for these floor vote PDFs, from their newest 200 in
        the last `REUSE_DAYS`. A body that cannot be read or does not match its SHA-256 is
        left out, so the PDF is fetched again."""
        if not urls:
            return {}
        cur = self.conn.cursor()
        cur.execute(
            "select distinct on (url) url, sha256, object_key from ingest.raw_objects"
            " where source = %s and url = any(%s) and http_status = 200 and fetched_at > %s"
            " order by url, fetched_at desc",
            (SOURCE, urls, self.now - timedelta(days=REUSE_DAYS)),
        )
        rows = cur.fetchall()
        self.conn.commit()
        held: dict[str, bytes] = {}
        for url, sha, key in rows:
            try:
                body = self.store.get(str(key))
            except Exception:  # missing from the store: fetch it again
                continue
            if hashlib.sha256(body).digest() == bytes(sha):
                held[str(url)] = body
        return held

    def bill_list(self, session: Session) -> list[str]:
        """Every bill id of the session. The page is stored only when it changed."""
        part = self._part("search", endpoints.bill_search(session.code))
        if self.state.search.get(session.identifier) != digest(part.body):
            self._store(f"{session.identifier}/search", part)
            self.state.search[session.identifier] = digest(part.body)
        else:
            self.counts["lists_unchanged"] += 1
        return bill_numbers(part.body)

    def daily(self, session: Session) -> list[str]:
        """The bills today's and yesterday's daily PDFs name, for any PDF new since the last
        poll."""
        named: list[str] = []
        for day in (self.today, self.today - timedelta(days=1)):
            if not session.covers(day):
                continue
            for chamber in CHAMBER_FILES:
                url = endpoints.daily_actions(session.code, chamber, day)
                held = self.state.pdfs.get(url, {})
                resp = self.client.get(
                    url, etag=held.get("etag"), last_modified=held.get("last_modified")
                )
                if resp.status in (304, 404):  # unchanged, or not posted yet
                    continue
                if resp.status != 200:
                    raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
                fresh = {
                    k: v
                    for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified))
                    if v
                }
                part = fast.part_of(f"daily-{chamber}", resp)
                self._store(f"{session.identifier}/daily/{chamber}{day:%m%d}", part)  # raw first
                bills = daily_bills(part.body)
                self.counts["daily_bills"] += len(bills)
                named.extend(bill_key(session.identifier, b) for b in bills)
                self.state.pdfs[url] = fresh
        # Only today's and yesterday's validators are worth keeping.
        keep = {
            endpoints.daily_actions(session.code, c, d)
            for c in CHAMBER_FILES
            for d in (self.today, self.today - timedelta(days=1))
        }
        prefix = f"{endpoints.DOCS}{session.code}/"
        self.state.pdfs = {
            u: v for u, v in self.state.pdfs.items() if not u.startswith(prefix) or u in keep
        }
        return named

    # --- one bill ---------------------------------------------------------------------------

    def bill(self, key: str, kind: RunKind) -> bool | None:
        """Fetch one bill page and, when it changed, its documents, and commit it. Returns
        None when the page is the one already seen, else whether the commit changed the bill.
        Raises on a failure; the caller logs it."""
        session, bill = split_key(key)
        code = endpoints.session_code(session)
        assert code is not None
        url = endpoints.bill_info(code, bill)
        page = self._part("page", url)
        sha = digest(page.body)
        if self.state.seen.get(key) == sha:
            return None
        ids = self._store(key, page)  # raw first (rule 3)
        try:
            info = parse_bill_page(page.body, url)
        except NotABill:
            self.state.seen[key] = sha
            self.counts["skipped"] += 1
            return False
        docs: dict[str, bytes] = {}
        lists = [self._part("docs", u) for u in needed_docs(info)]
        if lists:
            self._store(key, *lists)
            docs.update({p.url: p.body for p in lists})
        wanted = floor_vote_urls(info, docs)
        held = self.stored(wanted)
        if held:
            self.counts["votes_reused"] += len(held)
        docs.update(held)  # stored when first read (rule 3), so not stored again
        votes = [self._part("vote", u) for u in wanted if u not in held]
        if votes:
            self._store(key, *votes)
            docs.update({p.url: p.body for p in votes})
        snap = parse_bill(session, page.body, url, docs)
        done = commit_snapshot(
            self.conn,
            snap,
            run_id=self.run_id,
            run_kind=kind,
            raw_object_id=ids["page"],
            timezone=TZ,
        )
        self.counts["changed" if done.changed else "unchanged"] += 1
        self.counts["events"] += done.recorded
        self.state.seen[key] = sha
        is_settled = settled(info)
        if is_settled and key not in self.state.settled:
            self.state.settled.append(key)
        elif not is_settled and key in self.state.settled:
            self.state.settled.remove(key)
        return done.changed

    def try_bill(self, key: str, kind: RunKind) -> bool:
        """`bill`, with a failure logged instead of raised. Returns whether it succeeded."""
        self.fetched.add(key)
        try:
            result = self.bill(key, kind)
        except fast.FetchFailed as e:
            self.conn.rollback()
            self.counts["failed"] += 1
            self._failed(key, kind, f"FetchFailed: {e}")
            return False
        except Exception as e:  # one bad bill must not stop the run
            self.conn.rollback()
            self.counts["failed"] += 1
            self._failed(key, kind, f"{type(e).__name__}: {e}")
            return False
        if result is None:
            self.counts["same_page"] += 1
        self.state.retry.pop(key, None)
        self.state.quiet.pop(key, None)
        return True

    def _failed(self, key: str, kind: RunKind, error: str) -> None:
        """Retry the bill next run, as the same kind; give up after `RETRY_LIMIT` runs."""
        queue = self.state.quiet if kind == "backfill" else self.state.retry
        queue[key] = queue.get(key, 0) + 1
        if queue[key] >= RETRY_LIMIT:
            queue.pop(key)
            error = f"gave up after {RETRY_LIMIT} runs: {error}"
        self.errors.append({"ref": key, "error": error})

    # --- the two kinds of run -------------------------------------------------------------

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, LA, self.state.cursor())

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            bills: list[str] = []
            for session in self.sessions:
                bills.extend(bill_key(session.identifier, b) for b in self.bill_list(session))
            state.backfill = {"bills": bills, "done": 0}
            self.save()
        todo = list(state.backfill["bills"])
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            for key in todo[done : done + BACKFILL_CHUNK]:
                self.try_bill(key, "backfill")
            done = min(done + BACKFILL_CHUNK, len(todo))
            state.backfill["done"] = done
            self.save()
        state.backfill = None
        state.rotation = {}  # the rotation starts at the top of every session

    def sweep_due(self) -> bool:
        """In session every live run sweeps. Between sessions only the first live start of each
        Central day does (K-420); the other idle starts are the cheap check alone."""
        return self.session or self.state.swept_on != self.today.isoformat()

    def open_sessions(self, sessions: list[Session]) -> list[Session]:
        """The sessions whose bill list can still grow: no end date, or one from yesterday on
        (a daily PDF of yesterday is still read)."""
        since = self.today - timedelta(days=1)
        return [s for s in sessions if s.end is None or s.end >= since]

    def run_live(self) -> None:
        state = self.state
        current = [s for s in self.sessions if s.covers(self.today)]
        rotate = current or self.sessions
        sweep = self.sweep_due()
        if sweep and not self.session:
            state.swept_on = self.today.isoformat()
        listed = rotate if sweep else self.open_sessions(rotate)
        lists: dict[str, list[str]] = {}
        for session in rotate:
            state.enqueue(self.daily(session), front=True)
        for session in listed:
            bills = [bill_key(session.identifier, b) for b in self.bill_list(session)]
            lists[session.identifier] = bills
            state.enqueue(k for k in bills if k not in state.seen)
        tracked = {s.identifier for s in self.sessions}
        # A daily PDF names bills by number; only numbers the bill list holds are fetched.
        known = {k for bills in lists.values() for k in bills}
        if sweep:
            state.queue = [k for k in state.queue if k in known]
        else:  # a list the check did not read leaves its session's queued bills as they were
            state.queue = [k for k in state.queue if k in known or split_key(k)[0] not in lists]

        def spent() -> bool:
            return self.client.requests >= RUN_REQUESTS

        # Bills a backfill could not write stay silent; failed live bills are retried live.
        # Between sessions both wait for the day's sweep (K-420).
        if not sweep:
            self.counts["retries_waiting"] = len(state.quiet) + len(state.retry)
        for key in list(state.quiet) if sweep else []:
            if spent():
                break
            self.try_bill(key, "backfill")
        for key in list(state.retry) if sweep else []:
            if spent():
                break
            if key not in self.fetched:
                self.try_bill(key, "live")
        while state.queue and not spent():
            key = state.queue.pop(0)
            if key in state.settled:
                state.settled.remove(key)  # named again: it may act again (a veto override)
            if key not in self.fetched:
                self.try_bill(key, "live")
        self.counts["queued"] = len(state.queue)

        out = set(state.settled)
        for session in rotate if sweep else []:
            bills = lists[session.identifier]
            turn = [k for k in bills if k not in out]
            self.counts["rotation"] += len(turn)
            if not turn:
                continue
            # Resume after the last bill rotated, in the list's order.
            last = state.rotation.get(session.identifier)
            at = bills.index(last) + 1 if last in bills else 0
            order = [k for k in bills[at:] + bills[:at] if k not in out]
            for key in order:
                if spent():
                    break
                if key not in self.fetched:  # the queue read it a moment ago
                    self.try_bill(key, "live")
                self.counts["rotated"] += 1
                state.rotation[session.identifier] = key
        # Forget the pages of sessions no longer tracked.
        state.seen = {k: v for k, v in state.seen.items() if split_key(k)[0] in tracked}
        state.settled = [k for k in state.settled if split_key(k)[0] in tracked]


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, LA, today)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[list[Session]], None] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked within the idle
    pace). `note` hands the probe the sessions whose daily PDFs and bill lists it watches."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, LA).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("la-legis"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    sessions = tracked_sessions(conn, today)
    if note is not None:
        note(sessions)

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
        return _Run(
            conn, client, store, run_id, kind, now, today, session, state=state, sessions=sessions
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        ctx.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=LA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


class LiveProbe:
    """The cheap check of poll mode (K-762, decision 0726): the two requests a live run makes
    first to learn what changed:

    * the conditional GET of each chamber's Daily Legislative Actions PDF for today and
      yesterday, which answers 304 when unchanged and 404 until the chamber adjourns (the
      missing state, so a posted PDF is a change); and
    * the session's `BillSearch.aspx`, which lists each type's highest bill number and has no
      validators, so its bytes are compared by SHA-256.

    The sessions are the ones the run resolved from `core.sessions` and handed over by `note`
    (decision 0678)."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.sessions: tuple[Session, ...] = ()

    def note(self, sessions: Iterable[Session]) -> None:
        self.sessions = tuple(sessions)

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        urls = [endpoints.bill_search(session.code) for session in self.sessions]
        for session in self.sessions:
            for day in (today, today - timedelta(days=1)):
                if session.covers(day):
                    urls.extend(
                        endpoints.daily_actions(session.code, chamber, day)
                        for chamber in CHAMBER_FILES
                    )
        return self.state.changed(client, urls)


def main(argv: list[str]) -> int:
    probe = LiveProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.la_legis.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store, note=probe.note)
        ),
        probe=probe,
        jurisdiction_id=LA,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
