"""K-297: R2 answers an occasional request with a 500. A put asks again before it fails."""

from __future__ import annotations

import http.client
from typing import Any

import pytest
from kestrel_ingest.keepalive import Reply
from kestrel_ingest.pipeline.raw_store import R2RawStore

KEY = "raw/test/ab/abcd.json"


class _Pool:
    """Answers each (method) with the next status from its script."""

    def __init__(self, script: dict[str, list[int]]) -> None:
        self.script = script
        self.calls: list[tuple[str, str]] = []

    def request(self, method: str, url: str, **kw: Any) -> Reply:
        self.calls.append((method, kw["headers"]["x-amz-date"]))
        return Reply(self.script[method].pop(0), http.client.HTTPMessage(), b"")


def _store(pool: _Pool) -> tuple[R2RawStore, list[float]]:
    store = R2RawStore("acct", "key", "secret", "bucket", pool=pool)  # type: ignore[arg-type]
    waits: list[float] = []
    store.sleep = waits.append
    return store, waits


def test_a_put_after_two_server_errors_is_stored() -> None:
    pool = _Pool({"HEAD": [404], "PUT": [500, 503, 200]})
    store, waits = _store(pool)
    store.put(KEY, b"{}", "application/json")
    assert [m for m, _ in pool.calls] == ["HEAD", "PUT", "PUT", "PUT"]
    assert waits == [1, 2]
    store.put(KEY, b"{}", "application/json")  # stored: never asked again
    assert len(pool.calls) == 4


def test_a_head_server_error_is_asked_again_before_the_put() -> None:
    pool = _Pool({"HEAD": [500, 429, 200], "PUT": []})
    store, waits = _store(pool)
    store.put(KEY, b"{}", "application/json")
    assert [m for m, _ in pool.calls] == ["HEAD", "HEAD", "HEAD"]
    assert waits == [1, 2]


def test_a_put_that_keeps_failing_raises_after_four_tries() -> None:
    pool = _Pool({"HEAD": [404], "PUT": [500, 500, 500, 500]})
    store, waits = _store(pool)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        store.put(KEY, b"{}", "application/json")
    assert waits == [1, 2, 4]
    assert len(pool.calls) == 1 + R2RawStore.ATTEMPTS


def test_a_client_error_is_not_asked_again() -> None:
    pool = _Pool({"HEAD": [404], "PUT": [403]})
    store, waits = _store(pool)
    with pytest.raises(RuntimeError, match="HTTP 403"):
        store.put(KEY, b"{}", "application/json")
    assert waits == []


def test_a_get_refused_with_429_is_asked_again(  # K-696
) -> None:
    pool = _Pool({"GET": [429, 503, 200]})
    store, waits = _store(pool)
    assert store.get(KEY) == b""
    assert [m for m, _ in pool.calls] == ["GET", "GET", "GET"]
    assert waits == [1, 2]


def test_a_missing_object_is_not_asked_again() -> None:  # K-696
    import urllib.error

    pool = _Pool({"GET": [404]})
    store, waits = _store(pool)
    with pytest.raises(urllib.error.HTTPError):
        store.get(KEY)
    assert waits == []
