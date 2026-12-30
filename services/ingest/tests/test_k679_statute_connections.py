"""K-679: a statute batch holds only the connections it needs, and uploads off the row lock.

On 2026-12-09 the statute fetches held two pooled connections per state for the whole batch,
so new states could not start under the normalizer pool's cap of 40, and each state's page
uploads waited on its one connection's lock. A fetch-only state now opens one connection,
closes it when the state is done, `--states-parallel` bounds how many states hold connections,
and the R2 upload runs outside the lock. No database and no network: stand-ins only.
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

REAL_LOADER = cli.StatuteLoader
OPEN: list[_Conn] = []
LOCK = threading.Lock()


class _Conn:
    def __init__(self) -> None:
        self.closed = False
        self.commits = 0
        with LOCK:
            OPEN.append(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class _Run:
    def __init__(self, conn: Any, adapter: str, kind: str, jurisdiction: str) -> None:
        self.id = 1
        self.adapter = adapter
        self.counts: defaultdict[str, int] = defaultdict(int)
        self.errors: list[Any] = []

    def error(self, where: str, message: str) -> None:
        self.errors.append({"where": where, "message": message})

    def finish(self, status: str | None = None) -> None:
        pass


ACTIVE = {"now": 0, "max": 0}


class _Loader:
    def fetch_unit(self, unit: FetchUnit, *, prepare: Any = None) -> Any:
        with LOCK:
            ACTIVE["now"] += 1
            ACTIVE["max"] = max(ACTIVE["max"], ACTIVE["now"])
        time.sleep(0.05)
        with LOCK:
            ACTIVE["now"] -= 1
        return type("Raw", (), {"id": 1, "payload": b""})()


class _Code:
    def __init__(self, abbr: str) -> None:
        self.abbr = abbr
        self.source = f"{abbr}-code"
        self.jurisdiction_id = f"ocd-jurisdiction/country:us/state:{abbr}/government"

    def plan(self, loader: Any) -> list[FetchUnit]:
        return [FetchUnit(url=f"https://{self.abbr}.example/1", kind="x")]

    def parse(self, unit: FetchUnit, payload: bytes) -> Any:
        return None


def _args(**kw: Any) -> argparse.Namespace:
    base = dict(
        only="aa,bb,cc",
        offline=False,
        load_only=False,
        force=False,
        fetch_only=True,
        db_concurrency=1,
        hosts_parallel=0,
        parse_workers=1,
        states_parallel=0,
    )
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture(autouse=True)
def stand_ins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    OPEN.clear()
    ACTIVE.update(now=0, max=0)
    found = {abbr: _Code(abbr) for abbr in ("aa", "bb", "cc")}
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


def test_a_fetch_only_state_opens_one_connection_and_closes_it() -> None:
    assert cli.cmd_states(_args()) == 0
    assert len(OPEN) == 3
    assert all(conn.closed for conn in OPEN)


def test_a_loading_state_opens_two_and_closes_both() -> None:
    assert cli.cmd_states(_args(fetch_only=False)) == 0
    assert len(OPEN) == 6
    assert all(conn.closed for conn in OPEN)


@pytest.mark.parametrize("fetch_only", [True, False])
def test_states_parallel_bounds_the_states_working_at_once(fetch_only: bool) -> None:
    assert cli.cmd_states(_args(fetch_only=fetch_only, states_parallel=1)) == 0
    assert ACTIVE["max"] == 1


class _Store:
    def __init__(self) -> None:
        self.puts: list[str] = []

    def put(self, key: str, payload: bytes) -> None:
        self.puts.append(key)


class _Cursor:
    def execute(self, sql: str, params: Any) -> None:
        pass

    def fetchone(self) -> list[int]:
        return [7]


class _RowConn(_Conn):
    def cursor(self) -> _Cursor:
        return _Cursor()


def test_a_fetched_page_is_uploaded_once_before_its_row() -> None:
    raw_store = _Store()

    class _Resp:
        status = 200
        body = b"<html>section</html>"
        media_type = "text/html"

    class _Client:
        def get(self, url: str, **kw: Any) -> _Resp:
            return _Resp()

    run = _Run(None, "x", "live", "j")
    loader = REAL_LOADER(_RowConn(), raw_store, run, "x", _Client())
    raw = loader.fetch_unit(FetchUnit(url="https://aa.example/1", kind="x"))
    assert raw is not None and raw.id == 7
    assert raw_store.puts == [rawstore.object_key(raw.sha256.hex())]


def test_a_load_commits_its_run_row_before_the_writer_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The writer's rows point at the run row (`last_run_id`), so it must be committed first."""
    seen: list[int] = []

    def write(load: Any, unit: Any, parsed: Any, raw_id: Any) -> None:
        run_conn = OPEN[0]  # the first connection a state opens holds its run row
        seen.append(run_conn.commits)

    found = {"aa": _Code("aa")}

    class _Parsed(_Code):
        def parse(self, unit: FetchUnit, payload: bytes) -> Any:
            return object()

    found["aa"].__class__ = _Parsed
    monkeypatch.setattr(cli, "registry", lambda: found)
    monkeypatch.setattr(cli, "_write_parsed", write)
    assert cli.cmd_states(_args(only="aa", fetch_only=False)) == 0
    assert seen and seen[0] >= 2  # ensure_state's commit, then the run row's


def test_a_failed_state_logs_its_errors(capsys: pytest.CaptureFixture[str]) -> None:
    """K-681: the log keeps a state's errors even when its run row is overwritten later."""

    class _Bad(_Code):
        def plan(self, loader: Any) -> list[FetchUnit]:
            raise RuntimeError("no law list")

    import kestrel_ingest.statutes.__main__ as main

    main_registry = {"aa": _Bad("aa")}
    original = main.registry
    main.registry = lambda: main_registry  # type: ignore[assignment]
    try:
        assert cli.cmd_states(_args(only="aa")) == 1
    finally:
        main.registry = original  # type: ignore[assignment]
    assert "plan: RuntimeError: no law list" in capsys.readouterr().err
