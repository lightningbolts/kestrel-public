"""K-420: Louisiana between sessions checks its open sessions' bill lists at every idle start and
rotates the bill pages once a Central day (decision 0478).

An idle start is the conditional GETs of the daily PDFs (none once no session covers today or
yesterday) and the bill list of each session not yet over: in the prefiling weeks, the coming
regular session. A bill the list names for the first time is read at once. The rotation, the
closed sessions' lists and the retries run on the first live start of each Central day only
(`swept_on`). On the K-134 fixtures recorded once from www.legis.la.gov (la_fixtures); ReplayHttp
answers only recorded URLs (rule 14).

The scene is the prefiling weeks before the 2026 Regular Session (March 9 to June 1), with the
2025 Regular Session over. The bill pages are the recorded pages cut to May 10: their content
date does not matter here, only whether it changes.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.la_legis import endpoints, live
from kestrel_ingest.adapters.la_legis.parse import LA, SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import la_fixtures as fx
from fast.kit import Recorded, ReplayHttp, assert_changes, assert_idempotent, count

# Times in UTC; Louisiana is on Central Standard Time (UTC-6) in late February.
BACKFILL = datetime(2026, 2, 20, 15, 0, tzinfo=UTC)
SWEEP = datetime(2026, 2, 20, 15, 5, tzinfo=UTC)  # the day's first idle start: the sweep
CHECK = datetime(2026, 2, 20, 15, 10, tzinfo=UTC)  # the next idle start: the cheap check
NEXT_DAY = datetime(2026, 2, 21, 15, 0, tzinfo=UTC)

SEARCH_26 = endpoints.bill_search(fx.CODE)
SEARCH_25 = endpoints.bill_search("25RS")
_OPTION = r'<option[^>]*value="[HS][A-Z]*-\d+"[^>]*>[^<]*</option>'


def seed(conn: Any) -> None:
    ensure_state(conn, "la")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values"
        " (%s, '2025', '2025 Regular Session', 'regular', true, '2025-04-14', '2025-06-12'),"
        " (%s, '2026', '2026 Regular Session', 'regular', true, '2026-03-09', '2026-06-01')",
        (LA, LA),
    )
    conn.commit()


def routes(*, without_sb2: bool = False) -> dict[str, Recorded]:
    """The fixture routes, with the 2025 session's bill list cut to no bill (a closed session
    the check must not read), and the 2026 list cut to before SB 2 was filed when asked."""
    out = fx.routes(date(2026, 5, 10))
    empty = re.sub(_OPTION, "", fx.search_cut().decode()).encode()
    out[SEARCH_25] = Recorded(empty, "text/html")
    if without_sb2:
        out[SEARCH_26] = Recorded(fx.search_cut().replace(b"SB-2", b"SB-1"), "text/html")
    return out


@pytest.fixture
def http() -> ReplayHttp:
    return ReplayHttp(routes())


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def bills_state(conn: Any) -> str:
    cur = conn.cursor()
    cur.execute(
        "select coalesce(string_agg(b::text, '|' order by b.id), '') from core.bills b"
        " where b.jurisdiction_id = %s",
        (LA,),
    )
    out = str(cur.fetchone()[0])
    conn.commit()
    return out


def state(conn: Any) -> live.State:
    return live.State.load(load_cursor(conn, SOURCE, LA).value)


def pages(http: ReplayHttp) -> list[str]:
    return [u.rsplit("b=", 1)[1] for u in http.urls if "BillInfo.aspx" in u]


def rotation(conn: Any) -> list[str]:
    """The bills the rotation reads: every bill listed, less the settled ones."""
    now = state(conn)
    return sorted(k.split("/", 1)[1] for k in set(now.seen) - set(now.settled))


def swept_today(conn: Any, http: ReplayHttp, store: LocalRawStore) -> None:
    """The backfill out of session, then the day's first idle start: both bill lists and the
    rotation of every bill not settled. The pages are the same, so nothing is written."""
    seed(conn)
    first = live.run_live(conn, http, store, now=BACKFILL)
    assert first is not None and first.status == "succeeded", first and first.errors
    http.urls.clear()
    swept = live.run_live(conn, http, store, now=SWEEP)
    assert_idempotent(conn, swept)
    assert http.urls[:2] == [SEARCH_25, SEARCH_26]
    assert sorted(pages(http)) == rotation(conn)
    assert not any("lastlegs" in u for u in http.urls)
    assert state(conn).swept_on == "2026-02-20"


def test_louisiana_runs_at_the_default_idle_pace() -> None:
    assert idle_every("la-legis") == fast.IDLE


def test_an_idle_start_with_no_change_reads_only_the_open_session_s_list(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    swept_today(conn, http, store)
    raw, bills = raw_rows(conn), bills_state(conn)
    http.urls.clear()
    result = live.run_live(conn, http, store, now=CHECK)
    assert_idempotent(conn, result)
    # One request: the 2026 bill list. Not the closed 2025 list, no page, no daily PDF.
    assert http.urls == [SEARCH_26]
    assert result is not None and result.counts["requests"] == 1
    assert result.counts["lists_unchanged"] == 1 and result.counts["rotated"] == 0
    # Rule 4: nothing but the run log.
    assert raw_rows(conn) == raw and bills_state(conn) == bills


def test_an_idle_start_whose_list_grew_reads_only_the_new_bill(
    conn: Any, store: LocalRawStore
) -> None:
    http = ReplayHttp(routes(without_sb2=True))
    swept_today(conn, http, store)
    assert "2026/SB2" not in state(conn).seen
    raw = raw_rows(conn)
    http.routes = routes()  # SB 2 is filed
    http.urls.clear()
    result = live.run_live(conn, http, store, now=CHECK)
    # SB 2's page as cut to May 10: its history, sponsors, versions and two floor votes.
    events = {
        "action.added": 12,
        "bill.introduced": 1,
        "sponsor.changed": 2,
        "stage.changed": 5,
        "version.added": 4,
        "vote.recorded": 2,
    }
    assert_changes(conn, result, [("SB 2", e) for e, n in events.items() for _ in range(n)])
    # The changed list (stored), then SB 2's page and the floor votes it lists: no rotation.
    assert http.urls[:2] == [SEARCH_26, endpoints.bill_info(fx.CODE, "SB2")]
    assert len(http.urls) == 4 and all(u in fx.votes() for u in http.urls[2:])
    assert result is not None and result.counts["changed"] == 1
    # Raw first (rule 3): the list, the page and each vote PDF.
    assert raw_rows(conn) == raw + 4
    assert "2026/SB2" in state(conn).seen


def test_the_first_start_of_the_next_day_sweeps_again(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    swept_today(conn, http, store)
    live.run_live(conn, http, store, now=CHECK)
    http.urls.clear()
    result = live.run_live(conn, http, store, now=NEXT_DAY)
    assert_idempotent(conn, result)
    assert http.urls[:2] == [SEARCH_25, SEARCH_26]
    assert sorted(pages(http)) == rotation(conn)
    assert result is not None and result.counts["rotated"] == len(rotation(conn))
    assert state(conn).swept_on == "2026-02-21"


def test_retries_wait_for_the_day_s_sweep_between_sessions(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    swept_today(conn, http, store)
    value = load_cursor(conn, SOURCE, LA).value
    value["retry"] = {"2026/HB5": 1}
    save_cursor(conn, SOURCE, LA, Cursor(value))
    http.urls.clear()
    result = live.run_live(conn, http, store, now=CHECK)
    assert http.urls == [SEARCH_26]
    assert result is not None and result.counts["retries_waiting"] == 1
    assert state(conn).retry == {"2026/HB5": 1}
    http.urls.clear()
    live.run_live(conn, http, store, now=NEXT_DAY)
    assert pages(http)[0] == "HB5"  # retried first, before the rotation
    assert state(conn).retry == {}
