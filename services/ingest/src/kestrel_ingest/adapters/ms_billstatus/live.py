"""The Mississippi fast adapter's live runner (K-124, decisions 0149, 0150 and 0157).

    python -m kestrel_ingest.adapters.ms_billstatus.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). Each start does one of:

* **Backfill.** With no cursor, the run reads every measure of the watched sessions and writes
  them as a backfill run: no events and no deliveries (AGENTS.md rule 5). Progress is saved
  every few measures, so a stopped backfill resumes where it stopped.
* **Live run** (`ingest.runs.kind` 'live', so events fire) at every start while Mississippi is
  in session: a dated `core.sessions` row covers today, or a change list changed in the last 3
  days by its own DATETIMELASTCHG stamp (an extraordinary session that Open States has not
  dated yet, or an extended regular session). Otherwise at the idle pace (5 minutes, decision
  0477).

A live run polls each watched session's change list, `allmsrs.xml`, with If-Modified-Since. An
unchanged file answers 304 and costs nothing else. A changed one is stored raw, and each measure
whose listed fields (last action, title, document, author, flags) changed since the last run is
read again: its history XML, then each roll call PDF it links to. A roll call PDF already stored
is read back from the raw store instead of the site, so a changed bill costs one request plus
one per new roll call. A roll call link that answers 404 is checked again every 10 minutes for
3 days after its action, and the bill is written again when it posts.

K-273 (decision 0351) keeps a live run to what changed:

* **A history byte for byte the one last written is not written again.** The cursor's `seen`
  keeps, per bill, a digest of the history body its last successful commit read. A history
  fetched for a listing change or for the sweep that matches it is not stored, parsed or
  committed (`history_unchanged`).
* **A small sweep** reads the next SWEEP_IN_SESSION bills of the change lists in bill order
  each live run, so a change the list does not show (a cosponsor added) is caught within about
  a day. Swept bills are written as live.
* **Retries are capped.** A run retries at most RETRY_PER_RUN failed bills, fewest attempts
  first; the rest wait (`retries_waiting`). A bill that failed in the backfill is written as a
  backfill even when the change list shows it changed.
* **Roll calls already stored are looked up in one query a bill**, not one per link.

Between sessions (K-419, decision 0477) an idle start is the cheap check: the conditional GET of
each watched change list (a 304 each when nothing changed), the bills a changed list names, and
any roll call link still waited for. The sweep (SWEEP_OUT_OF_SESSION bills) and the retries of
failed bills run on the first live start of each Central day only (`swept_on`).

The watched sessions are those of the latest year on the site's sessions page, read once a day:
the regular session and any extraordinary session of that year.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ms_billstatus.parse import (
    SESSIONS_URL,
    SOURCE,
    TZ,
    History,
    RollCall,
    ShapeChanged,
    history_url,
    listing_url,
    parse_history,
    parse_listing,
    parse_roll_call,
    parse_sessions,
    session_year,
    snapshot,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.identity import MS
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

RECENT = timedelta(days=3)  # a change list stamped this recently keeps the run in session
VOTE_RECHECK = timedelta(minutes=10)  # how often a roll call link that answered 404 is tried
VOTE_WAIT = timedelta(days=3)  # how long after its action a missing roll call is waited for
BACKFILL_CHUNK = 25  # measures between saved backfill progress
RETRY_PER_RUN = 10  # failed bills retried a run, fewest attempts first
SWEEP_IN_SESSION = 15  # bills swept a live run in session: 4,100 measures in about a day
SWEEP_OUT_OF_SESSION = 100  # bills swept on the first live run of each day out of session


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def regular_dates(year: int) -> tuple[date, date]:
    """A regular session's constitutional dates (Miss. Const. art. 4, sec. 36): it convenes on
    the Tuesday after the first Monday of January and lasts 125 days in the first year of a term
    (2024, 2028) and 90 days in the other years. 2026: January 6 to April 5. The Legislature
    may end early or extend; the run stays live while a change list keeps changing (RECENT)."""
    first = date(year, 1, 1)
    monday = first + timedelta(days=(7 - first.weekday()) % 7)
    start = monday + timedelta(days=1)
    return start, start + timedelta(days=(125 if year % 4 == 0 else 90) - 1)


def ensure_ms(conn: Any, sessions: dict[str, str]) -> None:
    """Mississippi, its two chambers, and each watched session, with `on conflict do nothing`
    so the rows Open States wrote first stay as they are. A regular session gets its
    constitutional dates; an extraordinary session's dates are left for Open States to fill
    (decision 0107)."""
    ensure_state(conn, "ms")
    cur = conn.cursor()
    for ident, name in sorted(sessions.items()):
        regular = ident.isdigit()
        start, end = regular_dates(session_year(ident)) if regular else (None, None)
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
            " on conflict (jurisdiction_id, identifier) do nothing",
            (MS, ident, name or ident, "regular" if regular else "special", start, end),
        )
    conn.commit()


def latest_sessions(found: dict[str, str]) -> dict[str, str]:
    """The sessions of the latest year on the sessions page."""
    if not found:
        return {}
    year = max(session_year(s) for s in found)
    return {s: n for s, n in found.items() if session_year(s) == year}


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('ms-billstatus', Mississippi), as JSON:

    * `sessions`: the watched sessions, identifier -> name.
    * `lists`: per session, the change list's Last-Modified (`lm`), its DATETIMELASTCHG
      (`changed`), and per measure ('HB1') a digest of its listed fields (`digests`).
    * `retry`: per bill key ('2026/HB1'), its failed attempts and whether it failed in the
      backfill (then it is retried as a backfill, silently).
    * `votes`: per bill key, roll call links that answered 404 and the day of their action.
    * `backfill`: the bill keys of the first run and how many are done, until it finishes.
    * `seen`: per bill key, a digest of the history body its last successful commit read.
    * `swept`: the bill key the sweep stopped at.
    * `swept_on`: the Central day of the last out-of-session sweep (K-419).
    * `checked_at` (last finished run) and `daily_on` (last read of the sessions page).
    """

    sessions: dict[str, str] = field(default_factory=dict)
    lists: dict[str, dict[str, Any]] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    votes: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    daily_on: str | None = None
    seen: dict[str, str] = field(default_factory=dict)
    swept: str | None = None
    swept_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            sessions={str(k): str(v) for k, v in (value.get("sessions") or {}).items()},
            lists={str(k): dict(v) for k, v in (value.get("lists") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            votes={str(k): dict(v) for k, v in (value.get("votes") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            daily_on=value.get("daily_on"),
            seen={str(k): str(v) for k, v in (value.get("seen") or {}).items()},
            swept=value.get("swept"),
            swept_on=value.get("swept_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "sessions": self.sessions,
            "lists": self.lists,
            "retry": self.retry,
            "votes": self.votes,
            "checked_at": self.checked_at,
            "daily_on": self.daily_on,
            "seen": self.seen,
            "swept": self.swept,
            "swept_on": self.swept_on,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)

    def recently_changed(self, today: date) -> bool:
        """A watched change list says it was rebuilt within RECENT of today."""
        days = (stamp_day(str(e.get("changed") or "")) for e in self.lists.values())
        return any(d is not None and today - d <= RECENT for d in days)


def stamp_day(stamp: str) -> date | None:
    """The day of a DATETIMELASTCHG stamp: '07/17/2026 at 17:17' -> 2026-07-17."""
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", stamp)
    return date(int(m[3]), int(m[1]), int(m[2])) if m else None


# --- one measure ---------------------------------------------------------------------------------


def stored_bodies(conn: Any, store: RawStore, urls: list[str]) -> dict[str, bytes]:
    """The last stored 200 payload of each of `urls` found in the raw store, in one query."""
    get = getattr(store, "get", None)
    if get is None or not urls:
        return {}
    cur = conn.cursor()
    cur.execute(
        "select distinct on (url) url, object_key from ingest.raw_objects"
        " where url = any(%s) and source = %s and http_status = 200"
        " order by url, fetched_at desc",
        (list(urls), SOURCE),
    )
    rows = cur.fetchall()
    conn.commit()
    out: dict[str, bytes] = {}
    for url, key in rows:
        try:
            out[str(url)] = get(str(key))
        except Exception:  # a store that lost the object: fetch it again
            continue
    return out


def body_digest(body: bytes) -> str:
    """The `seen` digest of a history body."""
    return hashlib.sha256(body).hexdigest()[:16]


def bill_key(session: str, measure: str) -> str:
    return f"{session}/{measure}"


def _split(key: str) -> tuple[str, str, int]:
    session, measure = key.split("/")
    return session, measure[:2], int(measure[2:])


class MississippiAdapter:
    """One measure per ref: its history XML and every roll call PDF it links to."""

    name = SOURCE
    jurisdictions = [MS]

    def __init__(self, client: Any, reuse: Callable[[list[str]], dict[str, bytes]]) -> None:
        self.client = client
        self.reuse = reuse
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.skipped_keys: set[str] = set()  # bills with a roll call that could not be read
        self.reused: dict[str, bytes] = {}  # roll call PDFs read back from the raw store
        self.missing: dict[str, tuple[date, list[str]]] = {}  # key -> (action day, 404 links)
        self.histories: dict[str, History] = {}
        self.prefetched: dict[str, RawPart] = {}  # histories already fetched this run
        self.digests: dict[str, str] = {}  # key -> digest of the history body fetched

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:  # the runner lists the refs
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, key: str) -> RawRef:
        session, bill_type, number = _split(key)
        return RawRef(SOURCE, key, {"session": session, "type": bill_type, "number": number})

    def fetch_history(self, key: str) -> RawPart:
        session, bill_type, number = _split(key)
        return fast.get_part(self.client, "history", history_url(session, bill_type, number))

    def fetch(self, ref: RawRef) -> RawObject:
        session = ref.params["session"]
        history = self.prefetched.pop(ref.key, None) or self.fetch_history(ref.key)
        self.digests[ref.key] = body_digest(history.body)
        parsed = parse_history(history.body, history.url, session)
        parts: list[RawPart] = [history]
        missing: list[str] = []
        stored = self.reuse(parsed.vote_urls)
        for vote_url in parsed.vote_urls:
            body = stored.get(vote_url)
            if body is not None:
                self.reused[vote_url] = body
                continue
            resp = self.client.get(vote_url)
            if resp.status == 404:
                missing.append(vote_url)
                continue
            if resp.status != 200:
                raise FetchFailed(f"{vote_url}: HTTP {resp.status}")
            parts.append(fast.part_of("rollcall", resp))
        if missing:
            day = max(a.acted_on for a in parsed.actions if a.vote_url in missing)
            self.missing[ref.key] = (day, missing)
        else:
            self.missing.pop(ref.key, None)
        self.histories[ref.key] = parsed
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        history = self.histories[raw.ref.key]
        rolls: dict[str, RollCall] = {}
        bodies = {**self.reused, **{p.url: p.body for p in raw.parts if p.name == "rollcall"}}
        for url in history.vote_urls:
            if url not in bodies:
                continue
            try:
                rolls[url] = parse_roll_call(bodies[url], url)
            except ShapeChanged as e:  # one unreadable roll call must not hold the bill back
                self.skipped.append(f"{raw.ref.key}: {e}")
                self.skipped_keys.add(raw.ref.key)
        return [snapshot(history, rolls)]


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    """The shared run context (`fast.RunContext`) with Mississippi's cursor."""

    state: State = field(default_factory=State)
    sweep: int | None = None  # bills swept this run; None: by session

    def adapter(self) -> MississippiAdapter:
        return MississippiAdapter(
            self.client, lambda urls: stored_bodies(self.conn, self.store, urls)
        )

    def commit_refs(
        self, adapter: MississippiAdapter, kind: RunKind, keys: Iterable[str]
    ) -> set[str]:
        """Fetch, store, parse, and commit these measures. Returns the keys that failed. Each
        bill written without error records its history's digest in `seen`."""
        refs = [adapter.ref(k) for k in sorted(keys, key=_order)]
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.errors.extend(result.errors)
        failed = {e["ref"] for e in result.errors}
        for ref in refs:
            digest = adapter.digests.get(ref.key)
            if ref.key in failed or ref.key in adapter.skipped_keys or digest is None:
                self.state.seen.pop(ref.key, None)
            else:
                self.state.seen[ref.key] = digest
        return failed

    def unchanged(
        self, adapter: MississippiAdapter, keys: Iterable[str]
    ) -> tuple[set[str], set[str]]:
        """Fetch each history and drop those byte for byte the one last written (`seen`): they
        are not stored or committed again. Returns the keys to commit (their history kept for
        the commit, so it is not asked for twice) and the keys whose fetch failed."""
        fresh: set[str] = set()
        failed: set[str] = set()
        for key in sorted(keys, key=_order):
            try:
                part = adapter.fetch_history(key)
            except Exception as e:
                self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                failed.add(key)
                continue
            if self.state.seen.get(key) == body_digest(part.body):
                self.counts["history_unchanged"] += 1
                continue
            adapter.prefetched[key] = part
            fresh.add(key)
        return fresh, failed

    # --- the sessions page and the change lists -------------------------------------------------

    def watch(self) -> None:
        """Read the sessions page once a day (and whenever no session is watched yet)."""
        state = self.state
        if state.sessions and state.daily_on == self.today.isoformat():
            return
        try:
            part = fast.get_part(self.client, "sessions", SESSIONS_URL)
            self.sink(RawObject(RawRef(SOURCE, "sessions", {}), (part,)))
            found = latest_sessions(parse_sessions(part.body))
            if not found:
                raise FetchFailed(f"{SESSIONS_URL}: no sessions listed")
        except Exception as e:
            if not state.sessions:
                raise
            self.errors.append({"ref": "sessions", "error": f"{type(e).__name__}: {e}"})
            return
        state.daily_on = self.today.isoformat()
        state.sessions = found
        for gone in set(state.lists) - set(found):
            state.lists.pop(gone)
        for key in [k for k in state.seen if k.split("/")[0] not in found]:
            state.seen.pop(key)

    def poll(self, session: str) -> tuple[list[str], dict[str, Any]] | None:
        """The bill keys whose listed fields changed, and the change list's new cursor entry.
        None when the list is unchanged (304) or not published yet (404)."""
        url = listing_url(session)
        held = self.state.lists.get(session) or {}
        resp = self.client.get(url, last_modified=held.get("lm"))
        if resp.status == 304:
            self.counts["lists_unchanged"] += 1
            return None
        if resp.status == 404 and not held:
            self.counts["lists_not_posted"] += 1
            return None
        if resp.status != 200:
            raise FetchFailed(f"{url}: HTTP {resp.status}")
        part = fast.part_of("listing", resp)
        self.sink(RawObject(RawRef(SOURCE, f"{session}/listing", {}), (part,)))
        listing = parse_listing(resp.body, url)
        self.counts["lists_changed"] += 1
        old = held.get("digests") or {}
        changed = [bill_key(session, m.key) for m in listing.measures if old.get(m.key) != m.digest]
        entry = {
            "lm": resp.last_modified,
            "changed": listing.changed,
            "digests": {m.key: m.digest for m in listing.measures},
        }
        return changed, entry

    # --- backfill --------------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            keys: list[str] = []
            for session in sorted(state.sessions):
                polled = self.poll(session)
                if polled is None:
                    continue
                changed, entry = polled
                state.lists[session] = entry
                keys.extend(changed)
            state.backfill = {"keys": keys, "done": 0}
            save_cursor(self.conn, SOURCE, MS, state.cursor())
        adapter = self.adapter()
        todo = list(state.backfill["keys"])
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for key in self.commit_refs(adapter, "backfill", chunk):
                state.retry[key] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, MS, state.cursor())
        state.backfill = None
        # A roll call not posted yet is waited for even here: its bill was written silently,
        # and the roll call is news when it posts.
        self.note_votes(adapter, set(state.retry))

    # --- live ------------------------------------------------------------------------------------

    def run_live(self) -> None:
        state = self.state
        listed: set[str] = set()
        for session in sorted(state.sessions):
            polled = self.poll(session)
            if polled is None:
                continue
            changed, entry = polled
            state.lists[session] = entry
            listed.update(changed)
        self.counts["bills_changed"] = len(listed)
        posted = self.votes_posted()
        retries = self.due_retries(listed | posted)
        swept = self.sweep_keys(listed | posted | set(state.retry) | set(state.votes))
        adapter = self.adapter()
        # A listed or swept bill whose history is the one last written costs its one request.
        # A bill waiting for a roll call, or failed before, is written whatever its history.
        check = (listed | swept) - posted - set(state.retry) - set(state.votes)
        fresh, unfetched = self.unchanged(adapter, check)
        todo = ((listed | posted | retries) - check) | fresh
        silent = {k for k in todo if state.retry.get(k, {}).get("backfill")}
        self.counts["bills"] = len(todo)
        failed = self.commit_refs(adapter, "live", todo - silent)
        failed |= self.commit_refs(adapter, "backfill", silent)
        failed |= unfetched
        # A swept bill that fails is logged and left for the next turn of the sweep.
        tracked = listed | posted | retries
        for key in (todo & tracked) - failed:
            state.retry.pop(key, None)
        for key in failed & tracked:
            entry = state.retry.get(key, {})
            state.retry[key] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}
        self.note_votes(adapter, failed)

    def due_retries(self, exclude: set[str]) -> set[str]:
        """At most RETRY_PER_RUN failed bills, fewest attempts first, then in bill order. A
        failed bill the change list shows changed is written anyway, outside the cap."""
        waiting = sorted(
            (k for k in self.state.retry if k not in exclude),
            key=lambda k: (int(self.state.retry[k].get("attempts", 0)), _order(k)),
        )
        if not self.sweep_due():
            # Between sessions the retries wait for the day's sweep start (K-419).
            self.counts["retries_waiting"] = len(waiting)
            return set()
        self.counts["retries_waiting"] = max(0, len(waiting) - RETRY_PER_RUN)
        return set(waiting[:RETRY_PER_RUN])

    def sweep_due(self) -> bool:
        """In session, or with a sweep size set, every run sweeps. Between sessions only the
        first live run of each Central day does (K-419): the other idle starts are the cheap
        check alone."""
        return (
            self.session or self.sweep is not None or self.state.swept_on != self.today.isoformat()
        )

    def sweep_keys(self, exclude: set[str]) -> set[str]:
        """The next bills of the change lists after `swept`, in bill order, wrapping round."""
        size = self.sweep
        if size is None:
            if not self.sweep_due():
                return set()
            size = SWEEP_IN_SESSION if self.session else SWEEP_OUT_OF_SESSION
            if not self.session:
                self.state.swept_on = self.today.isoformat()
        keys = sorted(
            (
                bill_key(session, measure)
                for session, entry in self.state.lists.items()
                if session in self.state.sessions
                for measure in entry.get("digests") or {}
            ),
            key=_order,
        )
        if size <= 0 or not keys:
            return set()
        start = 0
        if self.state.swept is not None:
            mark = _order(self.state.swept)
            start = next((i for i, k in enumerate(keys) if _order(k) > mark), 0)
        taken: list[str] = []
        for i in range(len(keys)):
            key = keys[(start + i) % len(keys)]
            if key in exclude:
                continue
            taken.append(key)
            if len(taken) == size:
                break
        if taken:
            self.state.swept = taken[-1]
        self.counts["swept"] = len(taken)
        return set(taken)

    def votes_posted(self) -> set[str]:
        """Bills with a roll call link that answered 404 and now answers 200. Each link is
        tried at most every VOTE_RECHECK, and dropped VOTE_WAIT after its action."""
        posted: set[str] = set()
        for key, entry in sorted(self.state.votes.items()):
            if date.fromisoformat(entry["line_on"]) < self.today - VOTE_WAIT:
                self.state.votes.pop(key)
                self.counts["votes_not_posted"] += 1
                continue
            if self.now - datetime.fromisoformat(entry["checked_at"]) < VOTE_RECHECK:
                continue
            entry["checked_at"] = self.now.isoformat()
            for url in entry["urls"]:
                try:
                    resp = self.client.get(url)
                except Exception as e:
                    self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                    continue
                self.counts["votes_rechecked"] += 1
                if resp.status == 200:
                    # Stored now, so the bill's fetch reads it back instead of asking again.
                    self.sink(
                        RawObject(
                            RawRef(SOURCE, f"{key}/rollcall", {}), (fast.part_of("rollcall", resp),)
                        )
                    )
                    posted.add(key)
        return posted

    def note_votes(self, adapter: MississippiAdapter, failed: set[str]) -> None:
        for key in adapter.histories:
            if key in failed:
                continue
            missing = adapter.missing.get(key)
            if missing is None or missing[0] < self.today - VOTE_WAIT:
                self.state.votes.pop(key, None)
            else:
                self.state.votes[key] = {
                    "line_on": missing[0].isoformat(),
                    "urls": missing[1],
                    "checked_at": self.now.isoformat(),
                }
        self.counts["votes_waiting"] = len(self.state.votes)


def _order(key: str) -> tuple[str, str, int]:
    return _split(key)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    sweep: int | None = None,
    note: Callable[[dict[str, str]], None] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `sweep` sets how many bills a live run sweeps (by default by session). `note` hands the poll
    probe the watched sessions whose change lists it reads."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, MS).value
    state = State.load(cursor)
    if note is not None:
        note(state.sessions)
    session = fast.in_session(conn, MS, today) or state.recently_changed(today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ms-billstatus"),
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
        return _Run(
            conn, client, store, run_id, kind, now, today, session, state=state, sweep=sweep
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        ctx.watch()
        if note is not None:
            note(state.sessions)  # the sessions page is read at most once a day
        if state.sessions:
            ensure_ms(conn, state.sessions)
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, MS, state.cursor())
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=MS,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class ListingsProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of each watched
    session's change list, `allmsrs.xml` (`listing_url`), the request `poll` makes first. The
    site answers If-Modified-Since with 304, so a quiet list costs headers; the probe keeps the
    Last-Modified and SHA-256 in memory. The site's ETag changes on every answer (fixtures
    README), so the probe drops it and sends no If-None-Match, as the run's own `poll` does. A
    list not posted yet (404) is the missing state, not a change. The watched sessions come from
    the run's `note`, which reads the site's sessions page (decision 0678)."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()
        self.sessions: tuple[str, ...] = ()

    def note(self, sessions: dict[str, str]) -> None:
        self.sessions = tuple(sorted(sessions))

    def __call__(self, client: Any) -> bool:
        try:
            return self.state.changed(client, [listing_url(s) for s in self.sessions])
        finally:
            # A request carrying the rotating ETag always gets a 200; only Last-Modified answers
            # 304.
            for held in self.state.validators.values():
                held.pop("etag", None)


def main(argv: list[str]) -> int:
    probe = ListingsProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ms_billstatus.live",
        run=lambda conn, client, store: run_live(conn, client, store, note=probe.note),
        probe=probe,
        jurisdiction_id=MS,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
