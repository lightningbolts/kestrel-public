"""K-132 Utah fast adapter against a scratch database (decision 0167).

Every payload was recorded once from le.utah.gov (tests/fixtures/ut_legislature/README.md). The
tests replay sine die of the 2026 General Session, March 6, at the runner's own URLs:

* 16:45 Mountain: the first run, a silent backfill of the fixture bills numbered by then.
* 16:55: a live run. The House amended S.B. 296 at 16:50 and passed it at 16:52 (63-0-12).
* 22:30: a live run. H.B. 3 was numbered at 21:05 and passed both houses by 22:22.

The source keeps no history, so each run is served each bill's JSON as it stood at its time:
actions and documents dated later are taken out, and the bill's current owner is the owner of
its last action by then. A bill with no action yet is not in the listing. Each cut gets its own
ETag, as the server gives a changed file a new one. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ut_legislature.live import TOKEN_MARK, run_live
from kestrel_ingest.adapters.ut_legislature.parse import (
    MOUNTAIN,
    SOURCE,
    TZ,
    UT,
    bill_url,
    glen_billlist_url,
    listing_url,
    parse_bill,
)
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run, store_raw
from kestrel_ingest.snapshot import CastSnap

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ut_legislature"
SESSION = "2026GS"
BILLS = ["HB0001", "HB0003", "HB0005", "SB0037", "SB0296", "HJR001", "HR0001", "HCR001"]
T0 = datetime(2026, 3, 6, 16, 45)  # Mountain, as the source writes it
T1 = datetime(2026, 3, 6, 16, 55)
T2 = datetime(2026, 3, 6, 22, 30)
TOKEN = "test-token-not-a-real-key"


def utc(local: datetime) -> datetime:
    return local.replace(tzinfo=MOUNTAIN).astimezone(UTC)


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def _stamp(text: str) -> datetime:
    return datetime.fromisoformat(text.strip())


def bill_at(number: str, at: datetime) -> bytes | None:
    """The bill JSON as le.utah.gov showed it at `at`, or None before its first action."""
    data = json.loads(read(f"{number}.json"))
    actions = [a for a in data["actionHistoryList"] if _stamp(a["actionDate"]) <= at]
    if not actions:
        return None
    data["actionHistoryList"] = actions
    last = actions[-1]
    data.update(
        lastAction=last["description"],
        lastActionOwner=last["owner"],
        lastActionDate=f"{at.month}/{at.day}/{at.year}",
    )
    for version in data["billVersionList"]:
        version["billDocs"] = [d for d in version["billDocs"] if _stamp(d["fileDate"]) <= at]
    return json.dumps(data).encode()


_ITEM = re.compile(r"<LI><A HREF=\"[^\"]*/bills/static/(?P<num>[A-Z]+\d+)\.html\".*?</LI>", re.S)


def listing_at(at: datetime, bills: list[str]) -> bytes:
    """billlist.jsp with only the fixture bills that had an action by `at`."""
    items = {m["num"]: m[0] for m in _ITEM.finditer(read("listing.html").decode("latin-1"))}
    shown = [items[n] for n in bills if bill_at(n, at) is not None]
    page = '<div class="grouptitle">Bills</div><UL>' + "\n".join(shown) + "</UL>"
    return page.encode("latin-1")


def routes(at: datetime, bills: list[str] = BILLS, salt: str = "") -> dict[str, Recorded]:
    out = {listing_url(SESSION): Recorded(listing_at(at, bills), "text/html")}
    for n in bills:
        body = bill_at(n, at)
        if body is not None:
            etag = '"' + hashlib.sha256(body + salt.encode()).hexdigest()[:16] + '"'
            out[bill_url(SESSION, n)] = Recorded(body, etag=etag)
    # The committee minutes the bills' committee roll calls link (K-357, decision 0428).
    for f in sorted((FIXTURES / "minutes").glob("minutes-*.htm.gz")):
        page = f.name.removesuffix(".gz").removeprefix("minutes-")
        out[f"https://le.utah.gov/interim/2026/html/{page}"] = Recorded(
            gzip.decompress(f.read_bytes()), "text/html"
        )
    return out


def run(conn: Any, store: Any, at: datetime, http: ReplayHttp, **kw: Any):  # type: ignore[no-untyped-def]
    return run_live(conn, http, store, now=utc(at), **kw)


def backfill(conn: Any, store: Any) -> None:
    assert_silent_backfill(conn, run(conn, store, T0, ReplayHttp(routes(T0))))


# --- the four required tests ----------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: Any) -> None:
    result = run(conn, store, T0, ReplayHttp(routes(T0)))
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 7  # H.B. 3 is not numbered yet
    assert count(conn, "select count(*) from core.bill_events") == 0  # so no delivery either
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", UT) == 7
    # Rule 3: every payload was stored raw: the listing, seven bills, and the seven committee
    # minutes pages their committee roll calls link (K-357, decision 0428).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 15
    state = load_cursor(conn, SOURCE, UT).value
    assert state["session"] == SESSION and "backfill" not in state


def test_an_unchanged_bill_costs_a_304_and_writes_nothing(conn: Any, store: Any) -> None:
    backfill(conn, store)
    raw_before = count(conn, "select count(*) from ingest.raw_objects")
    http = ReplayHttp(routes(T0))
    result = run(conn, store, T0 + timedelta(minutes=5), http)
    assert_idempotent(conn, result)
    # Every bill the run read cost a 304. Since K-278 a run reads only the bills that are due
    # (S.B. 296 on its calendar) and a few the sweep picks, not all seven (decision 0356).
    read = [u for u in http.urls if u.endswith(".json")]
    assert result is not None and result.counts["not_modified"] == len(read) >= 2
    assert bill_url(SESSION, "SB0296") in read
    assert listing_url(SESSION) not in http.urls  # the listing is read at most once an hour
    assert count(conn, "select count(*) from ingest.raw_objects") == raw_before


def test_idempotency_the_same_payload_twice_writes_no_events(conn: Any, store: Any) -> None:
    backfill(conn, store)
    # New ETags on the same bodies: each bill is fetched, stored and committed again.
    http = ReplayHttp(routes(T0, salt="again"))
    result = run(conn, store, T0 + timedelta(minutes=5), http)
    assert_idempotent(conn, result)
    # Each bill the run read (the due ones and the sweep's, decision 0356) was committed again.
    read = [u for u in http.urls if u.endswith(".json")]
    assert result is not None and result.counts["unchanged"] == len(read) >= 2
    assert result.counts["changed"] == 0


def test_change_detection_writes_exactly_the_new_events(conn: Any, store: Any) -> None:
    backfill(conn, store)
    result = run(conn, store, T1, ReplayHttp(routes(T1)))
    assert_changes(
        conn,
        result,
        [
            ("SB 296", "action.added"),  # House/ 3rd reading
            ("SB 296", "action.added"),  # House/ floor amendment
            ("SB 296", "action.added"),  # House/ passed 3rd reading
            ("SB 296", "action.added"),  # House/ to Senate
            ("SB 296", "stage.changed"),  # in the second chamber -> passed both
            ("SB 296", "vote.recorded"),  # 63-0-12
        ],
    )
    cur = conn.cursor()
    cur.execute(
        "select v.reported_counts, v.voted_at from core.votes v"
        " join core.bills b on b.id = v.bill_id where b.identifier = 'SB 296'"
        " and v.chamber_id = 'ut-lower' and v.removed_at is null"
        " and v.committee_id is null"
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == 1 and rows[0][0] == {"aye": 63, "nay": 0, "absent": 12}

    # Later that night H.B. 3 is numbered and passes both houses: the hourly listing names it.
    result = run(conn, store, T2, ReplayHttp(routes(T2)))
    events = run_events(conn, result.run_id) if result else []
    assert ("HB 3", "bill.introduced") in events
    assert events.count(("HB 3", "vote.recorded")) == 2  # 71-1-3 and 28-0-1
    assert ("HB 3", "stage.changed") in events
    assert ("SB 296", "vote.recorded") in events  # the Senate concurred, 27-0-2


def test_the_change_run_replayed_writes_nothing(conn: Any, store: Any) -> None:
    backfill(conn, store)
    run(conn, store, T1, ReplayHttp(routes(T1)))
    assert_idempotent(
        conn, run(conn, store, T1 + timedelta(minutes=5), ReplayHttp(routes(T1, salt="x")))
    )


# --- the watch set, the session clock, the key ---------------------------------------------


def test_the_watch_set_puts_calendar_bills_first_and_stays_in_budget(conn: Any, store: Any) -> None:
    backfill(conn, store)
    http = ReplayHttp(routes(T1))
    result = run(conn, store, T1, http, watched=lambda identifier: ["HB0001", "XX"])
    assert result is not None
    bills = [u.rsplit("/", 1)[1].removesuffix(".json") for u in http.urls if u.endswith(".json")]
    # S.B. 296 sits on the House 3rd Reading Calendar, so it is read first; then the watched bill.
    assert bills[0] == "SB0296" and bills[1] == "HB0001"
    assert result.counts["watch_floor"] >= 1 and result.counts["watch_watched"] == 1
    assert len(http.urls) <= 25


def test_a_failing_watched_reader_does_not_stop_the_run(conn: Any, store: Any) -> None:
    backfill(conn, store)

    def broken(identifier: str) -> list[str]:
        raise RuntimeError("no ingest database")

    result = run(conn, store, T1, ReplayHttp(routes(T1)), watched=broken)
    assert result is not None and result.status == "partial"
    assert ("SB 296", "vote.recorded") in run_events(conn, result.run_id)


def test_out_of_session_it_runs_at_its_idle_pace(conn: Any, store: Any) -> None:
    autumn = datetime(2026, 11, 20, 9, 0)
    http = ReplayHttp(routes(autumn))
    assert run(conn, store, autumn, http) is not None  # the backfill
    assert run(conn, store, autumn + timedelta(minutes=2), http) is None  # within the idle pace
    later = run(conn, store, autumn + timedelta(hours=24), http)
    assert later is not None and later.status == "succeeded"


def test_the_glen_token_is_never_stored(conn: Any, store: Any) -> None:
    backfill(conn, store)
    glen = glen_billlist_url(SESSION, TOKEN)

    def glen_routes(at: datetime, stamps: dict[str, str]) -> dict[str, Recorded]:
        # Hand-written glen bodies (no payload is recorded yet, decision 0167).
        rows = [{"number": n, "updatetime": s} for n, s in stamps.items()]
        return {**routes(at), glen: Recorded(json.dumps(rows).encode())}

    first = {n: "2026-03-06 16:00:00" for n in BILLS}
    http = ReplayHttp(glen_routes(T1, first))
    result = run(conn, store, T1, http, token=TOKEN)
    assert result is not None and result.status == "succeeded"
    assert glen in http.urls
    second = {**first, "SB0296": "2026-03-06 18:00:00"}
    http = ReplayHttp(glen_routes(T1 + timedelta(minutes=30), second))
    run(conn, store, T1 + timedelta(minutes=30), http, token=TOKEN)
    assert glen not in http.urls  # at most once an hour, as Utah asks
    http = ReplayHttp(glen_routes(T1 + timedelta(hours=1), second))
    result = run(conn, store, T1 + timedelta(hours=1), http, token=TOKEN)
    assert glen in http.urls
    assert result is not None and result.counts["changed"] == 1  # S.B. 296's time moved
    assert any(u.endswith("/SB0296.json") for u in http.urls)
    assert result.counts["rotation"] == 0  # with the key, glen is the change list

    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where url like %s", ("%glen%",))
    urls = [r[0] for r in cur.fetchall()]
    cur.execute("select cursor::text from ingest.cursors where adapter = %s", (SOURCE,))
    cursor_text = cur.fetchone()[0]
    cur.execute("select coalesce(string_agg(errors::text, ''), '') from ingest.runs")
    errors_text = cur.fetchone()[0]
    conn.commit()
    assert urls and all(TOKEN not in u and TOKEN_MARK in u for u in urls)
    assert TOKEN not in cursor_text and TOKEN not in errors_text


def test_a_glen_failure_is_logged_without_the_token(conn: Any, store: Any) -> None:
    backfill(conn, store)
    http = ReplayHttp({**routes(T1), glen_billlist_url(SESSION, TOKEN): Recorded(b"", status=503)})
    result = run(conn, store, T1, http, token=TOKEN)
    assert result is not None and result.status == "partial"
    assert all(TOKEN not in e["error"] for e in result.errors)
    assert any(TOKEN_MARK in e["error"] for e in result.errors)


# --- precedence ---------------------------------------------------------------------------------


def test_a_roll_call_another_source_holds_with_names_is_kept(conn: Any, store: Any) -> None:
    """The Utah JSON has counts and no names. When Open States already holds the same roll call
    (chamber, date, ayes, nays) with member positions, the Utah adapter leaves it in place
    instead of replacing it with a copy that has no names (decision 0167)."""
    full = parse_bill(read("SB0296.json"), today=T2.date())
    house = next(
        v for v in full.votes if v.chamber_id == "ut-lower" and v.committee_source_key is None
    )
    names = [("aye", 63), ("absent", 12)]
    casts = tuple(
        CastSnap(name_raw=f"Member {pos} {i}", position=pos)  # type: ignore[arg-type]
        for pos, n in names
        for i in range(n)
    )
    os_vote = house.model_copy(update={"source_key": "ocd-vote/sb296-house", "casts": casts})
    os_snap = full.model_copy(
        update={
            "source": "openstates",
            "source_key": "ocd-bill/sb296",
            "votes": (os_vote,),
            "committees": (),
            "hearings": (),
            # Open States keys a version by note and date (openstates/source.py).
            "versions": tuple(
                v.model_copy(update={"source_version_key": f"{v.version_label}|{v.version_date}"})
                for v in full.versions
            ),
            "actions": tuple(
                a.model_copy(update={"committee_source_key": None}) for a in full.actions
            ),
        }
    )
    from kestrel_ingest.adapters.ut_legislature.live import ensure_ut

    ensure_ut(conn, SESSION)
    run_id = start_run(conn, "openstates", UT, "backfill")
    part = RawPart("legislation", "os://sb296", datetime.now(UTC), 200, "application/json", b"{}")
    ids = store_raw(conn, store, run_id, RawObject(RawRef("openstates", "sb296", {}), (part,)))
    commit_snapshot(
        conn,
        os_snap,
        run_id=run_id,
        run_kind="backfill",
        raw_object_id=ids["legislation"],
        timezone=TZ,
    )
    finish_run(conn, run_id, "succeeded", {}, [])

    assert_silent_backfill(conn, run(conn, store, T2, ReplayHttp(routes(T2))))
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, (select count(*) from core.vote_casts c where c.vote_id = v.id)"
        " from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.identifier = 'SB 296' and v.chamber_id = 'ut-lower' and v.voted_on = '2026-03-06'"
        " and v.removed_at is null"
    )
    rows = cur.fetchall()
    conn.commit()
    assert [tuple(r) for r in rows] == [("ocd-vote/sb296-house", 75)]
    # The bill's other roll calls come from the Utah adapter.
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.identifier = 'SB 296' and v.removed_at is null"
            " and v.source_key like '2026GS/%%'",
        )
        == 5
    )
