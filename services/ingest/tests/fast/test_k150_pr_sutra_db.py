"""K-150 SUTRA runner against a scratch database (decisions 0149, 0151).

Every page comes from the fixtures recorded once on 2026-11-27 (tests/fixtures/pr_sutra); no test
calls SUTRA (rule 14). The runs play November 17, 2026, the day the fixtures' list covers:

* today's list is the recorded 2026-11-17 list. Most tests serve its first page and then its last
  (pages 1 and 4, 65 measures) so a run stays short; the page-1 link to page 2 is routed to
  page 4.
* the lookback list (November 10 to 16) is served as the recorded empty list of 2026-11-26.
* the probe after the last measure, 163068, is the recorded "Medida no encontrada" page.
* "before" pages are the recorded pages with their last events taken out.
"""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.pr_sutra import endpoints
from kestrel_ingest.adapters.pr_sutra.live import LOOKBACK_DAYS, run_live
from kestrel_ingest.adapters.pr_sutra.parse import (
    PR,
    SOURCE,
    TZ,
    measure_snapshot,
    parse_measure,
)
from kestrel_ingest.adapters.pr_sutra.reference import ensure_pr
from kestrel_ingest.fast.live import FetchFailed
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run, store_raw

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pr_sutra"
TODAY = date(2026, 11, 17)
NOW = datetime(2026, 11, 17, 16, 0, tzinfo=UTC)  # noon in San Juan
EVENT = b'<li class="relative flex justify-between gap-x-6 py-5">'
NOT_FOUND = 163068


def recorded(rel: str) -> bytes:
    return gzip.decompress((FIXTURES / rel).read_bytes())


def html(body: bytes, status: int = 200) -> Recorded:
    return Recorded(body, "text/html", status=status)


def without_last_events(sutra_id: int, n: int) -> bytes:
    """The recorded page with its last `n` events taken out, as SUTRA showed it before them."""
    body = recorded(f"measures/{sutra_id}.html.gz")
    starts = [i for i in range(len(body)) if body.startswith(EVENT, i)]
    cut = starts[-n]
    end = body.index(b"</ul>", starts[-1])
    return body[:cut] + body[end:]


def lookback_url(today: date = TODAY) -> str:
    return endpoints.event_list(today - timedelta(days=LOOKBACK_DAYS), today - timedelta(days=1))


def sutra(today_pages: dict[int, str], measures: dict[int, bytes] | None = None) -> ReplayHttp:
    """Today's list from these recorded pages (by page number), every recorded measure page, and
    the empty lookback list. `measures` replaces measure pages."""
    routes: dict[str, Recorded] = {}
    for n, page in today_pages.items():
        routes[endpoints.event_list(TODAY, TODAY, n)] = html(recorded(f"lists/{page}.html.gz"))
    routes[lookback_url()] = html(recorded("lists/2026-11-26_2026-11-26-p1.html.gz"))
    for path in (FIXTURES / "measures").glob("*.html.gz"):
        sutra_id = int(path.name.split(".")[0])
        routes[endpoints.measure(sutra_id)] = html(gzip.decompress(path.read_bytes()))
    for sutra_id, body in (measures or {}).items():
        routes[endpoints.measure(sutra_id)] = html(body)
    return ReplayHttp(routes)


SHORT_DAY = {1: "2026-11-17_2026-11-17-p1", 2: "2026-11-17_2026-11-17-p4"}  # 65 measures


def measure_urls(http: ReplayHttp) -> list[str]:
    return [u for u in http.urls if "/medidas/" in u]


def pr_bills(conn: Any) -> int:
    return count(conn, "select count(*) from core.bills where jurisdiction_id = %s", PR)


def events_on(conn: Any, run_id: int) -> list[tuple[str, str, date | None]]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, e.type, e.occurred_on from core.bill_events e"
        " join core.bills b on b.id = e.bill_id where e.run_id = %s order by 1, 2, 3",
        (run_id,),
    )
    rows = [(str(r[0]), str(r[1]), r[2]) for r in cur.fetchall()]
    conn.commit()
    return rows


def open_states_holds(conn: Any, store: Any, sutra_id: int) -> None:
    """Load the measure as the Open States backfill would: the same actions, each on the
    measure's own chamber (as Open States assigns most of them), from another source."""
    snap = measure_snapshot(parse_measure(recorded(f"measures/{sutra_id}.html.gz"), sutra_id))
    copy = snap.model_copy(
        update={
            "source": "openstates",
            "source_key": f"ocd-bill/k150-{sutra_id}",
            "actions": tuple(
                a.model_copy(update={"chamber_id": snap.origin_chamber_id}) for a in snap.actions
            ),
            "votes": (),
            "versions": (),
            "hearings": (),
        }
    )
    ensure_pr(conn)
    run_id = start_run(conn, "openstates", PR, "backfill")
    raw = RawObject(
        RawRef("openstates", copy.source_key),
        (
            RawPart(
                name="body",
                url=f"test://openstates/{sutra_id}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=f"openstates {sutra_id}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    commit_snapshot(
        conn, copy, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=TZ
    )
    finish_run(conn, run_id, "succeeded", {}, [])


def cursor(conn: Any) -> dict[str, Any]:
    value = load_cursor(conn, SOURCE, PR).value
    conn.commit()
    return dict(value)


# --- tests -------------------------------------------------------------------------------------


def test_a_first_run_is_a_silent_backfill_and_a_rerun_writes_nothing(conn: Any, store: Any) -> None:
    http = sutra(SHORT_DAY)
    first = run_live(conn, http, store, now=NOW)
    assert_silent_backfill(conn, first)
    assert first is not None
    assert pr_bills(conn) == 65
    assert (
        count(
            conn,
            "select count(*) from core.bill_events e join core.bills b on b.id ="
            " e.bill_id where b.jurisdiction_id = %s",
            PR,
        )
        == 0
    )
    # No event, so no delivery: every delivery comes from one event (rule 5). The normalizer's
    # role cannot read app.deliveries.
    # Every list page and every measure page is stored raw (rule 3).
    assert (
        count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) >= 65 + 3
    )
    assert (first.counts["list_pages"], first.counts["probes"], first.counts["missing"]) == (
        3,
        1,
        1,
    )
    assert cursor(conn)["max_id"] == 163067

    # Five minutes on: the lists and the probe, no measure fetched again.
    http.urls.clear()
    quiet = run_live(conn, http, store, now=NOW + timedelta(minutes=5))
    assert_idempotent(conn, quiet)
    assert measure_urls(http) == [endpoints.measure(NOT_FOUND)]
    assert lookback_url() not in http.urls  # read once an hour

    # Fifteen minutes on: today's measures are fetched again, and nothing changed.
    http.urls.clear()
    again = run_live(conn, http, store, now=NOW + timedelta(minutes=15))
    assert_idempotent(conn, again)
    assert len(measure_urls(http)) == 65 + 1
    assert pr_bills(conn) == 65

    # An hour on, the lookback list is read again.
    http.urls.clear()
    run_live(conn, http, store, now=NOW + timedelta(minutes=65))
    assert lookback_url() in http.urls


def test_a_posted_event_is_recorded_once(conn: Any, store: Any) -> None:
    """PC0164 before the House concurred and enrolled it; NM0445 before the House confirmed it."""
    before = {152806: without_last_events(152806, 2), 161717: without_last_events(161717, 3)}
    assert_silent_backfill(conn, run_live(conn, sutra(SHORT_DAY, before), store, now=NOW))

    http = sutra(SHORT_DAY)
    after = run_live(conn, http, store, now=NOW + timedelta(minutes=10))
    assert_changes(
        conn,
        after,
        [
            # 'Descargado en Cámara', the House calendar, 'Confirmado por Cámara' (34-17)
            ("NM 445", "action.added"),
            ("NM 445", "action.added"),
            ("NM 445", "action.added"),
            ("NM 445", "stage.changed"),  # to the House
            ("NM 445", "stage.changed"),  # passed both chambers
            ("NM 445", "vote.recorded"),
            # 'Cuerpo de Origen concurre con enmiendas' (35-16), 'Se dispone que sea enrolado'
            ("PC 164", "action.added"),
            ("PC 164", "action.added"),
            ("PC 164", "version.added"),  # the enrolled text, listed only
            ("PC 164", "vote.recorded"),
        ],
    )
    # The next poll over the same pages records nothing again.
    assert_idempotent(conn, run_live(conn, http, store, now=NOW + timedelta(minutes=20)))


def test_the_probe_finds_measures_not_yet_listed(conn: Any, store: Any) -> None:
    """Run 1 lists page 3 only (ids up to 163052), and SUTRA has no 163053 yet. Run 2 finds the
    fifteen Senate resolutions filed after it by probing, though no list names them."""
    page3 = {1: "2026-11-17_2026-11-17-p3", 4: "2026-11-26_2026-11-26-p1"}  # p3 links to page 4
    empty = recorded(f"measures/{NOT_FOUND}.html.gz")
    first = run_live(conn, sutra(page3, {163053: empty}), store, now=NOW)
    assert_silent_backfill(conn, first)
    assert first is not None and first.counts["probes"] == 1
    assert cursor(conn)["max_id"] == 163052
    known = pr_bills(conn)

    http = sutra(page3)
    second = run_live(conn, http, store, now=NOW + timedelta(minutes=5))
    assert second is not None
    assert second.counts["probes"] == 16  # 163053 to 163067, then 163068 is not a measure
    assert measure_urls(http) == [endpoints.measure(i) for i in range(163053, 163069)]
    assert pr_bills(conn) == known + 15
    assert cursor(conn)["max_id"] == 163067
    events = run_events(conn, second.run_id)
    assert {bill for bill, _ in events} == {f"RS {n}" for n in range(680, 695)}
    assert_changes(conn, second, events)  # live, succeeded
    assert {t for _, t in events} <= {
        "bill.introduced",
        "action.added",
        "sponsor.changed",
        "version.added",
    }


def test_a_bill_open_states_loaded_alerts_only_todays_events(conn: Any, store: Any) -> None:
    """Open States holds PC0164 with its Senate actions on the House (other hashes than ours).
    SUTRA's first sight of it, in a live run, writes its history silently and alerts only what
    is dated today: the House's concurrence (35-16) and the enrolment."""
    open_states_holds(conn, store, 152806)
    p4 = {1: "2026-11-17_2026-11-17-p4"}
    assert_silent_backfill(conn, run_live(conn, sutra(p4), store, now=NOW))
    assert count(conn, "select count(*) from core.bill_events") == 0
    result = run_live(conn, sutra(SHORT_DAY), store, now=NOW + timedelta(minutes=5))
    assert result is not None and result.status == "succeeded", result and result.errors
    # Page 1 lists 50 measures: 43 filed before the lookback window, or held by Open States,
    # are history first; PC 1597 to 1603, filed in the window (five on November 16, two on
    # the 17th), are new filings.
    assert result.counts["adopted"] == 43
    events = events_on(conn, result.run_id)
    new = {bill for bill, kind, _ in events if kind == "bill.introduced"}
    assert new == {f"PC {n}" for n in range(1597, 1604)}
    assert {on for bill, _, on in events if bill not in new} == {TODAY}  # nothing from history
    # Today's two actions are on the House in both sources, so their hashes match and the
    # committer takes Open States' rows over without a second alert. What Open States lacks
    # is news: the enrolled text and the concurrence tally.
    assert [e for e in events if e[0] == "PC 164"] == [
        ("PC 164", "version.added", TODAY),
        ("PC 164", "vote.recorded", TODAY),
    ]
    # Without the history pass, the Senate's actions (on the House in Open States' copy, so
    # other hashes) would each have alerted again.
    assert (
        count(
            conn,
            "select count(*) from core.bill_events e join core.bills b on b.id = e.bill_id"
            " where b.bill_type = 'PC' and b.base_number = 164 and e.occurred_on < %s",
            TODAY,
        )
        == 0
    )
    # One bill, not two.
    assert (
        count(conn, "select count(*) from core.bills where bill_type = 'PC' and base_number = 164")
        == 1
    )
    assert_idempotent(
        conn, run_live(conn, sutra(SHORT_DAY), store, now=NOW + timedelta(minutes=20))
    )


def test_the_budget_caps_a_run_and_the_rest_wait(conn: Any, store: Any) -> None:
    http = sutra(SHORT_DAY)
    first = run_live(conn, http, store, now=NOW, budget=10)
    assert first is not None and first.status == "succeeded"
    assert len(measure_urls(http)) == 10  # no probe: the budget is spent
    assert pr_bills(conn) == 10
    http.urls.clear()
    run_live(conn, http, store, now=NOW + timedelta(minutes=5), budget=10)
    assert pr_bills(conn) == 20
    assert len(set(measure_urls(http))) == 10


def test_a_failed_list_fails_the_run_and_keeps_the_cursor(conn: Any, store: Any) -> None:
    http = sutra(SHORT_DAY)
    http.routes[endpoints.event_list(TODAY, TODAY, 1)] = html(b"", status=503)
    with pytest.raises(FetchFailed, match="HTTP 503"):
        run_live(conn, http, store, now=NOW)
    assert measure_urls(http) == []
    assert cursor(conn) == {}
    status = count(
        conn,
        "select count(*) from ingest.runs where adapter = %s and status = 'failed'",
        SOURCE,
    )
    assert status == 1


def test_k290_an_unchanged_list_page_is_not_stored_again(conn: Any, store: Any) -> None:
    http = sutra(SHORT_DAY)
    run_live(conn, http, store, now=NOW)
    stored = "select count(*) from ingest.raw_objects where source = %s"

    def measure(now: datetime) -> tuple[int, int]:
        http.urls.clear()
        before = count(conn, stored, SOURCE)
        assert_idempotent(conn, run_live(conn, http, store, now=now))
        return len(http.urls), count(conn, stored, SOURCE) - before

    # Five minutes on: today's list pages, unchanged, and the probe's miss. Only the miss is
    # stored (the runner stores every measure page it fetches before it parses it).
    assert measure(NOW + timedelta(minutes=5)) == (3, 1)
    # An hour on, the lookback list is read again: unchanged, it is not stored either.
    calls, new = measure(NOW + timedelta(minutes=65))
    assert lookback_url() in http.urls and new == calls - 2 - 1
