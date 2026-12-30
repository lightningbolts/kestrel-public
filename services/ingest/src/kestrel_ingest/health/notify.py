"""Only major outages, their recoveries (0806) and the daily download warning (0921) use health
channels. Source incidents stay silent.

* Slack: HEALTH_SLACK_WEBHOOK_URL uses the shared Slack driver and test guard (0804).

* ntfy: HEALTH_NTFY_URL is the full topic URL (https://ntfy.sh/<topic> or a self-hosted server).
  HEALTH_NTFY_TOKEN is an optional access token for a protected topic.
* Discord: HEALTH_DISCORD_WEBHOOK_URL, the team channel's incoming webhook (spec section 12).
* Email: HEALTH_ALERT_EMAIL_TO, sent through K-08's `kestrel_ingest.notify.email.send_email`
  (EMAIL_DRIVER, RESEND_API_KEY, EMAIL_FROM; its outbox driver, the default, sends nothing).
  Outside production (KESTREL_ENV is not 'production') every message goes to Resend's test
  inbox, delivered@resend.dev, so local code never emails a real person (AGENTS.md section 7,
  Safety); send_email's own test-mode guard would refuse any other address anyway.

K-16 replaced K-13's stand-in Resend client with send_email, so Kestrel has one email client.
"""

from __future__ import annotations

import html
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from kestrel_ingest import __version__
from kestrel_ingest.notify import slack
from kestrel_ingest.notify.email import RESEND_URL as RESEND_URL  # re-exported for callers
from kestrel_ingest.notify.email import send_email

RESEND_TEST_INBOX = "delivered@resend.dev"
USER_AGENT = f"Kestrel/{__version__} health"


class SendError(Exception):
    pass


# POST url, headers, body; returns the HTTP status and body. Raises SendError on a non-2xx reply.
Post = Callable[[str, Mapping[str, str], bytes], tuple[int, bytes]]


def http_post(url: str, headers: Mapping[str, str], body: bytes) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("User-Agent", USER_AGENT)
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as e:
        raise SendError(f"{url.split('?')[0]} answered HTTP {e.code}") from e
    except OSError as e:
        raise SendError(f"{url.split('?')[0]}: {e}") from e


@dataclass(frozen=True)
class Notice:
    kind: str  # 'alert' or 'recovery'
    subject: str
    text: str
    key: str  # stable per outage and alert cause set or recovery, for idempotency


class Channel(Protocol):
    name: str
    kind: str  # 'push' or 'email'

    def send(self, notice: Notice) -> None: ...


@dataclass
class NtfyChannel:
    url: str
    token: str | None = None
    post: Post = http_post
    name: str = "ntfy"
    kind: str = "push"

    def send(self, notice: Notice) -> None:
        headers = {
            "Title": notice.subject,
            "Priority": "high" if notice.kind == "alert" else "default",
            "Tags": "warning" if notice.kind == "alert" else "white_check_mark",
            "Content-Type": "text/plain; charset=utf-8",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.post(self.url, headers, notice.text.encode())


@dataclass
class DiscordChannel:
    webhook_url: str
    post: Post = http_post
    name: str = "discord"
    kind: str = "push"

    def send(self, notice: Notice) -> None:
        content = fit(f"**{notice.subject}**", notice.text, 2000)  # Discord's message limit
        body = json.dumps({"content": content, "allowed_mentions": {"parse": []}}).encode()
        self.post(self.webhook_url, {"Content-Type": "application/json"}, body)


class SendEmail(Protocol):
    def __call__(
        self, to: str, subject: str, text: str, html: str | None = None, *, idempotency_key: str
    ) -> str: ...


def test_mode() -> bool:
    return os.environ.get("KESTREL_ENV", "").strip() != "production"


@dataclass
class EmailChannel:
    to: str
    send_email: SendEmail = send_email
    sandbox: bool = field(default_factory=test_mode)
    name: str = "email"
    kind: str = "email"

    def send(self, notice: Notice) -> None:
        self.send_email(
            RESEND_TEST_INBOX if self.sandbox else self.to,
            notice.subject,
            notice.text,
            idempotency_key=f"kestrel-health-{notice.key}",
        )


def channels_from_env(
    env: Mapping[str, str] | None = None, post: Post = http_post
) -> list[Channel]:
    """The ntfy, Discord and email channels whose settings are present (blank counts as unset).
    The coverage digest (K-175) uses this list too; Slack is added only by `alert_settings`, so
    a webhook set for health alerts never reaches the coverage digest (decision 0804)."""
    env = os.environ if env is None else env
    out: list[Channel] = []
    if url := _value(env, "HEALTH_NTFY_URL"):
        out.append(NtfyChannel(url, _value(env, "HEALTH_NTFY_TOKEN") or None, post))
    if hook := _value(env, "HEALTH_DISCORD_WEBHOOK_URL"):
        out.append(DiscordChannel(hook, post))
    if to := _value(env, "HEALTH_ALERT_EMAIL_TO"):
        sandbox = env.get("KESTREL_ENV", "").strip() != "production"
        out.append(EmailChannel(to, send_email, sandbox))
    return out


def _value(env: Mapping[str, str], name: str) -> str:
    return env.get(name, "").strip()


def fit(head: str, text: str, limit: int) -> str:
    """`head` and `text` within `limit` characters. Lines are dropped from the middle of a long
    list, so its last two lines ("and N more", the health page link) always survive."""
    whole = f"{head}\n{text}"
    if len(whole) <= limit:
        return whole
    lines = text.split("\n")
    tail = lines[-2:]
    body = lines[:-2]
    note = "(list shortened; see the health page)"
    while body and len("\n".join([head, *body, note, *tail])) > limit:
        body.pop()
    return "\n".join([head, *body, note, *tail])[:limit]


@dataclass
class SlackChannel:
    webhook_url: str
    name: str = "slack"
    kind: str = "push"

    def send(self, notice: Notice) -> None:
        text = html.escape(f"{notice.subject}\n{notice.text}", quote=False)
        slack.post_message(
            self.webhook_url, {"text": text[:4000], "mrkdwn": False, "link_names": False}
        )


SETTINGS = {
    "slack": "HEALTH_SLACK_WEBHOOK_URL",
    "email": "HEALTH_ALERT_EMAIL_TO",
    "ntfy": "HEALTH_NTFY_URL",
    "discord": "HEALTH_DISCORD_WEBHOOK_URL",
}


def alert_settings(env: Mapping[str, str] | None = None) -> tuple[list[Channel], str]:
    """The channels chosen for health alerts, in priority order, and the delivery mode.
    Raises ValueError (never naming a secret) when the settings choose no usable channel."""
    env = os.environ if env is None else env
    delivery = _value(env, "HEALTH_ALERT_DELIVERY") or "first"
    if delivery not in ("first", "all"):
        raise ValueError("HEALTH_ALERT_DELIVERY must be first or all")
    configured: dict[str, Channel] = {c.name: c for c in channels_from_env(env)}
    if hook := _value(env, "HEALTH_SLACK_WEBHOOK_URL"):
        configured["slack"] = SlackChannel(hook)
    raw = _value(env, "HEALTH_ALERT_CHANNELS")
    names = (
        [name.strip() for name in raw.split(",") if name.strip()]
        if raw
        else [name for name in SETTINGS if name in configured]
    )
    if not names:
        raise ValueError(
            "no health alert channel is set: set HEALTH_ALERT_EMAIL_TO and/or"
            " HEALTH_SLACK_WEBHOOK_URL (or ntfy, Discord)"
        )
    production = env.get("KESTREL_ENV", "").strip() == "production"
    for name in names:
        if name not in SETTINGS:
            raise ValueError(
                "unknown HEALTH_ALERT_CHANNELS entry (use slack, email, ntfy or discord)"
            )
        if name not in configured:
            raise ValueError(f"{name} requires {SETTINGS[name]}")
        # An outbox driver records a send that never leaves the host, so "first" would never
        # fall back: refuse it where alerts are meant to be real.
        driver = {"slack": "SLACK_DRIVER", "email": "EMAIL_DRIVER"}.get(name)
        if production and driver and (_value(env, driver) or "outbox") == "outbox":
            raise ValueError(f"{name} health alerts need {driver} set to a real driver")
    return [configured[name] for name in dict.fromkeys(names)], delivery
