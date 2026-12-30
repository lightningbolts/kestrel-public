"""The Georgia API client: the token key, the bearer header, and one new token on a 401 (K-115).

These test the client, not the source: the fake answers are hand-written, like the K-105 toy
adapter. The parser tests wait for fixtures recorded once from the real API (rule 14).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from kestrel_ingest.adapters.ga_legis import api
from kestrel_ingest.http import Response


class FakeHttp:
    """Answers the token call with token-1, token-2, ...; any other URL answers 200 for the
    newest token and 401 for an older one (or for every token, with `reject_all`)."""

    def __init__(self, *, token_status: int = 200, reject_all: bool = False) -> None:
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.issued = 0
        self.token_status = token_status
        self.reject_all = reject_all

    def _answer(self, method: str, url: str, headers: dict[str, str] | None) -> Response:
        self.calls.append((method, url, dict(headers or {})))
        if "authentication/token" in url:
            if self.token_status != 200:
                return Response(url, self.token_status, "text/html", b"<html>")
            self.issued += 1
            return Response(
                url, 200, "application/json", json.dumps(f"token-{self.issued}").encode()
            )
        current = f"Bearer token-{self.issued}"
        if self.reject_all or (headers or {}).get("Authorization") != current:
            return Response(url, 401, None, b"")
        return Response(url, 200, "application/json", b"[]")

    def get(self, url: str, *, headers: dict[str, str] | None = None, **_: Any) -> Response:
        return self._answer("GET", url, headers)

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        return self._answer("POST", url, headers)


def test_token_key_is_the_sites_formula() -> None:
    ms = 1764115200000
    expected = hashlib.sha512(
        ("QFpCwKfd7f" + "jVEXFFwSu36BwwcP83xYgxLAhLYmKk" + "letvarconst" + str(ms)).encode()
    ).hexdigest()
    assert api.token_key(ms) == expected
    assert api.token_url(ms) == (
        f"https://www.legis.ga.gov/api/authentication/token?key={expected}&ms={ms}"
    )


def test_urls() -> None:
    assert api.vote_list_url(api.HOUSE, 1033) == "https://www.legis.ga.gov/api/Vote/list/1/1033"
    assert api.vote_detail_url(7) == "https://www.legis.ga.gov/api/Vote/detail/7"
    assert api.search_url(0) == "https://www.legis.ga.gov/api/Legislation/Search/250/0"
    assert json.loads(api.search_body(1033)) == {"sessionId": 1033}
    assert api.detail_url(69000) == "https://www.legis.ga.gov/api/Legislation/detail/69000"


def test_one_token_serves_many_calls() -> None:
    http = FakeHttp()
    client = api.GeorgiaClient(http, clock=lambda: 1764115200.0)
    assert client.get(api.sessions_url()).status == 200
    assert client.post(api.search_url(0), api.search_body(1)).status == 200
    assert client.tokens == 1
    assert [c[0] for c in http.calls] == ["GET", "GET", "POST"]
    assert http.calls[0][1] == api.token_url(1764115200000)
    assert http.calls[1][2]["Authorization"] == "Bearer token-1"


def test_a_401_derives_a_new_token_once() -> None:
    http = FakeHttp()
    client = api.GeorgiaClient(http)
    client.token = "expired"
    assert client.get(api.sessions_url()).status == 200
    assert client.tokens == 1 and client.token == "token-1"

    rejecting = FakeHttp(reject_all=True)
    client = api.GeorgiaClient(rejecting)
    assert client.get(api.sessions_url()).status == 401  # returned, not retried again
    assert client.tokens == 2


def test_a_failed_token_call_stops_the_run() -> None:
    client = api.GeorgiaClient(FakeHttp(token_status=404))
    with pytest.raises(api.TokenFailed, match="HTTP 404"):
        client.get(api.sessions_url())


def test_polite_client_adds_headers_but_keeps_its_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kestrel_ingest import http as http_module

    seen: list[Any] = []

    class Answer:
        status = 200
        headers = __import__("email.message").message.Message()

        def read(self) -> bytes:
            return b"[]"

        def __enter__(self) -> Answer:
            return self

        def __exit__(self, *a: object) -> None:
            return None

    def urlopen(request: Any, timeout: float, context: Any = None) -> Answer:
        seen.append(request)
        return Answer()

    monkeypatch.setattr(http_module, "_urlopen", urlopen)
    client = http_module.PoliteClient("Kestrel/test", min_interval=0)
    client._robots[api.HOST] = None  # no robots.txt (the site serves its app page there)
    client.get(api.sessions_url(), headers={"Authorization": "Bearer t", "User-Agent": "x"})
    client.post(api.search_url(0), b"{}", "application/json", headers={"Authorization": "Bearer t"})
    assert [r.get_header("Authorization") for r in seen] == ["Bearer t", "Bearer t"]
    assert [r.get_header("User-agent") for r in seen] == ["Kestrel/test", "Kestrel/test"]
    assert seen[1].get_header("Content-type") == "application/json"
