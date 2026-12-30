"""K-283 Ohio live runs fetch only what changed (decision 0361).

The payloads are the K-114 recordings (tests/fixtures/oh_solar, `fast/oh_solar_kit.py`). The
runs here fall on Friday, November 20, 2026, a day with no floor calendar and no committee
meeting, so the day's lists name no bill and only the sweep reads bills. No test calls the API
(rule 14).

Checked here: an unchanged list and unchanged bills fetch no bill page and store nothing; an
active bill whose actions changed is fetched in full once and writes exactly its new events; the
same payloads again write nothing; the sweep reads active bills every 40 minutes and idle ones
within a day, a few a run, the longest unread first; and failed bills are retried a few a run, in
turn.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.oh_solar import endpoints
from kestrel_ingest.adapters.oh_solar import live as oh_live
from kestrel_ingest.adapters.oh_solar.live import run_live
from kestrel_ingest.adapters.oh_solar.parse import OH, SOURCE
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, assert_changes, assert_idempotent, count, run_events
from fast.oh_solar_kit import BILLS, GA, SolarReplay, cut_actions, listing, routes

FRIDAY = datetime(2026, 11, 20, 17, 0, tzinfo=UTC)  # noon Eastern, no calendar, no meeting
NOV17 = datetime(2026, 11, 18, 0, 0, tzinfo=UTC)  # 7 PM Eastern on November 17
LIST_URL = endpoints.legislation(GA)
# Active bills (an action under 30 days old on November 20): H.B. 405, S.B. 120, H.B. 992 and
# H.B. 1043. H.R. 1 is adopted and never swept. The other five are idle.
ACTIVE = {"hb405", "sb120", "hb992", "hb1043"}
IDLE = {"hb10", "hb96", "hcr21", "hjr2", "sb2"}


class Clock:
    def __call__(self) -> float:
        return 0.0


def friday(bills: dict[str, dict[str, bytes]] | None = None, **kw: Any) -> dict[str, Recorded]:
    out = routes(bills=bills, **kw)
    for day in (FRIDAY.date(), FRIDAY.date() + timedelta(days=1)):
        for chamber in ("house", "senate"):
            out[endpoints.committee_meetings(GA, chamber, day)] = Recorded(b"[]")
    return out


def run(conn: Any, http: SolarReplay, store: Any, now: datetime) -> Any:
    return run_live(conn, http, store, now=now, clock=Clock())


def cursor(conn: Any) -> dict[str, Any]:
    return load_cursor(conn, SOURCE, OH).value


def bill_urls(http: SolarReplay) -> list[str]:
    return [u for u in http.urls if "/legislation/" in u and u != LIST_URL]


def raw_rows(conn: Any, run_id: int) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def settled(conn: Any, store: Any, bills: dict[str, dict[str, bytes]] | None = None) -> datetime:
    """A backfill, then a live run that reads every bill once. Returns that run's time."""
    run(conn, SolarReplay(friday(bills)), store, FRIDAY - timedelta(hours=1))
    first = FRIDAY - timedelta(minutes=50)
    result = run(conn, SolarReplay(friday(bills)), store, first)
    assert result.counts["rotated"] == len(BILLS) - 1  # every bill but the adopted H.R. 1
    return first


def test_an_unchanged_list_and_bills_fetch_no_bill_page(conn: Any, store: Any) -> None:
    first = settled(conn, store)
    # Ten minutes on, the list is due again and nothing moved: no bill is due either.
    http = SolarReplay(friday())
    result = run(conn, http, store, first + timedelta(minutes=10))
    assert_idempotent(conn, result)
    assert LIST_URL in http.urls
    assert bill_urls(http) == []
    assert result.counts["requests"] == 5  # the list and the day's four lists
    assert result.counts["list_changed"] == 0
    assert result.counts["hot_bills"] == len(ACTIVE)


def test_an_unchanged_actions_payload_is_stored_nowhere(conn: Any, store: Any) -> None:
    first = settled(conn, store)
    # 40 minutes on, the active bills are read again; their actions are as committed.
    http = SolarReplay(friday())
    result = run(conn, http, store, first + timedelta(minutes=40))
    assert_idempotent(conn, result)
    assert sorted(bill_urls(http)) == sorted(endpoints.actions(GA, n) for n in ACTIVE)
    assert result.counts["actions_unchanged"] == len(ACTIVE)
    # Only the list and the day's four lists are stored (rule 4: an unchanged read writes
    # nothing).
    assert raw_rows(conn, result.run_id) == 5


def test_a_changed_bill_is_fetched_once_and_writes_its_new_events(conn: Any, store: Any) -> None:
    # H.B. 1043 as it stood on the evening of November 17: introduced, not yet referred.
    before = {"hb1043": {"actions": cut_actions("hb1043", NOV17)}}
    first = settled(conn, store, before)
    http = SolarReplay(friday())
    result = run(conn, http, store, first + timedelta(minutes=40))
    assert_changes(
        conn,
        result,
        [("HB 1043", "action.added"), ("HB 1043", "stage.changed")],
    )
    assert result.counts["changed"] == 1
    # The actions were read once and reused; the versions and meetings were read once.
    assert http.urls.count(endpoints.actions(GA, "hb1043")) == 1
    assert endpoints.versions(GA, "hb1043") in http.urls
    assert endpoints.meetings(GA, "hb1043") in http.urls
    assert [u for u in bill_urls(http) if "hb1043" not in u] == [
        endpoints.actions(GA, n) for n in sorted(ACTIVE - {"hb1043"}, key=oh_live.bill_order)
    ]
    # The same payloads again, 40 minutes on: nothing written, nothing stored but the lists.
    again = run(conn, SolarReplay(friday()), store, first + timedelta(minutes=80))
    assert_idempotent(conn, again)
    assert again.counts["changed"] == 0
    assert raw_rows(conn, again.run_id) == 5


def test_the_sweep_rotates_idle_bills_within_a_day(conn: Any, store: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(oh_live, "COLD_CAP", 2)
    run(conn, SolarReplay(friday()), store, FRIDAY - timedelta(hours=1))
    read: list[set[str]] = []
    for k in range(4):
        http = SolarReplay(friday())
        run(conn, http, store, FRIDAY + timedelta(minutes=2 * k))
        read.append({u.split("/")[-3] for u in bill_urls(http)})
    # The first run reads the active bills (never read) and the first two idle ones; the next
    # runs read two idle bills each, the longest unread first, and no active bill (40 minutes).
    assert read[0] == ACTIVE | {"hb10", "hb96"}
    assert read[1] == {"hcr21", "hjr2"}
    assert read[2] == {"sb2"}
    assert read[3] == set()  # every idle bill was read within the last 20 hours
    assert set(cursor(conn)["read_at"]) == ACTIVE | IDLE
    # 20 hours on, the idle bills are due again, two a run, in the order they were last read.
    http = SolarReplay(friday())
    run(conn, http, store, FRIDAY + timedelta(hours=20))
    swept = {u.split("/")[-3] for u in bill_urls(http)}
    assert swept == ACTIVE | {"hb10", "hb96"}


def test_failed_bills_are_retried_a_few_a_run(conn: Any, store: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(oh_live, "RETRY_PER_RUN", 2)
    first = settled(conn, store)
    # Five bills' list rows move, and their versions fail: all five are queued for retry.
    moved = ("hb10", "hb96", "hcr21", "hjr2", "sb2")
    broken = friday(list_body=listing(revnos={n: 99_999_999 for n in moved}))
    for n in moved:
        broken[endpoints.versions(GA, n)] = Recorded(b"", status=503)
    failing = run(conn, SolarReplay(broken), store, first + timedelta(minutes=10))
    assert failing.status == "partial"
    assert sorted(cursor(conn)["retry"]) == sorted(moved)
    # The source is back. Each run retries two of them, in bill order, after the last one tried;
    # the third run's list read finds the last one still queued, and no retried bill again.
    fixed = friday(list_body=listing(revnos={n: 99_999_999 for n in moved}))
    tried = []
    for k in range(3):
        http = SolarReplay(fixed)
        result = run(conn, http, store, first + timedelta(minutes=12 + 2 * k))
        tried.append(
            sorted({u.split("/")[-3] for u in bill_urls(http) if u.endswith("/meetings/")})
        )
        assert result.status == "succeeded"
        assert run_events(conn, result.run_id) == []  # nothing changed in their payloads
    assert [len(t) for t in tried] == [2, 2, 1]
    assert sorted(sum(tried, [])) == sorted(moved)
    assert cursor(conn)["retry"] == {}
    assert cursor(conn)["revnos"]["hb10"] == 99_999_999
