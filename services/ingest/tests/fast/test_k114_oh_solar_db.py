"""K-114 Ohio fast adapter against a scratch database (decisions 0149, 0151 and 0231).

The payloads were recorded once from the SOLAR API (tests/fixtures/oh_solar; see
`fast/oh_solar_kit.py`) for the legislative day of 2026-11-18. The earlier states are made from
them in the tests. No test calls the API (rule 14).

Checked here: a first run is a silent backfill; the same payloads twice write nothing; an action
on a bill on that day's calendar or agenda (and the version it brings) is stored by the next
2-minute run without a list read; a new bill is stored by the first run after the 5-minute list
read; other bills are read by a rotation that resumes where it stopped; a bill that failed in the
backfill is written quietly later; and every roll call's casts add up to its counts.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.oh_solar import endpoints
from kestrel_ingest.adapters.oh_solar.live import LIST_EVERY, run_live
from kestrel_ingest.adapters.oh_solar.parse import OH, SOURCE
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import (
    Recorded,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)
from fast.oh_solar_kit import (
    BILLS,
    GA,
    SolarReplay,
    cut_actions,
    drop_versions,
    listing,
    routes,
)

# 2026-11-18, 9 PM Eastern. The House passed H.B. 405 from its calendar for the 2 PM session; the
# action is stamped 8:53 PM. The House Agriculture Committee heard S.B. 120 that morning.
NOW = datetime(2026, 11, 19, 2, 0, tzinfo=UTC)
NOV17 = datetime(2026, 11, 18, 0, 0, tzinfo=UTC)  # 7 PM Eastern on November 17
LIST_URL = endpoints.legislation(GA)


class Clock:
    """A run's monotonic clock: each read moves it on by `step` seconds."""

    def __init__(self, step: float = 0.0) -> None:
        self.t, self.step = 0.0, step

    def __call__(self) -> float:
        self.t += self.step
        return self.t


def run(conn: Any, http: SolarReplay, store: Any, now: datetime, step: float = 0.0) -> Any:
    return run_live(conn, http, store, now=now, clock=Clock(step))


def before_the_day() -> dict[str, Recorded]:
    """The bills as they stood on the evening of November 17: H.B. 405 not yet passed, S.B. 120
    not yet reported (and without the version its report brought)."""
    return routes(
        bills={
            "hb405": {"actions": cut_actions("hb405", NOV17)},
            "sb120": {
                "actions": cut_actions("sb120", NOV17),
                "versions": drop_versions("sb120", "03_RH"),
            },
        }
    )


def the_day(more: dict[str, dict[str, bytes]] | None = None) -> dict[str, Recorded]:
    """The recorded payloads, with H.B. 405's actions as they stood at 9 PM on November 18 (its
    Senate introduction came on November 24)."""
    return routes(bills={"hb405": {"actions": cut_actions("hb405", NOW)}, **(more or {})})


def cursor(conn: Any) -> dict[str, Any]:
    return load_cursor(conn, SOURCE, OH).value


def test_a_first_run_is_a_silent_backfill(conn: Any, store: Any) -> None:
    http = SolarReplay(routes())
    result = run(conn, http, store, NOW)
    assert_silent_backfill(conn, result)
    assert result.counts["changed"] == len(BILLS)
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", OH) == 10
    # The bills are stored under the Open States session '136', dated from the SOLAR list.
    assert (
        count(
            conn,
            "select count(*) from core.sessions where jurisdiction_id = %s and identifier = '136'"
            " and start_date = '2025-01-06' and end_date = '2026-12-31'",
            OH,
        )
        == 1
    )
    state = cursor(conn)
    assert "backfill" not in state
    assert sorted(state["shas"]) == sorted(BILLS) and sorted(state["revnos"]) == sorted(BILLS)
    # Every payload was stored raw (rule 3): the list, both daily lists, and four per bill (the
    # three API calls and the documents page, K-478).
    assert count(
        conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id
    ) == 3 + 4 * len(BILLS)


def test_the_same_payloads_twice_write_nothing(conn: Any, store: Any) -> None:
    run(conn, SolarReplay(the_day()), store, NOW - LIST_EVERY)
    http = SolarReplay(the_day())
    again = run(conn, http, store, NOW)
    assert_idempotent(conn, again)
    assert again.counts["changed"] == 0
    assert LIST_URL in http.urls  # the list was due, and nothing in it moved
    # No bill was fetched in full: only the actions of the day's bills and the rotation.
    assert not [u for u in http.urls if u.endswith(("/meetings/",)) and "/legislation/" in u]
    assert again.counts["bills_on_day"] == 3  # H.B. 405 (calendar), H.B. 992 and S.B. 120 (agenda)


def test_a_calendared_or_agenda_bill_is_stored_by_the_next_run(conn: Any, store: Any) -> None:
    # Backfilled 2 minutes before, so this run does not read the list: the change comes from the
    # day's calendar (H.B. 405) and committee agenda (S.B. 120) alone.
    run(conn, SolarReplay(before_the_day()), store, NOW - timedelta(minutes=2))
    http = SolarReplay(the_day())
    result = run(conn, http, store, NOW)
    assert LIST_URL not in http.urls
    assert_changes(
        conn,
        result,
        [
            ("HB 405", "action.added"),  # Passed
            ("HB 405", "stage.changed"),
            ("HB 405", "vote.recorded"),  # 11/18 House roll call
            ("SB 120", "action.added"),  # Reported - Re-referred to Rules and Reference
            # The As Reported by the House Agriculture Committee version lists five more
            # cosponsors.
            ("SB 120", "sponsor.changed"),
            ("SB 120", "sponsor.changed"),
            ("SB 120", "sponsor.changed"),
            ("SB 120", "sponsor.changed"),
            ("SB 120", "sponsor.changed"),
            ("SB 120", "version.added"),
            ("SB 120", "vote.recorded"),  # the committee's 13 - 0
        ],
    )
    assert result.counts["changed"] == 2
    # Each changed bill was fetched in full once; its actions were read once.
    assert http.urls.count(endpoints.actions(GA, "hb405")) == 1
    assert endpoints.versions(GA, "hb405") in http.urls
    assert endpoints.versions(GA, "hb992") not in http.urls  # on the agenda, unchanged


def test_a_new_bill_comes_from_the_five_minute_list_read(conn: Any, store: Any) -> None:
    without = tuple(b for b in BILLS if b != "hb1043")
    run(conn, SolarReplay(routes(list_body=listing(without))), store, NOW - LIST_EVERY)
    # Under five minutes after the last list read: not read, so the new bill waits.
    early = SolarReplay(the_day())
    quiet = run(conn, early, store, NOW - timedelta(minutes=2))
    assert LIST_URL not in early.urls
    assert ("HB 1043", "bill.introduced") not in run_events(conn, quiet.run_id)
    http = SolarReplay(the_day())
    result = run(conn, http, store, NOW)
    assert LIST_URL in http.urls
    assert [e for e in run_events(conn, result.run_id) if e[0] == "HB 1043"] == [
        ("HB 1043", "action.added"),
        ("HB 1043", "action.added"),
        ("HB 1043", "bill.introduced"),
        ("HB 1043", "hearing.scheduled"),
        ("HB 1043", "hearing.scheduled"),
        ("HB 1043", "sponsor.changed"),
        ("HB 1043", "sponsor.changed"),
        ("HB 1043", "sponsor.changed"),
        ("HB 1043", "stage.changed"),
        ("HB 1043", "version.added"),
    ]


def test_a_changed_revno_fetches_the_bill(conn: Any, store: Any) -> None:
    before = the_day({"hcr21": {"versions": drop_versions("hcr21", "05_EN")}})
    run(conn, SolarReplay(before), store, NOW - LIST_EVERY)
    moved = listing(revnos={"hcr21": 99_999_999})
    http = SolarReplay({**the_day(), LIST_URL: Recorded(moved)})
    result = run(conn, http, store, NOW, step=200.0)  # no rotation: only the list's bill
    assert result.counts["rotated"] == 0
    assert run_events(conn, result.run_id) == [("HCR 21", "version.added")]
    assert cursor(conn)["revnos"]["hcr21"] == 99_999_999


def test_the_rotation_reads_other_bills_and_resumes(conn: Any, store: Any) -> None:
    # H.C.R. 21 is on no calendar or agenda of the day; its last action (adopted by the Senate on
    # November 12, 2025) is missing at first.
    adopted = datetime(2025, 11, 12, 0, 0, tzinfo=UTC)
    before = the_day({"hcr21": {"actions": cut_actions("hcr21", adopted)}})
    run(conn, SolarReplay(before), store, NOW - timedelta(minutes=2))
    # A clock that allows two sweep reads a run (decision 0361). Active bills come first (H.B.
    # 1043, introduced November 16), then the idle ones in number order: HB 10, HB 96, HCR 21,
    # HJR 2, SB 2 (H.R. 1, adopted, is left out).
    first = run(conn, SolarReplay(the_day()), store, NOW, step=40.0)
    assert first.counts["rotated"] == 2 and run_events(conn, first.run_id) == []
    assert {"hb1043", "hb10"} <= set(cursor(conn)["read_at"])
    assert "hb96" not in cursor(conn)["read_at"]
    second = run(conn, SolarReplay(the_day()), store, NOW + timedelta(minutes=2), step=40.0)
    assert second.counts["rotated"] == 2
    events = run_events(conn, second.run_id)
    assert ("HCR 21", "action.added") in events and {e[0] for e in events} == {"HCR 21"}
    assert {"hb96", "hcr21"} <= set(cursor(conn)["read_at"])
    assert "hjr2" not in cursor(conn)["read_at"]
    # H.R. 1 was adopted: the rotation skips it (a change still moves its list revno).
    assert "hr1" in cursor(conn)["finished"]


def test_a_bill_that_failed_in_the_backfill_is_written_quietly(conn: Any, store: Any) -> None:
    broken = routes()
    broken[endpoints.versions(GA, "hb96")] = Recorded(b"", status=503)
    first = run(conn, SolarReplay(broken), store, NOW - timedelta(minutes=2))
    assert first.status == "partial"
    assert cursor(conn)["retry"] == {"hb96": {"attempts": 1, "backfill": True}}
    result = run(conn, SolarReplay(routes()), store, NOW)
    assert result.status == "succeeded"
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bills where identifier = 'HB 96'") == 1
    assert cursor(conn)["retry"] == {}


def test_every_roll_call_adds_up(conn: Any, store: Any) -> None:
    run(conn, SolarReplay(routes()), store, NOW)
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, (v.reported_counts->>'aye')::int, (v.reported_counts->>'nay')::int,"
        " count(*) filter (where c.position = 'aye'), count(*) filter (where c.position = 'nay'),"
        " v.counts_match from core.votes v join core.vote_casts c on c.vote_id = v.id"
        " group by v.id"
    )
    votes = cur.fetchall()
    conn.commit()
    assert len(votes) == 26
    for key, ayes, nays, aye_casts, nay_casts, match in votes:
        assert (ayes, nays) == (aye_casts, nay_casts), key
        assert match is True, key


def test_a_failed_actions_read_is_fetched_in_full_next_run(conn: Any, store: Any) -> None:
    run(conn, SolarReplay(before_the_day()), store, NOW - timedelta(minutes=2))
    broken = the_day()
    broken[endpoints.actions(GA, "hb405")] = Recorded(b"", status=502)
    first = run(conn, SolarReplay(broken), store, NOW)
    assert first.status == "partial"
    assert ("HB 405", "action.added") not in run_events(conn, first.run_id)
    assert cursor(conn)["retry"]["hb405"]["attempts"] == 1
    http = SolarReplay(the_day())
    second = run(conn, http, store, NOW + timedelta(minutes=2))
    assert ("HB 405", "action.added") in run_events(conn, second.run_id)
    assert http.urls.count(endpoints.actions(GA, "hb405")) == 1
    assert "hb405" not in cursor(conn)["retry"]
