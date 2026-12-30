"""K-689: a unit is skipped on its stamp only when its page is stored.

On 2026-12-09 an Alaska fetch answered 429 for most chapters, but each title's contents page
named its chapters and wrote their stamps. The next fetch skipped 71 chapters on those stamps,
26 of them with no stored page, so the load-only run could never read them. No database and no
network: the harness is K-677's.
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


def test_a_stamped_unit_with_no_stored_page_is_fetched_again(
    codes: dict[str, _Code], monkeypatch: pytest.MonkeyPatch
) -> None:
    units = [
        FetchUnit(url=f"https://fast.example/{n}", kind="x", stamp="2025", group=f"ch{n}")
        for n in (1, 2)
    ]
    codes["fa"]._units = units
    monkeypatch.setattr(store, "stamps", lambda conn, jurisdiction: {"ch1": "2025", "ch2": "2025"})
    monkeypatch.setattr(store, "parents", lambda conn, jurisdiction: {})
    monkeypatch.setattr(cli, "stored_urls", lambda conn, source, urls: {"https://fast.example/1"})
    assert cli.cmd_states(_args(only="fa")) == 0
    assert _Loader.fetched == ["https://fast.example/2"]


def test_force_fetches_every_unit(codes: dict[str, _Code], monkeypatch: pytest.MonkeyPatch) -> None:
    codes["fa"]._units = [
        FetchUnit(url="https://fast.example/1", kind="x", stamp="2025", group="ch1")
    ]
    monkeypatch.setattr(store, "stamps", lambda conn, jurisdiction: {"ch1": "2025"})
    monkeypatch.setattr(cli, "stored_urls", lambda conn, source, urls: set(urls))
    assert cli.cmd_states(_args(only="fa", force=True)) == 0
    assert _Loader.fetched == ["https://fast.example/1"]
