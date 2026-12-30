"""The Maine fast adapter's live runner (K-139, decision 0149 ME row, decision 0171).

    python -m kestrel_ingest.adapters.me_legislature.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab, not deployed without the
owner's word). Each start does one of:

* **Backfill.** With no cursor, the run notes the newest `StampID` and `RollcallID` first, then
  reads every LD of the current legislature (the Bill Tracker's default session), 100 bills a
  page, as a backfill run: no events, no deliveries (rule 5). Progress is saved after each page,
  so a stopped backfill resumes.
* **Live run**, when a dated core.sessions row of Maine covers today. Out of session, at the
  idle pace (`registry.idle_every`, 5 minutes, decision 0477); the other starts print "not due"
  and write nothing.

A live run finds what changed with three reads:

1. `Stamp` rows after the cursor's `StampID`. Clerks backdate entries, so the ID is the cursor,
   never `StampDate`: a stamp entered late with an older date still has a new ID.
2. `Rollcall` rows after the cursor's `RollcallID` (a roll call's positions may be entered
   after its stamp).
3. Bills with a governor's action dated in the last GOVERNOR_WINDOW days. A signature changes
   only the item's own fields, never a stamp. The cursor keeps a digest of each one's fields.

It then reads the changed bills, 25 at a time, with their stamps, sponsors, and roll calls,
plus bills whose roll call positions do not add up to the counts yet (`votes`, read again every
VOTE_RECHECK for up to VOTE_WAIT), and up to RETRY_PER_RUN bills that failed before (`retry`),
one bill a read, so one bad bill cannot hold back the others of its batch. A paper with no LD
number (a communication, an order, a confirmation) is not a bill and is not read. Every payload
is stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every bill that
changed goes through the shared committer (`pipeline.runner.run_refs`).

Only what changed costs anything (K-275, decision 0353):

* **A sweep** backs up the change lists, which miss a stamp edited in place and a sponsor added
  without a stamp. In session each run reads the next SWEEP bills of the legislature by item
  id (one request), so the whole legislature is read again within hours; out of session the
  day's first run reads it all, ITEM_PAGE bills a request (`swept_on`, K-419). The other idle
  starts of the day are the three change lists alone: 3 requests when nothing changed, and
  nothing stored but the run log (the reference reads come from the raw store).
* **An unchanged bill costs no database round trip.** The run reads the stored `content_hash`
  of every Maine bill once, and a bill whose snapshot hashes the same is not sent to the
  committer (decision 0343 did the same for Kansas). Its batch is still stored raw.
* **The reference reads** (LegislativeSession and Member) are fetched once a day and read back
  from the raw store on the day's other runs, or fetched again when a bill names a member the
  stored list does not have.
* **A change list whose body is byte for byte the last one stored** (an empty list, the same
  governor's list) is not stored again: the cursor keeps each list's SHA-256, as a 304 would.
* The Maine reference rows (`ensure_me`) are written once a run per legislature, not per bill.

A row that no longer has the shape `parse` reads raises `ShapeChanged`, and the run fails with
that error and keeps its cursor, so nothing is skipped once the adapter is fixed.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.me_legislature import endpoints, hearings, parse
from kestrel_ingest.adapters.me_legislature.parse import ME, SOURCE, TZ, ShapeChanged
from kestrel_ingest.adapters.me_legislature.sessions import ensure_me
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.pipeline.stored_hashes import read_stored
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.me_legislature.live"
GOVERNOR_WINDOW = timedelta(days=14)  # how far back the governor's actions are compared
MAX_FEED_PAGES = 10  # Stamp or Rollcall pages per run; the rest wait for the next start
VOTE_RECHECK = timedelta(minutes=10)
VOTE_WAIT = timedelta(days=3)
MAX_ATTEMPTS = 5  # runs a failing bill is retried before it is reported and dropped
RETRY_PER_RUN = 5  # failed bills read again in one run, one bill a request, fewest tries first
SWEEP_PAGES_OUT_OF_SESSION = 40  # ITEM_PAGE bills each; a legislature has about 2,300 LDs


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def _get(client: Fetcher, name: str, url: str) -> RawPart:
    return fast.get_part(client, name, url)


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('me-legislature', Maine), as JSON:

    * `stamp_id` and `rollcall_id`: the newest IDs already read.
    * `governor`: per item id, a digest of the governor's fields, for bills in the window.
    * `retry`: per item id, the runs that failed it and whether it failed in the backfill.
    * `votes`: per item id, a roll call whose positions did not add up, since when, and when
      it was last read.
    * `backfill`: the session being read and the last item id done, until it finishes.
    * `checked_at`: the last finished run.
    * `sweep`: the session the sweep reads and the last item id it read (K-275).
    * `reference`: the day of the last LegislativeSession and Member reads and the SHA-256 of
      each body, read back from the raw store on the same day (K-275).
    * `feeds`: per change list, the SHA-256 of the last body stored (K-275).
    * `swept_on`: the Eastern day of the last out-of-session sweep, once a day (K-419).
    """

    stamp_id: int | None = None
    rollcall_id: int | None = None
    governor: dict[str, str] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    votes: dict[str, dict[str, str]] = field(default_factory=dict)
    backfill: dict[str, int] | None = None
    checked_at: str | None = None
    sweep: dict[str, int] | None = None
    reference: dict[str, str] = field(default_factory=dict)
    feeds: dict[str, str] = field(default_factory=dict)
    swept_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            stamp_id=value.get("stamp_id"),
            rollcall_id=value.get("rollcall_id"),
            governor={str(k): str(v) for k, v in (value.get("governor") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            votes={str(k): dict(v) for k, v in (value.get("votes") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            sweep=value.get("sweep"),
            reference={str(k): str(v) for k, v in (value.get("reference") or {}).items()},
            feeds={str(k): str(v) for k, v in (value.get("feeds") or {}).items()},
            swept_on=value.get("swept_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "stamp_id": self.stamp_id,
            "rollcall_id": self.rollcall_id,
            "governor": self.governor,
            "retry": self.retry,
            "votes": self.votes,
            "checked_at": self.checked_at,
            "reference": self.reference,
            "feeds": self.feeds,
            "swept_on": self.swept_on,
        }
        if self.sweep is not None:
            value["sweep"] = self.sweep
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


# --- the adapter run_refs drives ----------------------------------------------------------------


class MaineAdapter:
    """Fetches one batch of bills (a ref) and parses it. The legislatures and members come from
    the run's own reads of LegislativeSession and Member, stored raw before this is used."""

    name = SOURCE
    jurisdictions = [ME]

    def __init__(
        self,
        client: Fetcher,
        legislatures: dict[int, parse.Legislature],
        people: dict[str, parse.Member],
        stored: Any = None,
        refresh: Any = None,
    ) -> None:
        self.client = client
        self.legislatures = legislatures
        self.people = people
        # [(source_key, content_hash in hand)] -> {source_key: stored content_hash}, each key
        # read once a run (K-275, K-1050)
        self.stored = stored
        # () -> a fresh Member list, when the one read from the raw store misses a code
        self.refresh = refresh
        self.hash_skipped = 0
        self.held: set[int] = set()  # item ids left to the retry queue, which reads them itself
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self.returned: dict[str, list[int]] = {}  # ref key -> the item ids its read returned
        self.sent: dict[str, list[int]] = {}  # ref key -> the item ids sent to the committer
        self.failed_items: dict[int, str] = {}  # item id -> why its snapshot failed
        self.parsed: dict[int, BillSnapshot] = {}

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        """Unused: the run builds its refs from the change lists (`_Run.live`)."""
        return ()

    def next_cursor(self) -> Cursor:
        """Unused: the run saves its own cursor (`State.cursor`)."""
        return Cursor({})

    def fetch(self, ref: RawRef) -> RawObject:
        if "ids" in ref.params:
            url = endpoints.items_by_id(ref.params["ids"])
        else:
            url = endpoints.session_items(
                ref.params["session"],
                ref.params["after"],
                ref.params.get("top", endpoints.ITEM_PAGE),
            )
        return RawObject(ref, (_get(self.client, "legislation", url),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        """The bills of one read that the committer must see: not a bill already read this
        run, and not a bill whose snapshot hashes the same as the stored one (rule 4)."""
        body = raw.part("legislation").body
        self.returned[raw.ref.key] = parse.item_ids(body)
        items = parse.items(body)
        if self.refresh is not None and member_codes(items) - set(self.people):
            self.people = self.refresh()
            self.refresh = None
        # Every snapshot and its hash first, so the stored hashes are read for these keys alone
        # (K-1050); an error stops the reading where it did, after the bills before it.
        held: list[tuple[int, BillSnapshot, bytes]] = []
        stop: BaseException | None = None
        for item in items:
            try:
                item_id = int(item["LegislativeItemID"])
                if item_id in self.parsed or item_id in self.held:
                    continue
                try:
                    snap = parse.snapshot(item, self.legislatures, self.people)
                except ShapeChanged:
                    raise
                except ValueError as e:  # one bill the adapter cannot key fails alone
                    self.failed_items[item_id] = f"{type(e).__name__}: {e}"
                    continue
                self.parsed[item_id] = snap
                held.append((item_id, snap, content_hash(normalize(snap))))
            except BaseException as e:
                stop = e
                break
        pairs = [(snap.source_key, h) for _, snap, h in held]
        stored = self.stored(pairs) if self.stored is not None and held else {}
        out = []
        for item_id, snap, h in held:
            if stored.get(snap.source_key) == h:
                self.hash_skipped += 1
                continue
            out.append(snap)
            self.sent.setdefault(raw.ref.key, []).append(item_id)
        if stop is not None:
            raise stop
        return out


def member_codes(items: list[Any]) -> set[str]:
    """Every member code the items' sponsors and roll calls name. Unchecked: `snapshot` checks
    each row, so this only reads what is there."""
    out: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        for s in item.get("Sponsors") or ():
            if isinstance(s, dict) and isinstance(s.get("MemberCode"), str):
                out.add(s["MemberCode"])
        for r in item.get("Rollcalls") or ():
            for d in (r.get("RollcallDetails") or ()) if isinstance(r, dict) else ():
                if isinstance(d, dict) and isinstance(d.get("MemberCode"), str):
                    out.add(d["MemberCode"])
    return out


def waiting_votes(snap: BillSnapshot) -> bool:
    """A roll call whose member positions are missing or do not add up to its counts."""
    return any(v.reported_counts and (not v.casts or counts_match(v) is False) for v in snap.votes)


# --- one run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    ensured: set[int] = field(default_factory=set)  # legislatures ensure_me wrote this run
    hashes: dict[str, bytes] = field(default_factory=dict)  # source_key -> stored content_hash
    asked: set[str] = field(default_factory=set)  # the keys `hashes` was read for, once a run
    cached_reference: bool = False  # this run's reference came from the raw store

    def keep(self, key: str, *parts: RawPart) -> None:
        """Store parts raw with one raw_objects row each, before they are parsed (rule 3)."""
        self.sink(RawObject(RawRef(SOURCE, key, {}), parts))

    def reference(self) -> tuple[dict[int, parse.Legislature], dict[str, parse.Member], bytes]:
        """LegislativeSession and Member: read back from the raw store when today's run already
        fetched them, else fetched and stored raw. Then parsed."""
        held = self.state.reference
        if held.get("day") == self.today.isoformat():
            try:
                sessions_body = self.store.get(object_key(SOURCE, bytes.fromhex(held["sessions"])))
                members_body = self.store.get(object_key(SOURCE, bytes.fromhex(held["members"])))
            except Exception:  # noqa: BLE001 - a missing object is fetched again
                pass
            else:
                self.cached_reference = True
                self.counts["reference_cached"] = 1
                return parse.sessions(sessions_body), parse.members(members_body), sessions_body
        sessions = _get(self.client, "sessions", endpoints.sessions())
        members = _get(self.client, "members", endpoints.members())
        self.keep(f"reference/{self.today}", sessions, members)
        self.state.reference = {
            "day": self.today.isoformat(),
            "sessions": sessions.sha256.hex(),
            "members": members.sha256.hex(),
        }
        return parse.sessions(sessions.body), parse.members(members.body), sessions.body

    def fresh_members(self) -> dict[str, parse.Member]:
        """Member, fetched again: a bill named a member the stored list does not have."""
        members = _get(self.client, "members", endpoints.members())
        self.keep(f"reference/{self.today}/members", members)
        self.state.reference = {**self.state.reference, "members": members.sha256.hex()}
        self.counts["members_refetched"] += 1
        return parse.members(members.body)

    def stored_hashes(self, pairs: list[tuple[str, bytes | None]]) -> dict[str, bytes]:
        """The stored Maine bills' content_hash, read for the keys in `pairs` (key, the hash in
        hand) the run has not asked for yet, compared in the database (K-1050)."""
        read_stored(self.conn, SOURCE, "%", pairs, self.hashes, self.asked)
        return self.hashes

    def adapter(
        self, legislatures: dict[int, parse.Legislature], people: dict[str, parse.Member]
    ) -> MaineAdapter:
        return MaineAdapter(
            self.client,
            legislatures,
            people,
            stored=self.stored_hashes,
            refresh=self.fresh_members if self.cached_reference else None,
        )

    def commit(self, adapter: MaineAdapter, kind: RunKind, refs: list[RawRef]) -> set[str]:
        """Fetch, store, parse, and commit these refs. Returns the refs that failed. A shape
        change in any bill stops the run."""
        if not refs:
            return set()

        def prepare(snap: BillSnapshot) -> None:
            legislature = int(snap.session_identifier)
            if legislature not in self.ensured:
                ensure_me(self.conn, legislature)
                self.ensured.add(legislature)

        skipped = adapter.hash_skipped
        result = run_refs(
            self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ, prepare=prepare
        )
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        if adapter.hash_skipped > skipped:
            self.counts["unchanged"] += adapter.hash_skipped - skipped
            self.counts["hash_skipped"] += adapter.hash_skipped - skipped
        shape = [e for e in result.errors if e["error"].startswith("ShapeChanged")]
        if shape:
            raise ShapeChanged(f"{shape[0]['ref']}: {shape[0]['error']}")
        self.errors.extend(result.errors)
        return {e["ref"] for e in result.errors}

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        legislatures, people, sessions_body = self.reference()
        if state.backfill is None:
            session_id = parse.default_session(sessions_body)
            if session_id not in legislatures:
                raise ShapeChanged(f"LegislativeSession: default {session_id} names no legislature")
            # The newest IDs first: anything entered while the backfill reads is read again by
            # the first live run, and only real differences alert.
            stamp = _get(self.client, "last_stamp", endpoints.last_stamp())
            rollcall = _get(self.client, "last_rollcall", endpoints.last_rollcall())
            governor = _get(
                self.client, "governor", endpoints.governor_since(self.today - GOVERNOR_WINDOW)
            )
            self.keep(f"backfill/{session_id}/start", stamp, rollcall, governor)
            stamps = parse.stamp_feed(stamp.body)
            rollcalls = parse.rollcall_feed(rollcall.body)
            state.stamp_id = max((r.row_id for r in stamps), default=0)
            state.rollcall_id = max((r.row_id for r in rollcalls), default=0)
            state.governor = parse.governor_digests(governor.body)
            state.backfill = {"session": session_id, "after": 0}
            save_cursor(self.conn, SOURCE, ME, state.cursor())
        adapter = self.adapter(legislatures, people)
        while True:
            session_id, after = state.backfill["session"], state.backfill["after"]
            ref = RawRef(
                SOURCE, f"backfill/{session_id}/{after}", {"session": session_id, "after": after}
            )
            if self.commit(adapter, "backfill", [ref]):
                return  # the page failed: the run is partial and the next start reads it again
            returned = adapter.returned.get(ref.key, [])
            self.note_failed(adapter, backfill=True)
            if len(returned) < endpoints.ITEM_PAGE:
                break
            state.backfill["after"] = max(returned)
            save_cursor(self.conn, SOURCE, ME, state.cursor())
        state.backfill = None
        self.counts["bills"] = len(adapter.parsed)

    # --- live --------------------------------------------------------------------------------

    def feed(self, name: str, url_of: Any, after: int, reader: Any) -> tuple[list[Any], int]:
        """Read a change list from `after`, page by page, each stored raw first."""
        out: list[Any] = []
        for _ in range(MAX_FEED_PAGES):
            part = _get(self.client, name, url_of(after))
            self.keep_list(name, f"live/{name}/{after}", part)
            rows = reader(part.body)
            out.extend(rows)
            if rows:
                after = max(r.row_id for r in rows)
            if len(rows) < endpoints.FEED_PAGE:
                return out, after
        self.counts[f"{name}_backlog"] = 1  # the next start reads on from `after`
        return out, after

    def keep_list(self, name: str, key: str, part: RawPart) -> None:
        """A change list, stored raw unless its body is byte for byte the last one stored (an
        empty list, the same governor's list): that body is in the raw store already, as a 304
        would say (decisions 0166 and 0343)."""
        sha = part.sha256.hex()
        if self.state.feeds.get(name) == sha:
            self.counts["lists_unchanged"] += 1
            return
        self.keep(key, part)
        self.state.feeds[name] = sha

    def live(self) -> None:
        state = self.state
        stamps, stamp_id = self.feed(
            "stamps", endpoints.stamps_after, state.stamp_id or 0, parse.stamp_feed
        )
        rollcalls, rollcall_id = self.feed(
            "rollcalls", endpoints.rollcalls_after, state.rollcall_id or 0, parse.rollcall_feed
        )
        governor_part = _get(
            self.client, "governor", endpoints.governor_since(self.today - GOVERNOR_WINDOW)
        )
        self.keep_list("governor", f"live/governor/{self.today}", governor_part)
        governor = parse.governor_digests(governor_part.body)
        self.counts["stamps"] = len(stamps)
        self.counts["rollcalls"] = len(rollcalls)

        changed = {str(r.item_id) for r in [*stamps, *rollcalls] if r.item_id}
        changed |= {k for k, d in governor.items() if state.governor.get(k) != d}
        changed |= self.votes_due()
        retry = self.retries_due(changed)
        silent = {k for k in retry if state.retry[k].get("backfill")}
        self.counts["items_changed"] = len(changed)

        legislatures, people, sessions_body = self.reference()
        adapter = self.adapter(legislatures, people)
        failed = self.read(adapter, "live", changed)
        failed |= self.read(adapter, "live", retry - silent, batch=1)
        failed |= self.read(adapter, "backfill", silent, batch=1)
        failed |= self.sweep(adapter, parse.default_session(sessions_body), legislatures)
        self.note_votes(adapter)
        for key in (changed | retry) - failed:
            state.retry.pop(key, None)
        for key in failed:
            entry = state.retry.get(key, {})
            attempts = int(entry.get("attempts", 0)) + 1
            if attempts >= MAX_ATTEMPTS:
                state.retry.pop(key, None)
                self.errors.append(
                    {"ref": f"item/{key}", "error": f"gave up after {attempts} runs"}
                )
            else:
                state.retry[key] = {**entry, "attempts": attempts}
        # A failed bill keeps its old governor digest, so its change is still new next run.
        state.governor = {
            k: (state.governor.get(k, "") if k in failed else d) for k, d in governor.items()
        }
        state.stamp_id, state.rollcall_id = stamp_id, rollcall_id
        self.counts["retry"] = len(state.retry)

    def retries_due(self, changed: set[str]) -> set[str]:
        """Up to RETRY_PER_RUN failed bills the change lists did not name, fewest tries first.
        The others wait, their tries unspent."""
        waiting = sorted(
            (k for k in self.state.retry if k not in changed),
            key=lambda k: (int(self.state.retry[k].get("attempts", 0)), int(k)),
        )
        self.counts["retry_waiting"] = max(len(waiting) - RETRY_PER_RUN, 0)
        return set(waiting[:RETRY_PER_RUN])

    def sweep(
        self, adapter: MaineAdapter, session_id: int, legislatures: dict[int, parse.Legislature]
    ) -> set[str]:
        """The next bills of the legislature by item id, read again as live: a change the lists
        missed (a stamp edited in place, a sponsor added) is written, and an unchanged bill is
        skipped by its hash. In session one read of SWEEP bills; out of session the day's first
        run reads the legislature through, ITEM_PAGE bills a read, and the day's other idle
        starts read none (K-419: they are the change lists alone). Returns the item ids that
        failed.
        """
        if session_id not in legislatures:
            raise ShapeChanged(f"LegislativeSession: default {session_id} names no legislature")
        state = self.state
        if not self.session:
            if state.swept_on == self.today.isoformat():
                self.counts["sweep_not_due"] = 1
                return set()
            state.swept_on = self.today.isoformat()
        # A queued retry is read by the retry path, as the kind it failed in: a bill the
        # backfill could not write must not be written as live, or its history would alert.
        adapter.held = {int(k) for k in state.retry}
        if state.sweep is None or state.sweep.get("session") != session_id:
            state.sweep = {"session": session_id, "after": 0}
        top, pages = (
            (endpoints.SWEEP, 1)
            if self.session
            else (endpoints.ITEM_PAGE, SWEEP_PAGES_OUT_OF_SESSION)
        )
        failed: set[str] = set()
        for _ in range(pages):
            after = int(state.sweep["after"])
            ref = RawRef(
                SOURCE,
                f"sweep/{session_id}/{after}",
                {"session": session_id, "after": after, "top": top},
            )
            bad = self.commit(adapter, "live", [ref])
            returned = adapter.returned.get(ref.key, [])
            failed |= self.note_failed(adapter, backfill=False)
            if bad:
                self.counts["sweep_failed"] += 1
                if ref.key not in adapter.returned:
                    return failed  # the read failed: the next run reads the same bills
                # A bill failed to commit, and the bills after it in the read were not
                # written: every bill of the read sent to the committer is retried one by
                # one, and the sweep moves on.
                failed |= {str(i) for i in adapter.sent.get(ref.key, [])}
            self.counts["swept"] += len(returned)
            if len(returned) < top:
                state.sweep["after"] = 0  # the end of the legislature: start over
                self.counts["sweep_wrapped"] = 1
                break
            state.sweep["after"] = max(returned)
        return failed

    def read(
        self,
        adapter: MaineAdapter,
        kind: RunKind,
        keys: Iterable[str],
        batch: int = endpoints.BATCH,
    ) -> set[str]:
        """Read these items in batches. Returns the item ids that failed."""
        ids = sorted(int(k) for k in keys)
        batches = [ids[i : i + batch] for i in range(0, len(ids), batch)]
        refs = [RawRef(SOURCE, f"items/{b[0]}-{b[-1]}", {"ids": b}) for b in batches]
        failed_refs = self.commit(adapter, kind, refs)
        failed = {str(i) for r in refs if r.key in failed_refs for i in r.params["ids"]}
        returned = {i for r in refs if r.key not in failed_refs for i in adapter.returned[r.key]}
        self.counts["not_bills"] += sum(
            1
            for r in refs
            if r.key not in failed_refs
            for i in r.params["ids"]
            if i not in returned
        )
        return failed | self.note_failed(adapter, backfill=kind == "backfill")

    def note_failed(self, adapter: MaineAdapter, *, backfill: bool) -> set[str]:
        """Bills whose snapshot failed: logged, and retried by later runs."""
        out: set[str] = set()
        for item_id, error in sorted(adapter.failed_items.items()):
            key = str(item_id)
            out.add(key)
            self.errors.append({"ref": f"item/{key}", "error": error})
            if backfill and key not in self.state.retry:
                self.state.retry[key] = {"attempts": 1, "backfill": True}
        adapter.failed_items.clear()
        return out

    def votes_due(self) -> set[str]:
        due: set[str] = set()
        for key, entry in sorted(self.state.votes.items()):
            if date.fromisoformat(entry["since"]) < self.today - VOTE_WAIT:
                self.state.votes.pop(key)
                self.counts["votes_not_posted"] += 1
            elif self.now - datetime.fromisoformat(entry["checked_at"]) >= VOTE_RECHECK:
                due.add(key)
        return due

    def note_votes(self, adapter: MaineAdapter) -> None:
        for item_id, snap in adapter.parsed.items():
            key = str(item_id)
            if not waiting_votes(snap):
                self.state.votes.pop(key, None)
                continue
            since = self.state.votes.get(key, {}).get("since", self.today.isoformat())
            self.state.votes[key] = {"since": since, "checked_at": self.now.isoformat()}
        self.counts["votes_waiting"] = len(self.state.votes)


def is_due(state: State, cursor: dict[str, Any], session: bool, now: datetime) -> bool:
    return fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("me-legislature"),
    )


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[State], None] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today). `note`
    hands the probe the change-list cursors it watches."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, ME).value
    state = State.load(cursor)
    if note is not None:
        note(state)
    session = fast.in_session(conn, ME, today)
    if not is_due(state, cursor, session, now):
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
        save_cursor(conn, SOURCE, ME, state.cursor())
        if note is not None:
            note(state)  # the feed cursors moved: the probe follows them

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=ME,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class FeedProbe:
    """The cheap check of poll mode (K-762, decision 0726): the three change lists the live run
    reads first, from the cursors the run last saved and handed over by `note`: the Stamp rows
    after its newest ID, the Rollcall rows after its newest ID, and the governor's actions in the
    window. A stamp or roll call row at the current "after ID" URL is a change, even the first
    time the probe sees that URL: the cursor moved after the run read the feed, so a row posted
    since then would otherwise be taken for a baseline and wait for the sweep. The governor's
    list has no rows to count, so its bytes are compared by SHA-256. The governor's URL carries
    the run's local day, so it is rebuilt on each probe (decision 0678)."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.stamp_id = 0
        self.rollcall_id = 0

    def note(self, state: State) -> None:
        self.stamp_id = state.stamp_id or 0
        self.rollcall_id = state.rollcall_id or 0

    def _rows(self, client: Fetcher, url: str, reader: Callable[[bytes], list[Any]]) -> list[Any]:
        resp = client.get(url)
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        return reader(resp.body)

    def __call__(self, client: Fetcher) -> bool:
        today = local_today(self._now())
        changed = bool(self._rows(client, endpoints.stamps_after(self.stamp_id), parse.stamp_feed))
        if self._rows(client, endpoints.rollcalls_after(self.rollcall_id), parse.rollcall_feed):
            changed = True
        if self.state.check(client, endpoints.governor_since(today - GOVERNOR_WINDOW)):
            changed = True
        return changed


def main(argv: list[str]) -> int:
    probe = FeedProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: _probe_run(conn, client, store, probe),
        probe=probe,
        jurisdiction_id=ME,
        timezone=TZ,
    )


def _probe_run(conn: Any, client: Any, store: Any, probe: FeedProbe) -> Any:
    result = run_live(conn, client, store, note=probe.note)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
