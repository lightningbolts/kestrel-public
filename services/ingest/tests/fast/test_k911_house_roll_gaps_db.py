"""House roll calls can reach the Clerk out of order (decision 0812)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.us_house_floor.parse import SOURCE
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.congress.live import VOTES_ADAPTER, run_votes
from kestrel_ingest.congress.votes import house_url
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor

from fast.kit import run_events
from fast.test_k106_house_floor_db import (
    NOV19,
    add_bill,
    cursor_of,
    house_clerk,
    senate_menu,
    votes_cursor,
)


def floor_327(conn: Any, last: int = 325) -> None:
    save_cursor(
        conn,
        SOURCE,
        US,
        Cursor({"days": {}, "rolls": {"2026": 327}, "checked_at": NOV19.isoformat()}),
    )
    votes_cursor(conn, last)


@pytest.mark.parametrize("missing_status", [200, 404])
def test_read_past_326_then_fill_it(conn: Any, store: LocalRawStore, missing_status: int) -> None:
    add_bill(conn, "HR", 4464, "HR 4464")
    add_bill(conn, "HR", 9640, "HR 9640")
    floor_327(conn)
    house = house_clerk(327)
    if missing_status == 404:
        # `house_clerk` answers other rolls as the Clerk does before posting (HTTP 200, `<xml>`).
        house.missing = (404, b"")
    first = run_votes(conn, house, senate_menu(None), store, today=NOV19.date(), now=NOV19)
    assert first.status == "succeeded", first.errors
    assert house.calls == [house_url(2026, 326), house_url(2026, 327)]
    assert ("HR 4464", "vote.recorded") in run_events(conn, first.run_id)
    assert cursor_of(conn, VOTES_ADAPTER)["house"] == {
        "year": 2026,
        "last": 327,
        "gaps": {"326": "2026-11-19"},
    }

    house = house_clerk(326)
    second = run_votes(conn, house, senate_menu(None), store, today=NOV19.date(), now=NOV19)
    assert second.status == "succeeded", second.errors
    assert house.calls == [house_url(2026, 326)]
    assert ("HR 9640", "vote.recorded") in run_events(conn, second.run_id)
    assert cursor_of(conn, VOTES_ADAPTER)["house"]["gaps"] == {}


def test_expired_gap_is_reported_once(conn: Any, store: LocalRawStore) -> None:
    floor_327(conn, 327)
    cursor = cursor_of(conn, VOTES_ADAPTER)
    cursor["house"]["gaps"] = {"326": "2026-11-16", "325": "2026-11-17"}
    save_cursor(conn, VOTES_ADAPTER, US, Cursor(cursor))
    house = house_clerk()
    result = run_votes(conn, house, senate_menu(None), store, today=NOV19.date(), now=NOV19)
    assert house.calls == [house_url(2026, 326), house_url(2026, 325)]
    assert result.status == "partial"
    (error,) = result.errors
    assert error["ref"] == "house/2026/326"
    assert "never posted" in error["error"]
    assert cursor_of(conn, VOTES_ADAPTER)["house"]["gaps"] == {"325": "2026-11-17"}


def test_an_old_gap_outlives_a_clerk_outage(conn: Any, store: LocalRawStore) -> None:
    floor_327(conn, 327)
    cursor = cursor_of(conn, VOTES_ADAPTER)
    cursor["house"]["gaps"] = {"326": "2026-11-16"}
    save_cursor(conn, VOTES_ADAPTER, US, Cursor(cursor))
    house = house_clerk()
    house.missing = (503, b"")
    result = run_votes(conn, house, senate_menu(None), store, today=NOV19.date(), now=NOV19)
    assert result.status == "partial"
    assert not any("never posted" in e["error"] for e in result.errors)
    assert cursor_of(conn, VOTES_ADAPTER)["house"]["gaps"] == {"326": "2026-11-16"}


def test_blind_probe_stops_at_unposted_roll(conn: Any, store: LocalRawStore) -> None:
    floor_327(conn)
    house = house_clerk(327)
    later = NOV19 + timedelta(hours=2)
    run_votes(conn, house, senate_menu(None), store, today=later.date(), now=later)
    assert house.calls == [house_url(2026, 326)]
    assert cursor_of(conn, VOTES_ADAPTER)["house"] == {"year": 2026, "last": 325}


def test_legacy_cursor_stops_at_unposted_floor_limit(conn: Any, store: LocalRawStore) -> None:
    floor_327(conn, 326)
    house = house_clerk()
    result = run_votes(conn, house, senate_menu(None), store, today=NOV19.date(), now=NOV19)
    assert result.status == "succeeded", result.errors
    assert house.calls == [house_url(2026, 327)]
    position = cursor_of(conn, VOTES_ADAPTER)["house"]
    assert position["last"] == 326
    assert not position.get("gaps")


def test_a_failing_clerk_stops_the_walk_without_a_gap(conn: Any, store: LocalRawStore) -> None:
    floor_327(conn)
    house = house_clerk(327)
    house.missing = (503, b"")
    result = run_votes(conn, house, senate_menu(None), store, today=NOV19.date(), now=NOV19)
    assert result.status == "partial"
    # `fetch` retries a 5xx before giving up; nothing past 326 is asked for.
    assert set(house.calls) == {house_url(2026, 326)}
    assert cursor_of(conn, VOTES_ADAPTER)["house"] == {"year": 2026, "last": 325, "gaps": {}}


JAN2 = datetime(2027, 1, 2, 15, 0, tzinfo=UTC)  # still the 119th Congress, second session


def year_end(conn: Any) -> None:
    save_cursor(
        conn, SOURCE, US, Cursor({"days": {}, "rolls": {"2027": 0}, "checked_at": JAN2.isoformat()})
    )
    save_cursor(
        conn,
        VOTES_ADAPTER,
        US,
        Cursor(
            {
                "house": {"year": 2026, "last": 10, "gaps": {"9": "2026-12-31"}},
                "senate": {"congress": 119, "session": 2, "last": 272},
                "retry": {},
            }
        ),
    )
    conn.commit()


def test_year_end_drops_a_gap_never_posted(conn: Any, store: LocalRawStore) -> None:
    year_end(conn)
    house = house_clerk()
    result = run_votes(conn, house, senate_menu(None), store, today=JAN2.date(), now=JAN2)
    assert house.calls == [house_url(2026, 9)]
    assert [e["ref"] for e in result.errors] == ["house/2026/9"]
    assert cursor_of(conn, VOTES_ADAPTER)["house"] == {"year": 2027, "last": 0, "gaps": {}}


def test_year_end_keeps_a_gap_the_clerk_failed_to_answer(conn: Any, store: LocalRawStore) -> None:
    year_end(conn)
    house = house_clerk()
    house.missing = (503, b"")
    run_votes(conn, house, senate_menu(None), store, today=JAN2.date(), now=JAN2)
    assert set(house.calls) == {house_url(2026, 9)}  # retried, as any 5xx is
    assert cursor_of(conn, VOTES_ADAPTER)["house"] == {
        "year": 2026,
        "last": 10,
        "gaps": {"9": "2026-12-31"},
    }
