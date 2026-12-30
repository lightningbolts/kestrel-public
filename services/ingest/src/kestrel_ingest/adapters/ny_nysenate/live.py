"""The New York fast adapter's live runner (K-107, decision 0207).

    python -m kestrel_ingest.adapters.ny_nysenate.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). With no key
(`NEW_YORK_API_KEY`, decision 0045) it prints that it skipped New York and writes nothing.
Otherwise each start does one of:

* **Backfill.** With no cursor, the run lists every bill of the current session year
  (`idsOnly=true`, 1,000 to a page) and writes each as a backfill: no events and no deliveries
  (rule 5). Progress is saved every few bills. A start backfills for `BACKFILL_SLICE` seconds
  and stops at a saved chunk; the next start first makes a live run over the update feed for the
  bills already written, then goes on (K-282, decision 0360), so live changes are not held back
  for the day or more a first load takes.
* **Live run**, at every start while a dated New York session covers today, else at the idle
  pace (5 minutes, decision 0477).
  It reads the bill update feed from its cursor (less a 5-minute overlap, because an update is
  stamped when Open Legislation processes it, and a slow write can land behind a later stamp)
  to now, 1,000 updates to a page. An update already committed is skipped by its digest. Each
  changed bill of the current session (and of the next one once prefiling starts) is fetched
  once with `view=no_fulltext`, plus the Assembly's vote page when an Assembly action comes with
  a vote, and committed through the shared committer.

What a live run skips (K-282, decision 0360):

* An Assembly page read more than `ASSEMBLY_SETTLE_DAYS` after the bill's newest Assembly vote
  action, and stored within 30 days, is read back from the raw store, not fetched again.
* A bill whose Open Legislation response and Assembly page are byte for byte the ones its
  committed row was written from, under the same code version, is neither stored nor committed:
  it cannot change (rule 4).
* Failed bills are retried at most `RETRY_PER_RUN` a run, fewest attempts first. One that failed
  in the backfill is always written as a backfill (rule 5).

What a live run adds: a recheck of bills with a recent Assembly vote action (the Assembly may
post the roll call hours later, and the feed does not show its page), at most `RECHECK_PER_RUN`
a run, each every `RECHECK_EVERY`; and a sweep of `SWEEP_IN_SESSION` committed bills in key
order, the backstop for a change the feed misses.

Between sessions (K-419, decision 0477) an idle start is the cheap check: the update feed
(one request when nothing changed, its page stored only when its bytes differ from the last
stored page) and the bills it names. The sweep (`SWEEP_OUT_OF_SESSION` bills) and the retries
of failed bills run on the first live start of each New York day only (`swept_on`).

Every payload is stored raw before it is parsed (rule 3). A rejected key (HTTP 401 or 403) or
an unreadable feed fails the run.

Settings: NEW_YORK_API_KEY (else the Open States key file), KESTREL_NORMALIZER_DATABASE_URL,
R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL (rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ny_nysenate import endpoints, hearings, stored
from kestrel_ingest.adapters.ny_nysenate.assembly import (
    Committees,
    committee_name,
    own_committee,
    parse_votes,
)
from kestrel_ingest.adapters.ny_nysenate.parse import (
    NY,
    SOURCE,
    TZ,
    assembly_vote_date,
    listing_page,
    needs_assembly_page,
    parse_bill,
    ref_key,
    session_identifier,
    session_year,
    update_page,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, code_version, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot, CommitteeSnap, VoteSnap

_ZONE = ZoneInfo(TZ)
OVERLAP = timedelta(minutes=5)
BACKFILL_CHUNK = 25
BACKFILL_SLICE = 240.0  # seconds a start backfills before the next start's live read (K-282)
ASSEMBLY_SETTLE_DAYS = 3  # an Assembly page read this soon after a vote action may still change
RETRY_PER_RUN = 10  # failed bills a live run retries, fewest attempts first
RECHECK_PER_RUN = 5  # bills with a recent Assembly vote action read again per live run
RECHECK_EVERY = timedelta(hours=4)  # how often one such bill is read again
SWEEP_IN_SESSION = 20  # committed bills each in-session live run reads again, in rotation
SWEEP_OUT_OF_SESSION = 300  # the same on the first live run of each day out of session


# Compare the envelope before parsing. Preserve the original bytes for the raw sink.
_WINDOW = re.compile(rb'"(?:fromDateTime|toDateTime)"\s*:\s*"[^"]*"')
_EMPTY = re.compile(rb'"items"\s*:\s*\[\s*\]')


def feed_fingerprint(body: bytes) -> str:
    if _EMPTY.search(body) and re.search(rb'"total"\s*:\s*0\b', body):
        return ""
    return hashlib.sha256(_WINDOW.sub(b"", body)).hexdigest()


def local_now(now: datetime) -> datetime:
    """New York wall time with no offset, as Open Legislation stamps its updates."""
    return now.astimezone(_ZONE).replace(tzinfo=None, microsecond=0)


def sessions_followed(today: date) -> set[int]:
    """The current session year, and from December of an even year the next one, whose
    bills are prefiled then."""
    current = session_year(today)
    if today.year % 2 == 0 and today.month == 12:
        return {current, current + 2}
    return {current}


def ensure_ny(conn: Any, session: int) -> None:
    """New York, its chambers and one session, as the Open States backfill writes them (on
    conflict, nothing): whichever source loads New York first creates the rows."""
    ensure_jurisdiction(conn, JURISDICTIONS["ny"], {"lower": "Assembly", "upper": "Senate"})
    identifier = session_identifier(session)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict do nothing",
        (NY, identifier, f"{session} Regular Session"),
    )
    conn.commit()


def stored_committees(conn: Any) -> Committees:
    """Resolve a committee to the row another source already stored for New York (Open States
    names them the same way: 'Health', 'Ways and Means'), so a committee is never stored twice.
    A committee no source holds gets this adapter's own key."""
    cur = conn.cursor()
    cur.execute(
        "select chamber_id, name, source_key, kind, classification from core.committees"
        " where jurisdiction_id = %s and chamber_id is not null and parent_id is null"
        " order by source_key",
        (NY,),
    )
    known: dict[tuple[str, str], CommitteeSnap] = {}
    for chamber_id, name, source_key, kind, classification in cur.fetchall():
        known.setdefault(
            (str(chamber_id), committee_name(str(name))),
            CommitteeSnap(
                source_key=str(source_key),
                name=str(name),
                chamber_id=str(chamber_id),
                kind=kind,
                classification=classification,
            ),
        )
    conn.commit()

    def resolve(chamber_id: str, name: str) -> CommitteeSnap:
        found = known.get((chamber_id, committee_name(name)))
        if found is None:
            found = own_committee(chamber_id, name)
            known[(chamber_id, committee_name(name))] = found
        return found

    return resolve


# --- the adapter ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Prepared:
    """One bill fetched for a commit (K-282). `raw` holds only the parts fetched now, which are
    stored before parsing (rule 3); `assembly` is the Assembly page the parse reads, fetched now
    or read back from the raw store; `voted_on` is the newest Assembly vote action."""

    raw: RawObject
    assembly: bytes | None
    voted_on: date | None


class NewYorkAdapter:
    """Fetches and parses one bill (`run_refs`); the change list lives in the runner. A bill the
    runner already fetched (`prepared`) is handed over as it is."""

    name = SOURCE
    jurisdictions = [NY]

    def __init__(
        self, client: Fetcher, today: date, committee_of: Committees = own_committee
    ) -> None:
        self.client = client
        self.today = today
        self.committee_of = committee_of
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.prepared: dict[str, Prepared] = {}
        self._assembly: dict[str, bytes] = {}

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    @staticmethod
    def ref(key: str) -> RawRef:
        session, print_no = key.split("/")
        return RawRef(SOURCE, key, {"session": int(session), "print_no": print_no})

    def fetch(self, ref: RawRef) -> RawObject:
        ready = self.prepared.pop(ref.key, None)
        if ready is not None:
            if ready.assembly is not None:
                self._assembly[ref.key] = ready.assembly
            return ready.raw
        session, print_no = int(ref.params["session"]), str(ref.params["print_no"])
        bill = fast.get_part(self.client, "bill", endpoints.bill(session, print_no))
        parts = [bill]
        if needs_assembly_page(bill.body):
            parts.append(
                fast.get_part(self.client, "assembly", endpoints.assembly_votes(session, print_no))
            )
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        votes: list[VoteSnap] = []
        committees: list[CommitteeSnap] = []
        names = {p.name for p in raw.parts}
        page = self._assembly.pop(raw.ref.key, None)
        if "assembly" in names:
            page = raw.part("assembly").body
        if page is not None:
            votes, committees = parse_votes(page, raw.ref.key, self.committee_of)
        return [
            parse_bill(
                raw.part("bill").body,
                today=self.today,
                assembly_votes=votes,
                assembly_committees=committees,
                committee_of=self.committee_of,
            )
        ]


# --- state ----------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('ny-nysenate', New York), as JSON:

    * `session`: the session year the backfill read.
    * `through`: New York wall time the last finished live read ran to.
    * `seen`: update digests already committed, by processed time, inside the overlap.
    * `retry`: per bill key ('2025/S1234'), failed runs and whether it failed in the backfill.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `assembly`: per bill with an Assembly vote action in the last `ASSEMBLY_SETTLE_DAYS`, that
      date and when its Assembly page was last read (the recheck queue, K-282).
    * `swept`: the last bill key the sweep read.
    * `swept_on`: the New York day of the last out-of-session sweep (K-419).
    * `feed_sha`: the window-independent hash of the last stored page, so an identical page (a
      quiet feed) is not stored again (rule 4).
    * `checked_at`: the last finished run.
    """

    session: int = 0
    through: str | None = None
    seen: dict[str, str] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    assembly: dict[str, dict[str, str]] = field(default_factory=dict)
    swept: str = ""
    swept_on: str | None = None
    feed_sha: str = ""
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            session=int(value.get("session") or 0),
            through=value.get("through"),
            seen={str(k): str(v) for k, v in (value.get("seen") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            assembly={str(k): dict(v) for k, v in (value.get("assembly") or {}).items()},
            swept=str(value.get("swept") or ""),
            swept_on=value.get("swept_on"),
            feed_sha=str(value.get("feed_sha") or ""),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "session": self.session,
            "through": self.through,
            "seen": self.seen,
            "retry": self.retry,
            "assembly": self.assembly,
            "swept": self.swept,
            "swept_on": self.swept_on,
            "feed_sha": self.feed_sha,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def digest(item: dict[str, Any]) -> str:
    bill = item["id"]
    return "|".join(
        (
            f"{bill['session']}/{bill['basePrintNo']}",
            str(item.get("sourceId") or ""),
            str(item["processedDateTime"]),
        )
    )


def _order(key: str) -> tuple[int, str, int]:
    session, print_no = key.split("/")
    return int(session), print_no[:1], int(print_no[1:])


def _assembly_url(key: str) -> str:
    session, print_no = key.split("/")
    return endpoints.assembly_votes(int(session), print_no)


def settled(fetched_at: datetime, voted_on: date) -> bool:
    """An Assembly page read more than `ASSEMBLY_SETTLE_DAYS` after the bill's newest Assembly
    vote action already shows that vote: the page is read back instead of fetched."""
    return (fetched_at.astimezone(_ZONE).date() - voted_on).days > ASSEMBLY_SETTLE_DAYS


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    wall: datetime = field(default_factory=datetime.now)
    sweep: int | None = None  # bills the sweep reads this run; None: by session
    backfill_slice: float = BACKFILL_SLICE
    _adapter: NewYorkAdapter | None = None
    _ensured: set[int] = field(default_factory=set)
    _version: str | None = None

    def adapter(self) -> NewYorkAdapter:
        if self._adapter is None:
            self._adapter = NewYorkAdapter(self.client, self.today, stored_committees(self.conn))
        return self._adapter

    def prepare(self, keys: list[str]) -> tuple[dict[str, Prepared], dict[str, str]]:
        """Fetch each bill, then its Assembly page unless the raw store holds one that cannot
        have changed. Returns the bills fetched and, per bill that failed, the error. A
        rejected key fails the run."""
        bodies: dict[str, tuple[RawPart, date | None]] = {}
        failed: dict[str, str] = {}
        for key in keys:
            session, print_no = key.split("/")
            try:
                part = fast.get_part(self.client, "bill", endpoints.bill(int(session), print_no))
                bodies[key] = (part, assembly_vote_date(part.body))
            except endpoints.KeyRejected:
                raise
            except Exception as e:  # one bad bill must not stop the run
                failed[key] = f"{type(e).__name__}: {e}"
        urls = {k: _assembly_url(k) for k, (_, voted) in bodies.items() if voted is not None}
        held = stored.assembly_pages(self.conn, self.store, list(urls.values()), self.now)
        ready: dict[str, Prepared] = {}
        for key, (part, voted) in bodies.items():
            ref = NewYorkAdapter.ref(key)
            if voted is None:
                ready[key] = Prepared(RawObject(ref, (part,)), None, None)
                continue
            page = held.get(urls[key])
            if page is not None and settled(page.fetched_at, voted):
                self.counts["assembly_reused"] += 1
                ready[key] = Prepared(RawObject(ref, (part,)), page.body, voted)
                continue
            try:
                found = fast.get_part(self.client, "assembly", urls[key])
            except Exception as e:
                failed[key] = f"{type(e).__name__}: {e}"
                continue
            ready[key] = Prepared(RawObject(ref, (part, found)), found.body, voted)
            if (self.today - voted).days <= ASSEMBLY_SETTLE_DAYS:
                self.state.assembly[key] = {
                    "voted_on": voted.isoformat(),
                    "checked": self.now.isoformat(),
                }
        return ready, failed

    def unchanged(self, ready: dict[str, Prepared], keys: set[str]) -> set[str]:
        """Of these bills, the ones whose payloads equal those their committed row was written
        from, under the same code: committing them could change nothing (rule 4)."""
        mine = {k: _assembly_url(k) for k in ready if k in keys}
        held = stored.committed(self.conn, mine)
        if self._version is None:
            self._version = code_version()
        same: set[str] = set()
        for key, done in held.items():
            p = ready[key]
            if done.code_version != self._version or done.bill_sha != p.raw.part("bill").sha256:
                continue
            if p.assembly is not None and done.assembly_sha != stored.sha256(p.assembly):
                continue
            same.add(key)
        return same

    def commit(self, kind: RunKind, keys: Iterable[str], same: Iterable[str] = ()) -> set[str]:
        """Fetch, store, parse, and commit these bills. A bill in `same` whose payloads did not
        change is not stored or committed. Returns the keys that failed."""
        ordered = sorted(set(keys), key=_order)
        if not ordered:
            return set()
        for session in sorted({int(k.split("/")[0]) for k in ordered}):
            if session not in self._ensured:
                ensure_ny(self.conn, session)
                self._ensured.add(session)
        ready, failed = self.prepare(ordered)
        self.errors.extend({"ref": k, "error": e} for k, e in failed.items())
        skip = self.unchanged(ready, set(same)) if same else set()
        self.counts["bills_same"] += len(skip)
        adapter = self.adapter()
        adapter.prepared.update({k: p for k, p in ready.items() if k not in skip})
        refs = [adapter.ref(k) for k in ordered if k in ready and k not in skip]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.errors.extend(result.errors)
        return set(failed) | {e["ref"] for e in result.errors}

    def settle(self, keys: set[str], failed: set[str], silent: set[str]) -> None:
        state = self.state
        for key in keys - failed:
            state.retry.pop(key, None)
        for key in keys & failed:
            entry = state.retry.get(key, {})
            state.retry[key] = {
                **entry,
                "attempts": int(entry.get("attempts", 0)) + 1,
                "backfill": key in silent,
            }

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, NY, self.state.cursor())

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            state.session = session_year(self.today)
            keys: set[str] = set()
            offset = 1
            while True:
                part = fast.get_part(
                    self.client, "listing", endpoints.listing(state.session, offset)
                )
                self.sink(
                    RawObject(RawRef(SOURCE, f"{state.session}/listing/{offset}", {}), (part,))
                )
                ids, total, end = listing_page(part.body)
                keys |= {ref_key(s, p) for s, p in ids if s == state.session}
                if not ids or end >= total:
                    break
                offset = end + 1
            # The live feed starts where the listing began, so nothing between is missed.
            state.through = self.wall.isoformat()
            state.backfill = {"keys": sorted(keys, key=_order), "done": 0}
            self.save()
        todo = [str(k) for k in state.backfill["keys"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        started = time.monotonic()
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for key in self.commit("backfill", chunk):
                state.retry[key] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
            if done < len(todo) and time.monotonic() - started >= self.backfill_slice:
                # Give the next start its live read first (K-282); it goes on from here.
                self.counts["backfill_left"] = len(todo) - done
                return
        state.backfill = None

    # --- live --------------------------------------------------------------------------------

    def live(self, pending: frozenset[str] = frozenset()) -> None:
        """Read the update feed and commit each changed bill. `pending` holds the bills an open
        backfill has not reached: they are left to it, and no recheck or sweep runs."""
        state = self.state
        follow = sessions_followed(self.today)
        through = datetime.fromisoformat(state.through) if state.through else self.wall
        start = through - OVERLAP
        wanted: set[str] = set()
        fresh: dict[str, str] = {}
        offset = 1
        while True:
            part = fast.get_part(
                self.client, "updates", endpoints.updates(start, self.wall, offset)
            )
            sha = feed_fingerprint(part.body)
            if sha and sha != state.feed_sha:
                self.sink(
                    RawObject(RawRef(SOURCE, f"updates/{start.isoformat()}/{offset}", {}), (part,))
                )
                state.feed_sha = sha
            else:
                self.counts["feed_same"] += 1
            items, total, end = update_page(part.body)
            self.counts["updates"] += len(items)
            for item in items:
                d = digest(item)
                fresh[d] = str(item["processedDateTime"])
                if d in state.seen:
                    continue
                bill = item["id"]
                if int(bill["session"]) not in follow:
                    self.counts["updates_other_sessions"] += 1
                    continue
                key = ref_key(int(bill["session"]), str(bill["basePrintNo"]))
                if key in pending:
                    self.counts["updates_backfill_pending"] += 1
                    continue
                wanted.add(key)
            if not items or end >= total:
                break
            offset = end + 1
        self.counts["bills_changed"] = len(wanted)
        # Failed bills, fewest attempts first, at most RETRY_PER_RUN a run. One that failed in
        # the backfill is written as a backfill whenever it commits, even when the feed shows it
        # (rule 5: its history must not raise events).
        waiting = sorted(
            (k for k in state.retry if k not in wanted),
            key=lambda k: (int(state.retry[k].get("attempts", 0)), _order(k)),
        )
        # Between sessions the retries wait for the day's sweep start (K-419), so a bill that
        # keeps failing does not cost requests at every 5-minute check.
        retry = set(waiting[:RETRY_PER_RUN]) if self.sweep_due() else set()
        if len(waiting) > len(retry):
            self.counts["retries_waiting"] = len(waiting) - len(retry)
        tried = wanted | retry
        silent = {k for k in tried if state.retry.get(k, {}).get("backfill")}
        loud = tried - silent
        self.counts["bills"] = len(tried)
        failed = self.commit("live", loud, same=wanted - set(state.retry))
        failed |= self.commit("backfill", silent)
        self.settle(tried, failed, silent)
        if not pending:
            handled = tried | set(state.retry)
            rechecked = self.recheck(handled)
            self.sweep_bills(handled | rechecked)
        # Keep the digests inside the next overlap. A failed bill's updates stay committed
        # here too: its retry entry fetches it again, whole.
        floor = (self.wall - OVERLAP).isoformat()
        state.seen = {d: at for d, at in {**state.seen, **fresh}.items() if at >= floor}
        state.through = self.wall.isoformat()

    def recheck(self, skip: set[str]) -> set[str]:
        """Read again the bills whose Assembly vote action is recent, at most
        `RECHECK_PER_RUN` a run, each at most once every `RECHECK_EVERY`: the Assembly may post
        a roll call hours after Open Legislation shows the action, and the feed does not show
        the Assembly page. A failure is logged and left for the next check."""
        queue = self.state.assembly
        for key in [k for k, v in queue.items() if not self._recent(v)]:
            del queue[key]
        floor = (self.now - RECHECK_EVERY).isoformat()
        due = sorted(
            (k for k, v in queue.items() if k not in skip and str(v.get("checked", "")) <= floor),
            key=lambda k: (str(queue[k].get("checked", "")), _order(k)),
        )[:RECHECK_PER_RUN]
        for key in due:
            queue[key]["checked"] = self.now.isoformat()
        self.counts["bills_rechecked"] = len(due)
        self.commit("live", due, same=due)
        return set(due)

    def _recent(self, entry: dict[str, str]) -> bool:
        try:
            voted = date.fromisoformat(str(entry.get("voted_on")))
        except ValueError:
            return False
        return (self.today - voted).days <= ASSEMBLY_SETTLE_DAYS

    def sweep_due(self) -> bool:
        """In session, or with a sweep size set, every run sweeps. Between sessions only the
        first live run of each New York day does (K-419): the other idle starts are the cheap
        check alone."""
        return (
            self.session or self.sweep is not None or self.state.swept_on != self.today.isoformat()
        )

    def sweep_bills(self, skip: set[str]) -> None:
        """Read the next committed bills after `state.swept`, in key order, wrapping round: the
        backstop for a change the feed does not show. Bills whose payloads did not change write
        nothing. A failure is logged and left to the next turn of the rotation."""
        size = self.sweep
        if size is None:
            if not self.sweep_due():
                return
            size = SWEEP_IN_SESSION if self.session else SWEEP_OUT_OF_SESSION
            if not self.session:
                self.state.swept_on = self.today.isoformat()
        if size <= 0:
            return
        patterns = [f"{s}/%" for s in sorted(sessions_followed(self.today))]
        cur = self.conn.cursor()
        sql = (
            "select source_key from core.bill_source_ids where source = %s"
            " and source_key like any(%s) and source_key > %s order by source_key limit %s"
        )
        cur.execute(sql, (SOURCE, patterns, self.state.swept, size))
        keys = [str(r[0]) for r in cur.fetchall()]
        if len(keys) < size:
            cur.execute(sql, (SOURCE, patterns, "", size - len(keys)))
            keys += [str(r[0]) for r in cur.fetchall() if str(r[0]) not in keys]
        self.conn.commit()
        if not keys:
            return
        self.state.swept = keys[-1]
        picked = [k for k in keys if k not in skip]
        self.counts["bills_swept"] = len(picked)
        self.commit("live", picked, same=picked)


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, NY, today)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    key: str,
    now: datetime | None = None,
    sweep: int | None = None,
    backfill_slice: float = BACKFILL_SLICE,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).

    While a backfill is open and its listing is read, the start first makes a live run over the
    update feed for the bills the backfill already wrote, then goes on with the backfill for
    `backfill_slice` seconds; it returns the backfill run. `sweep` sets how many bills the
    sweep reads (None: `SWEEP_IN_SESSION` or `SWEEP_OUT_OF_SESSION`)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, NY).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ny-nysenate"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    keyed = endpoints.KeyedClient(client, key)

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
            conn,
            client,
            store,
            run_id,
            kind,
            now,
            today,
            session,
            state=state,
            wall=local_now(now),
            sweep=sweep,
            backfill_slice=backfill_slice,
        )

    def cycle(kind: RunKind, pending: frozenset[str] = frozenset()) -> RunResult:
        def work(ctx: RunContext) -> None:
            assert isinstance(ctx, _Run)
            if kind == "backfill":
                ctx.backfill()
            else:
                ctx.live(pending)
            state.checked_at = now.isoformat()
            ctx.save()
            ctx.counts["retry"] = len(state.retry)

        return fast.run_cycle(
            conn,
            CountingClient(keyed),
            store,
            source=SOURCE,
            jurisdiction_id=NY,
            kind=kind,
            now=now,
            today=today,
            session=session,
            work=work,
            make_context=make_context,
        )

    if kind == "backfill" and state.backfill is not None and state.through:
        done = int(state.backfill["done"])
        cycle("live", frozenset(str(k) for k in state.backfill["keys"][done:]))
    return cycle(kind)


# --- command line ---------------------------------------------------------------------------------


def _with_hearings(conn: Any, client: Any, store: Any, result: RunResult | None) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


class UpdatesProbe:
    """The cheap check of poll mode (K-762, decision 0726): the bill update feed for the last
    five minutes, sent through the runner's `KeyedClient` so the key is added to the request and
    stripped from every error message (a robots or network error must never log it), and a 401
    or 403 is `KeyRejected`. The feed's URL carries the probe's own clock and its body may carry
    a per-request timestamp, so the bytes are not the comparison: the items are, by the
    adapter's own `digest`, and only an item not seen before is a change. An unchanged feed with
    a new timestamp or a sliding window therefore reports nothing. A 304 is the unchanged answer
    too."""

    def __init__(
        self, key: str, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._key = key
        self._now = now
        self.url: str | None = None
        self.validators: dict[str, str] = {}
        self.seen: set[str] | None = None

    def __call__(self, client: Any) -> bool:
        now = local_now(self._now())
        public = endpoints.updates(now - OVERLAP, now)
        if public != self.url:
            self.url, self.validators = public, {}
        resp = endpoints.KeyedClient(client, self._key).get(
            public,
            etag=self.validators.get("etag"),
            last_modified=self.validators.get("last_modified"),
        )
        if resp.status == 304:
            return False
        if resp.status != 200:
            raise fast.FetchFailed(f"{public}: HTTP {resp.status}")
        fresh = {k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified)) if v}
        if fresh:
            self.validators = fresh
        else:
            self.validators = {}
        items, _total, _end = update_page(resp.body)
        digests = {digest(item) for item in items}
        if self.seen is None:
            self.seen = digests  # the start run just read the feed: a baseline
            return False
        new = digests - self.seen
        self.seen |= digests
        return bool(new)


def main(argv: list[str]) -> int:
    key = endpoints.api_key()
    if key is None:
        # Decision 0045: a state whose legislature-issued key is missing is skipped, not failed.
        print(f"{SOURCE}: skipped: no key ({endpoints.KEY_VAR})")
        return 0
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ny_nysenate.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store, key=key)
        ),
        probe=UpdatesProbe(key),
        jurisdiction_id=NY,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
