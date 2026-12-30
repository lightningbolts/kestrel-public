"""The Florida fast adapter's live runner (K-128, decision 0168).

    python -m kestrel_ingest.adapters.fl_flhouse.live
    python -m kestrel_ingest.adapters.fl_flhouse.live --fill-casts [--dry-run]

Cron starts it every 10 minutes under `flock -n` (infra/cron/crontab, off until the owner turns
it on). In session it runs at every start; out of session once a day (decision 0149, section 1).

Every bill is read from its House page (`parse.read_bill_page`), at 1 request per second:
flhouse.gov sets no Crawl-delay. The House site numbers bill pages with one rising `BillId` for
every session, and has no list it allows us to read (`bills.aspx` is disallowed). So:

* **New bills.** Each run reads the ids past the highest one seen (`frontier`) until
  `MISS_LIMIT` in a row name no bill. A new bill is committed, and its key is mapped to its id.
* **Backfill.** With no cursor the run starts the walk at `START_ID`, the first bill of the 2027
  session (recorded 2026-11-26), and writes every bill it finds as a backfill: no events, no
  deliveries (rule 5). Progress is saved every `CHUNK` ids, so a stopped backfill resumes. It
  ends by reading the citators, so the first live run alerts only on real differences.
* **The day's calendars and agendas.** A bill whose history puts it on a floor calendar or a
  committee agenda for today or yesterday ('Bill added to Special Order Calendar (4/29/2026)',
  'On Committee agenda-- Rules, 04/28/26, ...'), or whose last action put it on a calendar or an
  agenda in the last `WAITING_DAYS` days, is read at every run (target 30 minutes).
* **Everything else.** The Online Sunshine citators of each open session (`senhist.pdf`,
  `hsehist.pdf`) are read with a conditional GET. When one changed, every bill whose block of
  text changed is read again (target 1 hour; the citators are rebuilt a few times a day).

A page is stored raw before it is parsed (rule 3), unless its bytes are the ones this id's page
had when it was last stored (`stored`): the walk's misses past the frontier and a calendared
bill read every run are then not stored again (K-290, decision 0368). When the page says the
same as at the last commit, nothing else is read; otherwise its floor vote pages are read, and
the bill goes through the shared committer. A floor vote page or a House committee vote page
(`billvote.aspx`, decision 0428) this source stored in the last `REUSE_DAYS` is read back from
the raw store, since a roll call does not change once taken; only a new one is fetched and
stored.

`--fill-casts` is the one-time reload of decision 0428, a `backfill` run (no events, no
deliveries): it walks the BillIds from `FILL_START` (the 2026 Regular Session's first bills) to
the frontier and commits every bill that has a House roll call stored without casts (Open
States' counts-only copies of the committee votes) or that this adapter holds, when its page
links committee votes. The named copy takes over the counts-only one (decision 0014). Progress
is saved every `CHUNK` ids, so a stopped fill resumes, and a finished fill reads nothing again.
`--dry-run` counts the bills and fetches nothing.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.fl_flhouse import hearings
from kestrel_ingest.adapters.fl_flhouse.parse import (
    FL,
    SOURCE,
    TZ,
    BillPage,
    CommitteeVote,
    FloorVote,
    bill_url,
    citator_bills,
    citator_url,
    named_days,
    read_bill_page,
    read_committee_vote,
    read_floor_vote,
    snapshot,
    waiting_since,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

# The first bill page of the 2027 Regular Session (SB 12, filed 2026-08-07), found on
# 2026-11-26. Ids below it belong to sessions Open States has already loaded.
START_ID = 84455
MISS_LIMIT = 5  # ids in a row with no bill that end a walk; filed bills leave no longer gaps
CHUNK = 25  # ids between saved backfill progress
WAITING_DAYS = 14  # how long a bill waits on a calendar or an agenda before it is read normally
OPEN_GRACE = timedelta(days=7)  # a session's citators are read this long after it ends
RETRY_LIMIT = 5
REUSE_DAYS = 30  # a floor vote page stored this recently is read back, not fetched again
# The first BillIds of the 2026 Regular Session (SB 194 of 2026 is 82700; 82500 is still a 2025
# resolution), where `--fill-casts` starts its walk (decision 0428).
FILL_START = 82500

# Florida's regular sessions by year (Art. III, s. 3(b), Fla. Const.: odd years convene on the
# first Tuesday after the first Monday in March, even years in January, for 60 days). A dated
# row is what tells `fast.in_session` the Legislature sits; Open States writes the same dates.
FL_REGULAR_SESSIONS: dict[str, tuple[date, date]] = {
    "2027": (date(2027, 3, 2), date(2027, 4, 30)),
}


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('fl-flhouse', Florida), as JSON:

    * `frontier`: the next BillId to try; `ids`: per bill key ('2026D/HB 1'), its BillId.
    * `pages`: per bill key, the digest of the page at its last commit.
    * `stored`: per BillId, the SHA-256 (first 16 hex) of the page bytes last stored raw.
    * `cited`: per bill key, the digest of its block in the last citator read.
    * `validators`: per citator URL, its ETag and Last-Modified.
    * `watch`: per bill key, the calendar and agenda days its history names and the day it began
      to wait on a calendar or an agenda.
    * `retry`: per bill key, the runs that failed it; `quiet`: those that failed in the
      backfill, written quietly when they are retried.
    * `backfill`: present until the first run finishes; `checked_at`: the last finished run.
    * `fill`: the `--fill-casts` walk: the next BillId (`next`), and `done` once it reached the
      frontier (decision 0428).
    """

    frontier: int = START_ID
    ids: dict[str, int] = field(default_factory=dict)
    pages: dict[str, str] = field(default_factory=dict)
    stored: dict[str, str] = field(default_factory=dict)
    cited: dict[str, str] = field(default_factory=dict)
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    watch: dict[str, dict[str, Any]] = field(default_factory=dict)
    retry: dict[str, int] = field(default_factory=dict)
    quiet: list[str] = field(default_factory=list)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    fill: dict[str, Any] | None = None

    @classmethod
    def load(cls, value: dict[str, Any], start_id: int = START_ID) -> State:
        return cls(
            frontier=int(value.get("frontier", start_id)),
            ids={str(k): int(v) for k, v in (value.get("ids") or {}).items()},
            pages={str(k): str(v) for k, v in (value.get("pages") or {}).items()},
            stored={str(k): str(v) for k, v in (value.get("stored") or {}).items()},
            cited={str(k): str(v) for k, v in (value.get("cited") or {}).items()},
            validators={str(k): dict(v) for k, v in (value.get("validators") or {}).items()},
            watch={str(k): dict(v) for k, v in (value.get("watch") or {}).items()},
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            quiet=[str(k) for k in value.get("quiet") or []],
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            fill=value.get("fill"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "frontier": self.frontier,
            "ids": self.ids,
            "pages": self.pages,
            "stored": self.stored,
            "cited": self.cited,
            "validators": self.validators,
            "watch": self.watch,
            "retry": self.retry,
            "quiet": self.quiet,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        if self.fill is not None:
            value["fill"] = self.fill
        return Cursor(value)


def on_calendar(entry: dict[str, Any], today: date) -> bool:
    """A bill on today's (or yesterday's) floor calendar or committee agenda, or one waiting on
    a calendar or an agenda since at most WAITING_DAYS ago."""
    days = [date.fromisoformat(d) for d in entry.get("days") or []]
    if any(today - timedelta(days=1) <= d <= today for d in days):
        return True
    waiting = entry.get("waiting")
    return waiting is not None and today - date.fromisoformat(waiting) <= timedelta(
        days=WAITING_DAYS
    )


def watch_entry(snap: BillSnapshot) -> dict[str, Any]:
    waiting = waiting_since(snap)
    return {
        "days": [d.isoformat() for d in named_days(snap)],
        "waiting": None if waiting is None else waiting.isoformat(),
    }


# --- sessions ------------------------------------------------------------------------------------


def ensure_session(conn: Any, identifier: str) -> None:
    """Florida, its chambers, and one numbering session ('2027', '2026D'), as Open States names
    them (decision 0144): written only when missing, so Open States' own rows stay."""
    ensure_state(conn, "fl")
    special = len(identifier) > 4
    name = (
        f"{identifier[:4]} Special Session {identifier[4:]}"
        if special
        else f"{identifier} Regular Session"
    )
    start, end = FL_REGULAR_SESSIONS.get(identifier, (None, None))
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (FL, identifier, name, "special" if special else "regular", start, end),
    )
    conn.commit()


def session_ends(conn: Any) -> dict[str, date | None]:
    cur = conn.cursor()
    cur.execute("select identifier, end_date from core.sessions where jurisdiction_id = %s", (FL,))
    rows = {str(r[0]): r[1] for r in cur.fetchall()}
    conn.commit()
    return rows


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    """The shared run context with Florida's cursor."""

    state: State = field(default_factory=State)
    ends: dict[str, date | None] = field(default_factory=dict)
    raw_ids: dict[int, int] = field(default_factory=dict)  # BillId -> its page's raw object
    unstored: dict[int, RawPart] = field(default_factory=dict)  # pages read but not stored

    def _part(self, name: str, url: str) -> RawPart:
        return fast.get_part(self.client, name, url)

    def _ended(self, session: str) -> bool:
        end = self.ends.get(session)
        return end is not None and end < self.today

    def _sink_page(self, bill_id: int, part: RawPart) -> None:
        ids = self.sink(RawObject(RawRef(SOURCE, f"id/{bill_id}", {}), (part,)))
        self.raw_ids[bill_id] = ids["bill"]
        self.state.stored[str(bill_id)] = part.sha256.hex()[:16]

    def read_page(self, bill_id: int) -> tuple[RawPart, BillPage | None]:
        """One bill page, stored raw before it is parsed (rule 3). Bytes this id's page had
        when it was last stored are stored already, so they are parsed without storing."""
        part = self._part("bill", bill_url(bill_id))
        if self.state.stored.get(str(bill_id)) == part.sha256.hex()[:16]:
            self.counts["pages_not_stored"] += 1
            self.unstored[bill_id] = part
        else:
            self._sink_page(bill_id, part)
        return part, read_bill_page(part.body, bill_id)

    def stored_votes(self, urls: list[str]) -> dict[str, bytes]:
        """The bodies the raw store holds for these floor vote pages, from their newest 200
        in the last `REUSE_DAYS`. A body that cannot be read or does not match its SHA-256 is
        left out, so the page is fetched again."""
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
        for url, sha, obj in rows:
            try:
                body = self.store.get(str(obj))
            except Exception:  # missing from the store: fetch it again
                continue
            if hashlib.sha256(body).digest() == bytes(sha):
                held[str(url)] = body
        return held

    def commit(self, page: BillPage, kind: RunKind) -> None:
        """Read the page's floor and committee votes (stored raw, or read back from the raw
        store), then commit the bill."""
        key = page.name.key
        if page.bill_id in self.unstored and page.bill_id not in self.raw_ids:
            # The commit names the page's raw object: one is written for this read.
            self._sink_page(page.bill_id, self.unstored.pop(page.bill_id))
        floor: dict[int, FloorVote] = {}
        held = self.stored_votes(
            [v.url for v in page.votes] + [v.url for v in page.committee_votes]
        )
        if held:
            self.counts["votes_reused"] += len(held)
        fetched = {
            v.url: self._part(f"vote-{v.vote_id}", v.url) for v in page.votes if v.url not in held
        }
        committee_parts = {
            v.url: self._part(f"committee-vote-{v.vote_id}", v.url)
            for v in page.committee_votes
            if v.url not in held
        }
        if fetched or committee_parts:
            parts = (*fetched.values(), *committee_parts.values())
            self.sink(RawObject(RawRef(SOURCE, f"{key}/votes", {}), parts))
        self.counts["committee_votes_fetched"] += len(committee_parts)
        bodies = {**held}
        bodies.update({url: p.body for url, p in (*fetched.items(), *committee_parts.items())})
        for v in page.votes:
            floor[v.vote_id] = read_floor_vote(bodies[v.url])
        committee: dict[int, CommitteeVote] = {
            v.vote_id: read_committee_vote(bodies[v.url]) for v in page.committee_votes
        }
        if page.name.session not in self.ends:
            ensure_session(self.conn, page.name.session)
            self.ends = session_ends(self.conn)
        snap = snapshot(
            page, floor, session_ended=self._ended(page.name.session), committee_votes=committee
        )
        done = commit_snapshot(
            self.conn,
            snap,
            run_id=self.run_id,
            run_kind=kind,
            raw_object_id=self.raw_ids.get(page.bill_id),
            timezone=TZ,
        )
        self.counts["changed" if done.changed else "unchanged"] += 1
        self.counts["events"] += done.recorded
        self.state.pages[key] = page.digest
        self.state.watch[key] = watch_entry(snap)
        if not self.state.watch[key]["days"] and self.state.watch[key]["waiting"] is None:
            self.state.watch.pop(key)

    def guarded(self, ref: str, work: Any) -> bool:
        try:
            work()
            return True
        except Exception as e:  # one bad bill must not stop the run
            self.conn.rollback()
            self.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
            return False

    # --- the walk over new ids ---------------------------------------------------------------

    def walk(self, kind: RunKind) -> None:
        """Read ids from the frontier until MISS_LIMIT in a row name no bill. The frontier moves
        past the last bill found, so a bill filed into a gap is still found next time. A page
        that cannot be read or parsed stops the walk at that id, to be tried again next run."""
        state = self.state
        misses = 0
        bill_id = state.frontier
        while misses < MISS_LIMIT:
            try:
                _, page = self.read_page(bill_id)
            except Exception as e:
                self.conn.rollback()
                self.errors.append({"ref": f"id/{bill_id}", "error": f"{type(e).__name__}: {e}"})
                break
            bill_id += 1
            if page is None:
                misses += 1
                continue
            misses = 0
            state.frontier = bill_id
            if page.name.organization:
                self.counts["organization_skipped"] += 1
                continue
            key = page.name.key
            state.ids[key] = page.bill_id
            self.counts["bills_found"] += 1
            if not self.guarded(key, lambda page=page: self.commit(page, kind)):
                self.failed(key, kind)
            if kind == "backfill" and (bill_id - START_ID) % CHUNK == 0:
                save_cursor(self.conn, SOURCE, FL, state.cursor())
        self.counts["frontier"] = state.frontier
        known = {str(i) for i in state.ids.values()}
        state.stored = {
            k: v for k, v in state.stored.items() if k in known or int(k) >= state.frontier
        }

    def failed(self, key: str, kind: RunKind) -> None:
        """Count a failed bill for the next runs. One that failed in the backfill is written
        quietly when it is retried, so its history never alerts (rule 5)."""
        state = self.state
        state.retry[key] = state.retry.get(key, 0) + 1
        if kind == "backfill" and key not in state.quiet:
            state.quiet.append(key)
        if state.retry[key] >= RETRY_LIMIT:
            state.retry.pop(key)
            if key in state.quiet:
                state.quiet.remove(key)
            self.errors.append({"ref": key, "error": f"gave up after {RETRY_LIMIT} runs"})

    # --- the citators ------------------------------------------------------------------------

    def open_sessions(self) -> list[str]:
        sessions = {k.split("/")[0] for k in self.state.ids}
        out = []
        for s in sorted(sessions):
            end = self.ends.get(s)
            if end is None or end >= self.today - OPEN_GRACE:
                out.append(s)
        return out

    def citators(self) -> set[str]:
        """Bills whose block changed in a citator that changed. A citator that fails is an
        error; its bills wait for the next run."""
        changed: set[str] = set()
        for session in self.open_sessions():
            for chamber in ("senhist", "hsehist"):
                url = citator_url(session, chamber)
                try:
                    part = fast.fetch_if_changed(self.client, chamber, url, self.state.validators)
                except Exception as e:
                    self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                    continue
                if part is None:
                    self.counts["citators_unchanged"] += 1
                    continue
                self.sink(
                    RawObject(RawRef(SOURCE, f"{session}/{chamber}/{self.today}", {}), (part,))
                )
                try:
                    blocks = citator_bills(part.body, session)
                except Exception as e:
                    self.state.validators.pop(url, None)  # read it again next run
                    self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                    continue
                self.counts["citators_read"] += 1
                for key, digest in blocks.items():
                    if self.state.cited.get(key) != digest:
                        changed.add(key)
                    self.state.cited[key] = digest
        return changed

    # --- backfill and live -------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            state.backfill = {"started": self.now.isoformat()}
            save_cursor(self.conn, SOURCE, FL, state.cursor())
        self.walk("backfill")
        self.citators()  # the digests the first live run compares with
        state.backfill = None

    def live(self) -> None:
        state = self.state
        self.walk("live")
        cited = self.citators()
        calendared = {k for k, e in state.watch.items() if on_calendar(e, self.today)}
        retry = set(state.retry)
        wanted = (cited | calendared | retry) & set(state.ids)
        self.counts["bills_cited"] = len(cited)
        self.counts["bills_calendared"] = len(calendared)
        self.counts["citator_unmapped"] = len(cited - set(state.ids))
        for key in sorted(wanted, key=_order):
            self.refresh(key)

    def refresh(self, key: str) -> None:
        """Read one known bill's page; commit it only when the page says something new."""
        state = self.state
        bill_id = state.ids[key]
        kind: RunKind = "backfill" if key in state.quiet else "live"

        def one() -> None:
            _, page = self.read_page(bill_id)
            if page is None or page.name.key != key:
                raise fast.FetchFailed(f"BillId {bill_id} no longer names {key}")
            self.counts["bills_read"] += 1
            if state.pages.get(key) == page.digest and key not in state.retry:
                self.counts["pages_unchanged"] += 1
                return
            self.commit(page, kind)

        if self.guarded(key, one):
            state.retry.pop(key, None)
            if key in state.quiet:
                state.quiet.remove(key)
        else:
            self.failed(key, kind)


# --- the committee casts reload (decision 0428) -------------------------------------------------

# Florida bills with a House roll call stored without casts, by session, type and number.
_CASTLESS = (
    "select distinct s.identifier, b.bill_type, b.base_number from core.votes v"
    " join core.bills b on b.id = v.bill_id join core.sessions s on s.id = b.session_id"
    " where b.jurisdiction_id = %s and v.chamber_id = 'fl-lower' and v.removed_at is null"
    " and v.record_kind = 'roll_call'"
    " and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)"
)


def castless(conn: Any) -> set[str]:
    """Bill keys ('2026/HB 967') with a House roll call stored without casts."""
    cur = conn.cursor()
    cur.execute(_CASTLESS, (FL,))
    rows = cur.fetchall()
    conn.commit()
    return {f"{s} {t} {int(n)}".replace(" ", "/", 1) for s, t, n in rows}


def fill_walk(state: State) -> range:
    """The BillIds `--fill-casts` still reads."""
    fill = state.fill or {}
    if fill.get("done"):
        return range(0)
    return range(int(fill.get("next", FILL_START)), state.frontier)


def fill_casts(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    start: int | None = None,
) -> RunResult:
    """Walk the BillIds from `FILL_START` (or `start`, for the tests) to the frontier as a
    `backfill` run, and commit, with its committee votes, every bill whose page links House
    committee votes and that either has a House roll call stored without casts or is one this
    adapter holds. Other pages are read only (and stored raw, rule 3)."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, FL).value
    state = State.load(cursor)
    if not cursor or state.backfill is not None:
        raise RuntimeError(f"{SOURCE}: the first backfill has not finished; run the adapter first")
    if start is not None and state.fill is None:
        state.fill = {"next": start}
    session = fast.in_session(conn, FL, today)
    ends = session_ends(conn)
    wanted = castless(conn)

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
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state, ends=ends)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        walk = fill_walk(state)
        ctx.counts["ids"] = len(walk)
        held = set(state.ids)
        for bill_id in walk:
            try:
                _, page = ctx.read_page(bill_id)
            except Exception as e:  # tried again by the next fill, from this id
                ctx.conn.rollback()
                ctx.errors.append({"ref": f"id/{bill_id}", "error": f"{type(e).__name__}: {e}"})
                break
            if page is not None and page.committee_votes and not page.name.organization:
                key = page.name.key
                if key in wanted or key in held:
                    ctx.counts["bills_filled"] += 1
                    if not ctx.guarded(key, lambda page=page: ctx.commit(page, "backfill")):
                        ctx.counts["bills_failed"] += 1
                    if key not in held:
                        # A bill of a session the live runs do not follow: nothing to watch.
                        state.pages.pop(key, None)
                        state.watch.pop(key, None)
            state.fill = {"next": bill_id + 1}
            if (bill_id + 1) % CHUNK == 0:
                save_cursor(conn, SOURCE, FL, state.cursor())
        else:
            state.fill = {"next": state.frontier, "done": True}
        save_cursor(conn, SOURCE, FL, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=FL,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def _order(key: str) -> tuple[str, str, int]:
    session, name = key.split("/")
    bill_type, number = name.split(" ")
    return session, bill_type, int(number)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    start_id: int = START_ID,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `start_id` lets the tests start the first walk at a recorded session's first bill."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, FL).value
    state = State.load(cursor, start_id)
    ensure_state(conn, "fl")
    for identifier in FL_REGULAR_SESSIONS:
        ensure_session(conn, identifier)
    session = fast.in_session(conn, FL, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("fl-flhouse"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    ends = session_ends(conn)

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
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state, ends=ends)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, FL, state.cursor())
        ctx.counts["retry"] = len(state.retry)
        ctx.counts["watched"] = len(state.watch)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=FL,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


# --- command line ------------------------------------------------------------------------------


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


# K-762 (decision 0726): no poll probe. The citator is rebuilt about once a day, and the real
# signal is each calendared bill's billsdetail.aspx page, which has no cheap change check. It
# keeps its 10-minute cron line.
def main(argv: list[str]) -> int:
    module = "kestrel_ingest.adapters.fl_flhouse.live"
    if argv[:1] != ["--fill-casts"]:
        return fast.main(
            argv,
            source=SOURCE,
            module=module,
            run=lambda conn, client, store: _with_hearings(
                conn, client, store, run_live(conn, client, store)
            ),
        )
    if argv[1:] not in ([], ["--dry-run"]):
        print(f"usage: python -m {module} [--fill-casts [--dry-run]]", file=sys.stderr)
        return 2
    if argv[1:] == ["--dry-run"]:
        from kestrel_ingest.db import connect

        conn = connect(fast.normalizer_url())
        try:
            state = State.load(load_cursor(conn, SOURCE, FL).value)
            wanted = castless(conn)
        finally:
            conn.close()
        walk = fill_walk(state)
        print(
            f"{SOURCE}: --fill-casts would read {len(walk)} BillIds"
            f" ({walk.start} to {walk.stop - 1}) and fill {len(wanted)} bills with House roll"
            " calls stored without casts, where their pages link committee votes"
        )
        return 0
    return fast.main(
        [],
        source=SOURCE,
        module=module,
        run=lambda conn, client, store: fill_casts(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
