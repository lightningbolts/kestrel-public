"""K-234 (decision 0312): text for every version, from any load, at the sites' own pace.

* A backfill (a bulk load) queues a text job for each version it stores, behind live work, and
  once the jobs run it has still written no event and no delivery (rule 5).
* The text fleet fetches several sites at once, keeps each site's one request per interval, and
  opens only its claimer and writer connections, however many sites and jobs it has.
* A running job whose lease ran out is taken back even while other sites have due jobs.
* The cleanup command closes the jobs no text job can read, without deleting a row.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import pg8000.dbapi
from kestrel_ingest.adapters.wa_wslws.parse import TZ
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, ReplayAdapter
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.jobs import LEASE_EXPIRED, claim
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text import cleanup, tiers
from kestrel_ingest.text.fleet import Fleet
from wa_wslws.conftest import FIXTURES, HOST, connect

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions


def _fleet(
    connect_db: Callable[[], Any], store: LocalRawStore, fetcher_for: Any, **kw: Any
) -> Fleet:
    return Fleet(connect_db, store, fetcher_for=fetcher_for, **kw)


def _superuser_count(db: str, sql: str) -> int:
    conn = pg8000.dbapi.connect(host=HOST, database=db, user="kestrel", password="kestrel")
    try:
        cur = conn.cursor()
        cur.execute(sql)
        return int(cur.fetchone()[0])
    finally:
        conn.close()


def _backfill(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")
    adapter = ReplayAdapter(FixtureClient(FIXTURES))
    run_id = start_run(conn, adapter.name, WA, "backfill")
    result = run_refs(conn, adapter, store, run_id, "backfill", [adapter.ref(1128)], timezone=TZ)
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == []


def test_a_backfill_queues_text_at_its_tier_and_stays_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _backfill(conn, store)
    versions = _versions(conn)
    assert versions
    # One job per version, at the bill's backlog tier: behind every live job (5).
    jobs = _rows(
        conn,
        "select payload ->> 'version_id', priority, status from ingest.jobs"
        " where kind = 'fetch_text' order by 1",
    )
    assert sorted(v for v, _, _ in jobs) == sorted(versions.values())
    [(tier,)] = _rows(
        conn,
        f"with cur as ({tiers.CURRENT_SESSIONS}) select {tiers.TIER}"
        " from core.bills b where b.base_number = 1128",
    )
    assert tier in (6, 7, 8)
    assert {(p, s) for _, p, s in jobs} == {(tier, "pending")}
    # The backfill queued nothing else: no alert matching, no event.
    assert _rows(conn, "select count(*) from ingest.jobs where kind <> 'fetch_text'") == [(0,)]

    # The text jobs run: text, lines and diffs land, and still no event or delivery (rule 5).
    counts = _fleet(
        lambda: connect(scratch_db), store, lambda _h, _p: FixtureFetcher(), min_interval=0.0
    ).run(until_idle=True)
    assert counts.get("done") == len(versions)
    assert _rows(
        conn,
        "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.base_number = 1128 and v.text_object_key is null",
    ) == [(0,)]
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]
    assert _rows(conn, "select count(*) from ingest.jobs where kind = 'match_event'") == [(0,)]
    assert (
        _superuser_count(
            scratch_db,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
        == 0
    )


def test_a_live_run_queues_text_at_live_priority(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)  # a replay run, which records events as a live run does
    assert _rows(conn, "select distinct priority from ingest.jobs where kind = 'fetch_text'") == [
        (tiers.LIVE,)
    ]


class _Timed:
    """A fetcher that keeps the fleet's pacing and records when it sent each request."""

    def __init__(self, host: str, pace: Callable[[str], None], log: list[tuple[str, float]]):
        self.host, self.pace, self.log = host, pace, log
        self.lock = threading.Lock()

    def get(self, url: str) -> Response:
        self.pace(self.host)
        with self.lock:
            self.log.append((self.host, time.monotonic()))
        return Response(url, 404, "text/html", b"not recorded")


HOSTS = ["a.example.gov", "b.example.gov", "c.example.gov"]
PER_HOST = 4


def _spread_jobs(conn: Any, store: LocalRawStore) -> None:
    """PER_HOST open fetch_text jobs on each of three sites."""
    _load_bill(conn, store)
    # The load queued its own versions' text; set those aside as dead so neither the claim
    # nor the fleet's backlog (which skips a version whose job is dead) picks them up.
    _rows(conn, "update ingest.jobs set status = 'dead' where kind = 'fetch_text' returning id")
    for host, version in zip(HOSTS, sorted(_versions(conn).values())[:3], strict=True):
        _rows(
            conn,
            "update core.bill_versions set url = %s where id = %s returning id",
            (f"https://{host}/bills/{version}.pdf", version),
        )
        for _ in range(PER_HOST):
            # No dedupe key, so one version can hold several open jobs (the trigger sets host).
            _rows(
                conn,
                "insert into ingest.jobs (kind, payload) values ('fetch_text', %s::jsonb)"
                " returning id",
                (json.dumps({"version_id": version}),),
            )
    assert _rows(
        conn,
        "select host, count(*) from ingest.jobs where kind = 'fetch_text'"
        " and status = 'pending' group by 1 order by 1",
    ) == [(h, PER_HOST) for h in HOSTS]


def test_the_fleet_fetches_sites_at_once_at_each_sites_pace_on_few_connections(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _spread_jobs(conn, store)
    gap = 0.4
    log: list[tuple[str, float]] = []
    opened = []

    def connect_db() -> Any:
        opened.append(1)
        return connect(scratch_db)

    fleet = _fleet(
        connect_db,
        store,
        lambda host, pace: _Timed(host, pace, log),
        min_interval=gap,
        writers=2,
    )
    counts = fleet.run(until_idle=True)

    # Every job was fetched once; a 404 backs off (rule: an HTTP error tries again later).
    assert len(log) == len(HOSTS) * PER_HOST
    assert counts.get("pending") == len(HOSTS) * PER_HOST
    # One claimer and two writers, for three sites and twelve jobs.
    assert len(opened) == 3
    # Each site's requests are at least its interval apart (rule 12) ...
    by_host: dict[str, list[float]] = {}
    for host, at in log:
        by_host.setdefault(host, []).append(at)
    for times in by_host.values():
        assert len(times) == PER_HOST
        assert all(b - a >= gap - 0.02 for a, b in zip(times, times[1:], strict=False))
    # ... while the sites are fetched at the same time: the twelve requests take about one
    # site's four, not twelve intervals in a row.
    first, last = min(t for _, t in log), max(t for _, t in log)
    assert last - first < (len(HOSTS) * PER_HOST - 1) * gap * 0.6
    starts = [times[0] for times in by_host.values()]
    assert max(starts) - min(starts) < gap
    # Their time is booked for every other worker to see (decision 0079).
    booked = _rows(
        conn, "select host from ingest.host_pacing where host = any(%s) order by host", (HOSTS,)
    )
    assert [h for (h,) in booked] == HOSTS


def _running_since(conn: Any, version: str | None, host: str, priority: int, hours: int) -> int:
    [(job_id,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, priority, host, status, attempts, locked_by,"
        " locked_at) values ('fetch_text', %s::jsonb, %s, %s, 'running', 1, 'gone-worker',"
        " now() - make_interval(hours => %s)) returning id",
        (json.dumps({"version_id": version or "x"}), priority, host, hours),
    )
    return int(job_id)


def test_an_expired_lease_comes_back_while_other_sites_have_jobs(conn: Any) -> None:
    """The bug: a host-spread claim found a free site's job every time, so it never reached the
    plain order, the only one that took expired leases, and the job stayed running for days."""
    stuck = _running_since(conn, None, "stuck.example.gov", 8, 72)
    [(due,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, priority, host)"
        " values ('fetch_text', '{\"version_id\": \"y\"}'::jsonb, 5, 'free.example.gov')"
        " returning id",
    )
    job = claim(conn, ["fetch_text"], "worker-b", spread_hosts=True)
    assert job is not None and job.id == due
    assert _rows(
        conn,
        "select status, attempts, locked_by, last_error from ingest.jobs where id = %s",
        (stuck,),
    ) == [("pending", 1, None, LEASE_EXPIRED)]
    again = claim(conn, ["fetch_text"], "worker-b", spread_hosts=True)
    assert again is not None and again.id == stuck and again.attempts == 2


def test_the_fleet_takes_back_an_expired_lease_and_fetches_it(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    [(stuck,)] = _rows(
        conn,
        "update ingest.jobs set status = 'running', attempts = 1, locked_by = 'gone-worker',"
        " locked_at = now() - interval '2 days'"
        " where id = (select min(id) from ingest.jobs where kind = 'fetch_text') returning id",
    )
    counts = _fleet(
        lambda: connect(scratch_db), store, lambda _h, _p: FixtureFetcher(), min_interval=0.0
    ).run(until_idle=True)
    assert counts.get("lease_expired_pending") == 1
    assert counts.get("done") == len(versions)
    assert _rows(conn, "select status, attempts from ingest.jobs where id = %s", (stuck,)) == [
        ("done", 2)
    ]


def test_the_cleanup_closes_jobs_no_text_job_reads_and_keeps_every_row(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    v_ca, v_keep, v_raise = sorted(_versions(conn).values())[:3]
    # A version on the leginfo site (its text comes from pubinfo), queued before K-184.
    _rows(
        conn,
        "update core.bill_versions set url = %s where id = %s returning id",
        ("https://leginfo.legislature.ca.gov/faces/billPdf.xhtml?bill_id=x&version=y", v_ca),
    )
    _rows(conn, "update ingest.jobs set status = 'done' where kind = 'fetch_text' returning id")

    def job(version: str, priority: int = 5) -> int:
        [(i,)] = _rows(
            conn,
            "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
            " values ('fetch_text', %s::jsonb, %s, %s) returning id",
            (json.dumps({"version_id": version}), f"fetch_text:{version}", priority),
        )
        return int(i)

    ca, keep, low = job(v_ca), job(v_keep), job(v_raise, priority=8)
    gone = job(str(uuid.uuid4()))
    stuck = _running_since(conn, v_keep, "lawfilesext.leg.wa.gov", 5, 2)
    [(total,)] = _rows(conn, "select count(*) from ingest.jobs")
    [(events,)] = _rows(conn, "select count(*) from core.bill_events")

    assert cleanup.run(conn, dry_run=True) == {"gone": 1, "no_text_job": 1}
    assert _rows(conn, "select count(*) from ingest.jobs where status = 'dead'") == [(0,)]

    counts = cleanup.run(conn)
    assert counts["closed_gone"] == 1 and counts["closed_no_text_job"] == 1
    assert counts["lease_expired_pending"] == 1
    status = dict(_rows(conn, "select id, status from ingest.jobs"))
    assert (status[ca], status[gone]) == ("dead", "dead")
    assert (status[keep], status[stuck]) == ("pending", "pending")
    [(error,)] = _rows(conn, "select last_error from ingest.jobs where id = %s", (ca,))
    assert error == cleanup.NO_TEXT
    # The 2025-26 Washington session is current, so the job queued at 8 moves to its tier.
    [(priority,)] = _rows(conn, "select priority from ingest.jobs where id = %s", (low,))
    assert priority in (6, 7)
    # Nothing deleted, nothing announced.
    assert _rows(conn, "select count(*) from ingest.jobs") == [(total,)]
    assert _rows(conn, "select count(*) from core.bill_events") == [(events,)]

    # A second run finds nothing more to close.
    again = cleanup.run(conn)
    assert (again["closed_gone"], again["closed_no_text_job"]) == (0, 0)
