"""Text fetch jobs from many sites at once (decision 0093).

* A new fetch_text job takes its host from its version's URL, by trigger.
* With spread_hosts, a claim takes a job whose host is free within a second before a
  higher-priority job whose host must wait, and falls back to the plain order when no free host
  has a job. A free host's job never jumps a due job with no host of higher priority.
* A retired host maps to the host the fetcher calls, so its pacing row matches.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from kestrel_ingest import jobs
from kestrel_ingest.jobs import claim
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text.fetch import quote_url

from .test_text_jobs import _load_bill, _rows


def _job(conn: Any, host: str | None, priority: int, kind: str = "fetch_text") -> int:
    [(job_id,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, priority, host)"
        " values (%s, %s::jsonb, %s, %s) returning id",
        (kind, json.dumps({"version_id": "x"}), priority, host),
    )
    return int(job_id)


def _pace(conn: Any, host: str, seconds: int) -> None:
    _rows(
        conn,
        "insert into ingest.host_pacing (host, next_at)"
        " values (%s, now() + make_interval(secs => %s)) returning host",
        (host, seconds),
    )


def test_url_host_matches_urlsplit_hostname(conn: Any) -> None:
    assert _rows(
        conn,
        "select ingest.url_host('HTTPS://user:pw@Leg.Example.GOV:8443/a/b.pdf?x=1'),"
        " ingest.url_host('http://lawfilesext.leg.wa.gov/biennium/x.pdf'), ingest.url_host('nope')",
    ) == [("leg.example.gov", "lawfilesext.leg.wa.gov", None)]


def test_a_new_text_job_gets_its_versions_host(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    rows = _rows(
        conn,
        "select j.host = ingest.url_host(v.url), j.host is not null from ingest.jobs j"
        " join core.bill_versions v on v.id = (j.payload ->> 'version_id')::uuid"
        " where j.kind = 'fetch_text'",
    )
    assert rows and all(r == (True, True) for r in rows)
    # A payload with no version id (as some tests write) leaves the host empty.
    job_id = _job(conn, None, 5)
    assert _rows(conn, "select host from ingest.jobs where id = %s", (job_id,)) == [(None,)]


def test_a_free_host_comes_before_a_busy_one(conn: Any) -> None:
    busy = _job(conn, "busy.example", 1)
    free = _job(conn, "free.example", 8)
    _pace(conn, "busy.example", 30)
    _pace(conn, "free.example", -1)

    first = claim(conn, ["fetch_text"], "w", spread_hosts=True)
    assert first is not None and first.id == free
    # No free host has a job left, so the plain order gives the busy host's job.
    second = claim(conn, ["fetch_text"], "w", spread_hosts=True)
    assert second is not None and second.id == busy


def test_without_spreading_priority_alone_decides(conn: Any) -> None:
    busy = _job(conn, "busy.example", 1)
    _job(conn, "free.example", 8)
    _pace(conn, "busy.example", 30)
    _pace(conn, "free.example", -1)
    job = claim(conn, ["fetch_text"], "w")
    assert job is not None and job.id == busy


def test_a_host_never_fetched_is_claimed_in_plain_order(conn: Any) -> None:
    new = _job(conn, "new.example", 5)
    later = _job(conn, "free.example", 8)
    _pace(conn, "free.example", 5)  # waits, so it is not free
    job = claim(conn, ["fetch_text"], "w", spread_hosts=True)
    assert job is not None and job.id == new
    second = claim(conn, ["fetch_text"], "w", spread_hosts=True)
    assert second is not None and second.id == later


def test_a_retired_host_maps_to_the_host_the_fetcher_calls(conn: Any) -> None:
    url = "https://beta.ilga.gov/documents/legislation/104/HB/PDF/10400HB0001lv.pdf"
    [(host,)] = _rows(conn, "select ingest.url_host(%s)", (url,))
    assert host == urlsplit(quote_url(url)).hostname == "www.ilga.gov"


def test_a_free_host_never_jumps_a_higher_priority_job_with_no_host(conn: Any) -> None:
    kinds = ["fetch_text", "diff_versions"]
    _job(conn, "free.example", 8)
    diff = _job(conn, None, 3, kind="diff_versions")
    _pace(conn, "free.example", -1)
    first = claim(conn, kinds, "w", spread_hosts=True)
    assert first is not None and first.id == diff
    # With the comparison done, the free host's job comes next.
    second = claim(conn, kinds, "w", spread_hosts=True)
    assert second is not None and second.kind == "fetch_text"


def test_a_site_never_fetched_is_not_starved_by_a_busy_one(conn: Any) -> None:
    """Decision 0221: a host with no pacing row is free. Before, the claim fell back to the plain
    order, which gave the busy host's higher-priority job every time, so New York, Illinois and
    North Carolina waited for days behind the paced sites."""
    _job(conn, "busy.example", 5)
    _pace(conn, "busy.example", 30)
    new = _job(conn, "new.example", 8)
    job = claim(conn, ["fetch_text"], "w", spread_hosts=True)
    assert job is not None and job.id == new


def test_max_priority_claims_only_urgent_jobs(conn: Any) -> None:
    _job(conn, "a.example", 5)
    urgent = _job(conn, "b.example", 1)
    for spread in (True, False):
        job = claim(conn, ["fetch_text"], "w", spread_hosts=spread, max_priority=1)
        assert job is None or job.id == urgent
    assert claim(conn, ["fetch_text"], "w", spread_hosts=True, max_priority=1) is None
    rest = claim(conn, ["fetch_text"], "w", spread_hosts=True)
    assert rest is not None and rest.id != urgent


def test_the_no_host_check_reads_only_the_claims_kinds(conn: Any) -> None:
    """Decision 0370: the check for a more urgent job with no host probes jobs_hostless_claim by
    kind. Before, it read every pending job with no host, and the summarize backlog (1.2 million
    jobs no text worker claims) put each text claim past the statement timeout."""
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, priority)"
        " select 'summarize', '{}'::jsonb, 5 from generate_series(1, 2000) returning 1",
    )
    free = _job(conn, "free.example", 8)
    diff = _job(conn, None, 9, kind="diff_versions")
    cur = conn.cursor()
    cur.execute("analyze ingest.jobs")
    cur.execute("set local enable_seqscan = off")
    cur.execute(
        "explain " + jobs._FREE_HOST,
        ("w", ["fetch_text", "diff_versions"], 32767, ["fetch_text", "diff_versions"]),
    )
    plan = "\n".join(r[0] for r in cur.fetchall())
    # Whichever index the planner picks on a small table, the check probes it by kind.
    assert "(kind = k.kind)" in plan, plan
    assert "Filter: (kind = ANY" not in plan, plan
    # And the no-host index leads with kind, so the probe skips the other kinds' backlog.
    [(indexdef,)] = _rows(
        conn,
        "select indexdef from pg_indexes"
        " where schemaname = 'ingest' and indexname = 'jobs_hostless_claim'",
    )
    assert "(kind, priority, run_after)" in indexdef, indexdef
    # A summarize job with no host and a higher priority is not among the claim's kinds.
    job = claim(conn, ["fetch_text", "diff_versions"], "w", spread_hosts=True)
    assert job is not None and job.id == free
    second = claim(conn, ["fetch_text", "diff_versions"], "w", spread_hosts=True)
    assert second is not None and second.id == diff
