"""Slack through an incoming webhook (spec section 10: "Incoming webhook that a workspace admin
connects"), with the standard library only.

Local code never posts to a real Slack workspace (AGENTS.md, Safety). Two drivers, chosen by
SLACK_DRIVER:

* `outbox` (the default): nothing leaves the process. The message is appended to `OUTBOX`, so a
  local run and the tests see what would have been posted.
* `webhook`: POST the message to the connection's webhook URL. Unless KESTREL_ENV=production
  (only the worker server's /etc/kestrel/worker.env sets it), the URL must be listed in
  SLACK_TEST_WEBHOOK_URLS (comma-separated), the owner's test channel. Slack has no test mode of
  its own, so this allow-list is the test mode: a real key on a laptop still reaches only the
  test channel.

Every driver refuses a URL that is not an https://hooks.slack.com/ webhook, so a decrypted URL
can never send workspace data to another host.

Slack webhooks take no idempotency key. A retry after a timeout whose first post did arrive can
post twice; decision 0021 accepts that.

Tests swap the HTTP call with `set_transport`, so no test reaches the network.
"""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from kestrel_ingest import __version__

WEBHOOK_HOST = "hooks.slack.com"


class SlackError(Exception):
    """A post that failed. `permanent` is True when retrying the same request cannot help."""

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
    url: str
    payload: dict[str, Any]


OUTBOX: list[OutboxMessage] = []


def is_webhook_url(url: str) -> bool:
    """An https URL on hooks.slack.com under /services/ (Slack's incoming webhook form)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == WEBHOOK_HOST
        and parts.port is None
        and parts.path.startswith("/services/")
        and not parts.username
        and not parts.password
    )


def _production() -> bool:
    return os.environ.get("KESTREL_ENV", "") == "production"


def test_webhooks() -> set[str]:
    raw = os.environ.get("SLACK_TEST_WEBHOOK_URLS", "")
    return {u.strip() for u in raw.split(",") if u.strip()}


def post_message(url: str, payload: dict[str, Any]) -> None:
    """Post one message to an incoming webhook. Raises SlackError on failure."""
    if not is_webhook_url(url):
        raise SlackError("the connection's URL is not a Slack incoming webhook", permanent=True)
    driver = os.environ.get("SLACK_DRIVER", "outbox") or "outbox"
    if driver == "outbox":
        OUTBOX.append(OutboxMessage(url, payload))
        return
    if driver != "webhook":
        raise SlackError(f"SLACK_DRIVER={driver!r} is not 'outbox' or 'webhook'", permanent=True)
    if not _production() and url not in test_webhooks():
        # Test mode: outside production only the listed test channels may receive posts.
        raise SlackError(
            "refusing to post to Slack outside production: the webhook is not in "
            "SLACK_TEST_WEBHOOK_URLS",
            permanent=True,
        )
    try:
        result = _transport(
            url,
            {"Content-Type": "application/json", "User-Agent": f"Kestrel/{__version__}"},
            json.dumps(payload).encode(),
        )
    except (OSError, http.client.HTTPException) as err:  # no answer: try again later
        # The type alone: an error's text can carry the webhook's secret path.
        raise SlackError(f"Slack could not be reached: {type(err).__name__}") from err
    if 200 <= result.status < 300:
        return
    detail = result.body[:200].decode("utf-8", "replace")
    # Slack answers 400 invalid_payload, 403 action_prohibited or invalid_token, 404 no_service
    # (the webhook was removed), and 410 channel_is_archived: retrying cannot help. 429 and 5xx
    # can pass on a later try.
    raise SlackError(
        f"Slack returned {result.status}: {detail}",
        permanent=result.status in (400, 403, 404, 410),
    )
