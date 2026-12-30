"""Listen on the LIS SignalR hub, `lis.virginia.gov/LegislationEvent/events` (decision 0233).

The public LIS bill page opens this hub and handles `ReceiveEvent`, a message whose argument is
a list of history event rows (the same rows as the public history API). The hub needs no key.

Kestrel only listens. It sends the transport's own requests and never invokes a hub method:

1. `POST /negotiate?negotiateVersion=1`, anonymous, which returns a connection token.
2. The first long poll, which the server answers at once and empty.
3. `POST ?id=<token>` with the JSON protocol handshake `{"protocol":"json","version":1}` and
   the record separator 0x1E. The next poll answers `{}` 0x1E.
4. Long polls, `GET ?id=<token>`, one after another. A poll returns as soon as the hub has a
   message. An idle poll is cut by the LIS gateway after 90 seconds with a 504 (recorded
   2026-11-26); the connection stays open and the next poll is held again.

Server-Sent Events are buffered by the same gateway (no answer in 60 seconds) and WebSockets
need a library Kestrel does not carry, so long polling it is: plain HTTP through `PoliteClient`,
the rule 13 User-Agent, at most one request a second, and about 40 requests an hour when idle.

`Frames` reads a poll's body. The runner stores the body raw before it reads it (rule 3).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote

from kestrel_ingest.adapters.va_lis.parse import API, ShapeChanged
from kestrel_ingest.http import Response

HUB = f"{API}/LegislationEvent/events"
HANDSHAKE = b'{"protocol":"json","version":1}\x1e'
RS = b"\x1e"
TEXT = "text/plain;charset=UTF-8"
POLL_TIMEOUT = 120.0  # seconds: longer than the gateway's 90


class HubClient(Protocol):
    def get(self, url: str) -> Response: ...
    def post(self, url: str, body: bytes, content_type: str) -> Response: ...


class HubLost(Exception):
    """The connection is gone: negotiate again."""


def negotiate_url() -> str:
    return f"{HUB}/negotiate?negotiateVersion=1"


def hub_url(token: str) -> str:
    return f"{HUB}?id={quote(token, safe='')}"


@dataclass
class Frames:
    rows: list[Any] = field(default_factory=list)  # ReceiveEvent rows, not yet parsed
    other: int = 0  # messages for other targets, pings, the handshake answer
    closed: bool = False
    error: str | None = None


def read_frames(body: bytes) -> Frames:
    """The SignalR JSON protocol: records separated by 0x1E. Type 1 is an invocation, 6 a ping,
    7 a close. `{}` answers the handshake, `{"error": ...}` refuses it."""
    out = Frames()
    for chunk in body.split(RS):
        if not chunk.strip():
            continue
        try:
            msg = json.loads(chunk)
        except ValueError as e:
            raise ShapeChanged(f"hub frame is not JSON: {chunk[:80]!r}") from e
        if not isinstance(msg, dict):
            raise ShapeChanged(f"hub frame is a {type(msg).__name__}")
        kind = msg.get("type")
        if kind is None and "error" in msg:
            out.closed, out.error = True, str(msg["error"])
        elif kind == 1 and msg.get("target") == "ReceiveEvent":
            for arg in msg.get("arguments") or ():
                out.rows.extend(arg if isinstance(arg, list) else [arg])
        elif kind == 7:
            out.closed, out.error = True, msg.get("error")
        else:
            out.other += 1
    return out


class HubConnection:
    """One listen-only connection. `poll` returns the body of a poll that carried data, or
    None for an idle one; it raises HubLost when the server has dropped the connection."""

    def __init__(self, client: HubClient) -> None:
        self.client = client
        self.token: str | None = None
        self.requests = 0

    def _get(self, url: str) -> Response:
        self.requests += 1
        return self.client.get(url)

    def _post(self, url: str, body: bytes) -> Response:
        self.requests += 1
        return self.client.post(url, body, TEXT)

    def connect(self) -> None:
        neg = self._post(negotiate_url(), b"")
        if neg.status != 200:
            raise HubLost(f"negotiate: HTTP {neg.status}")
        try:
            token = json.loads(neg.body)["connectionToken"]
        except (ValueError, KeyError, TypeError) as e:
            raise ShapeChanged(f"negotiate answered {neg.body[:120]!r}") from e
        self.token = str(token)
        first = self._get(hub_url(self.token))
        if first.status != 200:
            raise HubLost(f"first poll: HTTP {first.status}")
        shake = self._post(hub_url(self.token), HANDSHAKE)
        if shake.status != 200:
            raise HubLost(f"handshake: HTTP {shake.status}")

    def poll(self) -> bytes | None:
        if self.token is None:
            raise HubLost("not connected")
        resp = self._get(hub_url(self.token))
        if resp.status == 504:  # the gateway cut an idle poll; the connection lives
            return None
        if resp.status == 200:
            return resp.body or None
        self.token = None  # 204 (closed by the server), 404 (unknown connection), anything else
        raise HubLost(f"poll: HTTP {resp.status}")
