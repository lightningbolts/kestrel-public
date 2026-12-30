"""Root pytest hooks. A scratch database a fixture or test releases is dropped when it is done.

`release()` is called right after a database is made, so these hooks tell scratch_db which fixture
or test is running then (its owner), and `finish()` it when that fixture is torn down or that test
ends; the drop runs on a background thread (decision 0547). What is left is dropped at the end.

At the start, the databases of earlier runs that were killed before their end are dropped
(scripts/testing/scratch_db.py, decision 0271). SIGTERM and SIGHUP end the run the way Ctrl-C
does, so a timed-out or closed run still reaches pytest_sessionfinish.

With KESTREL_TEST_CONNECTION=kestrel, every `pg8000.dbapi.connect` in the tests returns the
connection production uses (`kestrel_ingest.db.Connection`: the begin, deferred writes, and
prefetched reads travel with the next statement, decision 0364), so the whole suite can be run
against that behavior: `KESTREL_TEST_CONNECTION=kestrel uv run pytest services/ingest/tests`.

Under pytest-xdist (`make test` runs `pytest -n`, decision 0501) each worker copies the migrated
database to its own and points KESTREL_DB_NAME at it before any test module is imported, so no
two workers ever connect to, or copy from, the same database. Only the controller drops the
orphans of earlier runs; each worker drops its own databases when it ends.
"""

from __future__ import annotations

import os
import signal
import sys
from collections.abc import Generator
from types import FrameType
from typing import Any

import pg8000.dbapi
import pytest

from scripts.testing import scratch_db


def _interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt(signal.Signals(signum).name)


def _production_connections() -> None:
    from kestrel_ingest.db import Connection

    def connect(*args: Any, **kwargs: Any) -> Any:
        return Connection(*args, **kwargs)

    pg8000.dbapi.connect = connect
    pg8000.connect = connect


_base = pytest.StashKey[str]()


def _worker_input(config: pytest.Config) -> dict[str, Any] | None:
    """Set in an xdist worker only. Not an environment variable: a pytest run that a test starts
    in a subprocess inherits those, and must not take itself for a worker."""
    return getattr(config, "workerinput", None)


def pytest_configure(config: pytest.Config) -> None:
    if os.environ.get("KESTREL_TEST_CONNECTION") == "kestrel":
        _production_connections()
    for sig in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sig) == signal.SIG_DFL:
            signal.signal(sig, _interrupt)
    worker = _worker_input(config)
    if worker is not None:
        base = os.environ.get("KESTREL_DB_NAME", "kestrel")
        config.stash[_base] = base
        os.environ["KESTREL_DB_NAME"] = scratch_db.worker_base(
            base, worker["testrunuid"], worker["workerid"]
        )


def pytest_sessionstart(session: pytest.Session) -> None:
    if _worker_input(session.config) is not None:
        base = session.config.stash[_base]
        try:
            scratch_db.create_worker_base(base, os.environ["KESTREL_DB_NAME"])
        except (OSError, pg8000.dbapi.InterfaceError, pg8000.dbapi.DatabaseError) as e:
            # No local database: the tests that need one will say so, against the base itself.
            print(f"\nwarning: no worker copy of {base}: {e}", file=sys.stderr)
            os.environ["KESTREL_DB_NAME"] = base
        return
    try:
        scratch_db.drop_orphans()
    except (OSError, pg8000.dbapi.InterfaceError, pg8000.dbapi.DatabaseError):
        pass  # No local database: the tests that need one will say so.


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(
    fixturedef: pytest.FixtureDef[Any], request: pytest.FixtureRequest
) -> Generator[None, Any, Any]:
    scratch_db.push_owner(fixturedef)
    try:
        return (yield)
    finally:
        scratch_db.pop_owner(fixturedef)


def pytest_fixture_post_finalizer(
    fixturedef: pytest.FixtureDef[Any], request: pytest.FixtureRequest
) -> None:
    scratch_db.finish(fixturedef)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, None, None]:
    scratch_db.push_owner(item)
    try:
        return (yield)
    finally:
        scratch_db.pop_owner(item)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, None, None]:
    # Fixtures that release their database in their own teardown do it here, and a module or
    # session fixture is torn down with the last test that uses it: the test owns those too.
    scratch_db.push_owner(item)
    try:
        return (yield)
    finally:
        scratch_db.pop_owner(item)
        scratch_db.finish(item)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    scratch_db.drop_released()
    scratch_db.drop_worker_bases()
