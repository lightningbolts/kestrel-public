"""A host name that fails to resolve for a moment is looked up again (decision 0371)."""

from __future__ import annotations

import socket
import urllib.error
from pathlib import Path

import pytest
from kestrel_ingest import http
from kestrel_ingest.http import PoliteClient


class _Reply:
    def __init__(self, body: bytes) -> None:
        self.status = 200
        self.headers = self
        self._body = body

    def get_content_type(self) -> str:
        return "text/plain"

    def get(self, _name: str, default: object = None) -> object:
        return default

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _no_address() -> urllib.error.URLError:
    return urllib.error.URLError(socket.gaierror(-5, "No address associated with hostname"))


def _site(
    monkeypatch: pytest.MonkeyPatch, failures: list[Exception]
) -> tuple[list[str], list[float]]:
    """Every request after robots.txt raises the next of `failures`, then answers."""
    asked: list[str] = []
    sleeps: list[float] = []

    def urlopen(request: object, timeout: float = 0) -> _Reply:
        url = getattr(request, "full_url", "")
        if url.endswith("/robots.txt"):
            return _Reply(b"")
        asked.append(url)
        if failures:
            raise failures.pop(0)
        return _Reply(b"page")

    monkeypatch.setattr(http, "_urlopen", urlopen)
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    return asked, sleeps


@pytest.fixture(autouse=True)
def _local_pacing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))


def test_a_lookup_that_fails_once_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    asked, sleeps = _site(monkeypatch, [_no_address()])
    resp = PoliteClient("a", min_interval=0).get("https://www.palegis.us/legislation/bills")
    assert resp.status == 200 and resp.body == b"page"
    assert len(asked) == 2
    assert http.DNS_RETRY_SECONDS[0] in sleeps


def test_a_lookup_that_keeps_failing_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    asked, _ = _site(monkeypatch, [_no_address() for _ in range(5)])
    with pytest.raises(urllib.error.URLError):
        PoliteClient("a", min_interval=0).get("https://www.palegis.us/legislation/bills")
    assert len(asked) == len(http.DNS_RETRY_SECONDS) + 1


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")),
        urllib.error.URLError(TimeoutError("timed out")),
    ],
)
def test_other_network_errors_are_not_retried(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    asked, _ = _site(monkeypatch, [error])
    with pytest.raises(urllib.error.URLError):
        PoliteClient("a", min_interval=0).get("https://www.palegis.us/legislation/bills")
    assert len(asked) == 1
