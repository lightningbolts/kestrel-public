"""K-121 Massachusetts bill actions against a scratch database (decision 0237).

Every response comes from the fixtures recorded once from malegislature.gov
(tests/fixtures/ma_malegislature_bills, see test_k121_ma_bills_parse.py). A "before" history is
the recorded one with its last lines taken out, so the before-and-after pair is the source's own
data (rule 14). No test calls the live source.

Checked here: a first run is a silent backfill; a second run over the same payloads writes
nothing and fetches no document page; a history with new lines writes exactly their events; a
bill Open States wrote first is taken over silently, with no duplicate action or version; a bill
new to core alerts; today's hearing agendas and a sitting branch's calendar make bills hot; the
daily list queues new and changed bills; and the roll call runner's votes are left alone.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ma_malegislature import bills_live
from kestrel_ingest.adapters.ma_malegislature.bills import (
    CALENDAR_URL,
    HEARINGS_URL,
    MA,
    SOURCE,
    document_of,
    document_url,
    documents_url,
    entry_digest,
    hearing_url,
    history_url,
    parse_calendar,
    parse_document,
    parse_history,
    sessions_url,
    snapshot,
)
from kestrel_ingest.adapters.ma_malegislature.bills_live import LIST_CURSOR, State, run_bills
from kestrel_ingest.adapters.ma_malegislature.parse import SOURCE as VOTE_SOURCE
from kestrel_ingest.adapters.ma_malegislature.parse import TZ
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import CastSnap, VoteSnap

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ma_malegislature_bills" / "194"
BILLS = ["H2465", "H4038", "H4248", "H4585", "H5296", "H5668", "S1436", "S2110", "SD1"]
HEARINGS = [5793, 5818, 5820, 5825]
# Monday, December 7, 2026, 5 PM Eastern: neither branch sits; hearing 5818 is that day.
NOW = datetime(2026, 12, 7, 22, 0, tzinfo=UTC)


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def before(key: str, drop: int) -> bytes:
    """The recorded history with its last `drop` lines taken out."""
    return json.dumps(json.loads(fixture(f"history-{key}.json.gz"))[:-drop]).encode()


def routes(
    histories: dict[str, bytes] | None = None, *, bills: list[str] = BILLS
) -> dict[str, Recorded]:
    listed = [
        e
        for e in json.loads(fixture("documents.json.gz"))
        if (e["BillNumber"] or e["DocketNumber"]) in bills
    ]
    hearings = [h for h in json.loads(fixture("hearings.json.gz")) if h["EventId"] in HEARINGS]
    out = {
        documents_url(194): Recorded(json.dumps(listed).encode()),
        HEARINGS_URL: Recorded(json.dumps(hearings).encode()),
        sessions_url(194): Recorded(fixture("sessions.json.gz")),
        **{
            u: Recorded(fixture(f"calendar-{c}.html.gz"), "text/html")
            for c, u in CALENDAR_URL.items()
        },
        **{hearing_url(h): Recorded(fixture(f"hearing-{h}.json.gz")) for h in HEARINGS},
    }
    for key in BILLS:
        out[document_url(194, key)] = Recorded(fixture(f"document-{key}.json.gz"))
        body = (histories or {}).get(key) or fixture(f"history-{key}.json.gz")
        out[history_url(194, key)] = Recorded(body)
    return out


class Site(ReplayHttp):
    """The recorded site, where a document no fixture holds answers 404, as the API does for
    a number it does not know. Only for the calendar test, whose calendars name 458 bills."""

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Response:
        if url not in self.routes and url.endswith("/DocumentHistoryActions"):
            self.urls.append(url)
            return Response(url, 404, "application/json", b"")
        return super().get(url, etag=etag, last_modified=last_modified)


def seed(conn: Any) -> None:
    """Massachusetts, the 194th General Court (dated, so in session), and one bill Open States
    loaded (H4038), as production holds before this runner starts."""
    ensure_state(conn, "ma")
    conn.cursor().execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
        " values ('ma-joint', %s, 'joint', 'Joint Session', 'Legislator') on conflict do nothing",
        (MA,),
    )
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '194th', '194th General Court', 'regular', true,"
        " '2025-01-01', '2026-12-31')",
        (MA,),
    )
    conn.commit()
    open_states_copy(conn, "H4038")


def open_states_copy(conn: Any, key: str, drop: int = 0, kind: RunKind = "backfill") -> Any:
    """The bill as Open States stores it: the bill page's history text (the same as ours), its
    'Download PDF' link as the version, under Open States' own keys and raw objects."""
    doc = document_of(parse_document(fixture(f"document-{key}.json.gz")))
    assert doc is not None
    history = before(key, drop) if drop else fixture(f"history-{key}.json.gz")
    ours = snapshot(194, "194th", doc, parse_history(history))
    snap = ours.model_copy(
        update={
            "source": "openstates",
            "source_key": f"ocd-bill/{key}",
            "versions": tuple(
                v.model_copy(update={"source_version_key": f"os-{v.source_version_key}"})
                for v in ours.versions
            ),
        }
    )
    run_id = start_run(conn, "openstates", MA, kind)
    store = LocalRawStore(Path("/tmp/kestrel-k121-os-raw"))
    part = RawPart(
        "legislation", f"os://{key}", datetime.now(UTC), 200, "application/json", history
    )
    ids = store_raw(conn, store, run_id, RawObject(RawRef("openstates", key), (part,)))
    done = commit_snapshot(
        conn,
        snap,
        run_id=run_id,
        run_kind=kind,
        raw_object_id=ids["legislation"],
        timezone=TZ,
    )
    conn.commit()
    finish_run(conn, run_id, "succeeded", {}, [])
    return done


def run(conn: Any, store: LocalRawStore, http: ReplayHttp, now: datetime = NOW) -> RunResult:
    result = run_bills(conn, http, store, now=now, clock=lambda: 0.0)
    assert result is not None
    return result


def backfill(
    conn: Any,
    store: LocalRawStore,
    histories: dict[str, bytes] | None = None,
    bills: list[str] = BILLS,
) -> RunResult:
    result = run(conn, store, ReplayHttp(routes(histories, bills=bills)), NOW - timedelta(days=1))
    assert_silent_backfill(conn, result)
    return result


def state(conn: Any) -> State:
    return State.load(load_cursor(conn, SOURCE, MA).value)


def put_state(conn: Any, s: State) -> None:
    save_cursor(conn, SOURCE, MA, Cursor(s.value()))
    conn.commit()


def own_rows(conn: Any, table: str, key: str) -> tuple[int, int]:
    """(rows, rows from this source's raw objects) of one bill's actions or versions."""
    sql = (
        f"select count(*), count(*) filter (where r.source = %s) from core.{table} x"
        " join core.bills b on b.id = x.bill_id"
        " left join ingest.raw_objects r on r.id = x.raw_object_id"
        " where b.bill_type || b.base_number = %s and x.removed_at is null"
    )
    cur = conn.cursor()
    cur.execute(sql, (SOURCE, key))
    row = cur.fetchone()
    conn.commit()
    return int(row[0]), int(row[1])


def documents_read(http: ReplayHttp) -> list[str]:
    return sorted(
        u.rsplit("/", 1)[1] for u in http.urls if u in {document_url(194, k) for k in BILLS}
    )


# --- the tests ---------------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = backfill(conn, store)
    assert result.counts["changed"] == len(BILLS)
    assert count(
        conn, "select count(*) from core.bill_source_ids where source = %s", SOURCE
    ) == len(BILLS)
    s = state(conn)
    assert s.backfill is None and s.court == 194 and s.hearing_max == max(HEARINGS)
    assert s.queue == [] and s.silent == []
    digests = load_cursor(conn, LIST_CURSOR, MA).value["digests"]
    assert sorted(digests) == BILLS
    # Every payload was stored raw first (rule 3): the list, the histories, the hearings.
    assert (
        count(
            conn,
            "select count(*) from ingest.raw_objects where source = %s and run_id = %s",
            SOURCE,
            result.run_id,
        )
        >= len(BILLS) + 3
    )


def test_a_second_run_writes_nothing_and_reads_no_document_page(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    backfill(conn, store)
    http = ReplayHttp(routes())
    result = run(conn, store, http)
    assert_idempotent(conn, result)
    assert result.counts["unchanged"] > 0 and result.counts["changed"] == 0
    assert documents_read(http) == []


def test_new_history_lines_write_exactly_their_events(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store, {"H2465": before("H2465", 2), "S1436": before("S1436", 1)})
    http = ReplayHttp(routes())
    result = run(conn, store, http)
    assert_changes(
        conn,
        result,
        [("H 2465", "action.added"), ("H 2465", "action.added"), ("S 1436", "action.added")],
    )
    # Only the two changed bills cost a document page.
    assert documents_read(http) == ["H2465", "S1436"]
    # The same payloads again: nothing (idempotency).
    assert_idempotent(conn, run(conn, store, ReplayHttp(routes()), NOW + timedelta(minutes=2)))


def test_a_bill_open_states_wrote_is_taken_over_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    open_states_copy(conn, "H4585", drop=1, kind="live")  # Open States lacks the signature
    backfill(conn, store, bills=[k for k in BILLS if k != "H4585"])  # not on the list yet
    assert own_rows(conn, "bill_actions", "H4585") == (15, 0)
    s = state(conn)
    s.queue = ["H4585"]
    put_state(conn, s)
    result = run(conn, store, ReplayHttp(routes()))
    # Open States announced the bill already: the takeover re-keys its rows without alerts
    # (decision 0237: adoption is silent, as the backfill that adopts nearly every bill is).
    assert result.status == "succeeded" and run_events(conn, result.run_id) == []
    assert own_rows(conn, "bill_actions", "H4585") == (16, 16)
    assert own_rows(conn, "bill_versions", "H4585") == (1, 1)  # the same URL: one version
    # The H4038 the seed loaded from Open States was taken over by the backfill the same way.
    assert own_rows(conn, "bill_actions", "H4038") == (3, 3)
    assert own_rows(conn, "bill_versions", "H4038") == (1, 1)
    # A later Open States run is secondary now and adds nothing.
    again = open_states_copy(conn, "H4585", kind="live")
    assert again.recorded == 0
    assert own_rows(conn, "bill_actions", "H4585") == (16, 16)


def test_a_bill_new_to_core_alerts(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store, {})
    cur = conn.cursor()
    cur.execute("delete from core.bills where bill_type = 'H' and base_number = 5296")
    conn.commit()
    s = state(conn)
    s.queue = ["H5296"]
    put_state(conn, s)
    result = run(conn, store, ReplayHttp(routes()))
    events = run_events(conn, result.run_id)
    assert ("H 5296", "bill.introduced") in events
    assert events.count(("H 5296", "action.added")) == 4


def test_todays_hearing_agenda_is_read(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store)
    s = state(conn)
    s.upcoming = {
        "5818": {"on": "2026-12-07", "bills": ["H5668"]},
        "5820": {"on": "2026-12-02", "bills": []},
    }
    s.hearing_max = 5818  # 5820 and 5825 are new to this run
    put_state(conn, s)
    http = ReplayHttp(routes())
    result = run(conn, store, http)
    assert result.status == "succeeded", result.errors
    assert result.counts["hot_agenda"] >= 2  # H5668 (today) and H5296 (5820, first seen)
    read = [u for u in http.urls if u.endswith("/DocumentHistoryActions")]
    assert set(read[:2]) == {history_url(194, "H5296"), history_url(194, "H5668")}  # read first
    after = state(conn)
    assert after.hearing_max == 5825
    assert "5820" not in after.upcoming  # past
    assert after.upcoming["5818"]["bills"] == ["H5668"]


def test_a_sitting_branchs_calendar_is_hot(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On July 29, 2026 the House sat with the recorded calendar; the Senate's was for July 30."""
    monkeypatch.setattr(bills_live, "HOT_PER_RUN", 1000)
    seed(conn)
    backfill(conn, store)
    s = state(conn)
    s.sittings = {"House": ["2026-07-29"], "Senate": ["2026-07-30"]}
    s.list_on = "2026-07-29"
    put_state(conn, s)
    http = Site(routes())
    result = run(conn, store, http, datetime(2026, 7, 29, 16, 0, tzinfo=UTC))
    assert result.status == "succeeded", result.errors
    house = parse_calendar(fixture("calendar-House.html.gz")).bills
    senate = parse_calendar(fixture("calendar-Senate.html.gz")).bills
    read = {
        u.split("/Documents/")[1].split("/")[0]
        for u in http.urls
        if u.endswith("/DocumentHistoryActions")
    }
    assert house <= read
    assert not (senate - house) & read - set(BILLS)  # the Senate calendar waits for its day
    assert result.counts["hot_calendar_house"] == len(house)
    assert "hot_calendar_senate" not in result.counts
    assert run_events(conn, result.run_id) == []


def test_the_daily_list_queues_new_and_changed_bills(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store)
    digests = load_cursor(conn, LIST_CURSOR, MA).value
    digests["digests"].pop("H5668")  # as if new on today's list
    digests["digests"]["H2465"] = "0" * 12  # as if its sponsors changed
    save_cursor(conn, LIST_CURSOR, MA, Cursor(digests))
    s = state(conn)
    s.list_on = "2026-12-06"
    put_state(conn, s)
    http = ReplayHttp(routes())
    result = run(conn, store, http)
    assert result.counts["list_changed"] == 2
    assert {"H2465", "H5668"} <= set(documents_read(http))  # queued bills read their page
    assert run_events(conn, result.run_id) == []  # nothing changed in either bill
    assert state(conn).queue == [] and state(conn).list_on == "2026-12-07"
    fresh = load_cursor(conn, LIST_CURSOR, MA).value["digests"]
    assert fresh["H2465"] == entry_digest(json.loads(fixture("document-H2465.json.gz")))


def test_the_roll_call_runners_votes_are_left_alone(conn: Any, store: LocalRawStore) -> None:
    """The bill runner writes no votes, removes none, and a bill with a roll call from today is
    hot (decision 0095 keeps roll calls with the roll call runner)."""
    seed(conn)
    backfill(conn, store, {"H4585": before("H4585", 1)})
    run_id = start_run(conn, "ma-malegislature-votes", MA, "backfill")
    vote = VoteSnap(
        source_key=f"{VOTE_SOURCE}:194:House:999",
        chamber_id="ma-lower",
        voted_on=date(2026, 12, 7),
        motion="On passing to be enacted",
        motion_kind="passage",
        threshold="majority_voting",
        reported_counts={"aye": 1, "nay": 0},
        casts=(CastSnap(name_raw="Mariano", position="aye"),),
    )
    part = RawPart(
        "vote",
        "https://malegislature.gov/RollCall/194/HouseRollCall999.pdf",
        NOW,
        200,
        "application/pdf",
        b"x",
    )
    ids = store_raw(conn, store, run_id, RawObject(RawRef(VOTE_SOURCE, "194/House/999"), (part,)))
    done = commit_bill_votes(
        conn,
        [vote],
        source=VOTE_SOURCE,
        jurisdiction_id=MA,
        session_identifier="194th",
        bill_type="H",
        base_number=4585,
        run_id=run_id,
        run_kind="backfill",
        raw_object_id=ids["vote"],
    )
    assert done is not None and done.written == 1
    finish_run(conn, run_id, "succeeded", {}, [])
    http = ReplayHttp(routes())
    result = run(conn, store, http)
    assert result.counts["hot_roll_call"] == 1
    assert http.urls.index(history_url(194, "H4585")) < min(
        http.urls.index(history_url(194, k)) for k in ("H2465", "S1436")
    )
    assert ("H 4585", "action.added") in run_events(conn, result.run_id)
    assert (
        count(
            conn,
            "select count(*) from core.votes where removed_at is null and source_key = %s",
            vote.source_key,
        )
        == 1
    )


def test_a_failed_bill_is_retried(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store)
    s = state(conn)
    s.queue = ["H2465"]
    put_state(conn, s)
    routes_ = routes()
    routes_[document_url(194, "H2465")] = Recorded(b"oops", status=503)
    result = run(conn, store, ReplayHttp(routes_))
    assert result.status == "partial"
    assert state(conn).queue == ["H2465"] and state(conn).retry == {"H2465": 1}
    result = run(conn, store, ReplayHttp(routes()), NOW + timedelta(minutes=2))
    assert result.status == "succeeded"
    assert state(conn).queue == [] and state(conn).retry == {}
