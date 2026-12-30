"""K-143 the Delaware fast adapter against a scratch database (decision 0186).

The site was recorded once (tests/fixtures/de_legis/README.md); `de_fixtures.site(day)` plays it
as it stood at the end of a day in January 2026. No test calls the live source (rule 14).

Checked here: a first run is a silent backfill of the General Assembly's list, with every payload
stored raw; the same site read again writes nothing; the Daily Records of January 13 and 14
write exactly the expected events; out of session the runner reads once a day; and a bill that
fails is read again on the next run.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.de_legis import parse
from kestrel_ingest.adapters.de_legis.live import run
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.de_fixtures import site
from fast.kit import (
    Recorded,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

DE = parse.DE


def evening(day: date) -> datetime:
    """8 PM Eastern (EST, UTC-5) on `day`."""
    return datetime(day.year, day.month, day.day, 20, tzinfo=UTC) + timedelta(hours=5)


JAN12, JAN13, JAN14 = date(2026, 1, 12), date(2026, 1, 13), date(2026, 1, 14)


def backfill(conn: Any, store: LocalRawStore) -> RunResult:
    result = run(conn, site(JAN12), store, now=evening(JAN12))
    assert_silent_backfill(conn, result)
    assert result is not None
    return result


def bills(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select bill_type || ' ' || base_number from core.bills where jurisdiction_id = %s"
        " order by 1",
        (DE,),
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def test_the_first_run_is_a_silent_backfill_of_the_assembly(
    conn: Any, store: LocalRawStore
) -> None:
    result = backfill(conn, store)
    assert len(bills(conn)) == 18
    assert "SB 27" in bills(conn) and "HB 151" in bills(conn)
    # Raw first (rule 3): every family and every change list payload has its row.
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", parse.SOURCE)
    assert raws >= 18 + 1 + 8 + 1 + 1 + 1  # families, RSS page, feeds, All Legislation, day, list
    cursor = load_cursor(conn, parse.SOURCE, DE).value
    assert cursor["backfill"] is None and cursor["ga"] == 153 and cursor["day"] == "2026-01-12"
    assert result.counts["changed"] == 18
    # The session row the runner made covers the day: the next start polls.
    cur = conn.cursor()
    cur.execute(
        "select start_date, end_date, kind from core.sessions"
        " where jurisdiction_id = %s and identifier = '153'",
        (DE,),
    )
    assert tuple(cur.fetchone()) == (date(2025, 1, 14), date(2026, 6, 30), "biennium")
    conn.commit()


def test_the_same_site_read_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    again = run(conn, site(JAN12), store, now=evening(JAN12) + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["changed"] == 0
    # Every bill read again, as if each row had moved: still no event.
    state = load_cursor(conn, parse.SOURCE, DE).value
    state["retry"] = dict(state["ids"])
    save_cursor(conn, parse.SOURCE, DE, Cursor(state))
    forced = run(conn, site(JAN12), store, now=evening(JAN12) + timedelta(minutes=10))
    assert_idempotent(conn, forced)
    assert forced is not None and forced.counts["changed"] == 0
    assert forced.counts["unchanged"] == 18


# What each day's run records, by bill: "action*4" is four action.added events, and so on. A new
# bill (introduced that day) records itself, its stage, its texts and each sponsor.
NAMES = {
    "action": "action.added",
    "bill": "bill.introduced",
    "sponsor": "sponsor.changed",
    "stage": "stage.changed",
    "version": "version.added",
    "vote": "vote.recorded",
}


def expand(events: dict[str, str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for bill, kinds in events.items():
        for kind in kinds.split():
            name, _, n = kind.partition("*")
            out += [(bill, NAMES[name])] * int(n or 1)
    return out


JAN13_EVENTS = {
    # Introduced, and assigned to a committee.
    "HB 259": "action bill sponsor*6 stage version*2",
    "HB 261": "action bill sponsor*3 stage version*2",
    "HB 263": "action bill sponsor*3 stage version",
    "HB 264": "action bill sponsor*8 stage version",
    "HB 266": "action bill sponsor*14 stage version*2",
    "HB 267": "action bill sponsor*6 stage version*2",
    "HR 21": "action bill sponsor stage version",
    "HR 22": "action bill sponsor*2 stage version",
    "SB 222": "action bill sponsor*6 stage version",
    "SB 223": "action bill sponsor*10 stage version",
    "SB 224": "action bill sponsor*3 stage version",
    # Introduced and adopted the same day: SCR 124 by the House on a voice vote.
    "SCR 114": "action*2 bill sponsor*4 stage version vote",
    "SCR 124": "action*3 bill sponsor*31 stage*2 version vote*2",
    "SCR 125": "action*3 bill sponsor*43 stage*2 version vote*2",
    # Reported out of committee.
    "HB 191": "action stage",
    "SB 27": "action",
    # Passed a chamber.
    "SB 26": "action stage vote",
    "SB 188": "action stage vote",
    "SB 106": "action*4 stage vote",
    # An amendment introduced.
    "SB 211": "action",
}

JAN14_EVENTS = {
    # Reported out of committee.
    "HB 141": "action stage",
    "HB 151": "action stage",
    "HB 183": "action stage",
    "HB 201": "action stage",
    "HB 224": "action stage",
    "HB 231": "action stage",
    "HB 260": "action stage",
    "SB 179": "action",
    "SB 208": "action stage",
    "SB 210": "action stage",
    "SB 213": "action stage",
    "SB 224": "action stage",
    # Assigned to a committee in the other chamber.
    "SB 26": "action stage",
    "SB 188": "action stage",
    # Passed the Senate: SB 27 with its two amendments, a roll call of 21.
    "SB 191": "action stage vote",
    "SB 27": "action*5 stage vote",
}


def test_two_days_of_the_daily_record_write_exactly_their_events(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    tue = run(conn, site(JAN13), store, now=evening(JAN13))
    assert_changes(conn, tue, expand(JAN13_EVENTS))
    wed = run(conn, site(JAN14), store, now=evening(JAN14))
    assert_changes(conn, wed, expand(JAN14_EVENTS))
    # January 13's rows, read again on the 14th (the last day read), name no bill a second time.
    assert wed is not None and wed.counts["changed_rows"] < wed.counts["change_rows"]
    # The same day polled again: no row moved, nothing written.
    again = run(conn, site(JAN14), store, now=evening(JAN14) + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["changed_rows"] == 0 and again.counts["fetched"] == 0


def test_a_vote_records_aye_and_nay_and_sums_to_its_counts(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run(conn, site(JAN13), store, now=evening(JAN13))
    run(conn, site(JAN14), store, now=evening(JAN14))
    cur = conn.cursor()
    cur.execute(
        "select c.position, count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " join core.bills b on b.id = v.bill_id where b.jurisdiction_id = %s"
        " and b.bill_type = 'SB' and b.base_number = 27 and v.voted_on = '2026-01-14'"
        " group by 1 order by 1",
        (DE,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [("aye", 21)]
    conn.commit()


def test_out_of_session_the_runner_reads_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    july = date(2026, 7, 2)  # the 153rd General Assembly ended on June 30
    replay = site(JAN12)
    replay.routes[parse.daily_url(july)] = replay.routes[parse.daily_url(JAN12)]
    first = run(conn, replay, store, now=evening(july))
    assert first is not None and first.status == "succeeded", first and first.errors
    assert run(conn, replay, store, now=evening(july) + timedelta(minutes=2)) is None
    assert run(conn, replay, store, now=evening(july) + timedelta(minutes=4)) is None
    replay.routes[parse.daily_url(date(2026, 7, 3))] = replay.routes[parse.daily_url(JAN12)]
    assert run(conn, replay, store, now=evening(july) + timedelta(days=1)) is not None


def test_a_bill_that_fails_is_read_again_next_time(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    broken = site(JAN13)
    broken.routes[parse.bill_url(141739)] = Recorded(b"", "text/html", status=500)  # SB 26
    first = run(conn, broken, store, now=evening(JAN13))
    assert first is not None and first.status == "partial"
    assert [e["ref"] for e in first.errors] == ["153/SB 26"]
    assert ("SB 26", "vote.recorded") not in run_events(conn, first.run_id)
    assert load_cursor(conn, parse.SOURCE, DE).value["retry"] == {"153/SB 26": 141739}
    second = run(conn, site(JAN13), store, now=evening(JAN13) + timedelta(minutes=5))
    assert_changes(conn, second, expand({"SB 26": JAN13_EVENTS["SB 26"]}))
    assert load_cursor(conn, parse.SOURCE, DE).value["retry"] == {}
