"""K-123: the Kansas fast adapter against a scratch database (decision 0166).

Every payload was recorded once from `kslegislature.gov/api/v1/` on 2026-11-26
(tests/fixtures/ks_kslegislature/README.md). The API keeps no history, so the earlier state the
change tests need is made from the recorded files inside the tests, not recorded:

* "before" is the API as it stood just before 10:57:58 AM on May 5, 2026: the three newest
  events (HB 2760, HB 2762 and HB 2767 died on the calendar) are taken off the events page and
  out of those bills' histories, and the newest roll call revision (the House's adoption of the
  SB 430 conference report, roll call 437) is taken off the votes page.
* "after" is the recorded files as they are.

The runner writes only the bills in `KEPT` (the tests do not need all 1,483), but it reads every
page the real run reads. No test calls the API (rule 14).
"""

from __future__ import annotations

import copy
import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.ks_kslegislature import live, parse
from kestrel_ingest.adapters.ks_kslegislature.record import fixture_name, vote_fixture
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.live import FetchFailed
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ks_kslegislature"
B = "b2025_26"
CENTRAL = ZoneInfo("America/Chicago")
DIED = ("HB2760", "HB2762", "HB2767")
KEPT = {*DIED, "SB430"}
ROLL_437 = "b2025_26/year2/house/legislative_days/day054_20260410/vote_records/0437_SB430.odt"


def _kept_votes() -> list[str]:
    """Every roll call on a kept bill, from the recorded votes pages (10: four on SB 430, two on
    each bill that died)."""
    apns, offset = [], 0
    while (FIXTURES / fixture_name("votes", offset)).exists():
        page = parse.parse_votes(read(fixture_name("votes", offset)))
        apns += [e.key for e in page.entries if e.bills and e.bills[0] in KEPT]
        offset += parse.VOTES_PAGE
    return apns


MAY5 = datetime(2026, 5, 5, 11, 0, tzinfo=CENTRAL).astimezone(UTC)
EXPECTED_AFTER = [
    *[(f"HB {n[2:]}", "action.added") for n in DIED],
    *[(f"HB {n[2:]}", "stage.changed") for n in DIED],
    ("SB 430", "vote.recorded"),
]


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def _json(data: Any) -> bytes:
    return json.dumps(data).encode()


def _cut_history(row: dict[str, Any]) -> dict[str, Any]:
    """The bill before its May 5 'Died on Calendar' entry."""
    row = copy.deepcopy(row)
    if row["BILLNO"] in DIED:
        row["HISTORY"] = [h for h in row["HISTORY"] if h["action_code"] != "dead_cal_201"]
    return row


def routes(before: bool = False) -> dict[str, Recorded]:
    out: dict[str, Recorded] = {}
    events = json.loads(read(fixture_name("events", 0)))
    votes = json.loads(read(fixture_name("votes", 0)))
    if before:
        events["results"] = events["results"][3:]
        assert votes["results"][0]["apn"] == ROLL_437
        votes["results"] = votes["results"][1:]
    out[parse.events_url(B)] = Recorded(_json(events))
    out[parse.votes_url(B)] = Recorded(_json(votes))
    offset = parse.VOTES_PAGE
    while (FIXTURES / fixture_name("votes", offset)).exists():
        out[parse.votes_url(B, offset)] = Recorded(read(fixture_name("votes", offset)))
        offset += parse.VOTES_PAGE
    offset = 0
    while (FIXTURES / fixture_name("bills", offset)).exists():
        page = json.loads(read(fixture_name("bills", offset)))
        if before:
            page["results"] = [_cut_history(r) for r in page["results"]]
        out[parse.bills_url(B, offset)] = Recorded(_json(page))
        offset += parse.BILLS_PAGE
    for billno in KEPT:
        detail = json.loads(read(fixture_name("bill", billno)))
        if before:
            detail["results"] = [_cut_history(r) for r in detail["results"]]
        out[parse.bill_url(B, billno)] = Recorded(_json(detail))
    for apn in _kept_votes():
        out[parse.vote_url(B, apn)] = Recorded(read(vote_fixture(apn)))
    return out


def in_session(conn: Any) -> None:
    """Kansas's biennium, dated so that May 5, 2026 is in session (Open States dates it to the
    April 10 sine die; the clerk's May 5 entries came after it)."""
    ensure_state(conn, "ks")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session', 'biennium',"
        " true, '2025-01-13', '2026-05-29') on conflict do nothing",
        (parse.KS,),
    )
    conn.commit()


def seed_member(conn: Any) -> str:
    """One representative, linked by the member page Open States lists for her."""
    in_session(conn)
    cur = conn.cursor()
    cur.execute(
        "insert into core.people (full_name, family_name, sort_name, links) values"
        " ('Avery Anderson', 'Anderson', 'Anderson, Avery', %s::jsonb) returning id::text",
        (
            json.dumps(
                [{"url": "https://kslegislature.gov/b2025_26/members/rep_anderson_avery_1/"}]
            ),
        ),
    )
    pid = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, 'ks-lower', 'Republican', '2025-01-13')",
        (pid,),
    )
    conn.commit()
    return pid


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, now: datetime) -> RunResult | None:
    return live.run_live(conn, http, store, now=now, keep=lambda n: n in KEPT)


def backfill(conn: Any, store: LocalRawStore) -> RunResult | None:
    in_session(conn)
    return run(conn, ReplayHttp(routes(before=True)), store, MAY5 - timedelta(minutes=30))


def swept_today(conn: Any, now: datetime) -> None:
    """The day's sweep already ran, so a live run reads only the bills the events name."""
    value = load_cursor(conn, parse.SOURCE, parse.KS).value
    day = now.astimezone(CENTRAL).date().isoformat()
    save_cursor(conn, parse.SOURCE, parse.KS, Cursor({**value, "swept_on": day}))


def stage_of(conn: Any, number: int) -> str:
    cur = conn.cursor()
    cur.execute(
        "select stage from core.bills where jurisdiction_id = %s and bill_type = 'HB'"
        " and base_number = %s",
        (parse.KS, number),
    )
    stage = str(cur.fetchone()[0])
    conn.commit()
    return stage


# --- the four required checks ---


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    first = backfill(conn, store)
    assert_silent_backfill(conn, first)
    assert first is not None
    assert first.counts["changed"] == len(KEPT)
    assert first.counts["votes_written"] == 9  # roll call 437 is not on the "before" page
    assert first.counts["bill_pages"] == 8
    assert count(conn, "select count(*) from core.votes") == 9
    assert stage_of(conn, 2767) != "dead"
    # Raw first (rule 3): the two marks, 8 bill pages, 15 vote pages and 3 roll calls.
    assert count(
        conn, "select count(*) from ingest.raw_objects where run_id = %s", first.run_id
    ) == 2 + 8 + 15 + 9 + len(KEPT)
    value = load_cursor(conn, parse.SOURCE, parse.KS).value
    assert "backfill" not in value
    assert value["events"]["stamp"] == "2026-05-05T10:57:54"


def test_a_stopped_backfill_resumes_where_it_stopped(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    http = ReplayHttp(routes(before=True))
    missing = parse.bills_url(B, 400)
    held = http.routes[missing]
    http.routes[missing] = Recorded(b"", status=503)
    with pytest.raises(FetchFailed):
        run(conn, http, store, MAY5 - timedelta(minutes=30))
    assert load_cursor(conn, parse.SOURCE, parse.KS).value["backfill"] == {"bills": 400, "votes": 0}
    http.routes[missing] = held
    http.urls.clear()
    resumed = run(conn, http, store, MAY5 - timedelta(minutes=25))
    assert_silent_backfill(conn, resumed)
    assert parse.bills_url(B, 0) not in http.urls and missing in http.urls


def test_the_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    http = ReplayHttp(routes(before=True))
    again = run(conn, http, store, MAY5 - timedelta(minutes=20))
    assert_idempotent(conn, again)
    assert again is not None
    # The day's sweep read every page and changed nothing; both lists were the same bodies.
    assert again.counts["changed"] == 0 and again.counts["unchanged"] == len(KEPT)
    assert again.counts["events_unchanged"] == 1 and again.counts["votes_unchanged"] == 1
    # Once swept, a quiet poll is two requests and stores nothing.
    poll = run(conn, http, store, MAY5 - timedelta(minutes=18))
    assert_idempotent(conn, poll)
    assert poll is not None and poll.counts["requests"] == 2
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", poll.run_id) == 0
    )


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    pid = seed_member(conn)
    backfill(conn, store)
    swept_today(conn, MAY5)
    http = ReplayHttp(routes())
    after = run(conn, http, store, MAY5)
    assert_changes(conn, after, EXPECTED_AFTER)
    assert after is not None
    assert after.counts["actions_new"] == 3 and after.counts["votes_new"] == 1
    # Only what changed was read: the two lists, three bills, one roll call.
    assert after.counts["requests"] == 6
    assert sorted(u for u in http.urls if "bill_status" in u) == sorted(
        parse.bill_url(B, n) for n in DIED
    )
    assert {stage_of(conn, int(n[2:])) for n in DIED} == {"dead"}
    # The roll call's casts are linked to the representative by her member page.
    assert (
        count(
            conn,
            "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.source_key = %s and c.person_id = %s::uuid and c.position = 'aye'",
            f"ks-kslegislature:{ROLL_437}",
            pid,
        )
        == 1
    )
    # The next poll finds nothing new.
    later = run(conn, http, store, MAY5 + timedelta(minutes=2))
    assert_idempotent(conn, later)
    assert later is not None and later.counts["requests"] == 2


def test_many_changed_bills_are_read_from_the_list_pages(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    swept_today(conn, MAY5)
    monkeypatch.setattr(live, "BULK", 2)
    http = ReplayHttp(routes())
    after = run(conn, http, store, MAY5)
    assert_changes(conn, after, EXPECTED_AFTER)
    assert not any(parse.bill_url(B, n) in http.urls for n in DIED)
    assert after is not None and after.counts["bill_pages"] == 8


def test_the_daily_sweep_finds_a_change_the_events_list_missed(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    http = ReplayHttp(routes())
    # The events list still shows the "before" page: only the bill pages changed.
    http.routes[parse.events_url(B)] = routes(before=True)[parse.events_url(B)]
    after = run(conn, http, store, MAY5)
    assert after is not None and after.counts["swept"] == 1
    assert sorted(e for e in run_events(conn, after.run_id) if e[1] != "vote.recorded") == sorted(
        e for e in EXPECTED_AFTER if e[1] != "vote.recorded"
    )


# --- runs, errors and the schedule ---


def test_out_of_session_the_runner_runs_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    conn.cursor().execute(
        "update core.sessions set end_date = '2026-04-10' where jurisdiction_id = %s", (parse.KS,)
    )
    conn.commit()
    http = ReplayHttp(routes(before=True))
    june = datetime(2026, 6, 1, 9, tzinfo=CENTRAL).astimezone(UTC)
    assert run(conn, http, store, june) is not None
    assert run(conn, http, store, june + timedelta(minutes=2)) is None
    assert run(conn, http, store, june + timedelta(days=1)) is not None


def test_a_failed_change_list_closes_the_run_as_failed(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    before = load_cursor(conn, parse.SOURCE, parse.KS).value
    http = ReplayHttp({**routes(), parse.events_url(B): Recorded(b"", status=429)})
    with pytest.raises(FetchFailed):
        run(conn, http, store, MAY5)
    assert count(conn, "select count(*) from ingest.runs where status = 'failed'") == 1
    assert load_cursor(conn, parse.SOURCE, parse.KS).value == before


def test_a_failed_bill_is_retried_and_its_action_still_alerts(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    swept_today(conn, MAY5)
    http = ReplayHttp({**routes(), parse.bill_url(B, "HB2767"): Recorded(b"", status=503)})
    first = run(conn, http, store, MAY5)
    assert first is not None and first.status == "partial"
    assert ("HB 2767", "action.added") not in run_events(conn, first.run_id)
    assert load_cursor(conn, parse.SOURCE, parse.KS).value["retry"]["HB2767"]["attempts"] == 1
    http.routes[parse.bill_url(B, "HB2767")] = routes()[parse.bill_url(B, "HB2767")]
    second = run(conn, http, store, MAY5 + timedelta(minutes=2))
    assert second is not None and second.status == "succeeded"
    assert run_events(conn, second.run_id) == [
        ("HB 2767", "action.added"),
        ("HB 2767", "stage.changed"),
    ]
    assert load_cursor(conn, parse.SOURCE, parse.KS).value["retry"] == {}


# --- K-264: an unchanged bill costs no round trip (decision 0343) ---


def _calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The refs each `run_refs` call is handed: the bills sent to the committer."""
    seen: list[list[str]] = []
    real = live.run_refs

    def spy(conn: Any, adapter: Any, store: Any, run_id: int, kind: Any, refs: Any, **kw: Any):
        refs = list(refs)
        seen.append([r.params["billno"] for r in refs])
        return real(conn, adapter, store, run_id, kind, refs, **kw)

    monkeypatch.setattr(live, "run_refs", spy)
    return seen


def _statements(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real = pg8000.dbapi.Cursor.execute

    def spy(self: Any, operation: str, *args: Any, **kw: Any) -> Any:
        seen.append(operation)
        return real(self, operation, *args, **kw)

    monkeypatch.setattr(pg8000.dbapi.Cursor, "execute", spy)
    return seen


def _raw(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where run_id = %s order by url", (run_id,))
    urls = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return urls


def _page_of(billno: str) -> int:
    offset = 0
    while (FIXTURES / fixture_name("bills", offset)).exists():
        rows, _, _ = parse.parse_bill_page(read(fixture_name("bills", offset)))
        if any(r["BILLNO"] == billno for r in rows):
            return offset
        offset += parse.BILLS_PAGE
    raise LookupError(billno)


def test_an_unchanged_sweep_sends_no_bill_to_the_committer(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    committed = _calls(monkeypatch)
    http = ReplayHttp(routes(before=True))
    # The first sweep after the backfill parses every page, but each kept bill hashes the same
    # as its stored row: none reaches the committer, and only the 8 pages are stored.
    first = run(conn, http, store, MAY5 - timedelta(minutes=20))
    assert_idempotent(conn, first)
    assert first is not None and committed == []
    assert first.counts["hash_skipped"] == len(KEPT) == first.counts["unchanged"]
    assert len(_raw(conn, first.run_id)) == 8
    # The next day's sweep reads the same 8 page bodies: nothing is stored or parsed, and the
    # run's statements are the run log and cursor, not one per bill.
    statements = _statements(monkeypatch)
    nextday = run(conn, http, store, MAY5 + timedelta(days=1))
    statements = list(statements)
    assert_idempotent(conn, nextday)
    assert nextday is not None and nextday.counts["swept"] == 1
    assert nextday.counts["bill_pages_unchanged"] == 8 and nextday.counts["requests"] == 10
    assert committed == [] and _raw(conn, nextday.run_id) == []
    assert not [s for s in statements if "core.bill_source_ids" in s or "core.bills" in s]
    assert not any("insert into ingest.raw_objects" in s for s in statements)
    assert len(statements) < 30, statements
    assert load_cursor(conn, parse.SOURCE, parse.KS).value["last_page"] == 7 * parse.BILLS_PAGE


def test_a_change_to_one_bill_commits_only_that_bill(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    http = ReplayHttp(routes(before=True))
    run(conn, http, store, MAY5 - timedelta(minutes=20))  # the day's sweep keeps each page's digest
    committed = _calls(monkeypatch)
    # Next day: HB 2767's "Died on Calendar" entry shows only on its list page (the events list
    # still shows the "before" page), so the sweep is what finds it.
    changed = _page_of("HB2767")
    page = json.loads(http.routes[parse.bills_url(B, changed)].body)
    after_rows = json.loads(read(fixture_name("bills", changed)))["results"]
    page["results"] = [
        next(a for a in after_rows if a["BILLNO"] == "HB2767") if r["BILLNO"] == "HB2767" else r
        for r in page["results"]
    ]
    http.routes[parse.bills_url(B, changed)] = Recorded(_json(page))
    after = run(conn, http, store, MAY5 + timedelta(days=1))
    assert after is not None and after.status == "succeeded"
    assert committed == [["HB2767"]]
    assert run_events(conn, after.run_id) == [
        ("HB 2767", "action.added"),
        ("HB 2767", "stage.changed"),
    ]
    assert stage_of(conn, 2767) == "dead" and stage_of(conn, 2760) != "dead"
    # Raw first (rule 3): the changed page, and the bill as taken from it. The other 7 pages
    # are the bodies the last sweep wrote, so none is stored again.
    assert _raw(conn, after.run_id) == sorted([parse.bills_url(B, changed)] * 2)
    assert after.counts["bill_pages_unchanged"] == 7
