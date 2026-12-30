"""K-275: Maine live runs fetch only what changed (decision 0353).

The fixtures are the K-139 recordings (tests/fixtures/me_legislature): a backfill on 2026-04-14
and a live day on 2026-04-30. Here the second regular session is extended to May 31, so the live
day is in session and each run reads one sweep page of SWEEP bills. No test calls the backend
(rule 14).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.me_legislature import endpoints, live
from kestrel_ingest.adapters.me_legislature.live import GOVERNOR_WINDOW, run_live
from kestrel_ingest.adapters.me_legislature.parse import ME, SOURCE
from kestrel_ingest.adapters.me_legislature.sessions import ensure_me
from kestrel_ingest.pipeline import runner
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import Recorded, ReplayHttp, assert_changes, assert_idempotent, count, run_events
from fast.test_k139_me_db import BACKFILL, LIVE, body, manifest

EASTERN = ZoneInfo("America/New_York")
BACKFILL_AT = datetime(2026, 4, 14, 21, 0, tzinfo=EASTERN).astimezone(UTC)
LIVE_AT = datetime(2026, 4, 30, 12, 0, tzinfo=EASTERN).astimezone(UTC)
LD_127, LD_323 = 280095566, 280096134
SESSION = 16  # the 132nd Legislature


def in_session(conn: Any) -> None:
    """The 132nd's second regular session, extended here to May 31 so April 30 is in session."""
    ensure_me(conn, 132)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
        " bill_numbering, start_date, end_date) select %s, id, '132-2',"
        " '132nd Legislature, Second Regular Session', 'regular', false, '2026-01-07',"
        " '2026-05-31' from core.sessions where jurisdiction_id = %s and identifier = '132'"
        " on conflict do nothing",
        (ME, ME),
    )
    conn.commit()


def routes(*names: str) -> dict[str, Recorded]:
    m = manifest()
    return {m[n]["runner_url"]: Recorded(body(n)) for n in names}


def bills(name: str, *ids: int) -> list[dict[str, Any]]:
    """The bills of a recorded item read (no communication), or only these item ids."""
    out = [i for i in json.loads(body(name)) if i["LDNum"]]
    return [i for i in out if not ids or i["LegislativeItemID"] in ids]


def page(items: list[dict[str, Any]]) -> Recorded:
    return Recorded(json.dumps(items).encode())


def sweep_url(after: int = 0) -> str:
    return endpoints.session_items(SESSION, after, endpoints.SWEEP)


def governor_url(now: datetime) -> str:
    return endpoints.governor_since(now.astimezone(EASTERN).date() - GOVERNOR_WINDOW)


def backfill(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    first = run_live(conn, ReplayHttp(routes(*BACKFILL)), store, now=BACKFILL_AT)
    assert first is not None and first.status == "succeeded"


def live_day(conn: Any, store: LocalRawStore) -> ReplayHttp:
    """The recorded live day, in session: every change of April 30, and the sweep's first page
    (the legislature's two bills as the live read shows them)."""
    http = ReplayHttp(routes(*LIVE))
    http.routes[sweep_url()] = page(bills("items-live"))
    result = run_live(conn, http, store, now=LIVE_AT)
    assert result is not None and result.status == "succeeded", result and result.errors
    return http


def quiet(at: datetime, sweep: Recorded, after: int = 0) -> ReplayHttp:
    """No new stamp, roll call or governor's action; the sweep page answered by `sweep`."""
    http = ReplayHttp(routes("stamps-quiet", "rollcalls-quiet"))
    http.routes[governor_url(at)] = Recorded(body("governor-live"))
    http.routes[sweep_url(after)] = sweep
    return http


@pytest.fixture
def committed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The source key of every snapshot sent to the shared committer."""
    seen: list[str] = []
    real = runner.commit_snapshot

    def spy(conn: Any, snap: Any, **kw: Any) -> Any:
        seen.append(snap.source_key)
        return real(conn, snap, **kw)

    monkeypatch.setattr(runner, "commit_snapshot", spy)
    return seen


def raw_count(conn: Any, run_id: int) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def item_reads(http: ReplayHttp) -> list[str]:
    """The bill reads by id (the change lists' bills and the retries), not the sweep."""
    return [u for u in http.urls if "LegislativeItemID%20eq" in u]


# --- an unchanged listing ------------------------------------------------------------------------


def test_an_unchanged_listing_reads_no_bill_and_writes_nothing(
    conn: Any, store: LocalRawStore, committed: list[str]
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    committed.clear()
    at = LIVE_AT + timedelta(minutes=3)
    first = run_live(conn, quiet(at, page(bills("items-live"))), store, now=at)
    assert_idempotent(conn, first)
    assert first is not None and first.counts["items_changed"] == 0
    # Three change lists and one sweep page. The reference lists come from the raw store (the
    # day's first run fetched them), and no bill is read by id.
    assert first.counts["requests"] == 4 and first.counts["reference_cached"] == 1
    # The sweep's two bills hash the same as the stored ones: neither reaches the committer.
    assert committed == [] and first.counts["hash_skipped"] == 2
    # The next poll: every list is byte for byte the last one stored, so only the sweep page is
    # stored raw.
    at2 = at + timedelta(minutes=3)
    http = quiet(at2, page(bills("items-live")))
    second = run_live(conn, http, store, now=at2)
    assert_idempotent(conn, second)
    assert second is not None and second.counts["requests"] == 4
    assert second.counts["lists_unchanged"] == 3 and raw_count(conn, second.run_id) == 1
    assert item_reads(http) == [] and committed == []
    assert not [u for u in http.urls if u in (endpoints.sessions(), endpoints.members())]


def test_the_reference_lists_are_fetched_again_on_a_new_day(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    at = LIVE_AT + timedelta(days=1)
    http = quiet(at, page(bills("items-live")))
    http.routes.update(routes("sessions", "members"))
    result = run_live(conn, http, store, now=at)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["requests"] == 6
    assert "reference_cached" not in result.counts
    held = load_cursor(conn, SOURCE, ME).value["reference"]
    assert held["day"] == "2026-05-01"


def test_a_bill_naming_an_unknown_member_reads_members_again(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    at = LIVE_AT + timedelta(minutes=3)
    swept = bills("items-live")
    swept[1]["Sponsors"].append({**swept[1]["Sponsors"][0], "MemberCode": "NEWMEMB", "SeqNbr": 99})
    http = quiet(at, page(swept))
    http.routes.update(routes("members"))
    result = run_live(conn, http, store, now=at)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["members_refetched"] == 1 and result.counts["requests"] == 5
    assert result.counts["changed"] == 1  # LD 323's new cosponsor, found by the sweep


# --- a changed bill ------------------------------------------------------------------------------


def only_ld_127(conn: Any, store: LocalRawStore) -> ReplayHttp:
    """The live day with only LD 127 on the change lists: its new stamps and roll calls. The
    governor's list shows nothing new, and the sweep page shows both bills as the backfill
    stored them."""
    http = ReplayHttp(routes("sessions", "members"))
    m = manifest()
    stamps = [r for r in json.loads(body("stamps-live")) if r["LegislativeItemID"] == LD_127]
    rollcalls = [r for r in json.loads(body("rollcalls-live")) if r["LegislativeItemID"] == LD_127]
    http.routes[m["stamps-live"]["runner_url"]] = page(stamps)
    http.routes[m["rollcalls-live"]["runner_url"]] = page(rollcalls)
    http.routes[governor_url(LIVE_AT)] = Recorded(b"[]")
    http.routes[endpoints.items_by_id([LD_127])] = page(bills("items-live", LD_127))
    http.routes[sweep_url()] = page(bills("backfill-page"))
    return http


def test_a_changed_bill_is_read_and_writes_exactly_its_events(
    conn: Any, store: LocalRawStore, committed: list[str]
) -> None:
    backfill(conn, store)
    committed.clear()
    http = only_ld_127(conn, store)
    result = run_live(conn, http, store, now=LIVE_AT)
    assert_changes(
        conn,
        result,
        [
            ("LD 127", "action.added"),
            ("LD 127", "action.added"),
            ("LD 127", "action.added"),
            ("LD 127", "action.added"),
            ("LD 127", "stage.changed"),
            ("LD 127", "vote.recorded"),
            ("LD 127", "vote.recorded"),
            ("LD 127", "vote.recorded"),
            ("LD 127", "vote.recorded"),
        ],
    )
    # One read by id, for LD 127 alone; the sweep's LD 323 is unchanged and skipped by hash,
    # and its LD 127 was read already this run.
    assert item_reads(http) == [endpoints.items_by_id([LD_127])]
    assert committed == ["132/LD 127"]
    assert result is not None and result.counts["requests"] == 7
    assert result.counts["hash_skipped"] == 1


def test_the_same_payloads_twice_write_nothing_and_reach_no_committer(
    conn: Any, store: LocalRawStore, committed: list[str]
) -> None:
    backfill(conn, store)
    after_backfill = load_cursor(conn, SOURCE, ME).value
    run_live(conn, only_ld_127(conn, store), store, now=LIVE_AT)
    committed.clear()
    save_cursor(conn, SOURCE, ME, Cursor(after_backfill))
    again = run_live(conn, only_ld_127(conn, store), store, now=LIVE_AT + timedelta(minutes=2))
    assert_idempotent(conn, again)
    assert committed == []
    assert again is not None and again.counts["hash_skipped"] == 2
    assert again.counts["unchanged"] == 2 and again.counts["changed"] == 0


# --- the sweep -----------------------------------------------------------------------------------


def test_the_sweep_rotates_and_finds_a_change_the_lists_miss(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    monkeypatch.setattr(endpoints, "SWEEP", 1)
    sweep = load_cursor(conn, SOURCE, ME).value["sweep"]
    assert sweep == {"session": SESSION, "after": 0}  # the live day's page was short: wrapped
    at = LIVE_AT
    seen = []
    for after, answer in ((0, [LD_127]), (LD_127, [LD_323]), (LD_323, [])):
        at += timedelta(minutes=3)
        swept = bills("items-live", *answer) if answer else []
        if answer == [LD_323]:
            # A cosponsor added with no stamp: only the sweep can see it.
            swept[0]["Sponsors"].append({**swept[0]["Sponsors"][0], "MemberCode": "ARATAB"})
            swept[0]["Sponsors"][-1]["SeqNbr"] = 99
            swept[0]["Sponsors"][-1]["SponsorType"] = "C"
        result = run_live(conn, quiet(at, page(swept), after), store, now=at)
        assert result is not None and result.status == "succeeded", result and result.errors
        seen.append((result.counts["swept"], result.counts["changed"]))
        events = run_events(conn, result.run_id)
        assert all(bill == "LD 323" for bill, _ in events)
        assert bool(events) == (answer == [LD_323])
    assert seen == [(1, 0), (1, 1), (0, 0)]
    assert load_cursor(conn, SOURCE, ME).value["sweep"] == {"session": SESSION, "after": 0}


# --- retries -------------------------------------------------------------------------------------


def test_a_failed_bill_is_retried_alone_under_the_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    monkeypatch.setattr(live, "RETRY_PER_RUN", 1)
    value = load_cursor(conn, SOURCE, ME).value
    value["retry"] = {str(LD_127): {"attempts": 1}, str(LD_323): {"attempts": 2}}
    save_cursor(conn, SOURCE, ME, Cursor(value))
    # The first run reads one retry, the one with fewer tries, alone; it succeeds.
    at = LIVE_AT + timedelta(minutes=3)
    http = quiet(at, page(bills("items-live")))
    http.routes[endpoints.items_by_id([LD_127])] = page(bills("items-live", LD_127))
    first = run_live(conn, http, store, now=at)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert item_reads(http) == [endpoints.items_by_id([LD_127])]
    assert first.counts["retry_waiting"] == 1 and first.counts["requests"] == 5
    assert load_cursor(conn, SOURCE, ME).value["retry"] == {str(LD_323): {"attempts": 2}}
    # The next run reads LD 323, which fails again: its tries go up and it stays queued.
    at += timedelta(minutes=3)
    http = quiet(at, page(bills("items-live")))
    http.routes[endpoints.items_by_id([LD_323])] = Recorded(b"", status=500)
    second = run_live(conn, http, store, now=at)
    assert second is not None and second.status == "partial"
    assert item_reads(http) == [endpoints.items_by_id([LD_323])]
    assert load_cursor(conn, SOURCE, ME).value["retry"] == {str(LD_323): {"attempts": 3}}
    assert run_events(conn, second.run_id) == []


def test_a_bill_that_fails_in_a_sweep_page_is_queued_for_a_single_retry(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    at = LIVE_AT + timedelta(minutes=3)
    real = runner.commit_snapshot

    def failing(conn: Any, snap: Any, **kw: Any) -> Any:
        if snap.source_key == "132/LD 127":
            raise RuntimeError("commit failed")
        return real(conn, snap, **kw)

    monkeypatch.setattr(runner, "commit_snapshot", failing)
    swept = bills("items-live")
    swept[0]["OriginalTitle"] += " (amended)"  # LD 127 changed, so it reaches the committer
    result = run_live(conn, quiet(at, page(swept)), store, now=at)
    assert result is not None and result.status == "partial"
    retry = load_cursor(conn, SOURCE, ME).value["retry"]
    # LD 323 hashed the same as the stored bill and was never sent, so only LD 127 waits.
    assert retry == {str(LD_127): {"attempts": 1}}


def test_the_sweep_leaves_a_bill_the_backfill_could_not_write_to_its_retry(
    conn: Any, store: LocalRawStore, committed: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    live_day(conn, store)
    monkeypatch.setattr(live, "RETRY_PER_RUN", 0)  # every retry waits this run
    value = load_cursor(conn, SOURCE, ME).value
    value["retry"] = {str(LD_127): {"attempts": 1, "backfill": True}}
    save_cursor(conn, SOURCE, ME, Cursor(value))
    committed.clear()
    at = LIVE_AT + timedelta(minutes=3)
    swept = bills("items-live")
    swept[0]["OriginalTitle"] += " (amended)"  # LD 127 differs from the stored bill
    result = run_live(conn, quiet(at, page(swept)), store, now=at)
    assert_idempotent(conn, result)
    assert committed == []  # LD 127 waits for its silent retry; LD 323 is unchanged
    assert load_cursor(conn, SOURCE, ME).value["retry"] == value["retry"]
