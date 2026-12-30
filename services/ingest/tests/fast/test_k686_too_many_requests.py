"""K-686: a 429 Too Many Requests slows the host and asks again (decision 0680).

On 2026-12-09 Alaska's www.akleg.gov answered 429 to 639 of 1,000 statute requests at the 4/s
rate K-678 approved, and the client recorded each as a failure without slowing down. No network:
`_open` is a stand-in that answers from a script.
"""

from __future__ import annotations

from email.message import Message
from typing import Any

import pytest
from kestrel_ingest import http


class _Reply:
    def __init__(self, status: int, retry_after: str | None = None) -> None:
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = "text/html"
        if retry_after is not None:
            self.headers["Retry-After"] = retry_after

    def read(self) -> bytes:
        return b"ok" if self.status == 200 else b"slow down"

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        return None


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"script": [], "asked": 0, "slept": []}

    def fake_open(request: Any, timeout: float, **extra: Any) -> _Reply:
        state["asked"] += 1
        return state["script"].pop(0)

    monkeypatch.setattr(http, "_open", fake_open)
    monkeypatch.setattr(http.time, "sleep", lambda s: state["slept"].append(s))
    return state


def _client() -> http.PoliteClient:
    return http.PoliteClient("Kestrel/test", min_interval=0.0)


def test_a_429_slows_the_host_and_retries(server: dict[str, Any]) -> None:
    server["script"] = [_Reply(429), _Reply(200)]
    client = _client()
    resp = client._raw_get("https://example.gov/a")
    assert resp.status == 200
    assert server["asked"] == 2
    assert server["slept"][0] == http.RETRY_429[0]
    assert client.interval("example.gov") >= 1.0  # slower for the rest of the run


def test_retry_after_is_honored(server: dict[str, Any]) -> None:
    server["script"] = [_Reply(429, "45"), _Reply(200)]
    client = _client()
    assert client._raw_get("https://example.gov/a").status == 200
    assert server["slept"][0] == 45.0
    assert client.interval("example.gov") == 45.0


def test_a_long_retry_after_returns_the_429(server: dict[str, Any]) -> None:
    server["script"] = [_Reply(429, "3600")]
    client = _client()
    assert client._raw_get("https://example.gov/a").status == 429
    assert server["asked"] == 1
    assert client.interval("example.gov") == http.MAX_SLOWED_GAP


def test_retries_stop_after_the_last_pause(server: dict[str, Any]) -> None:
    server["script"] = [_Reply(429)] * (len(http.RETRY_429) + 1)
    assert _client()._raw_get("https://example.gov/a").status == 429
    assert server["asked"] == len(http.RETRY_429) + 1


def test_alaska_has_no_fast_rate() -> None:
    assert "www.akleg.gov" not in http.host_rates()


def test_retry_after_forms() -> None:
    assert http._retry_after("120") == 120.0
    assert http._retry_after(None) is None
    assert http._retry_after("soon") is None
    assert http._retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0


def test_wyoming_has_no_fast_rate() -> None:
    """K-688: wyoleg.gov served error pages for whole-title PDFs at 4/s."""
    assert "wyoleg.gov" not in http.host_rates()


def test_hawaii_has_no_fast_rate() -> None:
    """K-690: data.capitol.hawaii.gov reset and refused connections at 4/s."""
    assert "data.capitol.hawaii.gov" not in http.host_rates()
