"""The text fleet (K-193): every site's text jobs at once, on a few database connections.

* It claims a block of jobs for several sites in one statement, and books each site's time in
  ingest.host_pacing so no other worker fetches there meanwhile.
* It stores each payload's raw_objects row before it parses the payload (rule 3).
* It publishes text, lines, sections, and diffs as the job worker does.
* A bot challenge fails for good; an HTTP error backs off.
* When it stops, the jobs no site fetched go back as they were.
* It queues the backlog itself, so versions with no job get one and are fetched.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
from collections.abc import Callable
from concurrent.futures import Executor, Future
from typing import Any

from kestrel_ingest.http import Response
from kestrel_ingest.jobs import claim_host_blocks, reserve_hosts
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text.fleet import Fleet
from wa_wslws.conftest import connect

from .conftest import FixtureFetcher
from .test_text_jobs import THREE, _load_bill, _rows, _versions


def _fleet(scratch_db: str, store: LocalRawStore, fetcher: Any, **kw: Any) -> Fleet:
    return Fleet(
        lambda: connect(scratch_db),
        store,
        fetcher_for=lambda _host, _pace: fetcher,
        min_interval=0.0,
        **kw,
    )


def _job(conn: Any, host: str, priority: int = 5) -> int:
    [(job_id,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, priority, host)"
        " values ('fetch_text', %s::jsonb, %s, %s) returning id",
        (json.dumps({"version_id": "x"}), priority, host),
    )
    return int(job_id)


def test_blocks_for_several_sites_in_one_claim_and_their_time_booked(conn: Any) -> None:
    for host in ("a.example", "b.example", "c.example"):
        for _ in range(3):
            _job(conn, host)
    _job(conn, "busy.example")
    _rows(
        conn,
        "insert into ingest.host_pacing (host, next_at) values ('busy.example',"
        " now() + interval '30 seconds') returning host",
    )

    claimed = claim_host_blocks(conn, "fleet", hosts=10, size=2, sizes={"c.example": 1})
    per_host: dict[str, int] = {}
    for hj in claimed:
        per_host[hj.host] = per_host.get(hj.host, 0) + 1
        assert not hj.found  # the payload names no version
    # Two each, one for the site with a longer interval, none for the site another worker holds.
    assert per_host == {"a.example": 2, "b.example": 2, "c.example": 1}
    assert _rows(conn, "select count(*) from ingest.jobs where status = 'running'") == [(5,)]

    # A site the fleet holds is claimed again whatever its pacing row says.
    again = claim_host_blocks(conn, "fleet", hosts=10, size=5, own=["busy.example"])
    assert {hj.host for hj in again} == {"a.example", "b.example", "c.example", "busy.example"}

    # Booking: a new site starts now; a site booked again starts after its first booking.
    first = reserve_hosts(conn, {"a.example": 20.0})
    assert first["a.example"] < 1
    second = reserve_hosts(conn, {"a.example": 20.0, "busy.example": 5.0})
    assert 18 < second["a.example"] <= 20
    assert 28 < second["busy.example"] <= 30
    [(ahead,)] = _rows(
        conn,
        "select extract(epoch from next_at - now()) from ingest.host_pacing"
        " where host = 'a.example'",
    )
    assert 38 < float(ahead) <= 40


class _CheckRaw(Executor):
    """Runs each parse at once, after checking that the payload's raw_objects row is there."""

    def __init__(self, scratch_db: str) -> None:
        self.db = scratch_db
        self.checked = 0

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        body = args[1]
        other = connect(self.db)
        try:
            rows = _rows(
                other,
                "select count(*) from ingest.raw_objects where source = 'bill-text'"
                " and sha256 = %s",
                (hashlib.sha256(body).digest(),),
            )
        finally:
            other.close()
        assert rows == [(1,)], "parsed before its raw_objects row was stored"
        self.checked += 1
        future: Future[Any] = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except Exception as e:
            future.set_exception(e)
        return future


def test_the_fleet_publishes_what_the_job_worker_does(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    fetcher = FixtureFetcher()
    parser = _CheckRaw(scratch_db)
    counts = _fleet(scratch_db, store, fetcher, parser=parser, writers=2).run(until_idle=True)

    assert counts.get("done") == len(versions)
    assert parser.checked == len(versions)
    assert len(fetcher.requests) == len(versions)
    assert _rows(
        conn, "select status, count(*) from ingest.jobs where kind = 'fetch_text' group by 1"
    ) == [("done", len(versions))]
    # Every version has its text, a line map, and sections that are slices of the text.
    for version in THREE:
        [(key, pages)] = _rows(
            conn,
            "select text_object_key, page_count from core.bill_versions where id = %s",
            (versions[version],),
        )
        assert key is not None and pages
        text = store.get(key).decode()
        sections = _rows(
            conn,
            "select body, char_start, char_end from core.bill_version_sections"
            " where version_id = %s order by ordinal",
            (versions[version],),
        )
        assert sections and all(text[a:b] == body for body, a, b in sections)
        assert _rows(
            conn,
            "select count(*) from core.bill_version_line_maps where version_id = %s",
            (versions[version],),
        ) == [(1,)]
    # Neighbouring versions are diffed, whichever writer published first (the advisory lock).
    [(diffs,)] = _rows(conn, "select count(*) from core.bill_version_diffs")
    assert diffs == len(versions) - 1
    # Each text queues its summary, as the job worker's does.
    assert _rows(conn, "select count(*) from ingest.jobs where kind = 'summarize'") == [
        (len(versions),)
    ]
    # The run is recorded, and its raw payloads cite it.
    [(status, run_id)] = _rows(
        conn, "select status, id from ingest.runs where adapter = 'bill-text' order by id"
    )
    assert status == "succeeded"
    assert _rows(
        conn, "select distinct run_id from ingest.raw_objects where source = 'bill-text'"
    ) == [(run_id,)]


def test_a_bot_challenge_is_dead_and_an_http_error_backs_off(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)

    class Mixed(FixtureFetcher):
        def get(self, url: str) -> Response:
            if url.endswith("1128.pdf"):
                return Response(url, 503, "text/html", b"<script>cf_chl_opt={}</script>")
            if url.endswith("1128-S.pdf"):
                return Response(url, 500, "text/html", b"try later")
            return super().get(url)

    counts = _fleet(scratch_db, store, Mixed()).run(until_idle=True)
    assert counts.get("dead") == 1 and counts.get("pending") == 1
    assert counts.get("done") == len(versions) - 2
    jobs = {
        (p if isinstance(p, dict) else json.loads(p))["version_id"]: (s, later, err)
        for p, s, later, err in _rows(
            conn,
            "select payload, status, run_after > now(), last_error from ingest.jobs"
            " where kind = 'fetch_text'",
        )
    }
    status, _, error = jobs[versions["1128"]]
    assert status == "dead" and "bot challenge" in error
    assert jobs[versions["1128-S"]][:2] == ("pending", True)
    # Both answers were stored raw before they were turned down (rule 3).
    assert sorted(
        s
        for (s,) in _rows(
            conn,
            "select http_status from ingest.raw_objects where source = 'bill-text'"
            " and http_status <> 200",
        )
    ) == [500, 503]
    assert _rows(
        conn, "select status from ingest.runs where adapter = 'bill-text' order by id desc limit 1"
    ) == [("partial",)]


def test_a_site_that_does_not_answer_is_held_for_an_hour(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """K-210 (decision 0293): one fetch that gets no answer holds the site's other jobs."""
    _load_bill(conn, store)
    versions = _versions(conn)

    class Silent(FixtureFetcher):
        def get(self, url: str) -> Response:
            self.requests.append(url)
            raise urllib.error.URLError(TimeoutError("timed out"))

    fetcher = Silent()
    counts = _fleet(scratch_db, store, fetcher).run(until_idle=True)
    assert len(fetcher.requests) == 1
    assert counts.get("pending") == 1 and not counts.get("done")
    jobs = _rows(
        conn,
        "select status, attempts, last_error, run_after > now() + interval '50 minutes'"
        " from ingest.jobs where kind = 'fetch_text' order by attempts desc, id",
    )
    assert len(jobs) == len(versions)
    status, attempts, error, _ = jobs[0]
    assert (status, attempts) == ("pending", 1) and "site not answering" in error
    for status, attempts, error, held in jobs[1:]:
        assert (status, attempts, held) == ("pending", 0, True)
        assert error.startswith("site not answering: held for 60 minutes")


def test_jobs_no_site_fetched_go_back_when_the_fleet_stops(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    holder: list[Fleet] = []

    class StopAfterOne(FixtureFetcher):
        def get(self, url: str) -> Response:
            holder[0].stopping.set()
            return super().get(url)

    fleet = _fleet(scratch_db, store, StopAfterOne())
    holder.append(fleet)
    counts = fleet.run()
    # The one fetched job finished; every other went back pending, its attempt not counted.
    assert counts.get("done") == 1
    assert counts.get("released") == len(versions) - 1
    assert sorted(
        _rows(
            conn,
            "select status, attempts, locked_by is null from ingest.jobs where kind = 'fetch_text'",
        )
    ) == sorted([("done", 1, False)] + [("pending", 0, True)] * (len(versions) - 1))


def test_the_fleet_queues_the_backlog_and_fetches_it(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """Decision 0221's backlog runs inside the fleet: versions with no job get one, and the
    fleet fetches them without waiting for a free database slot."""
    _load_bill(conn, store)
    versions = _versions(conn)
    # As if every job ran once and came back with no text: none is pending, so none is queued.
    _rows(
        conn,
        "update ingest.jobs set status = 'done' where kind = 'fetch_text' returning id",
    )
    counts = _fleet(scratch_db, store, FixtureFetcher()).run(until_idle=True)
    assert counts.get("backlog_queued") == len(versions)
    assert counts.get("done") == len(versions)
    assert _rows(
        conn,
        "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.base_number = 1128 and v.text_object_key is null",
    ) == [(0,)]


def test_a_second_stop_closes_the_run_as_failed_and_puts_the_jobs_back(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """A later TERM raises SystemExit in the main loop (main's handler): the run closes as
    failed, not left running, and the claimed jobs no site fetched go back pending."""
    _load_bill(conn, store)
    versions = _versions(conn)

    holder: list[Fleet] = []

    class Hangs(FixtureFetcher):
        def get(self, url: str) -> Response:
            holder[0].stopping.wait(10)
            raise TimeoutError(url)

    class Stopped(Fleet):
        calls = 0

        def _claim(self, c: Any) -> int:
            Stopped.calls += 1
            if Stopped.calls == 2:
                raise SystemExit(143)
            return int(super()._claim(c))

    fleet = Stopped(
        lambda: connect(scratch_db),
        store,
        fetcher_for=lambda _h, _p: Hangs(),
        min_interval=0.0,
    )
    holder.append(fleet)
    try:
        fleet.run()
    except SystemExit:
        pass
    else:
        raise AssertionError("the stop did not propagate")
    assert _rows(
        conn, "select status from ingest.runs where adapter = 'bill-text' order by id desc limit 1"
    ) == [("failed",)]
    # The one job its site was asking for when the stop came keeps its lease, and a worker
    # takes it again when the lease runs out; every other goes back as it was.
    jobs = dict(
        _rows(
            conn,
            "select status || ':' || attempts, count(*) from ingest.jobs"
            " where kind = 'fetch_text' group by 1",
        )
    )
    assert jobs.get("pending:0", 0) >= len(versions) - 1
    assert set(jobs) <= {"pending:0", "running:1"}


def test_a_refused_upload_backs_off_and_the_site_keeps_fetching(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """Object storage refusing one payload is a retry for that job only: the site's thread goes
    on with the rest."""
    _load_bill(conn, store)
    versions = _versions(conn)

    class Flaky:
        def __init__(self) -> None:
            self.refused = 0

        def put(self, key: str, body: bytes, media_type: str | None = None) -> None:
            if not self.refused:
                self.refused += 1
                raise RuntimeError("R2 PUT: HTTP 503")
            store.put(key, body, media_type)

        def __getattr__(self, name: str) -> Any:
            return getattr(store, name)

    flaky = Flaky()
    counts = _fleet(scratch_db, flaky, FixtureFetcher()).run(until_idle=True)  # type: ignore[arg-type]
    assert flaky.refused == 1
    assert counts.get("pending") == 1
    assert counts.get("done") == len(versions) - 1


def test_a_failure_at_a_url_the_version_no_longer_has_goes_back_for_the_new_one(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """A live run can replace a version's URL after the claim. A permanent failure at the old
    URL does not kill the job: it goes back pending for the new URL, its attempt not counted."""
    _load_bill(conn, store)
    versions = _versions(conn)
    moved = versions["1128"]

    class MovesFirst(FixtureFetcher):
        def get(self, url: str) -> Response:
            if url.endswith("1128.pdf"):
                other = connect(scratch_db)
                try:
                    _rows(
                        other,
                        "update core.bill_versions set url = url || '?v=2' where id = %s"
                        " returning id",
                        (moved,),
                    )
                finally:
                    other.close()
                return Response(url, 200, "text/html", b"<html>This document has moved</html>")
            return super().get(url)

    fetcher = MovesFirst()
    counts = _fleet(scratch_db, store, fetcher).run(until_idle=True)
    assert counts.get("url_changed") == 1
    assert counts.get("dead") is None
    # Claimed again at once and fetched from the new URL (which the fixtures lack, so that
    # attempt backs off as any HTTP error does).
    assert any(u.endswith("1128.pdf?v=2") for u in fetcher.requests)
    [(status, attempts)] = _rows(
        conn,
        "select status, attempts from ingest.jobs"
        " where kind = 'fetch_text' and payload ->> 'version_id' = %s",
        (moved,),
    )
    assert (status, attempts) == ("pending", 1)


def test_a_request_needs_its_full_interval_inside_the_booking() -> None:
    """Whoever books the site next may send at the booking's end, so the fleet sends only while
    the booking still covers the request and one full interval after it (rule 12)."""
    from kestrel_ingest.text import fleet as fleet_mod

    class FakeClock:
        def __init__(self) -> None:
            self.now = 0.0

        def monotonic(self) -> float:
            return self.now

        def sleep(self, seconds: float) -> None:
            self.now += max(seconds, 0.0)

    class StubFleet:
        min_interval = 2.0
        clock = FakeClock()
        stopping = __import__("threading").Event()
        asks: list[Any] = []

        def fetcher_for(self, host: str, pace: Any) -> Any:
            return object()

        def ask_time(self, site: Any) -> None:
            self.asks.append(site.host)
            self.stopping.set()  # end the wait: the test reads what was sent

        def block_size(self, gap: float) -> int:
            return 3

    stub = StubFleet()
    site = fleet_mod.Site(stub, "slow.example")  # type: ignore[arg-type]
    site.grant(0.0, 6.0)  # requests at 0 and 2 fit; one at 4 would leave 2 s, not 2 + margin
    sent = []
    try:
        for _ in range(3):
            site.pace()
            sent.append(stub.clock.now)
    except fleet_mod._Stopped:
        pass
    assert sent == [0.0, 2.0]
    assert stub.asks == ["slow.example"]


def test_stopping_the_parsers_ends_a_parse_still_running() -> None:
    """A long OCR parse must not hold the exit: the stop ends the worker it runs in."""
    import multiprocessing
    import time
    from concurrent.futures import ProcessPoolExecutor

    from kestrel_ingest.text.fleet import _stop_parsers

    pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("forkserver"))
    running = pool.submit(time.sleep, 120)
    deadline = time.monotonic() + 30
    while not running.running() and time.monotonic() < deadline:
        time.sleep(0.05)
    procs = list(pool._processes.values())
    _stop_parsers(pool)
    for proc in procs:
        proc.join(10)
        assert not proc.is_alive()
