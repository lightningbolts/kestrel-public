"""K-288 (decision 0366): readers' text requests as a long-running poller, and the text
runners' leased connection, on HB 1128 (2025-26).

* An idle hour asks one cheap question every few seconds, opens one run (the heartbeat), and
  makes no request. The minute-cron loop it replaces opened 60 runs an hour.
* A request that arrives mid-hour opens one run, is fetched ahead of the backlog, and the run
  closes once nothing is due.
* `has_work` sees a due request, a priority-1 text or comparison job, and nothing else.
* The text worker on a `LeasedConnection` fetches and writes as before, and a fetch or model
  call that outlasts the grace gives the idle connection back.
* The crontab starts the pollers for an hour, not 55 seconds, and Idaho every 5 minutes.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.fast.registry import FAST_ADAPTERS
from kestrel_ingest.lease import LeasedConnection
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import requests, worker
from test_k232_lease import FakeConn
from wa_wslws.conftest import connect

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions


class Clock:
    """A clock that moves only when the poller sleeps; `at` runs a step at a given time."""

    def __init__(self) -> None:
        self.t = 0.0
        self.steps: list[tuple[float, Any]] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds
        while self.steps and self.steps[0][0] <= self.t:
            self.steps.pop(0)[1]()


def _runs(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn, "select id, status, counts from ingest.runs where adapter = 'bill-text' order by id"
    )


def _request(conn: Any, version_id: str) -> None:
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('text_request', %s::jsonb, %s, 1) returning id",
        (json.dumps({"version_id": version_id}), f"text_request:{version_id}"),
    )


def test_the_pass_kinds_are_the_fetch_kinds() -> None:
    assert frozenset(requests.PASS_KINDS) == worker.FETCH_KINDS


def test_has_work(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    v = _versions(conn)
    # The live run queued every version's text at 5: the backlog is not a reader's.
    assert requests.has_work(conn) is False
    _request(conn, v["1128"])
    assert requests.has_work(conn) is True
    _rows(
        conn,
        "update ingest.jobs set run_after = now() + interval '1 hour'"
        " where kind = 'text_request' returning id",
    )
    assert requests.has_work(conn) is False  # not due yet
    _rows(
        conn,
        "update ingest.jobs set priority = 1 where dedupe_key = %s returning id",
        (f"fetch_text:{v['1128-S']}",),
    )
    assert requests.has_work(conn) is True
    _rows(
        conn,
        "update ingest.jobs set status = 'running' where dedupe_key = %s returning id",
        (f"fetch_text:{v['1128-S']}",),
    )
    assert requests.has_work(conn) is False
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('diff_versions', %s::jsonb, 'diff_versions:x', 1) returning id",
        (json.dumps({"from": v["1128"], "to": v["1128-S"]}),),
    )
    assert requests.has_work(conn) is True


def test_an_idle_hour_opens_one_run_and_makes_no_request(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    before = _runs(conn)
    clock, fetcher = Clock(), FixtureFetcher()
    out = requests.serve(
        conn, store, fetcher, seconds=2 * 3600, clock=clock, sleep=clock.sleep, log=lambda _: None
    )
    # Two hours: the first check's heartbeat and the next hour's. A minute-cron loop: 120 runs.
    assert out["runs"] == 2
    assert fetcher.requests == []
    new = _runs(conn)[len(before) :]
    assert [r[1] for r in new] == ["succeeded", "succeeded"]
    # One check every 5 seconds, each one statement.
    assert 1400 <= out["checks"] <= 1450
    # The backlog was left to the fleet.
    assert _rows(
        conn, "select distinct priority, status from ingest.jobs where kind = 'fetch_text'"
    ) == [(5, "pending")]


def test_a_request_mid_hour_opens_one_run_and_is_fetched(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    wanted = _versions(conn)["1128-S2"]
    before = _runs(conn)
    clock, fetcher = Clock(), FixtureFetcher()
    clock.steps.append((600.0, lambda: _request(conn, wanted)))
    out = requests.serve(
        conn, store, fetcher, seconds=3000, clock=clock, sleep=clock.sleep, log=lambda _: None
    )
    assert out["runs"] == 2  # the heartbeat at the start, then the request
    assert out["raised"] == 1 and out["fetch_done"] == 1
    assert len(fetcher.requests) == 1 and fetcher.requests[0].endswith("1128-S2.pdf")
    assert _rows(
        conn, "select text_object_key is not null from core.bill_versions where id = %s", (wanted,)
    ) == [(True,)]
    new = _runs(conn)[len(before) :]
    assert [r[1] for r in new] == ["succeeded", "succeeded"]
    counts = new[1][2] if isinstance(new[1][2], dict) else json.loads(new[1][2])
    assert counts["raised"] == 1 and counts["fetch_done"] == 1
    # The raw payload cites the run that fetched it (rule 3).
    assert _rows(
        conn, "select count(*) from ingest.raw_objects where run_id = %s", (new[1][0],)
    ) == [(1,)]


def test_the_worker_on_a_lease_fetches_and_writes(scratch_db: str, store: LocalRawStore) -> None:
    setup = connect(scratch_db)
    try:
        _load_bill(setup, store)
        versions = _versions(setup)
    finally:
        setup.close()
    lease = LeasedConnection(lambda: connect(scratch_db), grace=worker.GRACE)
    fetcher = FixtureFetcher()
    try:
        counts = worker.run(
            lease, store, worker.LeasedFetcher(fetcher, lease), None, fetch_only=True
        )
        assert counts.get("done", 0) >= len(versions) and not counts.get("dead")
        assert _rows(
            lease, "select count(*) from core.bill_versions where text_object_key is null"
        ) == [(0,)]
        assert lease.connects == 1  # quick fetches keep the connection
    finally:
        lease.close()


class _Slow:
    name = "slow"

    def __init__(self) -> None:
        self.calls = 0

    def get(self, url: str) -> Any:
        time.sleep(0.15)
        return url

    def allowed(self, url: str) -> bool:
        time.sleep(0.15)
        return True

    def generate(self, prompt: str) -> str:
        time.sleep(0.15)
        return "s"

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
        time.sleep(0.15)
        return {}


def test_a_long_wait_gives_the_connection_back() -> None:
    lease = LeasedConnection(FakeConn, grace=0.02)
    slow = _Slow()
    fetcher = worker.LeasedFetcher(slow, lease)
    model = worker.LeasedModel(slow, lease)
    calls = [
        lambda: fetcher.get("u"),
        lambda: fetcher.allowed("u"),
        lambda: model.generate("p"),
        lambda: model.generate_json("p", {}),
    ]
    for call in calls:
        lease.cursor().execute("select 1")
        lease.commit()
        assert lease.connected
        call()
        assert not lease.connected
    assert model.name == "slow" and lease.releases == 4
    # A wait inside a transaction keeps the connection.
    lease.cursor().execute("update x")
    fetcher.get("u")
    assert lease.connected
    # A fetcher without robots.txt support still reads as one.
    assert getattr(worker.LeasedFetcher(object(), lease), "allowed", None) is None


CRONTAB = Path(__file__).resolve().parents[4] / "infra" / "cron" / "crontab"


def _cron_line(module: str) -> str:
    return next(
        x
        for x in CRONTAB.read_text().splitlines()
        if f"python -m {module} " in x and x.lstrip("# ")[:1] in "*0123456789"
    )


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_crontab_runs_the_pollers_for_an_hour() -> None:
    requests_line = _cron_line("kestrel_ingest.text.requests")
    assert requests_line.startswith("* * * * * flock -n /tmp/kestrel-text-requests.lock ")
    assert "text.requests --hours 1 >>" in requests_line and "--for" not in requests_line
    reports_line = _cron_line("kestrel_ingest.reports")
    assert reports_line.startswith("* * * * * flock -n /tmp/kestrel-reports.lock ")
    assert "reports --for 3540 >>" in reports_line
    # K-900 (decision 0803): a minute loop stops 5 seconds short of the minute and the next start
    # waits up to 15 seconds for the lock instead of skipping, so no minute is lost to an
    # overrunning pass (a skipped start left a loop down for a whole minute).
    for command in (
        "alerts --only send --for 55",
        "alerts --only match --for 55",
        "alerts --only purge --for 55",
        "text.search_index --jobs --for 3595",
    ):
        lines = [
            line
            for line in CRONTAB.read_text().splitlines()
            if f"python -m kestrel_ingest.{command} >>" in line
        ]
        assert len(lines) == 1
        assert lines[0].startswith("* * * * * flock -w 15 ") and "slot.sh" not in lines[0]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_idaho_polls_every_5_minutes_within_its_target() -> None:
    line = _cron_line("kestrel_ingest.adapters.id_legislature.live")
    # On since the move back to Kestrel-1 (decision 0388); test_k315_crontab.py checks that.
    assert line.removeprefix("# ").startswith("*/5 * * * * ")
    idaho = next(a for a in FAST_ADAPTERS if a.source == "id-legislature")
    assert idaho.target.total_seconds() >= 5 * 60
