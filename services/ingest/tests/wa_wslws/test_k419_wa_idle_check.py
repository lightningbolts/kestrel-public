"""K-419: between sessions Washington checks its three change feeds every 5 minutes and reloads
its roster and committee reports once a day (decision 0477).

The cheap check is what the live run already reads first: GetLegislativeStatusChangesByDateRange,
GetLegislationIntroducedSince and GetCommitteeMeetings for the next three weeks (the hearings).
A bill is fetched only when a feed shows a line not yet committed, an agenda only when its
meeting changed. The roster (about 40 requests, most of the 198 s that kept Washington once a
day under decision 0461) and the committee reports stay once a Pacific day (`daily_on`).
Recorded payloads only (rule 14), through the K-05b `LiveClient`.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.replay import BIENNIUM
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import FAST_ADAPTERS, idle_every
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import load_cursor

from .test_wa_live import DAY, NEXT, LiveClient, at, count, fetched, keep, patch_cursor, read, run

FEEDS = ("GetLegislativeStatusChangesByDateRange", "GetLegislationIntroducedSince")
MEETINGS = "GetCommitteeMeetings?"


class NextDayClient(LiveClient):
    """The second start of 2026-02-12 asks for that day's window alone; it answers with the
    recorded window that ends that day, whose lines the first start committed."""

    WINDOW = {
        endpoints.status_changes_by_date(
            BIENNIUM, NEXT, NEXT
        ): "status-changes-2026-02-11-to-2026-02-12.xml",
        endpoints.introduced_since(NEXT): "introduced-since-2026-02-11.xml",
    }

    def get(self, url: str) -> Response:
        if url in self.WINDOW:
            self.urls.append(url)
            return Response(url, 200, "text/xml", keep(read(self.WINDOW[url]), self.numbers))
        return super().get(url)


def rows(conn: Any) -> tuple[int, ...]:
    return tuple(
        count(conn, f"select count(*) from {t}")
        for t in ("core.bills", "core.bill_actions", "core.bill_events", "ingest.raw_objects")
    )


def checked(conn: Any, store: LocalRawStore) -> None:
    """Out of session: the backfill, then the first live run, which commits the day's lines and
    remembers the feeds and the meetings."""
    ensure_wa(conn, "2025-2026")  # no dated session
    assert run(conn, store, LiveClient(numbers={1710}), at(DAY, 9)) is not None
    patch_cursor(conn, daily_on=DAY.isoformat())
    first = run(conn, store, LiveClient(numbers={1710}), at(DAY, 9) + timedelta(minutes=5))
    assert first is not None and first.status == "succeeded", first.errors


def test_washington_runs_at_the_default_idle_pace() -> None:
    assert idle_every("wa-wslws") == fast.IDLE
    entry = next(a for a in FAST_ADAPTERS if a.source == "wa-wslws")
    assert not entry.idle_reason


def test_an_idle_start_with_no_change_reads_only_the_three_feeds(
    conn: Any, store: LocalRawStore
) -> None:
    checked(conn, store)
    before = rows(conn)
    client = LiveClient(numbers={1710})
    result = run(conn, store, client, at(DAY, 9) + timedelta(minutes=10))
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["requests"] == 3
    assert len(client.urls) == 3
    assert sum(any(f in u for f in FEEDS) for u in client.urls) == 2
    assert sum(MEETINGS in u for u in client.urls) == 1  # hearings are in the check
    assert fetched(client) == set() and result.counts["bills"] == 0
    assert rows(conn) == before  # no bill row, no event, no stored payload (rule 4)
    # Inside the pace, a start is not due and writes nothing.
    runs = count(conn, "select count(*) from ingest.runs")
    early = run(conn, store, LiveClient(numbers={1710}), at(DAY, 9) + timedelta(minutes=12))
    assert early is None
    assert count(conn, "select count(*) from ingest.runs") == runs


def test_an_idle_start_whose_check_shows_a_change_fetches_only_that_bill(
    conn: Any, store: LocalRawStore
) -> None:
    checked(conn, store)
    client = LiveClient(numbers={1710, 2215})  # the feed now lists HB 2215's lines too
    result = run(conn, store, client, at(DAY, 9) + timedelta(minutes=10))
    assert result is not None and result.status == "succeeded", result.errors
    assert fetched(client) == {2215}
    assert result.counts["bills"] == 1
    assert not any("SponsorService" in u for u in client.urls)  # the roster stays daily
    assert count(conn, "select count(*) from core.bills where base_number = 2215") == 1
    cursor = load_cursor(conn, "wa-wslws", WA).value
    assert cursor["daily_on"] == DAY.isoformat()


def test_the_first_start_of_a_pacific_day_reloads_the_roster(
    conn: Any, store: LocalRawStore
) -> None:
    checked(conn, store)
    client = LiveClient(numbers={1710})
    result = run(conn, store, client, at(NEXT, 9))
    assert result is not None and result.status == "succeeded", result.errors
    assert any("SponsorService" in u for u in client.urls)
    assert result.counts["roster_members"] > 100
    assert len(client.urls) > 3
    assert load_cursor(conn, "wa-wslws", WA).value["daily_on"] == NEXT.isoformat()
    # Five minutes on, the same day: the cheap check only.
    again = NextDayClient(numbers={1710})
    later = run(conn, store, again, at(NEXT, 9) + timedelta(minutes=5))
    assert later is not None and later.status == "succeeded", later.errors
    assert len(again.urls) == 3 and not any("SponsorService" in u for u in again.urls)
