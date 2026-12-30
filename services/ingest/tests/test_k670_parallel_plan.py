"""K-670: `statutes states` plans every selected state at the same time.

Each plan walks its own site's listings at that host's pace; planned one after another, a
six-state run waited the sum of six plans before its first fetch. The fake codes below wait on a
barrier that only opens when both plans are running at once, so a serial loop fails the test.
No database and no network: every collaborator of cmd_states is a stand-in.
"""

from __future__ import annotations

import argparse
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

import kestrel_ingest.backfill.db as db
import kestrel_ingest.backfill.rawstore as rawstore
import pytest
from kestrel_ingest.statutes import __main__ as cli
from kestrel_ingest.statutes import store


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

    def error(self, where: str, message: str) -> None:
        self.errors.append((where, message))

    def finish(self, status: str | None = None) -> None:
        pass


class _Code:
    def __init__(self, abbr: str, barrier: threading.Barrier, planned: list[str]) -> None:
        self.abbr = abbr
        self.source = f"{abbr}-code"
        self.jurisdiction_id = f"ocd-jurisdiction/country:us/state:{abbr}/government"
        self._barrier = barrier
        self._planned = planned

    def plan(self, loader: Any) -> list[Any]:
        self._barrier.wait()  # raises BrokenBarrierError if the other plan is not running too
        self._planned.append(self.abbr)
        return []


def test_states_plan_at_the_same_time(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    barrier = threading.Barrier(2, timeout=5)
    planned: list[str] = []
    codes = {abbr: _Code(abbr, barrier, planned) for abbr in ("aa", "bb")}
    finished: list[str] = []
    monkeypatch.setenv("KESTREL_STATUTES_LOCK_DIR", str(tmp_path))
    monkeypatch.setattr(db, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(rawstore, "default_store", lambda: None)
    monkeypatch.setattr(cli, "registry", lambda: codes)
    monkeypatch.setattr(cli, "ensure_state", lambda conn, abbr: None)
    monkeypatch.setattr(cli, "Run", _Run)
    monkeypatch.setattr(cli, "StatuteLoader", lambda *a, **k: object())
    monkeypatch.setattr(cli, "_live_client", lambda offline: None)
    monkeypatch.setattr(cli, "_finish_state", lambda load: finished.append(load.code.abbr))
    monkeypatch.setattr(store, "stamps", lambda conn, jurisdiction: {})
    args = argparse.Namespace(
        only="aa,bb",
        offline=False,
        load_only=False,
        force=False,
        fetch_only=True,
        db_concurrency=1,
        hosts_parallel=4,
        parse_workers=1,
    )
    assert cli.cmd_states(args) == 0
    assert sorted(planned) == ["aa", "bb"]
    assert sorted(finished) == ["aa", "bb"]  # a state with nothing to fetch still finishes
