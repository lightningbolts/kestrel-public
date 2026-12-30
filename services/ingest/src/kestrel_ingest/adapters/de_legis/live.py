"""The Delaware fast adapter's live runner (K-143, decision 0186).

    python -m kestrel_ingest.adapters.de_legis.live

Cron starts it every 5 minutes under `flock -n`. In session each start polls; out of session it
runs once a day (decision 0149, section 1).

A poll reads the change lists, each stored raw before it is parsed (rule 3):

* the eight stage feeds (Introduced, Committee, Out of Committee, In Lieu, Stricken, House
  Passed, Senate Passed, Governor Signed). Their links change with each General Assembly, so
  the RSS page is read once a day for them, together with the All Legislation page, which names
  the current General Assembly;
* the Daily Record of today, and of the last day read when that was an earlier day (its last
  rows), with the bills of each committee the record lists as reporting or assigning.

Each row has a signature (its status, its text and its step time). A row whose signature moved
names a bill: the bill, and its substitutes, are read again and committed as one snapshot. The
signatures are saved only for bills that committed, so a failed bill is read again next time.

The first run (no cursor) is a backfill (rule 5): it notes every change list row as seen, then
reads every bill of each held General Assembly from the full list, 20 a page, and commits them
with no events and no deliveries. It saves its place after each page and each 25 bills, so a
stopped backfill resumes. The first live run after it alerts only on real differences.

The held General Assemblies (K-493, decision 0543) are the one the All Legislation page selects
and, until that one first sits in January, the one before it: the site moves to the next
General Assembly right after the November election, two months before it has a bill. The
cursor's `held` lists each General Assembly whose full list was read; a run that finds a held
one missing from it (a new General Assembly, or a cursor from before K-493) is a backfill of
that list, so the cursor that read only the empty 154th on 2026-11-28 reads the 153rd's bills
on its next start.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.de_legis import hearings, parse
from kestrel_ingest.adapters.de_legis.family import family_ids, fetch_family, post_part
from kestrel_ingest.adapters.de_legis.parse import DE, SOURCE, TZ, Change
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.de_legis.live"
CHUNK = 25  # bills between saved backfill progress
FEEDS = 8  # the RSS page has listed eight stage feeds in every General Assembly so far
KEEP_HELD = 4  # General Assemblies the cursor remembers as read


def held_gas(ga: int, today: date) -> list[int]:
    """The General Assemblies the adapter holds on `today`, given the site's current one: that
    one, and the one before it until the current one first sits (decision 0543)."""
    return [ga, ga - 1] if today < parse.ga_dates(ga)[0] else [ga]


def ensure_ga(conn: Any, ga: int) -> None:
    """Delaware, its chambers, and the General Assembly's numbering session. An existing row
    (Open States writes the same identifier, '153') is left as it is."""
    ensure_state(conn, "de")
    identifier, name, start, end = parse.session_row(ga)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'biennium', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (DE, identifier, name, start, end),
    )


class FamilyAdapter:
    """The runner's adapter for `run_refs`: one ref is one bill and its substitutes."""

    name = SOURCE
    jurisdictions = [DE]

    def __init__(self, client: Any) -> None:
        self.client = client
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self.read: dict[str, list[int]] = {}  # ref key -> every legislation id its fetch read
        self.bills: dict[str, tuple[str, int]] = {}  # ref key -> (source_key, the bill's id)

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        raw = fetch_family(self.client, ref)
        self.read[ref.key] = family_ids(raw)
        return raw

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        snap = parse.family_snapshot(raw)
        if snap is None:  # only amendments were read: nothing to commit
            self.skipped.append(raw.ref.key)
            return []
        base = parse.family_members(raw)[0]
        self.bills[raw.ref.key] = (snap.source_key, base.legislation_id)
        return [snap]


class Runner:
    def __init__(
        self,
        conn: Any,
        client: Any,
        store: RawStore,
        now: datetime,
        *,
        note: Callable[[list[str]], None] | None = None,
    ) -> None:
        self.conn = conn
        self.client = client
        self.store = store
        self.now = now
        self.note = note
        self.today = fast.local_today(now, TZ)
        self.state: dict[str, Any] = dict(load_cursor(conn, SOURCE, DE).value)

    # --- the cursor ---------------------------------------------------------------------------

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, DE, Cursor(self.state))

    @property
    def seen(self) -> dict[str, str]:
        return self.state.setdefault("seen", {})  # type: ignore[no-any-return]

    @property
    def ids(self) -> dict[str, int]:
        return self.state.setdefault("ids", {})  # type: ignore[no-any-return]

    @property
    def held(self) -> list[int]:
        return self.state.setdefault("held", [])  # type: ignore[no-any-return]

    def pending(self) -> list[int]:
        """The held General Assemblies whose full list no backfill has read yet."""
        ga = self.state.get("ga")
        if ga is None:
            return []
        done = set(self.state.get("held") or [])
        return [g for g in held_gas(int(ga), self.today) if g not in done]

    @property
    def retry(self) -> dict[str, int]:
        return self.state.setdefault("retry", {})  # type: ignore[no-any-return]

    # --- one cron start -----------------------------------------------------------------------

    def run(self) -> RunResult | None:
        ensure_state(self.conn, "de")
        self.conn.commit()
        session = fast.in_session(self.conn, DE, self.today)
        backfill_open = self.state.get("backfill") is not None or bool(self.pending())
        if not fast.is_due(
            has_cursor=bool(self.state),
            backfill_open=backfill_open,
            checked_at=self.state.get("checked_at"),
            session=session,
            now=self.now,
            idle_every=idle_every("de-legis"),
        ):
            return None
        kind: RunKind = "backfill" if not self.state or backfill_open else "live"
        return fast.run_cycle(
            self.conn,
            self.client,
            self.store,
            source=SOURCE,
            jurisdiction_id=DE,
            kind=kind,
            now=self.now,
            today=self.today,
            session=session,
            work=self.work,
        )

    def work(self, ctx: RunContext) -> None:
        if not self.state:
            self.start_backfill(ctx)
        if self.state.get("backfill") is None:
            self.plan_backfill()
        if self.state.get("backfill") is not None:
            self.backfill(ctx)
        else:
            self.poll(ctx)
        self.state["checked_at"] = self.now.isoformat()
        self.save()

    # --- change lists -------------------------------------------------------------------------

    def keep(self, ctx: RunContext, part: RawPart) -> RawPart:
        """Raw first (rule 3): one raw_objects row per change list payload."""
        ctx.sink(RawObject(RawRef(SOURCE, f"list/{part.name}"), (part,)))
        return part

    def read_index(self, ctx: RunContext) -> None:
        """Once a day: the feed links, and the current General Assembly."""
        page = self.keep(ctx, fast.get_part(ctx.client, "rss", parse.RSS_PAGE))
        links = parse.feed_links(page.body)
        if len(links) != FEEDS:
            ctx.errors.append(
                {"ref": "rss", "error": f"the RSS page links {len(links)} feeds, not {FEEDS}"}
            )
        self.state["feeds"] = links
        page = self.keep(ctx, fast.get_part(ctx.client, "all", parse.ALL_PAGE))
        ga = parse.current_ga(page.body)
        if ga != self.state.get("ga"):
            ensure_ga(self.conn, ga)
            self.conn.commit()
            self.state["ga"] = ga
        self.state["index_on"] = self.today.isoformat()

    def changes(self, ctx: RunContext, days: list[date]) -> list[Change]:
        if self.state.get("index_on") != self.today.isoformat() or not self.state.get("feeds"):
            self.read_index(ctx)
        if self.note is not None:
            self.note(list(self.state["feeds"]))  # the probe learns which feeds a run reads
        found: list[Change] = []
        for url in self.state["feeds"]:
            part = self.keep(ctx, fast.get_part(ctx.client, "feed", url))
            found += parse.feed_changes(url, part.body)
        for day in days:
            part = self.keep(ctx, fast.get_part(ctx.client, "daily", parse.daily_url(day)))
            record = parse.daily_record(part.body)
            found += record.changes
            for kind, committees in (
                ("report", record.reports),
                ("assignment", record.assignments),
            ):
                for cid in committees:
                    url = parse.committee_url(kind, cid, day)
                    part = self.keep(ctx, post_part(ctx.client, "committee", url))
                    found += parse.committee_changes(kind, cid, part.body)
        ctx.counts["change_rows"] += len(found)
        return found

    # --- committing bills ---------------------------------------------------------------------

    def ref_for(self, start: int, display: str) -> RawRef:
        """A family's ref: keyed by its bill when the display text names one, and started at
        the bill's own id when the cursor knows it (no walk up)."""
        code = parse.base_code(display)
        if code is None:
            return RawRef(SOURCE, f"id/{start}", {"id": start})
        # Between the election and January the lists can name a bill of the General Assembly
        # before the current one: key it by the General Assembly whose id map holds it.
        keys = [parse.family_key(g, code) for g in held_gas(int(self.state["ga"]), self.today)]
        key = next((k for k in keys if k in self.ids), keys[0])
        return RawRef(SOURCE, key, {"id": self.ids.get(key, start)})

    def commit(self, ctx: RunContext, refs: list[RawRef]) -> set[str]:
        """Fetch, store, parse and commit each family. Returns the ref keys that failed."""
        adapter = FamilyAdapter(ctx.client)
        done: set[int] = set()

        def todo() -> Iterator[RawRef]:
            for ref in refs:
                if int(ref.params["id"]) in done:  # read already, under another ref
                    continue
                yield ref
                done.update(adapter.read.get(ref.key, []))

        result = run_refs(
            self.conn,
            adapter,
            ctx.store,
            ctx.run_id,
            ctx.kind,
            todo(),
            timezone=TZ,
            prepare=lambda snap: ensure_ga(self.conn, int(snap.session_identifier)),
        )
        ctx.counts.update(result.counts)
        ctx.errors.extend(result.errors)
        for source_key, bill_id in adapter.bills.values():
            self.ids[source_key] = bill_id
        return {e["ref"] for e in result.errors}

    # --- the backfill -------------------------------------------------------------------------

    def start_backfill(self, ctx: RunContext) -> None:
        """Note every change list row as seen (which also reads the current General
        Assembly); `plan_backfill` then plans the full lists."""
        self.state["day"] = self.today.isoformat()
        for c in self.changes(ctx, [self.today]):
            self.seen[c.key] = c.signature
        self.state["held"] = []
        self.save()

    def plan_backfill(self) -> None:
        """Plan the full list of the next held General Assembly no backfill has read."""
        pending = self.pending()
        if pending:
            self.state["backfill"] = {"ga": pending[0], "page": 1, "pages": None, "todo": []}
            self.save()

    def backfill(self, ctx: RunContext) -> None:
        while self.state.get("backfill") is not None:
            self.backfill_ga(ctx)
            self.plan_backfill()

    def backfill_ga(self, ctx: RunContext) -> None:
        b = self.state["backfill"]
        ga = int(b["ga"])
        ensure_ga(self.conn, ga)
        self.conn.commit()
        while b["pages"] is None or b["page"] <= b["pages"]:
            url = parse.all_legislation_url(ga, b["page"])
            part = self.keep(ctx, post_part(ctx.client, "list", url))
            total, bills = parse.all_legislation(part.body)
            b["pages"] = math.ceil(total / parse.PAGE_SIZE)
            for bill in bills:
                key = parse.family_key(ga, bill.code)
                self.ids.setdefault(key, bill.legislation_id)
                if key not in b["todo"]:
                    b["todo"].append(key)
            b["page"] += 1
            self.save()
        while b["todo"]:
            chunk = b["todo"][:CHUNK]
            refs = [RawRef(SOURCE, key, {"id": self.ids[key]}) for key in chunk]
            failed = self.commit(ctx, refs)
            for key in chunk:
                if key in failed:
                    self.retry[key] = self.ids[key]
            del b["todo"][: len(chunk)]
            self.save()
        self.state["held"] = sorted({*self.held, ga})[-KEEP_HELD:]
        self.state["backfill"] = None

    # --- a live poll --------------------------------------------------------------------------

    def poll(self, ctx: RunContext) -> None:
        last = date.fromisoformat(self.state.get("day") or self.today.isoformat())
        days = sorted({last, self.today})
        moved: dict[str, list[Change]] = {}
        starts: dict[str, RawRef] = {}
        for c in self.changes(ctx, days):
            if self.seen.get(c.key) == c.signature:
                continue
            ref = self.ref_for(c.legislation_id, c.display)
            starts.setdefault(ref.key, ref)
            moved.setdefault(ref.key, []).append(c)
        for key, lid in self.retry.items():
            starts.setdefault(key, RawRef(SOURCE, key, {"id": lid}))
        ctx.counts["changed_rows"] += sum(len(v) for v in moved.values())
        failed = self.commit(ctx, list(starts.values()))
        for key, ref in starts.items():
            if key in failed:
                self.retry[key] = int(ref.params["id"])
                continue
            self.retry.pop(key, None)
            for c in moved.get(key, []):
                self.seen[c.key] = c.signature
        self.state["day"] = self.today.isoformat()


def run(
    conn: Any,
    client: Any,
    store: RawStore,
    now: datetime | None = None,
    *,
    note: Callable[[list[str]], None] | None = None,
) -> RunResult | None:
    return Runner(conn, client, store, now or datetime.now(UTC), note=note).run()


def feed_digest(url: str, body: bytes) -> str:
    """The feed's items and their signatures, without the channel's per-request `lastBuildDate`:
    a quiet source that moves only that timestamp must not look changed."""
    rows = sorted((c.key, c.signature) for c in parse.feed_changes(url, body))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


class DailyRecordProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the Daily
    Record of today, and of each stage feed the run holds in its cursor. The run reads the eight
    feeds before the Daily Record (decision 0186), so a change that only a feed shows must be
    seen within one probe, not left to the five-minute sweep. Feeds are compared by their items
    (`parse.feed_changes`), not their bytes, so an RSS `lastBuildDate` alone does not fire. A new
    local day's record is a change even before it has a row, so the poller does not wait for its
    bytes to differ."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None
        self.feeds: list[str] = []
        self.feed_validators: dict[str, dict[str, str]] = {}
        self.feed_seen: dict[str, str] = {}

    def note(self, feeds: list[str]) -> None:
        """The run's cursor just told us which stage feeds it reads."""
        self.feeds = list(feeds)

    def _feed_changed(self, client: Any, url: str) -> bool:
        held = self.feed_validators.get(url, {})
        resp = client.get(url, etag=held.get("etag"), last_modified=held.get("last_modified"))
        if resp.status == 304:
            return False
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        fresh = {k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified)) if v}
        if fresh:
            self.feed_validators[url] = fresh
        else:
            self.feed_validators.pop(url, None)
        digest = feed_digest(url, resp.body)
        before = self.feed_seen.get(url)
        self.feed_seen[url] = digest
        return before is not None and before != digest

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        url = parse.daily_url(today)
        if self.day is None:
            self.day = today
            self.state.check(client, url)  # the start run just read it: a baseline
            for feed in self.feeds:
                self._feed_changed(client, feed)  # the same: a baseline
            return False
        changed = today != self.day
        self.day = today
        if self.state.changed(client, [url]):
            changed = True
        for feed in self.feeds:
            if self._feed_changed(client, feed):
                changed = True
        return changed


def _run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    note: Callable[[list[str]], None] | None = None,
) -> RunResult | None:
    result = run(conn, client, store, note=note)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


def main(argv: list[str]) -> int:
    probe = DailyRecordProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: _run_live(conn, client, store, note=probe.note),
        probe=probe,
        jurisdiction_id=DE,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
