"""The Puerto Rico SUTRA runner (K-150, decisions 0149 and 0151).

    python -m kestrel_ingest.adapters.pr_sutra.live

Cron starts it every 5 minutes. SUTRA has no feed, no API and no conditional GET (every page is
`Cache-Control: no-store`, with no ETag or Last-Modified). Its search page filters measures by
event date (`fecha_evento_desde`, `fecha_evento_hasta`), and that is the change list:

1. **Today's list**, every run: every page of the measures with an event dated today (Puerto
   Rico's date, rule 7), 50 a page. A measure new to the list is fetched at once; one already
   fetched is fetched again once it is `REFRESH_TODAY` old, because a second event on the same
   day does not change the list. So an event posted today with today's date is stored within
   15 minutes.
2. **The lookback list**, once an hour: the measures with an event dated in the `LOOKBACK_DAYS`
   before today. SUTRA posts some events days after their date, and such an event is never in
   today's list. A measure new to that list is fetched at once; one already fetched is fetched
   again once a day.
3. **The probe**, every run: the ids after the highest one seen, one at a time, until SUTRA
   answers "Medida no encontrada". A measure filed and posted today is usually in today's list
   too; the probe finds one whose "Radicado" event is not posted yet.

A list page whose bytes match the ones last stored for that page (the cursor's `lists`, by
SHA-256) is read without being stored again: it is stored already (rule 3, decision 0368). Each
measure page is stored raw before it is parsed (rule 3), and a page whose snapshot is
unchanged writes nothing (rule 4). At most `BUDGET` measures are fetched a run, those never
fetched first, then the oldest; a busy day's rest wait for the next run.

The document links (`/SutraFiles*`) are disallowed by robots.txt. They are listed as versions
and never fetched, by this runner or the text jobs (`text.fetch.disallowed_document`).

The first run (no cursor) is a backfill: no events, no deliveries (rule 5). After it, a measure
this adapter has never written is history as well as news: a bill the Open States backfill
already holds (whose action hashes differ from ours wherever Open States names another chamber),
or an old measure first listed for a late event. Such a measure is written twice in one run
(`SutraAdapter.parse`): first as a backfill, with only what is dated before today, then live in
full, so only today's events alert. A measure filed in the lookback window that core does not
hold yet is a new filing, written live in full.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.pr_sutra import endpoints
from kestrel_ingest.adapters.pr_sutra.parse import (
    PR,
    SOURCE,
    TZ,
    NotAMeasure,
    measure_snapshot,
    parse_list,
    parse_measure,
)
from kestrel_ingest.adapters.pr_sutra.reference import ensure_pr, ensure_session
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK_DAYS = 7
LOOKBACK_EVERY = timedelta(hours=1)
REFRESH_TODAY = timedelta(minutes=10)  # with a 5-minute cron, an event is seen within 15
REFRESH_WINDOW = timedelta(hours=24)
BUDGET = 120  # measure pages a run, probes included: about 2 minutes at 1 request a second
MAX_PAGES = 40  # list pages a run reads at most (2,000 measures): a guard, never reached


class SutraAdapter:
    """One measure page per ref. Pages SUTRA answers "Medida no encontrada" are counted in
    `missing`, not stored as bills."""

    name = SOURCE
    jurisdictions = [PR]

    def __init__(
        self, client: Fetcher, conn: Any = None, today: date | None = None, live: bool = False
    ) -> None:
        self.client = client
        self.conn = conn
        self.today = today
        self.live = live
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self.missing: set[int] = set()
        self.adopted = 0
        # The history snapshot `parse` returned and `kind_of` has not met yet. Held, not keyed by
        # id(): a freed snapshot's id can come back on the next one.
        self._history: BillSnapshot | None = None

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []  # the runner below builds the refs

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, sutra_id: int) -> RawRef:
        return RawRef(SOURCE, f"medida/{sutra_id}", {"id": sutra_id})

    def fetch(self, ref: RawRef) -> RawObject:
        url = endpoints.measure(int(ref.params["id"]))
        return RawObject(ref, (fast.get_part(self.client, "legislation", url),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        sutra_id = int(raw.ref.params["id"])
        try:
            snap = measure_snapshot(parse_measure(raw.part("legislation").body, sutra_id))
        except NotAMeasure as e:
            self.missing.add(sutra_id)
            self.skipped.append(str(e))
            return []
        if not self.live or self.today is None or not self._is_history(snap, self.today):
            return [snap]
        past = history(snap, self.today)
        self._history = past
        self.adopted += 1
        return [past, snap]

    def _is_history(self, snap: BillSnapshot, today: date) -> bool:
        """True for a measure this adapter has not written yet, unless it is a new filing: filed
        within the lookback window, and not in core from another source."""
        cur = self.conn.cursor()
        cur.execute(
            "select exists (select 1 from core.bill_source_ids where source = %s"
            " and source_key = %s),"
            " exists (select 1 from core.bills b join core.sessions s on s.id = b.session_id"
            " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
            " and b.base_number = %s)",
            (
                SOURCE,
                snap.source_key,
                PR,
                snap.session_identifier,
                snap.bill_type,
                snap.base_number,
            ),
        )
        held, in_core = cur.fetchone()
        if held:
            return False
        recent = snap.introduced_on is not None and snap.introduced_on >= today - timedelta(
            days=LOOKBACK_DAYS
        )
        return bool(in_core) or not recent

    def kind_of(self, kind: RunKind) -> Callable[[BillSnapshot], RunKind]:
        def pick(snap: BillSnapshot) -> RunKind:
            if self._history is not None and snap is self._history:
                self._history = None
                return "backfill"
            return kind

        return pick


def history(snap: BillSnapshot, before: date) -> BillSnapshot:
    """The measure as it stood before `before` (Puerto Rico's date): its actions, votes,
    versions, and hearings dated earlier."""
    tz = ZoneInfo(TZ)
    return snap.model_copy(
        update={
            "actions": tuple(a for a in snap.actions if a.acted_on < before),
            "votes": tuple(v for v in snap.votes if v.voted_on < before),
            "versions": tuple(
                v for v in snap.versions if v.version_date is None or v.version_date < before
            ),
            "hearings": tuple(
                h for h in snap.hearings if h.starts_at.astimezone(tz).date() < before
            ),
        }
    )


def read_list(
    ctx: RunContext, since: date, until: date, lists: dict[str, str] | None = None
) -> list[int]:
    """Every page of the event-date list, each stored raw before it is read unless `lists`
    (page key -> SHA-256 of the bytes last stored) shows it is stored already."""
    lists = {} if lists is None else lists
    ids: list[int] = []
    page = 1
    for _ in range(MAX_PAGES):
        url = endpoints.event_list(since, until, page)
        part = fast.get_part(ctx.client, "list", url)
        key = f"list/{since}/{until}/{page}"
        sha = part.sha256.hex()[:16]
        if lists.get(key) == sha:
            ctx.counts["list_pages_not_stored"] += 1
        else:
            ctx.sink(RawObject(RawRef(SOURCE, key), (part,)))
            lists[key] = sha
        ctx.counts["list_pages"] += 1
        listed = parse_list(part.body)
        ids.extend(i for i in listed.ids if i not in ids)
        if listed.next_page is None or listed.next_page <= page:
            break
        page = listed.next_page
    return ids


def due_ids(
    today_ids: list[int],
    window_ids: list[int],
    fetched: dict[str, str],
    now: datetime,
    budget: int,
) -> list[int]:
    """The measures to fetch this run: never fetched first, then the oldest, up to `budget`."""
    out: list[tuple[str, int]] = []
    today_set = set(today_ids)
    for sutra_id in [*today_ids, *(i for i in window_ids if i not in today_set)]:
        last = fetched.get(str(sutra_id))
        age = REFRESH_TODAY if sutra_id in today_set else REFRESH_WINDOW
        if last is None:
            out.append(("", sutra_id))
        elif now - datetime.fromisoformat(last) >= age:
            out.append((last, sutra_id))
    out.sort(key=lambda t: t[0])  # stable: list order among equals
    return [i for _, i in out[:budget]]


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    budget: int = BUDGET,
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    ensure_pr(conn)
    cursor = load_cursor(conn, SOURCE, PR).value
    session = fast.in_session(conn, PR, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("pr-sutra"),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    fetched: dict[str, str] = dict(cursor.get("fetched") or {})
    window: list[int] = [int(i) for i in cursor.get("window") or []]
    lookback_at = cursor.get("lookback_at")
    max_id = int(cursor.get("max_id") or 0)
    lists: dict[str, str] = {str(k): str(v) for k, v in (cursor.get("lists") or {}).items()}

    def work(ctx: RunContext) -> None:
        nonlocal window, lookback_at, max_id
        adapter = SutraAdapter(ctx.client, ctx.conn, today, live=ctx.kind == "live")
        today_ids = read_list(ctx, today, today, lists)
        since = today - timedelta(days=LOOKBACK_DAYS)
        if lookback_at is None or now - datetime.fromisoformat(lookback_at) >= LOOKBACK_EVERY:
            window = read_list(ctx, since, today - timedelta(1), lists)
            lookback_at = now.isoformat()
        max_id = max([max_id, *today_ids, *window])

        def run(ids: list[int]) -> set[int]:
            result = run_refs(
                ctx.conn,
                adapter,
                ctx.store,
                ctx.run_id,
                ctx.kind,
                [adapter.ref(i) for i in ids],
                timezone=TZ,
                prepare=lambda snap: ensure_session(ctx.conn, snap.session_identifier),
                kind_of=adapter.kind_of(ctx.kind),
            )
            for name, n in result.counts.items():
                if name != "skipped":
                    ctx.counts[name] += n
            ctx.errors.extend(result.errors)
            failed = {e["ref"] for e in result.errors}
            done = {i for i in ids if f"medida/{i}" not in failed}
            for i in done:
                fetched[str(i)] = now.isoformat()
            return done

        due = due_ids(today_ids, window, fetched, now, budget)
        run(due)
        # The probe: the next ids, until one is not a measure. Not before any id is known: a
        # first run on a quiet day lists nothing, and the probe waits for a list to name one.
        left = budget - len(due) if max_id else 0
        while left > 0:
            probe = max_id + 1
            left -= 1
            ctx.counts["probes"] += 1
            done = run([probe])
            if probe in adapter.missing or probe not in done:
                fetched.pop(str(probe), None)
                break
            max_id = probe
        ctx.counts["adopted"] += adapter.adopted
        ctx.counts["missing"] += len(adapter.missing)
        ctx.counts["skipped"] += len(adapter.skipped) - len(adapter.missing)
        keep = {str(i) for i in (*today_ids, *window)}
        save_cursor(
            ctx.conn,
            SOURCE,
            PR,
            Cursor(
                {
                    "fetched": {k: v for k, v in sorted(fetched.items()) if k in keep},
                    "window": window,
                    "lookback_at": lookback_at,
                    "max_id": max_id,
                    "checked_at": now.isoformat(),
                    # Only today's list and the current lookback list are read again.
                    "lists": {
                        k: v
                        for k, v in sorted(lists.items())
                        if k.startswith((f"list/{today}/{today}/", f"list/{since}/"))
                    },
                }
            ),
        )

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=PR,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


class _Body:
    """The client as `SourceProbe` sees it, keeping the body of the last 200 so the probe can
    read a list page's `next_page` without a second request."""

    def __init__(self, client: Fetcher) -> None:
        self.client = client
        self.body: bytes | None = None

    def get(self, url: str, **kw: Any) -> Any:
        resp = self.client.get(url, **kw)
        self.body = resp.body if resp.status == 200 else None
        return resp


class MeasuresProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of every page of
    today's event-date list, the change list the run reads first. The run walks the pages by
    `next_page`, and a busy day's new filings are the highest ids on the last page, so a probe
    of page 1 alone would miss one until the safety sweep. SUTRA answers `no-store` with no ETag
    or Last-Modified, so `SourceProbe` compares each page's SHA-256; a new measure on any page is
    a change, and a quiet day costs every page's bytes."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self._day: date | None = None
        self._pages: list[str] = []

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        if today != self._day:
            self._day, self._pages = today, []
        # The pages the last probe read first, so a 304 on page 1 still lets every page be
        # checked; then follow `next_page` on each 200 exactly as `read_list` does.
        urls = list(self._pages) or [endpoints.event_list(today, today, 1)]
        changed = False
        index = 0
        while index < len(urls) and index < MAX_PAGES:
            url = urls[index]
            index += 1
            page = _Body(client)
            changed = self.state.check(page, url) or changed
            if page.body is None:
                continue
            following = parse_list(page.body).next_page
            if following is None:
                continue
            nxt = endpoints.event_list(today, today, following)
            if nxt not in urls:
                urls.append(nxt)
        self._pages = urls[:index]
        return changed


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.pr_sutra.live",
        run=lambda conn, client, store: run_live(conn, client, store),
        probe=MeasuresProbe(),
        jurisdiction_id=PR,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
