"""K-284: Massachusetts live runs fetch only what changed (decision 0362).

Every response comes from the fixtures recorded once from malegislature.gov
(tests/fixtures/ma_malegislature_bills, see test_k121_ma_bills_parse.py); a "before" history is
the recorded one with its last lines taken out (rule 14). No test calls the live source.

Checked here: a history that matches its fingerprint costs one request and nothing else (no raw
object, no statement, no document page); a changed bill is fetched and writes exactly its new
events, and its next change reads the stored document page back instead of fetching it; a
second run over the same payloads writes nothing; the backstop sweep rotates and ignores the
fingerprints; a failed bill is retried under the per-run cap, fewest tries first; today's
hearings are read again only every 30 minutes; and a recently acted bill is in the warm tier.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pg8000
import pytest
from kestrel_ingest.adapters.ma_malegislature import bills_live
from kestrel_ingest.adapters.ma_malegislature.bills import (
    MA,
    document_url,
    hearing_url,
    history_url,
)
from kestrel_ingest.adapters.ma_malegislature.bills_live import PRINT_VERSION, PRINTS_CURSOR
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, ReplayHttp, assert_changes, assert_idempotent, run_events
from fast.test_k121_ma_bills_db import (
    NOW,
    backfill,
    before,
    documents_read,
    put_state,
    routes,
    run,
    seed,
    state,
)


def raw_urls(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where run_id = %s order by url", (run_id,))
    urls = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return urls


def histories_read(http: ReplayHttp) -> list[str]:
    return [
        u.split("/Documents/")[1].split("/")[0]
        for u in http.urls
        if u.endswith("/DocumentHistoryActions")
    ]


def prints(conn: Any) -> dict[str, str]:
    value = load_cursor(conn, PRINTS_CURSOR, MA).value
    assert value.get("v") == PRINT_VERSION and value.get("court") == 194
    return dict(value["prints"])


def statements(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real = pg8000.dbapi.Cursor.execute

    def spy(self: Any, operation: str, *args: Any, **kw: Any) -> Any:
        seen.append(operation)
        return real(self, operation, *args, **kw)

    monkeypatch.setattr(pg8000.dbapi.Cursor, "execute", spy)
    return seen


def test_an_unchanged_history_costs_one_request_and_nothing_else(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bills_live, "BACKSTOP_PER_RUN", 0)  # every bill in a fingerprint tier
    monkeypatch.setattr(bills_live, "WARM_DAYS", 10_000)
    seed(conn)
    backfill(conn, store)
    # The first live run checks each bill against core once, and keeps its fingerprint.
    first = run(conn, store, ReplayHttp(routes()))
    assert_idempotent(conn, first)
    held = prints(conn)
    assert held
    # The next run reads the same histories: each matches its print, so nothing is stored, no
    # document page is read, and no statement touches a bill.
    seen = statements(monkeypatch)
    http = ReplayHttp(routes())
    second = run(conn, store, http, NOW + timedelta(minutes=2))
    sql = list(seen)
    assert_idempotent(conn, second)
    read = histories_read(http)
    assert read and set(read) <= set(held)
    assert second.counts["history_same"] == len(read) == second.counts["unchanged"]
    assert documents_read(http) == []
    assert not [u for u in raw_urls(conn, second.run_id) if u.endswith("DocumentHistoryActions")]
    assert not [s for s in sql if "core.bill_actions" in s or "core.bill_source_ids" in s]
    assert second.counts["requests"] == len(http.urls)


def test_a_changed_bill_writes_exactly_its_events_and_reuses_its_document(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bills_live, "WARM_DAYS", 10_000)
    seed(conn)
    backfill(conn, store, {"H2465": before("H2465", 2)})
    old = routes({"H2465": before("H2465", 2)})
    assert_idempotent(conn, run(conn, store, ReplayHttp(old)))  # keeps the old fingerprint
    old_print = prints(conn)["H2465"]
    # One new history line: the print no longer matches, the actions differ, and the bill's
    # document page is fetched (none is stored yet: the backfill read the list).
    http = ReplayHttp(routes({"H2465": before("H2465", 1)}))
    result = run(conn, store, http, NOW + timedelta(minutes=2))
    assert_changes(conn, result, [("H 2465", "action.added")])
    assert documents_read(http) == ["H2465"]
    assert document_url(194, "H2465") in raw_urls(conn, result.run_id)  # stored raw (rule 3)
    assert prints(conn)["H2465"] != old_print
    # The next line: the document page stored a run ago is read back, not fetched.
    http = ReplayHttp(routes())
    result = run(conn, store, http, NOW + timedelta(minutes=4))
    assert_changes(conn, result, [("H 2465", "action.added")])
    assert documents_read(http) == []
    assert result.counts["documents_reused"] == 1
    # The same payloads again: nothing.
    again = ReplayHttp(routes())
    result = run(conn, store, again, NOW + timedelta(minutes=6))
    assert_idempotent(conn, result)
    assert documents_read(again) == [] and run_events(conn, result.run_id) == []


def test_the_backstop_sweep_rotates_and_ignores_prints(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bills_live, "BACKSTOP_PER_RUN", 1)
    monkeypatch.setattr(bills_live, "ACTIVE_PER_RUN", 0)
    monkeypatch.setattr(bills_live, "WARM_PER_RUN", 0)
    seed(conn)
    backfill(conn, store)
    swept: list[str] = []
    for i in range(3):
        http = ReplayHttp(routes())
        result = run(conn, store, http, NOW + timedelta(minutes=2 * i))
        assert_idempotent(conn, result)
        assert result.counts["read_backstop"] == 1
        read = histories_read(http)
        assert len(read) == 1
        swept.extend(read)
        # A swept history is compared with core, never ended on its print: it is stored raw.
        assert history_url(194, read[0]) in raw_urls(conn, result.run_id)
        assert "history_same" not in result.counts
    rest = _rest(conn)
    assert len(rest) > 3 and swept == rest[:3]  # a new bill each run, in order
    assert state(conn).at["backstop"] == 3


def _rest(conn: Any) -> list[str]:
    adapter = bills_live.BillsAdapter(conn, None, 194, "194th")
    work = bills_live._Work(conn, state(conn), 194, adapter, lambda: 0.0)
    return work.bills(NOW.date())[2]


def test_a_failed_bill_is_retried_under_its_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bills_live, "RETRY_PER_RUN", 1)
    seed(conn)
    backfill(conn, store)
    s = state(conn)
    s.queue = ["H2465", "S1436"]
    s.retry = {"H2465": 2, "S1436": 1}
    put_state(conn, s)
    broken = routes()
    for key in ("H2465", "S1436"):
        broken[document_url(194, key)] = Recorded(b"oops", status=503)
    http = ReplayHttp(broken)
    result = run(conn, store, http)
    # Only the bill with the fewest tries is retried; the other waits its turn.
    assert documents_read(http) == ["S1436"]
    assert result.counts["retries_waiting"] == 1 and result.status == "partial"
    after = state(conn)
    assert after.retry == {"H2465": 2, "S1436": 2} and set(after.queue) == {"H2465", "S1436"}
    # Tied on tries: by key. H2465 now reads and leaves the queue; S1436 waits once more.
    http = ReplayHttp(routes())
    result = run(conn, store, http, NOW + timedelta(minutes=2))
    assert documents_read(http) == ["H2465"]
    assert state(conn).queue == ["S1436"] and state(conn).retry == {"S1436": 2}
    http = ReplayHttp(routes())
    result = run(conn, store, http, NOW + timedelta(minutes=4))
    assert documents_read(http) == ["S1436"] and result.status == "succeeded"
    assert state(conn).queue == [] and state(conn).retry == {}


def test_todays_hearings_are_read_every_half_hour(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store)
    s = state(conn)
    s.upcoming = {"5818": {"on": "2026-12-07", "bills": ["H5668"]}}
    s.hearing_max = 5825
    put_state(conn, s)
    hearing = hearing_url(5818)
    seen = []
    for minutes in (0, 2, 28, 31):
        http = ReplayHttp(routes())
        result = run(conn, store, http, NOW + timedelta(minutes=minutes))
        assert result.status == "succeeded", result.errors
        seen.append((hearing in http.urls, result.counts.get("hot_agenda", 0)))
    assert seen == [(True, 1), (False, 0), (False, 0), (True, 1)]


def test_a_recently_acted_bill_is_warm(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bills_live, "ACTIVE_PER_RUN", 0)
    monkeypatch.setattr(bills_live, "BACKSTOP_PER_RUN", 0)
    seed(conn)
    backfill(conn, store)
    cur = conn.cursor()
    cur.execute(
        "update core.bills set last_action_on = %s where bill_type = 'H' and base_number = 5668",
        (NOW.date() - timedelta(days=2),),
    )
    conn.commit()
    http = ReplayHttp(routes())
    result = run(conn, store, http)
    assert result.counts["read_warm"] == 1 and histories_read(http) == ["H5668"]
    assert run_events(conn, result.run_id) == []
