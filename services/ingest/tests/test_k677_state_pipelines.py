"""K-677: in `statutes states`, a state fetches and finishes without waiting for another plan.

On 2026-12-08 a nine-state archbox run spent hours with eight states planned and idle while New
Hampshire's plan walked gc.nh.gov at about four pages a minute: every state's fetch waited for
the slowest plan, and every run row stayed "running" until the whole batch ended. Each state now
runs its own plan, fetch, and finish.

The slow fake code's plan waits until the fast state's run has finished. With one shared fetch
after every plan, that never happens and the wait times out. No database and no network: every
collaborator of cmd_states is a stand-in.
"""

from __future__ import annotations

import argparse
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import kestrel_ingest.backfill.db as db
import kestrel_ingest.backfill.rawstore as rawstore
import pytest
from kestrel_ingest.statutes import __main__ as cli
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import FetchUnit

FINISHED: dict[str, threading.Event] = {}


class _Conn:
    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class _Run:
    def __init__(self, conn: Any, adapter: str, kind: str, jurisdiction: str) -> None:
        self.id = 1
        self.adapter = adapter
        self.counts: defaultdict[str, int] = defaultdict(int)
        self.errors: list[Any] = []
        self.finished = 0

    def error(self, where: str, message: str) -> None:
        self.errors.append((where, message))

    def finish(self, status: str | None = None) -> None:
        self.finished += 1
        FINISHED.setdefault(self.adapter, threading.Event()).set()


class _Loader:
    fetched: list[str] = []

    def fetch_unit(self, unit: FetchUnit, *, prepare: Any = None) -> Any:
        _Loader.fetched.append(unit.url)
        return type("Raw", (), {"id": 1, "payload": b""})()


class _Code:
    def __init__(self, abbr: str, units: list[FetchUnit], wait_for: str | None) -> None:
        self.abbr = abbr
        self.source = f"{abbr}-code"
        self.jurisdiction_id = f"ocd-jurisdiction/country:us/state:{abbr}/government"
        self._units = units
        self._wait_for = wait_for
        self.saw_other_finish: bool | None = None

    def plan(self, loader: Any) -> list[FetchUnit]:
        if self._wait_for:
            event = FINISHED.setdefault(self._wait_for, threading.Event())
            self.saw_other_finish = event.wait(timeout=5)
        return self._units

    def parse(self, unit: FetchUnit, payload: bytes) -> Any:
        return None


def _args(**kw: Any) -> argparse.Namespace:
    base = dict(
        only="fa,sl",
        offline=False,
        load_only=False,
        force=False,
        fetch_only=True,
        db_concurrency=1,
        hosts_parallel=0,
        parse_workers=1,
    )
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def codes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, _Code]:
    FINISHED.clear()
    _Loader.fetched = []
    fast = _Code("fa", [FetchUnit(url="https://fast.example/1", kind="x")], wait_for=None)
    slow = _Code("sl", [FetchUnit(url="https://slow.example/1", kind="x")], wait_for="fa-code")
    found = {"fa": fast, "sl": slow}
    monkeypatch.setenv("KESTREL_STATUTES_LOCK_DIR", str(tmp_path))
    monkeypatch.setattr(db, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(rawstore, "default_store", lambda: None)
    monkeypatch.setattr(cli, "registry", lambda: found)
    monkeypatch.setattr(cli, "ensure_state", lambda conn, abbr: None)
    monkeypatch.setattr(cli, "Run", _Run)
    monkeypatch.setattr(cli, "StatuteLoader", lambda *a, **k: _Loader())
    monkeypatch.setattr(cli, "_live_client", lambda offline: None)
    monkeypatch.setattr(cli, "_finish_state", lambda load: None)
    monkeypatch.setattr(cli, "_write_parsed", lambda *a, **k: None)
    monkeypatch.setattr(store, "stamps", lambda conn, jurisdiction: {})
    return found


def test_a_fast_state_fetches_and_finishes_while_a_slow_one_still_plans(
    codes: dict[str, _Code],
) -> None:
    assert cli.cmd_states(_args()) == 0
    assert codes["sl"].saw_other_finish is True
    assert sorted(_Loader.fetched) == ["https://fast.example/1", "https://slow.example/1"]


def test_a_loading_state_finishes_its_run_while_a_slow_one_still_plans(
    codes: dict[str, _Code],
) -> None:
    assert cli.cmd_states(_args(fetch_only=False)) == 0
    assert codes["sl"].saw_other_finish is True
    assert FINISHED["sl-code"].is_set()


def test_a_state_with_nothing_to_fetch_still_finishes_once(
    codes: dict[str, _Code], monkeypatch: pytest.MonkeyPatch
) -> None:
    runs: list[_Run] = []

    def make_run(*a: Any) -> _Run:
        run = _Run(*a)
        runs.append(run)
        return run

    monkeypatch.setattr(cli, "Run", make_run)
    codes["fa"]._units = []
    assert cli.cmd_states(_args(fetch_only=False)) == 0
    assert [r.finished for r in runs] == [1, 1]


def test_a_finished_state_releases_its_lock_while_others_still_work(
    codes: dict[str, _Code], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """K-682: a finished state's lock is free at once, so it can be loaded while a slower state
    in the same batch is still fetching."""
    import fcntl

    free: list[bool] = []
    slow_plan = codes["sl"].plan

    def plan(loader: Any) -> list[FetchUnit]:
        units = slow_plan(loader)  # returns once the fast state's run has finished
        # The run signals "finished" inside `run.finish()`, and its lock is released just after,
        # so try for as long as the slow plan itself waits (5 s). This state is still inside its
        # plan meanwhile, so a free lock here is still "free while others still work".
        deadline = time.monotonic() + 5
        with open(tmp_path / "kestrel-statutes-fa.lock", "w") as handle:
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    free.append(True)
                    fcntl.flock(handle, fcntl.LOCK_UN)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        free.append(False)
                        break
                    time.sleep(0.01)
        return units

    monkeypatch.setattr(codes["sl"], "plan", plan)
    assert cli.cmd_states(_args()) == 0
    assert free == [True]
