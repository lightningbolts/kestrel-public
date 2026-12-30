"""The South Dakota fast adapter's live runner (K-142 and K-279, decisions 0185 and 0357).

    python -m kestrel_ingest.adapters.sd_legislature.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab). In session every start
polls; out of session one run a day does (decision 0150, `fast.is_due`).

A poll is one request: `GET /api/Bills/BillStatus/{SessionId}`, every bill of the session with
its whole action log, about 3.7 MB. The host caches it for 60 seconds and sends no ETag or
Last-Modified, so a conditional GET is not possible. Instead the cursor keeps the SHA-256 of the
last body stored: an identical body is not stored again (rule 4; the raw store is
content-addressed anyway). Parsing it takes about 50 ms, so every run parses it.

Each bill's entry is compared with the digest it was last read with. Only a bill whose entry
changed is read: its detail (sponsors and keywords), its versions, and each of its roll calls
(`/api/Votes/{VoteId}`). A roll call's body is read back from the raw store when one fetched in
the last REUSE_DAYS days has the same yeas and nays as the bill's entry, so a changed bill costs
2 requests plus its new roll calls. Then the bill's snapshot is hashed: when the hash equals the
one stored for the bill, nothing is stored or committed (rule 4). Otherwise the payloads are
stored raw (rule 3) and committed through the shared committer (`pipeline.runner.run_refs`). In
session no bill is read after BUDGET seconds; bills left over keep their old digest and go first
in the next run.

A bill that fails is kept in `retry` with the entry digest it failed on, and is not counted as
changed again until its entry moves. A live run retries at most RETRY_PER_RUN of them, fewest
attempts first. A bill that failed in the backfill stays quiet: it is written as a backfill.

A version is often posted hours after the action that made it, and a sponsor can be added with
no action, so the entry does not move. Two checks catch those:

* Each bill read live is rechecked once a day for RECHECK_DAYS days: its versions are read, and
  the bill is read again when they changed. In session a run rechecks at most RECHECK_PER_RUN.
* A sweep reads the SWEEP_IN_SESSION bills (SWEEP_OUT_OF_SESSION out of session) read longest
  ago, skipping any read today. In session that covers all 666 bills of 2026 every day.

The first run has no cursor: it is a backfill (rule 5), writes no events and no deliveries, and
saves its progress every BACKFILL_CHUNK bills, so a stopped backfill resumes. Sessions are read
once a day; when the site's current session changes (in January), its bills are new and arrive
live.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.sd_legislature.parse import (
    SD,
    SOURCE,
    TZ,
    SdSession,
    bill_digest,
    bill_key,
    bill_status_url,
    bill_url,
    build_snapshot,
    current_session,
    parse_bill_status,
    parse_detail,
    parse_sessions,
    parse_versions,
    parse_vote,
    sessions_url,
    versions_url,
    vote_ids,
    vote_url,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext, get_part
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.pipeline.stored_hashes import read_stored
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.sd_legislature.live"
BUDGET = 150.0  # seconds; in session, no new bill is read after this (cron runs every 5 min)
BACKFILL_CHUNK = 25  # bills between saved backfill progress
RECHECK_DAYS = 3  # a bill read live has its versions rechecked once a day for this many days
RECHECK_PER_RUN = 5  # in session; out of session the one daily run rechecks every one due
RETRY_PER_RUN = 5  # failed bills a live run reads again
SWEEP_IN_SESSION = 3  # bills read longest ago that each run reads again
SWEEP_OUT_OF_SESSION = 50
REUSE_DAYS = 30  # a roll call fetched this recently is read back from the raw store
MEDIA = "application/json"


@dataclass
class State:
    """The adapter's `ingest.cursors` row."""

    session_id: int | None = None
    session: str | None = None  # the session identifier: '2026'
    status_sha: str | None = None  # the last BillStatus body stored raw
    bills: dict[str, str] = field(default_factory=dict)  # 'HB 1001' -> entry digest last read
    fetched: dict[str, str] = field(default_factory=dict)  # key -> local day its pages were read
    # key -> {digest (the entry it failed on), attempts, quiet (failed in the backfill)}
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    # key -> {on (read live), versions (their SHA-256), checked (the day last rechecked)}
    recent: dict[str, dict[str, str]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None  # {"todo": [keys], "done": n}
    sessions_on: str | None = None  # the local day Sessions was last read
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        known = {k: v for k, v in value.items() if k in cls.__dataclass_fields__}
        state = cls(**known)
        # Before K-279 a bill that failed in the backfill sat in `silent`, with no digest.
        for key in value.get("silent") or []:
            state.retry.setdefault(key, {"digest": None, "attempts": 1, "quiet": True})
        return state

    def cursor(self) -> Cursor:
        return Cursor({k: getattr(self, k) for k in self.__dataclass_fields__})


class SdAdapter:
    """One bill per ref: `fetch` reads its detail, versions and roll calls; `parse` builds its
    snapshot from those and the BillStatus entry the ref carries.

    `stored` (set by the run) maps roll call URLs to bodies the raw store already holds; those
    are not fetched or stored again. `prefetched` holds parts the run already fetched (a
    rechecked versions list). A ref fetched once is answered from memory the second time, so
    the run can hash a bill before it hands it to `run_refs`."""

    name = SOURCE
    jurisdictions = [SD]

    def __init__(
        self,
        client: Fetcher,
        session: str,
        stored: Callable[[dict[str, dict[str, Any]]], dict[str, bytes]] | None = None,
    ) -> None:
        self.client = client
        self.session = session
        self.stored = stored
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.versions_sha: dict[str, str] = {}
        self.prefetched: dict[str, RawPart] = {}
        self.reused = 0
        self._fetched: dict[str, RawObject] = {}  # ref key -> the parts fetched (to store)
        self._whole: dict[str, RawObject] = {}  # ref key -> every part (to parse)

    def ref(self, bill: dict[str, Any]) -> RawRef:
        return RawRef(SOURCE, f"{self.session}/{bill_key(bill)}", {"bill": bill})

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:  # the runner picks the refs
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        if ref.key in self._fetched:
            return self._fetched[ref.key]
        bill = ref.params["bill"]
        bill_id = int(bill["BillId"])
        url = versions_url(bill_id)
        versions = self.prefetched.pop(url, None) or get_part(self.client, "versions", url)
        fetched = [get_part(self.client, "legislation", bill_url(bill_id)), versions]
        whole = list(fetched)
        summaries = {int(a["Vote"]["VoteId"]): a["Vote"] for a in bill["ActionLogs"] if a["Vote"]}
        wanted = {vote_url(v): summaries[v] for v in vote_ids(bill)}
        held = self.stored(wanted) if self.stored and wanted else {}
        for v in vote_ids(bill):
            u = vote_url(v)
            if u in held:
                self.reused += 1
                whole.append(RawPart(f"vote-{v}", u, versions.fetched_at, 200, MEDIA, held[u]))
                continue
            part = get_part(self.client, f"vote-{v}", u)
            fetched.append(part)
            whole.append(part)
        self.versions_sha[bill_key(bill)] = _sha(versions.body)
        raw = RawObject(ref, tuple(fetched))
        self._fetched[ref.key] = raw
        self._whole[ref.key] = RawObject(ref, tuple(whole))
        return raw

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        whole = self._whole.get(raw.ref.key, raw)
        bill = whole.ref.params["bill"]
        votes = {}
        for part in whole.parts:
            if part.name.startswith("vote-"):
                votes[int(part.name.removeprefix("vote-"))] = parse_vote(part.body)
        return [
            build_snapshot(
                bill,
                parse_detail(whole.part("legislation").body),
                parse_versions(whole.part("versions").body),
                votes,
                session_identifier=self.session,
            )
        ]

    def forget(self) -> None:
        self._fetched.clear()
        self._whole.clear()


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def same_counts(body: bytes, summary: dict[str, Any]) -> bool:
    """A stored roll call still matches the bill's entry: the same yeas and nays. (The entry's
    excused count is not reliable, decision 0185, so it is not compared.)"""
    try:
        data = json.loads(body)
        return bool(data["Yeas"] == summary.get("Yeas") and data["Nays"] == summary.get("Nays"))
    except (ValueError, KeyError, TypeError):
        return False


def ensure_sd(conn: Any, session: SdSession) -> None:
    """South Dakota, its chambers, and the session the bills are numbered in. The session row
    carries no dates: Open States dates it (its scraper's start and end dates), and a session
    with no end date would read as in session for good."""
    ensure_state(conn, "sd")
    name = session.name if session.special else f"{session.identifier} Regular Session"
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, %s, true) on conflict (jurisdiction_id, identifier) do nothing",
        (SD, session.identifier, name, "special" if session.special else "regular"),
    )
    conn.commit()


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    sweep: int | None = None  # bills the sweep reads this run; None: by session
    hashes: dict[str, bytes] = field(default_factory=dict)  # stored content_hash by source_key
    asked: set[str] = field(default_factory=set)  # the keys `hashes` was read for, once a run
    read: set[str] = field(default_factory=set)  # bills read this run

    def over_budget(self) -> bool:
        return self.session and self.clock() - self.started >= BUDGET

    def adapter(self) -> SdAdapter:
        assert self.state.session is not None
        return SdAdapter(self.client, self.state.session, stored=self.stored)

    # --- the raw store and the stored hashes --------------------------------------------------

    def stored(self, wanted: dict[str, dict[str, Any]]) -> dict[str, bytes]:
        """The bodies the raw store holds for these roll calls, from their newest 200 in the
        last REUSE_DAYS, when they still match the entry's counts. A body that cannot be read,
        does not match its hash, or reports other counts is left out, so it is fetched again."""
        cur = self.conn.cursor()
        cur.execute(
            "select distinct on (url) url, sha256, object_key from ingest.raw_objects"
            " where source = %s and url = any(%s) and http_status = 200 and fetched_at > %s"
            " order by url, fetched_at desc",
            (SOURCE, list(wanted), self.now - timedelta(days=REUSE_DAYS)),
        )
        rows = cur.fetchall()
        self.conn.commit()
        held: dict[str, bytes] = {}
        for url, sha, key in rows:
            try:
                body = self.store.get(key)
            except Exception:  # missing from the store: fetch it again
                continue
            if hashlib.sha256(body).digest() == bytes(sha) and same_counts(body, wanted[url]):
                held[url] = body
        return held

    def local_hash(self, adapter: SdAdapter, raw: RawObject) -> bytes | None:
        """The content_hash of the bill's snapshot; None when it does not parse."""
        try:
            return content_hash(normalize(adapter.parse(raw)[0]))
        except Exception:
            return None

    def unchanged(self, raw: RawObject, local: bytes | None) -> bool:
        """True when the bill's snapshot hashes (`local`) the same as the stored one, so the
        committer would write nothing (rule 4). Any doubt (not stored, a parse error) sends the
        bill to the committer, which stores it raw first (rule 3). The stored hashes of the
        run's bills are read by `commit` (K-1050)."""
        stored = self.hashes.get(raw.ref.key)
        if stored is None or local is None:
            return False
        same = local == stored
        if same:
            self.counts["unchanged"] += 1
            self.counts["hash_skipped"] += 1
        return same

    # --- sessions ----------------------------------------------------------------------------

    def _get(self, name: str, url: str, key: str) -> RawPart:
        part = get_part(self.client, name, url)
        self.sink(RawObject(RawRef(SOURCE, key, {}), (part,)))
        return part

    def sessions(self) -> None:
        state = self.state
        if state.session_id is not None and state.sessions_on == self.today.isoformat():
            return
        part = self._get("sessions", sessions_url(), "sessions")
        current = current_session(parse_sessions(part.body))
        state.sessions_on = self.today.isoformat()
        if state.session_id is not None and state.session_id != current.session_id:
            # A new session: its bills are new (live), and the old session's state is done.
            self.counts["new_session"] += 1
            state.bills, state.fetched, state.retry, state.recent = {}, {}, {}, {}
            state.status_sha = None
        state.session_id, state.session = current.session_id, current.identifier
        ensure_sd(self.conn, current)

    # --- the poll ----------------------------------------------------------------------------

    def status(self) -> dict[str, dict[str, Any]]:
        """Every bill of the session by key. The body is stored raw unless it is the one
        stored last."""
        state = self.state
        assert state.session_id is not None
        part = get_part(self.client, "billstatus", bill_status_url(state.session_id))
        sha = _sha(part.body)
        if sha == state.status_sha:
            self.counts["unchanged_polls"] += 1
        else:
            self.sink(RawObject(RawRef(SOURCE, f"{state.session}/billstatus", {}), (part,)))
            state.status_sha = sha
        bills = {bill_key(b): b for b in parse_bill_status(part.body)}
        self.counts["bills_listed"] = len(bills)
        return bills

    # --- reading bills -----------------------------------------------------------------------

    def commit(self, adapter: SdAdapter, kind: RunKind, bills: list[dict[str, Any]]) -> set[str]:
        """Read these bills; store, parse and commit the ones whose snapshot changed. Returns
        the keys that failed, which go to `retry`."""
        failed: set[str] = set()
        sent: set[str] = set()
        fetched: list[tuple[dict[str, Any], RawObject, bytes | None]] = []
        for b in bills:
            ref = adapter.ref(b)
            self.read.add(bill_key(b))
            try:
                raw = adapter.fetch(ref)
            except Exception as e:  # as run_refs logs a fetch that fails
                self.errors.append({"ref": ref.key, "error": f"{type(e).__name__}: {e}"})
                failed.add(bill_key(b))
                continue
            fetched.append((b, raw, self.local_hash(adapter, raw)))
        pairs = [(raw.ref.key, h) for _, raw, h in fetched]
        like = f"{self.state.session}/%"
        read_stored(self.conn, SOURCE, like, pairs, self.hashes, self.asked)
        send = [b for b, raw, h in fetched if not self.unchanged(raw, h)]
        if send:
            refs = [adapter.ref(b) for b in send]
            result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
            self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
            self.errors.extend(result.errors)
            failed |= {e["ref"].split("/", 1)[1] for e in result.errors}
            sent = {bill_key(b) for b in send}
            for key in sent:
                self.hashes.pop(f"{adapter.session}/{key}", None)
        if adapter.reused:
            self.counts["votes_reused"] += adapter.reused
            adapter.reused = 0
        adapter.forget()
        for b in bills:
            key = bill_key(b)
            if key in failed:
                self.failed(b, kind)
            else:
                self.done(adapter, b, kind, key in sent)
        return failed

    def done(self, adapter: SdAdapter, bill: dict[str, Any], kind: RunKind, sent: bool) -> None:
        state, key, today = self.state, bill_key(bill), self.today.isoformat()
        state.bills[key] = bill_digest(bill)
        state.fetched[key] = today
        state.retry.pop(key, None)
        sha = adapter.versions_sha.get(key)
        if sha is None:
            return
        if sent and kind == "live":
            state.recent[key] = {"on": today, "versions": sha, "checked": today}
        elif key in state.recent:
            state.recent[key].update(versions=sha, checked=today)

    def failed(self, bill: dict[str, Any], kind: RunKind) -> None:
        key = bill_key(bill)
        held = self.state.retry.get(key, {})
        self.state.retry[key] = {
            "digest": bill_digest(bill),
            "attempts": int(held.get("attempts", 0)) + 1,
            "quiet": bool(held.get("quiet")) or kind == "backfill",
        }

    def one(self, adapter: SdAdapter, bill: dict[str, Any]) -> None:
        """One bill in a live run: quiet (as a backfill) when it failed in the backfill."""
        quiet = bool(self.state.retry.get(bill_key(bill), {}).get("quiet"))
        self.commit(adapter, "backfill" if quiet else "live", [bill])

    # --- the backfill and the live run -------------------------------------------------------

    def backfill(self, bills: dict[str, dict[str, Any]]) -> None:
        state = self.state
        if state.backfill is None:
            state.backfill = {"todo": sorted(bills), "done": 0}
            save_cursor(self.conn, SOURCE, SD, state.cursor())
        adapter = self.adapter()
        todo = list(state.backfill["todo"])
        done = int(state.backfill["done"])
        while done < len(todo):
            chunk = [bills[k] for k in todo[done : done + BACKFILL_CHUNK] if k in bills]
            self.commit(adapter, "backfill", chunk)
            done += BACKFILL_CHUNK
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, SD, state.cursor())
        state.backfill = None

    def is_change(self, key: str, bill: dict[str, Any]) -> bool:
        """The entry moved since it was last read. A failed bill whose entry has not moved
        since it failed is a retry, not a change."""
        digest = bill_digest(bill)
        if self.state.bills.get(key) == digest:
            return False
        held = self.state.retry.get(key)
        return held is None or held.get("digest") not in (None, digest)

    def live(self, bills: dict[str, dict[str, Any]]) -> None:
        state = self.state
        adapter = self.adapter()
        changed = sorted(k for k, b in bills.items() if self.is_change(k, b))
        self.counts["bills_changed"] = len(changed)
        left = 0
        for i, key in enumerate(changed):
            if self.over_budget():
                left = len(changed) - i
                break
            self.one(adapter, bills[key])
        self.counts["bills_left"] = left
        # Retries, fewest attempts first.
        waiting = sorted(
            (k for k in state.retry if k in bills and k not in self.read),
            key=lambda k: (int(state.retry[k].get("attempts", 0)), k),
        )
        self.counts["retries_waiting"] = max(0, len(waiting) - RETRY_PER_RUN)
        for key in waiting[:RETRY_PER_RUN]:
            if self.over_budget():
                break
            self.counts["retried"] += 1
            self.one(adapter, bills[key])
        for key in self.recheck(adapter, bills):
            self.one(adapter, bills[key])
        self.sweep_bills(adapter, bills)
        cutoff = (self.today - timedelta(days=RECHECK_DAYS)).isoformat()
        state.recent = {k: v for k, v in state.recent.items() if v["on"] > cutoff}

    def recheck(self, adapter: SdAdapter, bills: dict[str, dict[str, Any]]) -> list[str]:
        """Bills read live lately and not checked today whose versions changed. Their new
        versions list goes with the bill, so it is not fetched twice."""
        state, today = self.state, self.today.isoformat()
        due = sorted(
            (v.get("checked", v["on"]), k)
            for k, v in state.recent.items()
            if k in bills and k not in self.read and v.get("checked", v["on"]) < today
        )
        cap = RECHECK_PER_RUN if self.session else None
        out = []
        for _, key in due[:cap]:
            if self.over_budget():
                break
            url = versions_url(int(bills[key]["BillId"]))
            try:
                part = get_part(self.client, "versions", url)
            except Exception as e:
                self.errors.append(
                    {"ref": f"{state.session}/{key}", "error": f"{type(e).__name__}: {e}"}
                )
                continue
            self.counts["versions_rechecked"] += 1
            state.recent[key]["checked"] = today
            if _sha(part.body) != state.recent[key].get("versions"):
                adapter.prefetched[url] = part  # stored raw with the bill (rule 3)
                out.append(key)
        return out

    def sweep_bills(self, adapter: SdAdapter, bills: dict[str, dict[str, Any]]) -> None:
        """The bills read longest ago, none read today: a change the entry does not show (a
        sponsor added, a version posted late) is caught within a day in session."""
        state, today = self.state, self.today.isoformat()
        n = self.sweep
        if n is None:
            n = SWEEP_IN_SESSION if self.session else SWEEP_OUT_OF_SESSION
        due = sorted(
            (state.fetched.get(k, ""), k)
            for k in bills
            if k in state.bills
            and k not in state.retry
            and k not in self.read
            and state.fetched.get(k, "") < today
        )
        for _, key in due[:n]:
            if self.over_budget():
                break
            self.counts["swept"] += 1
            self.one(adapter, bills[key])


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    sweep: int | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `sweep` sets the sweep's size (None: by session)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, SD).value
    state = State.load(cursor)
    session = fast.in_session(conn, SD, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("sd-legislature"),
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
            conn, client, store, run_id, kind, now, today, session,
            state=state, clock=clock, started=clock(), sweep=sweep,
        )  # fmt: skip

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        ctx.sessions()
        bills = ctx.status()
        if kind == "backfill":
            ctx.backfill(bills)
        else:
            ctx.live(bills)
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, SD, state.cursor())
        ctx.counts["retry"] = len(state.retry)
        ctx.counts["silent"] = sum(1 for v in state.retry.values() if v.get("quiet"))

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=SD,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


# K-762 (decision 0726): no poll probe. The run's trigger is a 3.7 MB (about 505 KB gzipped)
# BillStatus body with no validators; hashing it after decompression every 15 seconds is about
# 3 GB a day. Its 5-minute start is the cheaper check.
def main(argv: list[str]) -> int:
    return fast.main(argv, source=SOURCE, module=MODULE, run=lambda c, h, s: run_live(c, h, s))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
