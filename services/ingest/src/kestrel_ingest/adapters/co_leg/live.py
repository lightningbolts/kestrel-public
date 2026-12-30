"""The Colorado fast adapter's live runner (K-122, decision 0257).

    python -m kestrel_ingest.adapters.co_leg.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab; off until the owner turns it
on). The change list is the General Assembly's bill search sorted by "Last Action Descending":
25 measures a page, each with its last action's date and text. A poll reads page 1 and keeps
reading while a page is full and its last row is no older than a day before the newest last
action of the previous run, so one poll usually costs one request. A measure whose last action
differs from the one already committed is fetched: its bill page and every vote page it links
that the raw store does not already hold from the last 30 days (`adapter.ColoradoAdapter`,
decision 0341). Every search page and bill payload is stored raw before parsing (rule 3), and
every bill goes through the shared committer (`pipeline.runner.run_refs`).

* **Retries.** A bill that failed is retried on later runs, at most `RETRY_PER_RUN` a run,
  fewest attempts first, so a failure that hits many bills at once (K-254 failed 115) cannot
  make every run fetch all of them again.
* **Sweep.** A change the listing does not show (a vote page posted after the action that
  linked it, a sponsor added) is caught by a slow rotation: each live run also fetches the next
  few committed bills in order (`SWEEP_IN_SESSION`, or `SWEEP_OUT_OF_SESSION` on the first run
  of a Mountain day out of session), costing about one request each since their vote pages are
  read back.

* **Backfill.** With no cursor, the run reads every search page of the watched sessions and
  writes every measure as a backfill run: no events, no deliveries (rule 5). Progress is saved
  every 25 measures, so a stopped backfill resumes.
* **Watched sessions.** The search's session filter lists the sessions newest first. The runner
  watches every session of the newest year ('2026 Regular Session', and an extraordinary
  session of that year when there is one). When a new year's session appears, its measures are
  new, so the live run writes them with events.
* **Sessions.** The runner adds the current year's regular session to `core.sessions` with the
  constitution's dates (second Wednesday of January, 120 days), so polling switches to every
  cron start on the first day. In session the run is due at every start; out of session at the
  idle pace (`fast.is_due`, 5 minutes, decision 0461).
* **Idle starts** (K-419, decision 0477). Between sessions a start is the cheap check: search
  page 1, one request when no last action moved (the site has no conditional GET), and only the
  measures whose last action changed. The 50-bill sweep runs on the first start of a Mountain
  day (`State.swept_on`), not at every start.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.co_leg import hearings
from kestrel_ingest.adapters.co_leg.adapter import ColoradoAdapter
from kestrel_ingest.adapters.co_leg.parse import (
    CO,
    PAGE_SIZE,
    SOURCE,
    TZ,
    Listed,
    parse_bill_id,
    parse_search,
    regular_session_dates,
    search_url,
    session_year,
    stable_digest,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import PoliteClient, Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

ACCEPT = "text/html"  # the site may answer 406 to a request with no Accept header
LOOKBACK = timedelta(days=1)  # how far before the last run's newest action a poll still reads
MAX_PAGES = 12  # a live poll reads at most this many search pages (300 measures)
BACKFILL_CHUNK = 25  # measures between saved backfill progress
REUSE_DAYS = 30  # a vote page fetched this recently is read back from the raw store
RETRY_PER_RUN = 10  # failed bills a live run retries
SWEEP_IN_SESSION = 10  # committed bills each in-session live run fetches again, in rotation
SWEEP_OUT_OF_SESSION = 50  # the same for the one daily run out of session

Filters = tuple[tuple[str, str], ...]


@dataclass
class State:
    """The cursor in ingest.cursors ('co-leg', Colorado), as JSON:

    * `sessions`: the watched session names ('2026 Regular Session').
    * `seen`: per measure ('HB26-1116'), the digest of the last action already committed.
    * `through`: the newest last action date the runs have read.
    * `retry`: per measure, a failed fetch or commit: its digest, attempts, and whether it
      failed in the backfill (a backfill failure is retried silently).
    * `backfill`: the measures of the first run, their digests, and how many are done.
    * `pages`: per search URL, its digest without the per-request form tokens
      (`parse.stable_digest`). A page that has not changed is not stored again (rule 4).
    * `swept`: the last measure the sweep fetched; the next run goes on after it.
    * `swept_on`: the local day of the last out-of-session sweep (once a day, K-419).
    * `checked_at`: the last finished run.
    """

    sessions: list[str] = field(default_factory=list)
    seen: dict[str, str] = field(default_factory=dict)
    through: str | None = None
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    pages: dict[str, str] = field(default_factory=dict)
    swept: str | None = None
    swept_on: str | None = None
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            sessions=[str(s) for s in value.get("sessions") or []],
            seen={str(k): str(v) for k, v in (value.get("seen") or {}).items()},
            through=value.get("through"),
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            pages={str(k): str(v) for k, v in (value.get("pages") or {}).items()},
            swept=value.get("swept"),
            swept_on=value.get("swept_on"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "sessions": self.sessions,
            "seen": self.seen,
            "through": self.through,
            "retry": self.retry,
            "pages": self.pages,
            "swept": self.swept,
            "swept_on": self.swept_on,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def watched(choices: tuple[str, ...]) -> list[str]:
    """The sessions of the newest year in the search's session filter, in its order."""
    newest = max(session_year(c) for c in choices)
    return [c for c in choices if session_year(c) == newest]


# --- sessions ------------------------------------------------------------------------------------


def ensure_regular_session(conn: Any, year: int) -> None:
    """The year's regular session, with the constitution's dates, unless it is stored already
    (the Open States runner may have added it first; that row stays as it is)."""
    start, end = regular_session_dates(year)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (CO, f"{year}A", f"{year} Regular Session", start, end),
    )
    conn.commit()


def ensure_session(conn: Any, row: Listed) -> None:
    """The session a listed measure belongs to: a regular session with its dates, an
    extraordinary session ('2025B') with none, since its length is not fixed."""
    bill = parse_bill_id(row.bill_id)
    if not bill.letter:
        ensure_regular_session(conn, bill.year)
        return
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'special', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (CO, bill.session_identifier, row.session_name),
    )
    conn.commit()


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    extra: Filters = ()
    sweep: int | None = None  # bills the sweep fetches this run; None: by session

    def stored(self, urls: list[str]) -> dict[str, bytes]:
        """The bodies the raw store holds for these vote pages, from their newest 200 in the
        last `REUSE_DAYS`. A body that cannot be read or does not match its hash is left out,
        so the page is fetched again."""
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
                body = self.store.get(key)
            except Exception:  # missing from the store: fetch it again
                continue
            if hashlib.sha256(body).digest() == bytes(sha):
                held[url] = body
        return held

    def page(self, sessions: list[str], n: int) -> Any:
        url = search_url(sessions, n, self.extra)
        part = fast.get_part(self.client, f"search-{n}", url)
        stable = stable_digest(part.body)
        if self.state.pages.get(url) == stable:
            # The same page as one already stored, but for its form tokens: nothing to keep.
            self.counts["search_pages_unchanged"] += 1
        else:
            key = f"search/{'+'.join(sessions) or 'all'}/{self.now.isoformat()}/{n}"
            self.sink(RawObject(RawRef(SOURCE, key, {}), (part,)))  # raw first (rule 3)
            self.state.pages[url] = stable
        return parse_search(part.body)

    def listing(self, *, whole: bool) -> dict[str, Listed]:
        """The measures the search shows, newest last action first: every page when `whole`,
        else the pages a poll needs. Switches the watched sessions when a newer year appears."""
        state = self.state
        found = self.page(state.sessions, 1)
        wanted = watched(found.sessions)
        if wanted != state.sessions:
            self.counts["session_switches"] += 1
            state.sessions = wanted
            found = self.page(wanted, 1)
        floor = None
        if state.through and not whole:
            floor = date.fromisoformat(state.through) - LOOKBACK
        rows: dict[str, Listed] = {}
        n = 1
        while True:
            for row in found.rows:
                rows.setdefault(row.bill_id, row)
            self.counts["search_pages"] += 1
            last = found.rows[-1].last_action_on if found.rows else None
            if len(found.rows) < PAGE_SIZE or n * PAGE_SIZE >= found.total:
                break
            if not whole:
                if floor is None or last is None or last < floor:
                    break
                if n >= MAX_PAGES:
                    self.errors.append({"ref": "search", "error": f"stopped after {n} pages"})
                    break
            n += 1
            found = self.page(state.sessions, n)
        return rows

    def commit(self, kind: RunKind, rows: dict[str, Listed], ids: list[str]) -> set[str]:
        """Fetch, store, parse, and commit these measures. Returns the ids that failed."""
        if not ids:
            return set()
        adapter = ColoradoAdapter(self.client, self.today, self.stored)
        for bill_id in ids:
            if bill_id in rows:
                ensure_session(self.conn, rows[bill_id])
        refs = [adapter.ref(b) for b in ids]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        if adapter.reused:
            self.counts["votes_reused"] += adapter.reused
        self.errors.extend(result.errors)
        # A vote page that could not be read fails only that vote (K-254): the bill is
        # committed without it, and the run logs it so the shape change is seen.
        for line in adapter.skipped:
            self.counts["votes_unread"] += 1
            ref, _, error = line.partition(" ")
            self.errors.append({"ref": f"{ref} vote", "error": error})
        return {e["ref"] for e in result.errors}

    def settle(
        self, ids: list[str], failed: set[str], digests: dict[str, str], silent: bool
    ) -> None:
        state = self.state
        for bill_id in ids:
            if bill_id in failed:
                old = state.retry.get(bill_id, {})
                state.retry[bill_id] = {
                    "digest": digests.get(bill_id, old.get("digest", "")),
                    "attempts": int(old.get("attempts", 0)) + 1,
                    "backfill": silent,
                }
            else:
                state.retry.pop(bill_id, None)
                if bill_id in digests:
                    state.seen[bill_id] = digests[bill_id]

    def advance(self, rows: dict[str, Listed]) -> None:
        dates = [r.last_action_on for r in rows.values() if r.last_action_on]
        if dates:
            newest = max(dates).isoformat()
            if self.state.through is None or newest > self.state.through:
                self.state.through = newest

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            rows = self.listing(whole=True)
            self.advance(rows)
            state.backfill = {
                "bills": list(rows),
                "digests": {b: r.digest for b, r in rows.items()},
                "sessions": {b: r.session_name for b, r in rows.items()},
                "done": 0,
            }
            save_cursor(self.conn, SOURCE, CO, state.cursor())
        todo = [str(b) for b in state.backfill["bills"]]
        digests = {str(k): str(v) for k, v in state.backfill["digests"].items()}
        names = state.backfill.get("sessions") or {}
        rows = {b: Listed(b, str(names.get(b, "")), None, "") for b in todo if names.get(b)}
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            failed = self.commit("backfill", rows, chunk)
            self.settle(chunk, failed, digests, silent=True)
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, CO, state.cursor())
        state.backfill = None

    def live(self) -> None:
        state = self.state
        rows = self.listing(whole=False)
        # A measure that failed with the last action it still shows is a retry, not a change:
        # it waits its turn under the cap, and one that failed in the backfill stays silent.
        changed = [
            b
            for b, r in rows.items()
            if state.seen.get(b) != r.digest and state.retry.get(b, {}).get("digest") != r.digest
        ]
        self.counts["bills_listed"] = len(rows)
        self.counts["bills_changed"] = len(changed)
        waiting = sorted(
            (b for b in state.retry if b not in changed),
            key=lambda b: (int(state.retry[b].get("attempts", 0)), b),
        )
        retry = waiting[:RETRY_PER_RUN]
        if len(waiting) > len(retry):
            self.counts["retries_waiting"] = len(waiting) - len(retry)
        silent = [b for b in retry if state.retry[b].get("backfill")]
        loud = changed + [b for b in retry if b not in silent]
        digests = {b: r.digest for b, r in rows.items()}
        for b in retry:
            digests.setdefault(b, str(state.retry[b].get("digest", "")))
        self.counts["bills"] = len(loud) + len(silent)
        failed = self.commit("live", rows, loud)
        self.settle(loud, failed, digests, silent=False)
        failed = self.commit("backfill", rows, silent)
        self.settle(silent, failed, digests, silent=True)
        self.sweep_bills(set(loud) | set(silent) | set(state.retry))
        self.advance(rows)

    def sweep_bills(self, skip: set[str]) -> None:
        """Fetch the next committed bills after `state.swept`, in order, wrapping round. A
        failure is logged and left to the next turn of the rotation, not retried."""
        size = self.sweep
        day = self.today.isoformat()
        if size is None:
            if self.session:
                size = SWEEP_IN_SESSION
            elif self.state.swept_on != day:
                # Out of session the sweep is daily (K-419): the other idle starts are the
                # one-request check of the listing.
                size = SWEEP_OUT_OF_SESSION
                self.state.swept_on = day
            else:
                size = 0
        pool = sorted(b for b in self.state.seen if b not in skip)
        if size <= 0 or not pool:
            return
        after = self.state.swept or ""
        start = next((i for i, b in enumerate(pool) if b > after), 0)
        picked = (pool[start:] + pool[:start])[:size]
        self.counts["bills_swept"] = len(picked)
        self.commit("live", {}, picked)
        self.state.swept = picked[-1]


def run(
    conn: Any,
    client: Any,
    store: RawStore,
    now: datetime | None = None,
    *,
    extra: Filters = (),
    sweep: int | None = None,
) -> RunResult | None:
    """One cron start. `extra` narrows the search (tests use the recorded memorial search);
    `sweep` sets how many bills the sweep fetches (None: `SWEEP_IN_SESSION`, or out of session
    `SWEEP_OUT_OF_SESSION` on the day's first run and none after)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    ensure_regular_session(conn, today.year)
    cursor = load_cursor(conn, SOURCE, CO).value
    state = State.load(cursor)
    session = fast.in_session(conn, CO, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("co-leg"),
    ):
        return None
    kind: RunKind = "backfill" if not cursor or state.backfill is not None else "live"

    def make_context(
        conn: Any,
        client: fast.CountingClient,
        store: RawStore,
        run_id: int,
        kind: RunKind,
        now: datetime,
        today: date,
        session: bool,
    ) -> _Run:
        return _Run(
            conn,
            client,
            store,
            run_id,
            kind,
            now,
            today,
            session,
            state=state,
            extra=extra,
            sweep=sweep,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, CO, state.cursor())

    return fast.run_cycle(
        conn,
        client,
        store,
        source=SOURCE,
        jurisdiction_id=CO,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class _Stable:
    """A client whose bodies are the page's stable digest: its bytes without the CSRF token the
    site sends with every answer (`parse.stable_digest`). The probe then compares the page, not
    the token."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def get(self, url: str, **kw: Any) -> Response:
        resp: Response = self.client.get(url, **kw)
        return replace(resp, body=stable_digest(resp.body).encode())


class SearchProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the bill
    search's first page, compared by its stable digest because the site moves its ETag and
    CSRF token on every answer. The watched sessions come from the search's own filter through
    the adapter's `watched` helper, exactly as the run picks them (decision 0678); they are
    re-read once a local day, so a new year's session is seen without a restart."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None
        self.sessions: list[str] = []

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        changed = self.day is not None and today != self.day
        if self.day != today or not self.sessions:
            self.day = today
            # The filter's choices are on the unfiltered page; `watched` keeps the newest year.
            part = fast.get_part(client, "search-1", search_url([], 1))
            self.sessions = watched(parse_search(part.body).sessions)
            self.state.check(_Stable(client), search_url(self.sessions, 1))
            return changed
        return self.state.check(_Stable(client), search_url(self.sessions, 1))


def _run_live(conn: Any, client: PoliteClient, store: RawStore) -> RunResult | None:
    client.accept = ACCEPT
    result = run(conn, client, store)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.co_leg.live",
        run=_run_live,
        probe=SearchProbe(),
        jurisdiction_id=CO,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
