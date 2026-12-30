"""K-273: Mississippi live runs fetch only what changed (decision 0351), on the fixtures
recorded once from billstatus.ls.state.ms.us (decision 0165). Nothing here calls the site
(rule 14): ReplayHttp answers only recorded URLs.

The fixtures and their 19 + 8 measure change lists are the K-124 ones
(`test_k124_ms_billstatus_db.py`).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.ms_billstatus import live
from kestrel_ingest.adapters.ms_billstatus.parse import (
    HOST,
    SESSIONS_URL,
    listing_url,
    parse_listing,
)
from kestrel_ingest.identity import MS
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    run_events,
)
from fast.test_k124_ms_billstatus_db import (
    FIXTURES,
    HOUSE_VOTE,
    SB2001,
    _before,
    recorded_routes,
)

HB1 = f"{HOST}/2026/pdf/history/HB/HB0001.xml"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.fixture
def http() -> ReplayHttp:
    return ReplayHttp(recorded_routes())


def _committed(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The bill keys each `run_refs` call is handed: the bills sent to the committer."""
    seen: list[list[str]] = []
    real = live.run_refs

    def spy(conn: Any, adapter: Any, store: Any, run_id: int, kind: Any, refs: Any, **kw: Any):
        refs = list(refs)
        seen.append([r.key for r in refs])
        return real(conn, adapter, store, run_id, kind, refs, **kw)

    monkeypatch.setattr(live, "run_refs", spy)
    return seen


def _raw(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where run_id = %s order by url", (run_id,))
    urls = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return urls


def _state(conn: Any) -> live.State:
    return live.State.load(load_cursor(conn, "ms-billstatus", MS).value)


def _save(conn: Any, state: live.State) -> None:
    save_cursor(conn, "ms-billstatus", MS, state.cursor())


def _histories(urls: list[str]) -> list[str]:
    return [u for u in urls if "/pdf/history/" in u]


def _all_keys(conn: Any) -> list[str]:
    state = _state(conn)
    keys = [live.bill_key(s, m) for s, e in state.lists.items() for m in e["digests"]]
    return sorted(keys, key=live._order)


# --- the change list ------------------------------------------------------------------------------


def test_a_list_with_no_measure_changed_fetches_no_bill_page(
    conn: Any, http: ReplayHttp, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    live.run_live(conn, http, store, now=at("2026-11-27T12:00:00"))
    # Both lists are rebuilt (a new Last-Modified, so a 200) but no measure's row changed.
    for session in ("2026", "20261E"):
        old = http.routes[listing_url(session)]
        http.routes[listing_url(session)] = Recorded(
            old.body, old.media_type, last_modified="Sun, 29 Nov 2026 15:00:00 GMT"
        )
    committed = _committed(monkeypatch)
    http.urls.clear()
    result = live.run_live(conn, http, store, sweep=0, now=at("2026-11-28T12:00:00"))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["lists_changed"] == 2
    assert http.urls == [SESSIONS_URL, listing_url("2026"), listing_url("20261E")]
    assert result.counts["bills"] == 0 and committed == []


def test_a_changed_bill_writes_its_new_events_and_the_same_payloads_write_nothing(
    conn: Any, http: ReplayHttp, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    after = dict(http.routes)
    _before(http)
    assert_silent_backfill(conn, live.run_live(conn, http, store, now=at("2026-07-16T19:05:00")))

    http.routes = after
    http.urls.clear()
    result = live.run_live(conn, http, store, sweep=0, now=at("2026-07-17T22:20:00"))
    assert_changes(
        conn,
        result,
        [
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "bill.enacted"),
            ("SB 2001", "stage.changed"),
            ("SB 2001", "stage.changed"),
            ("SB 2001", "vote.recorded"),
        ],
    )
    # The changed list, then SB 2001's history and its one new roll call: nothing else.
    assert _histories(http.urls) == [SB2001]
    assert [u for u in http.urls if u.endswith(".pdf")] == [HOUSE_VOTE]
    assert result is not None and result.counts["requests"] == 5

    # The same files again, with the list read as if SB 2001's row had changed: one request
    # for its history, which is the one last written, so nothing is stored or committed.
    state = _state(conn)
    state.lists["20261E"]["digests"].pop("SB2001")
    state.lists["20261E"]["lm"] = None
    _save(conn, state)
    committed = _committed(monkeypatch)
    http.urls.clear()
    again = live.run_live(conn, http, store, sweep=0, now=at("2026-07-17T22:22:00"))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["history_unchanged"] == 1
    assert committed == [] and _histories(http.urls) == [SB2001]
    assert _raw(conn, again.run_id) == [listing_url("20261E")]


# --- the sweep ------------------------------------------------------------------------------------


def test_the_sweep_rotates_and_skips_unchanged_histories(
    conn: Any, http: ReplayHttp, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    live.run_live(conn, http, store, now=at("2026-11-27T12:00:00"))
    keys = _all_keys(conn)
    assert len(keys) == 27
    url = {k: live.history_url(*live._split(k)) for k in keys}
    committed = _committed(monkeypatch)

    # Day 1: the first 10 bills in bill order. Each history is the one last written: one
    # request each, no history stored, nothing committed.
    http.urls.clear()
    day1 = live.run_live(conn, http, store, sweep=10, now=at("2026-11-28T12:00:00"))
    assert_idempotent(conn, day1)
    assert day1 is not None
    assert _histories(http.urls) == [url[k] for k in keys[:10]]
    assert day1.counts["swept"] == 10 and day1.counts["history_unchanged"] == 10
    assert committed == [] and _raw(conn, day1.run_id) == [SESSIONS_URL]  # the daily page only
    assert _state(conn).swept == keys[9]

    # Day 2: the next 10.
    http.urls.clear()
    live.run_live(conn, http, store, sweep=10, now=at("2026-11-29T12:00:00"))
    assert _histories(http.urls) == [url[k] for k in keys[10:20]]

    # Day 3: the last 7, then round to the first 3. HB 1 gained a cosponsor that its list row
    # does not show: the sweep writes it as live, with its event, and only it.
    body = http.routes[HB1].body.replace(
        b"</PRINCIPAL>",
        b"</PRINCIPAL>\n\t\t<ADDITIONAL>\n\t\t\t<CO_NAME>Bain</CO_NAME>\n\t\t</ADDITIONAL>",
    )
    http.routes[HB1] = Recorded(body, "text/xml")
    http.urls.clear()
    day3 = live.run_live(conn, http, store, sweep=10, now=at("2026-11-30T12:00:00"))
    assert day3 is not None and day3.status == "succeeded", day3 and day3.errors
    assert sorted(_histories(http.urls)) == sorted(url[k] for k in keys[20:] + keys[:3])
    assert committed == [["2026/HB1"]]
    events = run_events(conn, day3.run_id)
    assert events and {bill for bill, _ in events} == {"HB 1"}
    assert ("HB 1", "sponsor.changed") in events
    assert _state(conn).swept == keys[2]

    # Day 4: HB 1 swept again later is the history just written: nothing.
    state = _state(conn)
    state.swept = keys[-1]
    _save(conn, state)
    committed.clear()
    day4 = live.run_live(conn, http, store, sweep=1, now=at("2026-12-01T12:00:00"))
    assert_idempotent(conn, day4)
    assert committed == []


def test_the_sweep_leaves_out_a_bill_waiting_for_a_roll_call(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    # As of April 15, HB 1653's veto roll call answers 404: the bill waits in `votes`, and the
    # sweep does not ask for it (votes_posted does, every 10 minutes).
    live.run_live(conn, http, store, now=at("2026-04-15T22:00:00"))
    assert list(_state(conn).votes) == ["2026/HB1653"]
    http.urls.clear()
    live.run_live(conn, http, store, sweep=100, now=at("2026-04-15T22:05:00"))
    swept = _histories(http.urls)
    assert len(swept) == 26 and live.history_url("2026", "HB", 1653) not in swept


# --- retries --------------------------------------------------------------------------------------


def test_a_failed_bill_is_retried_under_its_cap(
    conn: Any, http: ReplayHttp, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "RETRY_PER_RUN", 3)
    keys = [live.bill_key("20261E", m) for m in ("SB2001", "SB2002", "SB2003", "SB2004", "HB1")]
    saved = {}
    for key in keys:
        url = live.history_url(*live._split(key))
        saved[url] = http.routes.pop(url)
    backfill = live.run_live(conn, http, store, now=at("2026-11-27T12:00:00"))
    assert backfill is not None and sorted(e["ref"] for e in backfill.errors) == sorted(keys)
    state = _state(conn)
    assert set(state.retry) == set(keys)
    # Two of them have failed more often: they wait behind the others.
    for key in keys[:2]:
        state.retry[key]["attempts"] = 4
    _save(conn, state)

    http.routes.update(saved)
    committed = _committed(monkeypatch)
    first = live.run_live(conn, http, store, sweep=0, now=at("2026-11-28T12:00:00"))
    assert first is not None and first.status == "succeeded", first and first.errors
    # The 3 with the fewest attempts, written as a backfill: their history is not news.
    assert committed == [sorted(keys[2:], key=live._order)]
    assert first.counts["retries_waiting"] == 2
    assert run_events(conn, first.run_id) == []
    assert set(_state(conn).retry) == set(keys[:2])

    # A retry that still fails counts one more attempt and stays.
    url = live.history_url(*live._split(keys[0]))
    http.routes.pop(url)
    committed.clear()
    second = live.run_live(conn, http, store, sweep=0, now=at("2026-11-29T12:00:00"))
    assert second is not None and [e["ref"] for e in second.errors] == [keys[0]]
    assert committed == [sorted(keys[:2], key=live._order)]
    state = _state(conn)
    assert list(state.retry) == [keys[0]] and state.retry[keys[0]]["attempts"] == 5
    assert state.retry[keys[0]]["backfill"] is True


def test_a_bill_that_failed_in_the_backfill_is_written_silently_when_listed(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    after = dict(http.routes)
    _before(http)
    http.routes.pop(SB2001)
    backfill = live.run_live(conn, http, store, now=at("2026-07-16T19:05:00"))
    assert backfill is not None and [e["ref"] for e in backfill.errors] == ["20261E/SB2001"]
    # The list now shows SB 2001 changed. It was never written, so its whole history would be
    # news to a live commit: it is written as a backfill, with no events (rule 5).
    http.routes = after
    result = live.run_live(conn, http, store, sweep=0, now=at("2026-07-17T22:20:00"))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_events(conn, result.run_id) == []
    assert _state(conn).retry == {}
    assert "20261E/SB2001" in _state(conn).seen


# --- the cursor -----------------------------------------------------------------------------------


def test_the_cursor_stays_small_with_seen() -> None:
    listing = gzip.decompress((FIXTURES / "2026" / "allmsrs.xml.gz").read_bytes())
    parsed = parse_listing(listing, listing_url("2026"))
    state = live.State(
        sessions={"2026": "2026 Regular Session"},
        lists={
            "2026": {
                "lm": "x",
                "changed": "x",
                "digests": {m.key: m.digest for m in parsed.measures},
            }
        },
        seen={live.bill_key("2026", m.key): m.digest for m in parsed.measures},
    )
    cursor: Cursor = state.cursor()
    assert len(json.dumps(cursor.value)) < 300_000
