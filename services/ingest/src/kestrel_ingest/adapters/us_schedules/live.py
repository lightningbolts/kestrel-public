"""The House floor schedule and committee meeting runner (K-113, decision 0253).

    python -m kestrel_ingest.adapters.us_schedules.live

Cron starts it every 5 minutes. Each start reads:

* **Bills This Week** for this week's Monday and the next one (2 requests). A file is stored raw
  and parsed only when its bytes changed (rules 3 and 4). A week not yet published answers a
  "File Not Found" page, which is skipped.
* **The Senate list** (`hearings.xml`) by conditional GET (1 request, a 304 when unchanged). A
  meeting whose `last_update` moved is written again; a meeting still ahead that left the list is
  marked cancelled.
* **The House committee feeds**, every 15 minutes (23 requests). A feed is parsed only when its
  bytes changed, and only a meeting dated from yesterday on whose `pubDate` moved is fetched
  (1 request each).

A payload that does not parse is logged as an error (the run is partial) and writes nothing.

The first run (no cursor) is a backfill: it writes the meetings and no events (rule 5).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.us_schedules.parse import (
    HOUSE_COMMITTEES,
    SENATE_URL,
    SOURCE,
    TZ,
    Meeting,
    ShapeChanged,
    feed_url,
    mondays,
    parse_feed,
    parse_meeting,
    parse_senate,
    parse_week,
    week_url,
)
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HOUSE_EVERY = timedelta(minutes=15) - timedelta(minutes=1)  # cron jitter
KEEP_MEETINGS = timedelta(days=7)  # cursor entries for meetings older than this are dropped


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def is_missing_week(part: Any) -> bool:
    """docs.house.gov answers 200 with an HTML "File Not Found" page for a week not posted."""
    head = part.body[:2048].lower()
    return b"<floorschedule" not in head and b"file not found" in part.body.lower()


class Work:
    """One run's work, with the cursor it reads and the cursor it saves."""

    def __init__(self, cursor: dict[str, Any], kind: RunKind, now: datetime) -> None:
        self.kind = kind
        self.now = now
        self.weeks: dict[str, str] = dict(cursor.get("weeks") or {})
        self.feeds: dict[str, str] = dict(cursor.get("feeds") or {})
        self.house: dict[str, list[str]] = dict(cursor.get("house") or {})  # id: [pubDate, day]
        self.senate: dict[str, str] = dict(cursor.get("senate") or {})
        self.validators: dict[str, dict[str, str]] = dict(cursor.get("validators") or {})
        self.house_checked_at: str | None = cursor.get("house_checked_at")

    @property
    def live(self) -> bool:
        return self.kind == "live"

    def cursor(self) -> Cursor:
        today = fast.local_today(self.now, TZ)
        keep = (today - KEEP_MEETINGS).isoformat()
        house = {k: v for k, v in self.house.items() if v[1] >= keep}
        weeks = dict(sorted(self.weeks.items())[-4:])
        return Cursor(
            {
                "weeks": weeks,
                "feeds": self.feeds,
                "house": house,
                "senate": self.senate,
                "validators": self.validators,
                "house_checked_at": self.house_checked_at,
                "checked_at": self.now.isoformat(),
            }
        )

    def _add(self, ctx: RunContext, counts: dict[str, int]) -> None:
        for name, n in counts.items():
            ctx.counts[name] += n

    def _commit(self, ctx: RunContext, meeting: Meeting, raw_object_id: int) -> None:
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting,
            jurisdiction_id=US,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=raw_object_id,
            run_id=ctx.run_id,
            live=self.live,
        )
        self._add(ctx, counts)

    def _error(self, ctx: RunContext, ref: str, e: Exception) -> None:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})

    # --- the three sources -----------------------------------------------------------------

    def floor(self, ctx: RunContext) -> None:
        for monday in mondays(ctx.today):
            day = monday.isoformat()
            part = fast.get_part(ctx.client, "week", week_url(monday))
            if is_missing_week(part):
                ctx.counts["weeks_unposted"] += 1
                continue
            sha = _sha(part.body)
            if self.weeks.get(day) == sha:
                continue
            ids = ctx.sink(RawObject(RawRef(SOURCE, f"week/{day}"), (part,)))
            try:
                meeting = parse_week(part.body)
                self._commit(ctx, meeting, ids["week"])
                ctx.conn.commit()
            except ShapeChanged as e:
                self._error(ctx, f"week/{day}", e)
                continue
            self.weeks[day] = sha
            ctx.counts["weeks_changed"] += 1

    def senate_list(self, ctx: RunContext) -> None:
        part = fast.fetch_if_changed(ctx.client, "senate", SENATE_URL, self.validators)
        if part is None:
            return
        sha = _sha(part.body)
        if self.senate.get("_sha") == sha:
            return
        ids = ctx.sink(RawObject(RawRef(SOURCE, "senate/hearings"), (part,)))
        try:
            found = parse_senate(part.body)
        except ShapeChanged as e:
            self._error(ctx, "senate/hearings", e)
            self.validators.pop(SENATE_URL, None)  # read it in full again next time
            return
        cur = ctx.conn.cursor()
        seen = {"_sha": sha}
        for s in found:
            seen[s.identifier] = s.last_update
            if self.senate.get(s.identifier) == s.last_update:
                continue
            self._commit(ctx, s.meeting, ids["senate"])
            ctx.counts["senate_changed"] += 1
        if found:  # an empty list is more likely a fault than a Senate with no meetings
            present = {s.meeting.source_key for s in found}
            self._add(
                ctx,
                cancel_missing_meetings(
                    cur,
                    prefix=f"{SOURCE}:senate:",
                    present=present,
                    now=self.now,
                    timezone=TZ,
                    source=SOURCE,
                    raw_object_id=ids["senate"],
                    run_id=ctx.run_id,
                    live=self.live,
                ),
            )
        ctx.conn.commit()
        self.senate = seen

    def house_due(self) -> bool:
        if self.house_checked_at is None:
            return True
        return self.now - datetime.fromisoformat(self.house_checked_at) >= HOUSE_EVERY

    def house_feeds(self, ctx: RunContext) -> None:
        since = ctx.today - timedelta(days=1)
        for code in HOUSE_COMMITTEES:
            try:
                part = fast.get_part(ctx.client, "feed", feed_url(code))
            except FetchFailed as e:
                self._error(ctx, f"feed/{code}", e)
                continue
            sha = _sha(part.body)
            if self.feeds.get(code) == sha:
                continue
            ctx.sink(RawObject(RawRef(SOURCE, f"feed/{code}"), (part,)))
            try:
                items = parse_feed(part.body)
            except ShapeChanged as e:
                self._error(ctx, f"feed/{code}", e)
                continue
            clean = True
            for item in items:
                if item.meeting_on is None or item.meeting_on < since:
                    continue
                held = self.house.get(item.event_id)
                if held is not None and held[0] == item.published:
                    continue
                if not self.meeting(ctx, item.event_id, item.xml_url):
                    clean = False
                    continue
                self.house[item.event_id] = [item.published, item.meeting_on.isoformat()]
            if clean:
                self.feeds[code] = sha
        self.house_checked_at = self.now.isoformat()

    def meeting(self, ctx: RunContext, event_id: str, url: str) -> bool:
        ref = f"meeting/{event_id}"
        try:
            part = fast.get_part(ctx.client, "meeting", url)
        except FetchFailed as e:
            self._error(ctx, ref, e)
            return False
        ids = ctx.sink(RawObject(RawRef(SOURCE, ref), (part,)))
        try:
            meeting = parse_meeting(part.body, event_id)
        except ShapeChanged as e:
            self._error(ctx, ref, e)
            return False
        self._commit(ctx, meeting, ids["meeting"])
        ctx.conn.commit()
        ctx.counts["house_changed"] += 1
        return True

    def __call__(self, ctx: RunContext) -> None:
        self.floor(ctx)
        self.senate_list(ctx)
        if self.house_due():
            self.house_feeds(ctx)
        save_cursor(ctx.conn, SOURCE, US, self.cursor())


def run_live(
    conn: Any, client: Fetcher, store_: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, US).value
    session = fast.in_session(conn, US, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("us-schedules"),
    )
    if not due:
        return None
    kind: RunKind = "live" if cursor else "backfill"
    return fast.run_cycle(
        conn,
        CountingClient(client),
        store_,
        source=SOURCE,
        jurisdiction_id=US,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=Work(cursor, kind, now),
    )


class ScheduleProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the House's two
    Bills This Week files and the Senate hearings list, with their validators and last SHA-256
    kept in memory. A week not posted yet is the "File Not Found" page, treated as missing so
    its per-request bytes are not a change. The committee feeds keep their own 15-minute gate
    inside the safety sweep's full cycle."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        changed = False
        for monday in mondays(today):
            if self.state.check(client, week_url(monday), missing=is_missing_week):
                changed = True
        if self.state.check(client, SENATE_URL):
            changed = True
        return changed


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.us_schedules.live",
        run=lambda conn, client, raw: run_live(conn, client, raw),
        probe=ScheduleProbe(),
        jurisdiction_id=US,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
