"""K-1021 (decision 0889): a cookie goes only to the origin that it is meant for, every other
header follows a redirect as before, and a loader can end its run at a 429.
The servers are local."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from kestrel_ingest import http


class Host:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, str]]] = []
        self.moves: dict[str, str] = {}
        self.status = 200
        host = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                host.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                to = host.moves.get(self.path)
                self.send_response(302 if to else host.status)
                if to:
                    self.send_header("Location", to)
                self.send_header("Set-Cookie", "JSESSIONID=set-here; Path=/")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_: Any) -> None:
                return None

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def hosts(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Host, Host]]:
    monkeypatch.setattr(http.time, "sleep", lambda _: None)
    two = (Host(), Host())
    yield two
    for host in two:
        host.server.shutdown()
        host.server.server_close()


SENT = {"Cookie": "JSESSIONID=ours", "Authorization": "Bearer t", "X-Api-Key": "k"}


def ask(url: str) -> http.Response:
    return http.PoliteClient("Kestrel/test", min_interval=0.0)._raw_get(url, request_headers=SENT)


def test_a_redirect_to_another_origin_gets_no_cookie_and_sets_none(
    hosts: tuple[Host, Host],
) -> None:
    ours, other = hosts
    ours.moves["/a"] = f"{other.url}/b"
    other.moves["/b"] = f"{ours.url}/c"  # and back: the cookie does not come back with it
    resp = ask(f"{ours.url}/a")
    assert "cookie" in ours.seen[0][1]
    assert "cookie" not in other.seen[0][1] and "cookie" not in ours.seen[1][1]
    # What every adapter relied on before: the other headers follow.
    for _, headers in (*other.seen, *ours.seen):
        assert (headers["authorization"], headers["x-api-key"]) == ("Bearer t", "k")
    assert resp.status == 200
    del other.moves["/b"]
    assert ask(f"{ours.url}/a").cookies == ""


def test_a_redirect_within_the_origin_keeps_the_cookie(hosts: tuple[Host, Host]) -> None:
    ours, _ = hosts
    ours.moves["/a"] = "/b"
    resp = ask(f"{ours.url}/a")
    assert [h.get("cookie") for _, h in ours.seen] == ["JSESSIONID=ours"] * 2
    assert resp.cookies == "JSESSIONID=set-here"


def test_an_https_downgrade_is_another_origin() -> None:
    assert http._origin("https://a.example/x") == http._origin("https://a.example:443/y")
    assert http._origin("https://a.example/x") != http._origin("http://a.example/x")
    assert http._origin("https://a.example/x") != http._origin("https://b.example/x")


def test_only_a_loader_that_asks_for_it_ends_at_a_429(hosts: tuple[Host, Host]) -> None:
    ours, _ = hosts
    ours.status = 429
    client = http.PoliteClient("Kestrel/test", min_interval=0.0)
    assert client._raw_get(f"{ours.url}/a").status == 429
    assert len(ours.seen) == 1 + len(http.RETRY_429)  # every other adapter, as before
    ours.seen.clear()
    client = http.PoliteClient("Kestrel/test", min_interval=0.0)
    client.asks_after_429 = False
    assert client._raw_get(f"{ours.url}/a").status == 429 and len(ours.seen) == 1
