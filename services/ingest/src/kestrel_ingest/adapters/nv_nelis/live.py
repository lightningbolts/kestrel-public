"""The Nevada live runner (K-135, decision 0184).

Run as `python -m kestrel_ingest.adapters.nv_nelis.live`, from cron under `flock -n`.

NELIS has no change list: its list pages carry no last-action dates, and the `*/Reports/*`
pages that might are disallowed by robots.txt. So the runner walks every bill in turn:

* Each run reads the session's bill tree (two JSON requests, one per house) to learn every bill
  and its NELIS key. A new bill goes to the front of the walk.
* For each bill in the walk it reads the Overview tab, which holds the full history, the
  hearings, the sponsors, and the final passage totals. The tab is byte-stable between fetches,
  so its SHA-256 is the change signal. An unchanged bill costs that one request.
* A changed bill also costs its Text tab, its Votes tab, and each vote panel under it. Those
  parts are stored raw (rule 3), parsed into one BillSnapshot, and committed. A roll call's
  member list is read back from the raw store when it was stored in the last `REUSE_DAYS`,
  since a vote once taken does not change; only a new roll call's list is fetched. A
  placeholder roll call nobody voted on is not read (K-290, decision 0368).
* In session a run reads at most `IN_SESSION_BILLS` bills and the next run goes on from there,
  so a pass through about 1,200 bills takes about four runs (cron every 5 minutes, about 25
  minutes a pass). While the next session takes prefiled bills, a pass takes about an hour
  (`PREFILING_PASS`): a run reads a twelfth of the bills, at least `PREFILING_MIN`. A new
  bill is still read by the first run that sees it in the tree. Out of session the runner is
  due at the idle pace (5 minutes, decision 0461) and reads a whole pass once a day (below).
* **Idle starts** (K-420, decision 0478). Between sessions a start is the cheap check: the two
  bill trees, which the run reads anyway. A tree is stored raw only when its bytes change, and
  the check reads only the bills new to the tree (an unchanged start costs 2 requests, about
  2 seconds, and writes nothing but the run log, rule 4). NELIS has no change list, no dated
  list, no conditional GET, and no hearing list the adapter reads (the hearings are on each
  Overview), so the whole pass, which catches every other change, runs on the first live
  start of each Pacific day (cursor `swept_on`, the local day of the last out-of-session
  pass) and when a pass stopped part way. A bill that failed waits for that pass.

A session slug the cursor has not read before is read as a backfill: no events, no deliveries
(rule 5). The pass saves its place every `CHUNK` bills, so a stopped backfill resumes, and the
runs stay backfills until the pass finishes. The first live run after it alerts only on real
differences. Bills listed as "Previous Session Bills" (an earlier session's vetoed bills taken
up again) sit under another tree node and are not read: their bill identity is the earlier
session's.
"""

from __future__ import annotations

import hashlib
import math
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.fetch import detail_parts, overview_part
from kestrel_ingest.adapters.nv_nelis.parse import (
    NV,
    SOURCE,
    TZ,
    TreeBill,
    parse_bill,
    parse_tree,
)
from kestrel_ingest.backfill.seed import ensure_state, ordinal
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.fast.sessions import ensure_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

IN_SESSION_BILLS = 300  # bills a run reads in session: about 5 minutes at 1 request a second
PREFILING_PASS = 12  # runs (5 minutes apart) a pass takes while prefiled bills come in: an hour
PREFILING_MIN = 25  # bills a prefiling run reads at the least
REUSE_DAYS = 30  # a roll call's member list stored this recently is read back, not fetched
CHUNK = 25  # bills between cursor saves


def session_slug(today: date) -> str:
    """The regular session to read. Nevada meets in odd years (the 83rd in 2025). From
    November 15 of an even year the next session's prefiled bills are what moves, so the
    runner moves to it; until then it stays on the last one."""
    year = today.year if today.year % 2 else today.year - 1
    if today.year % 2 == 0 and (today.month, today.day) >= (11, 15):
        year = today.year + 1
    return f"{ordinal(83 + (year - 2025) // 2)}{year}"


def regular_session(slug: str) -> tuple[str, str, date, date] | None:
    """A regular session's row: it opens the first Monday in February and lasts 120 days
    (Nevada Constitution art. 4, sec. 2). None for a special session's slug."""
    m = endpoints._REGULAR.match(slug)
    if not m:
        return None
    year = int(m.group(2))
    first = date(year, 2, 1)
    start = first + timedelta(days=(7 - first.weekday()) % 7)
    return (
        endpoints.session_identifier(slug),
        f"{year} Regular Session",
        start,
        start + timedelta(days=119),
    )


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


class NelisAdapter:
    """The pipeline's adapter interface over one session (run_refs calls fetch and parse). The
    walk decides which bills to fetch, so changed_since is not used."""

    name = SOURCE
    jurisdictions = [NV]

    def __init__(
        self,
        client: Any,
        slug: str,
        *,
        session_ended: bool,
        conn: Any = None,
        store: RawStore | None = None,
        now: datetime | None = None,
    ) -> None:
        self.client = client
        self.slug = slug
        self.session_ended = session_ended
        self.conn = conn
        self.store = store
        self.now = now or datetime.now(UTC)
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self.overviews: dict[int, RawPart] = {}  # read by the walk, reused by fetch
        self.bills: dict[int, TreeBill] = {}
        self.reused: dict[str, dict[str, bytes]] = {}  # ref key -> member lists read back
        self.reused_count = 0

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, bill: TreeBill) -> RawRef:
        self.bills[bill.key] = bill
        return RawRef(SOURCE, f"{self.slug}/{bill.identifier}", {"key": bill.key})

    def stored(self, urls: list[str]) -> dict[str, bytes]:
        """The bodies the raw store holds for these member lists, from their newest 200 in
        the last `REUSE_DAYS`. A body that cannot be read or does not match its SHA-256 is
        left out, so the list is fetched again."""
        if self.conn is None or self.store is None or not urls:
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

    def fetch(self, ref: RawRef) -> RawObject:
        key = int(ref.params["key"])
        overview = self.overviews.get(key) or overview_part(self.client, self.slug, key)
        reused: dict[str, bytes] = {}
        details = detail_parts(
            self.client,
            self.slug,
            key,
            stored=self.stored if self.store is not None else None,
            reused=reused,
        )
        self.reused[ref.key] = reused
        self.reused_count += len(reused)
        return RawObject(ref, (overview, *details))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        bill = self.bills[int(raw.ref.params["key"])]
        parts = {**self.reused.pop(raw.ref.key, {}), **{p.name: p.body for p in raw.parts}}
        return [parse_bill(parts, bill, self.slug, session_ended=self.session_ended)]


def session_ended(conn: Any, slug: str, today: date) -> bool:
    cur = conn.cursor()
    cur.execute(
        "select end_date from core.sessions where jurisdiction_id = %s and identifier = %s",
        (NV, endpoints.session_identifier(slug)),
    )
    row = cur.fetchone()
    conn.commit()
    return bool(row and row[0] is not None and row[0] < today)


def read_trees(ctx: RunContext, slug: str, trees: dict[str, str]) -> list[TreeBill]:
    """Both houses' bill trees. Stored raw only when the bytes changed since the last run."""
    bills: list[TreeBill] = []
    for house, node in endpoints.TREE_NODES.items():
        part = fast.get_part(ctx.client, f"tree-{house}", endpoints.tree(slug, node))
        sha = digest(part.body)
        if trees.get(house) != sha:
            ctx.sink(RawObject(RawRef(SOURCE, f"{slug}/tree/{house}"), (part,)))
            trees[house] = sha
            ctx.counts["trees_changed"] += 1
        bills.extend(parse_tree(part.body))
    return bills


def idle_check(*, kind: str, session: bool, pending: list[int], swept_on: Any, day: str) -> bool:
    """An out-of-session live start reads only bills new to the trees (K-420): not a backfill,
    not in session or prefiling, no pass left open, and the pass already ran this local day."""
    return kind == "live" and not session and not pending and swept_on == day


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    slug: str | None = None,
    budget: int | None = None,
) -> RunResult | None:
    """One cron start. None when out of session and already checked within a day."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    slug = slug or session_slug(today)
    value = load_cursor(conn, SOURCE, NV).value
    if value.get("slug") != slug:  # a session not read before: start its backfill
        value = {"slug": slug, "backfill_open": True}
    pending: list[int] = [int(k) for k in value.get("pending") or []]
    sitting = fast.in_session(conn, NV, today)
    session = sitting or fast.prefiling(conn, NV, today)
    if not fast.is_due(
        has_cursor="checked_at" in value,
        backfill_open=bool(value.get("backfill_open")) or bool(pending),
        checked_at=value.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("nv-nelis"),
    ):
        return None
    kind: RunKind = "backfill" if value.get("backfill_open") else "live"
    seen: dict[str, str] = dict(value.get("seen") or {})
    trees: dict[str, str] = dict(value.get("trees") or {})
    day = today.isoformat()
    swept_on = value.get("swept_on")
    adapter = NelisAdapter(
        client,
        slug,
        session_ended=session_ended(conn, slug, today),
        conn=conn,
        store=store,
        now=now,
    )

    def limit_for(bills: int) -> int | None:
        if budget is not None:
            return budget
        if sitting:
            return IN_SESSION_BILLS
        if session:  # prefiling: a pass about each hour
            return max(PREFILING_MIN, math.ceil(bills / PREFILING_PASS))
        return None

    def save(open_pass: bool) -> None:
        save_cursor(
            conn,
            SOURCE,
            NV,
            Cursor(
                {
                    "slug": slug,
                    "backfill_open": bool(value.get("backfill_open")) and open_pass,
                    "pending": pending,
                    "seen": seen,
                    "trees": trees,
                    "swept_on": swept_on,
                    "checked_at": now.isoformat(),
                }
            ),
        )

    def work(ctx: RunContext) -> None:
        nonlocal swept_on
        adapter.client = ctx.client
        bills = {b.key: b for b in read_trees(ctx, slug, trees)}
        row = regular_session(slug)
        if bills and row:  # the first prefiled bill makes the session (K-250, decision 0325)
            ident, name, start, end = row
            ensure_state(ctx.conn, "nv")
            if ensure_session(ctx.conn, NV, ident, name, "regular", start, end):
                ctx.counts["sessions_created"] += 1
        for gone in [k for k in seen if int(k) not in bills]:
            seen.pop(gone)
        pending[:] = [k for k in pending if k in bills]
        fresh = [k for k in sorted(bills) if str(k) not in seen and k not in pending]
        idle = idle_check(kind=kind, session=session, pending=pending, swept_on=swept_on, day=day)
        ctx.counts["lists_unchanged"] = len(endpoints.TREE_NODES) - ctx.counts["trees_changed"]
        ctx.counts["swept"] = 0
        if not idle:
            if not pending:  # a new pass: every bill, in key order
                pending.extend(k for k in sorted(bills) if k not in fresh)
            if kind == "live" and not session:
                swept_on = day  # the day's out-of-session pass (K-420)
        pending[:0] = fresh  # bills never read go first
        # Bills never read are read by this run whatever the limit, so a new bill alerts at once.
        limit = limit_for(len(bills))
        if limit is not None and kind == "live":
            limit = max(limit, len(fresh))
        read = 0
        while pending and (limit is None or read < limit):
            chunk = pending[: CHUNK if limit is None else min(CHUNK, limit - read)]
            changed: list[RawRef] = []
            digests: dict[int, str] = {}
            for key in chunk:
                part = overview_part(ctx.client, slug, key)
                sha = digest(part.body)
                if seen.get(str(key)) == sha:
                    ctx.counts["unchanged"] += 1
                    continue
                adapter.overviews[key] = part
                digests[key] = sha
                changed.append(adapter.ref(bills[key]))
            result = run_refs(
                ctx.conn, adapter, ctx.store, ctx.run_id, ctx.kind, changed, timezone=TZ
            )
            for name in ("fetched", "parsed", "changed", "unchanged", "events"):
                ctx.counts[name] += result.counts.get(name, 0)
            ctx.errors.extend(result.errors)
            failed = {e["ref"] for e in result.errors}
            for key, sha in digests.items():
                if f"{slug}/{bills[key].identifier}" not in failed:
                    seen[str(key)] = sha  # a failed bill is read again next pass
            adapter.overviews.clear()
            del pending[: len(chunk)]
            read += len(chunk)
            ctx.counts["bills_read"] += len(chunk)
            if not idle:
                ctx.counts["swept"] += len(chunk)
            save(open_pass=True)
        if adapter.reused_count:
            ctx.counts["roll_calls_reused"] = adapter.reused_count
        save(open_pass=bool(pending))

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=NV,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


# K-762 (decision 0726): no poll probe. NELIS has no change list and no conditional GET; the
# bill trees list bills only, and actions live in each bill's Overview tab. It keeps its
# 5-minute cron line.
def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.nv_nelis.live",
        run=lambda conn, client, store: run_live(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
