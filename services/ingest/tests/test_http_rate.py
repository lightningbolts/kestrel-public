"""The per-host request spacing holds across clients and processes (rule 12, decision 0046)."""

from __future__ import annotations

import multiprocessing
import time
from pathlib import Path

import pytest
from kestrel_ingest import http
from kestrel_ingest.http import PoliteClient
from wa_wslws.conftest import HOST, scratch_db  # noqa: F401  (pytest fixture)

GAP = 0.3


def _one_wait(rate_dir: str, host: str) -> float:
    import os

    os.environ["KESTREL_RATE_DIR"] = rate_dir
    PoliteClient("test", min_interval=GAP)._wait(host)
    return time.time()


def test_two_clients_share_one_gap_per_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    first, second = PoliteClient("a", min_interval=GAP), PoliteClient("b", min_interval=GAP)
    start = time.monotonic()
    first._wait("www.govinfo.gov")
    second._wait("www.govinfo.gov")
    assert time.monotonic() - start >= GAP * 0.95
    # Another host has its own gap, so it does not wait.
    start = time.monotonic()
    second._wait("www.congress.gov")
    assert time.monotonic() - start < GAP / 2


def test_processes_take_turns(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(3) as pool:
        stamps = sorted(pool.starmap(_one_wait, [(str(tmp_path), "www.govinfo.gov")] * 3))
    gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
    assert min(gaps) >= GAP * 0.9


def test_an_unusable_directory_falls_back_to_the_client_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("")
    monkeypatch.setenv("KESTREL_RATE_DIR", str(blocker))
    assert http._wait_shared("www.govinfo.gov", GAP) is False
    client = PoliteClient("a", min_interval=GAP)
    start = time.monotonic()
    client._wait("www.govinfo.gov")
    client._wait("www.govinfo.gov")
    assert time.monotonic() - start >= GAP * 0.95


# Shared pacing through the database (decision 0079): two machines, each with its own rate
# directory, still take turns on one host.


def _one_machine(rate_dir: str, db_url: str, host: str) -> float:
    import os

    os.environ["KESTREL_RATE_DIR"] = rate_dir
    os.environ["KESTREL_SHARED_PACING"] = "1"
    os.environ["KESTREL_NORMALIZER_DATABASE_URL"] = db_url
    PoliteClient("test", min_interval=GAP)._wait(host)
    return time.time()


def _url(name: str) -> str:
    return f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{name}"


def test_two_machines_share_one_gap_through_the_database(
    tmp_path: Path,
    scratch_db: str,  # noqa: F811  (the fixture imported above)
) -> None:
    ctx = multiprocessing.get_context("spawn")
    args = [(str(tmp_path / f"machine-{i}"), _url(scratch_db), "www.govinfo.gov") for i in range(3)]
    with ctx.Pool(3) as pool:
        stamps = sorted(pool.starmap(_one_machine, args))
    gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
    assert min(gaps) >= GAP * 0.9


def test_without_the_database_the_file_lock_doubles_the_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(http, "_pacing", None)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    monkeypatch.setenv("KESTREL_SHARED_PACING", "1")
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL", "postgres://nobody:nothing@127.0.0.1:1/none"
    )
    assert http._wait_db("www.govinfo.gov", GAP) is False
    client = PoliteClient("a", min_interval=GAP)
    start = time.monotonic()
    client._wait("www.govinfo.gov")
    client._wait("www.govinfo.gov")
    assert time.monotonic() - start >= 2 * GAP * 0.95


# A robots.txt Crawl-delay longer than the client's interval becomes the host's interval
# (decision 0098: legislature.vermont.gov asks for 30 seconds).


class _Reply:
    def __init__(self, body: bytes) -> None:
        self.status = 200
        self.headers = self
        self._body = body

    def get_content_type(self) -> str:
        return "text/plain"

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _fake_site(monkeypatch: pytest.MonkeyPatch, robots: str) -> list[float]:
    """Answer every URL from memory and record each sleep instead of sleeping."""
    sleeps: list[float] = []

    def urlopen(request: object, timeout: float = 0) -> _Reply:
        url = getattr(request, "full_url", "")
        return _Reply(robots.encode() if url.endswith("/robots.txt") else b"page")

    monkeypatch.setattr(http, "_urlopen", urlopen)
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    return sleeps


def test_a_longer_crawl_delay_spaces_that_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    robots = "User-agent: *\nCrawl-delay: 30\nDisallow: /bill/loadBillRollCalls/\n"
    sleeps = _fake_site(monkeypatch, robots)
    client = PoliteClient("test", min_interval=1.0)
    assert client.get("https://legislature.vermont.gov/bill/roll-call/2026/2").body == b"page"
    assert client.interval("legislature.vermont.gov") == 30.0
    # The page waited out the delay after the robots.txt request; the next one does too.
    assert sleeps and max(sleeps) > 29
    sleeps.clear()
    client.get("https://legislature.vermont.gov/bill/roll-call/2026/3")
    assert sleeps and max(sleeps) > 29
    # A disallowed path is never fetched.
    with pytest.raises(http.RobotsDisallowed):
        client.get("https://legislature.vermont.gov/bill/loadBillRollCalls/2026/1")
    # Another host keeps the client's own interval.
    assert client.interval("www.govinfo.gov") == 1.0


def test_a_shorter_crawl_delay_keeps_the_client_interval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    _fake_site(monkeypatch, "User-agent: *\nCrawl-delay: 0.5\n")
    client = PoliteClient("test", min_interval=1.0)
    client.get("https://example.org/a")
    assert client.interval("example.org") == 1.0
