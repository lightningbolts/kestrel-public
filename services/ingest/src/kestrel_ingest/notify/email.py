"""Email through Resend's HTTP API, with the standard library only (no SDK, no new dependency).

Local code never sends real email (AGENTS.md, Safety). Two drivers, chosen by EMAIL_DRIVER:

* `outbox` (the default): nothing leaves the process. The message is appended to `OUTBOX` and
  a fake id is returned, so a local run and the tests see what would have been sent.
* `resend`: POST https://api.resend.com/emails with RESEND_API_KEY and EMAIL_FROM. Unless
  KESTREL_ENV=production (only the worker server's /etc/kestrel/worker.env sets it), every
  recipient must be one of Resend's test inboxes at resend.dev (delivered@resend.dev and the
  like), which is Resend's test mode: a real API call, no real delivery.

`idempotency_key` goes to Resend's Idempotency-Key header, so a retry after a timeout whose
first request did go through does not send twice (Resend keeps keys for 24 hours).

Tests swap the HTTP call with `set_transport`, so no test reaches the network.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

from kestrel_ingest import __version__

RESEND_URL = "https://api.resend.com/emails"
TEST_DOMAIN = "resend.dev"


class EmailError(Exception):
    """A send that failed. `permanent` is True when retrying the same request cannot help."""

    def __init__(self, message: str, *, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: bytes


# (url, headers, body) -> response. The default is urllib; tests install a fake.
Transport = Callable[[str, dict[str, str], bytes], HttpResult]


def _urllib_transport(url: str, headers: dict[str, str], body: bytes) -> HttpResult:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return HttpResult(resp.status, resp.read())
    except urllib.error.HTTPError as err:
        return HttpResult(err.code, err.read())


_transport: Transport = _urllib_transport


def set_transport(transport: Transport | None) -> None:
    """Install a transport (tests), or None to restore urllib."""
    global _transport
    _transport = transport or _urllib_transport


@dataclass
class OutboxMessage:
    to: str
    subject: str
    text: str
    html: str | None
    idempotency_key: str
    headers: dict[str, str] = field(default_factory=dict)
    id: str = ""


OUTBOX: list[OutboxMessage] = []


def _production() -> bool:
    return os.environ.get("KESTREL_ENV", "") == "production"


def send_email(
    to: str,
    subject: str,
    text: str,
    html: str | None = None,
    *,
    idempotency_key: str,
    headers: dict[str, str] | None = None,
) -> str:
    """Send one message and return the provider's message id. Raises EmailError on failure."""
    driver = os.environ.get("EMAIL_DRIVER", "outbox") or "outbox"
    extra = dict(headers or {})
    if driver == "outbox":
        digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:16]
        message_id = f"outbox-{digest}"
        if not any(m.idempotency_key == idempotency_key for m in OUTBOX):
            OUTBOX.append(
                OutboxMessage(to, subject, text, html, idempotency_key, extra, message_id)
            )
        return message_id
    if driver != "resend":
        raise EmailError(f"EMAIL_DRIVER={driver!r} is not 'outbox' or 'resend'", permanent=True)

    key = os.environ.get("RESEND_API_KEY", "")
    sender = os.environ.get("EMAIL_FROM", "")
    if not key or not sender:
        raise EmailError("EMAIL_DRIVER=resend needs RESEND_API_KEY and EMAIL_FROM")
    if not _production() and to.rsplit("@", 1)[-1].lower() != TEST_DOMAIN:
        # Test mode: outside production only Resend's test inboxes may receive mail.
        raise EmailError(
            f"refusing to email {to!r} outside production: use an @{TEST_DOMAIN} test address",
            permanent=True,
        )
    payload: dict[str, object] = {"from": sender, "to": [to], "subject": subject, "text": text}
    if html is not None:
        payload["html"] = html
    if extra:
        payload["headers"] = extra
    try:
        result = _transport(
            RESEND_URL,
            {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Idempotency-Key": idempotency_key[:256],
                "User-Agent": f"Kestrel/{__version__}",
            },
            json.dumps(payload).encode(),
        )
    except (OSError, http.client.HTTPException) as err:  # no answer: try again later
        raise EmailError(f"Resend could not be reached: {type(err).__name__}: {err}") from err
    if 200 <= result.status < 300:
        try:
            message_id = json.loads(result.body)["id"]
        except (ValueError, KeyError, TypeError) as err:
            raise EmailError(f"Resend returned {result.status} without an id") from err
        return str(message_id)
    detail = result.body[:300].decode("utf-8", "replace")
    # 400 and 422 reject the request itself; 401, 403, 429, and 5xx can pass on a later try
    # (a fixed key, a lifted limit, a recovered service).
    raise EmailError(
        f"Resend returned {result.status}: {detail}", permanent=result.status in (400, 422)
    )
