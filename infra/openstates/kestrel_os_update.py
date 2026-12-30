"""Runs openstates-core's `os-update` under Kestrel's crawl rules (AGENTS.md rules 12 and 13).

This file lives in infra/openstates/, the only place that may import Open States code (rule 22).
It runs inside the scraper image and is never imported by a Kestrel package.

Before the scraper starts, every HTTP request made through `requests` (scrapelib's Scraper is a
requests.Session, and the Washington scraper's other calls use requests directly) is changed so:

* It sends `Kestrel/<version> (+https://<KESTREL_BOT_DOMAIN>/bot; <SCRAPER_CONTACT_EMAIL>)`. The
  run refuses to start without both values. No address is written into the image.
* It obeys each host's robots.txt, read once per host with the same User-Agent, by RFC 9309
  (`kestrel_robots.py`, a byte-identical copy of `kestrel_ingest/robots.py`, decision 0314;
  the standard library's parser misread the Oklahoma, Colorado and Puerto Rico files). Hosts in
  KESTREL_ROBOTS_EXCEPTIONS (comma-separated, empty by default) skip the check; each one needs
  an owner decision in docs/decisions/. A disallowed URL raises
  RobotsDisallowed, which is not a requests error, so scrapelib does not retry it.
* It waits so one host gets at most one request per KESTREL_MIN_INTERVAL seconds (at least 1).
* Indiana's API host answers robots.txt with 403 "Invalid API key" unless the request carries
  the key, so in an Indiana run the robots.txt read sends the key the way the scraper does
  (ROBOTS_KEYS, decision 0076), over verified TLS only. The rules it answers with are obeyed
  like any other host's, and a 401 or 403 still disallows everything. That read never follows a
  redirect, so the key cannot go to another host or over plain HTTP.
* In a run for a state whose legislature issues an API key (KEYED_STATES, decision 0045), it
  verifies TLS on every request, whatever the scraper passes. The pinned DC, New York, and
  Virginia scrapers send `verify=False`, which would let anyone on the network path read the
  key and change the data. Their hosts serve complete certificate chains. Other states keep the
  scraper's own setting: several of their hosts (Alaska, Connecticut, Illinois, Ohio, Oklahoma)
  serve incomplete chains, and they send no key.

Usage (the image's entrypoint passes the arguments through):
    python kestrel_os_update.py or bills votes --scrape --import --datadir /data
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import requests

# kestrel_robots.py sits next to this file, in the image and in the repo.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kestrel_robots  # noqa: E402

ROBOTS_AGENT = "Kestrel"
KEYED_STATES = frozenset({"dc", "in", "ny", "va"})
# Hosts whose robots.txt needs the legislature's key: state -> {host: (variable, header)}.
ROBOTS_KEYS = {"in": {"api.iga.in.gov": ("INDIANA_API_KEY", "x-api-key")}}


class RobotsDisallowed(Exception):
    pass


def user_agent() -> str:
    version = os.environ.get("KESTREL_VERSION", "0.0.0").strip() or "0.0.0"
    domain = os.environ.get("KESTREL_BOT_DOMAIN", "").strip()
    email = os.environ.get("SCRAPER_CONTACT_EMAIL", "").strip()
    if not domain or not email:
        sys.exit(
            "set KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL before a run (AGENTS.md rule 13)"
        )
    return f"Kestrel/{version} (+https://{domain}/bot; {email})"


class Rules:
    def __init__(
        self,
        agent: str,
        exceptions: set[str],
        interval: float,
        verify_tls: bool = False,
        robots_headers: dict[str, dict[str, str]] | None = None,
    ) -> None:
        self.agent = agent
        # Extra headers for a host's robots.txt read; sent only over verified TLS.
        self.robots_headers = (robots_headers or {}) if verify_tls else {}
        self.exceptions = exceptions
        self.verify_tls = verify_tls
        self.interval = max(1.0, interval)
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._robots: dict[str, kestrel_robots.RobotsTxt] = {}

    def wait(self, host: str) -> None:
        with self._lock:
            now = time.monotonic()
            target = max(now, self._last.get(host, 0.0) + self.interval)
            self._last[host] = target
            pause = target - now
        if pause > 0:
            time.sleep(pause)

    def robots(self, send: Any, session: Any, scheme: str, netloc: str, host: str) -> Any:
        key = f"{scheme}://{netloc}"
        if key not in self._robots:
            self.wait(host)
            # A read that carries a key never follows a redirect: requests keeps custom headers
            # on a redirect, even to another host or to plain HTTP.
            extra = self.robots_headers.get(host, {})
            try:
                r = send(
                    session,
                    "GET",
                    f"{key}/robots.txt",
                    headers={"User-Agent": self.agent, **extra},
                    timeout=60,
                    allow_redirects=not extra,
                    **({"verify": True} if self.verify_tls else {}),
                )
                status, text = r.status_code, r.text
            except requests.RequestException as exc:
                raise RobotsDisallowed(f"cannot read {key}/robots.txt: {exc!r}") from exc
            if extra and 300 <= status < 400:
                raise RobotsDisallowed(
                    f"{key}/robots.txt redirected ({status}); not following it with the key"
                )
            # 401 or 403 disallows all, other 4xx allows all, 5xx stops the run (RFC 9309).
            if status in (401, 403):
                parser = kestrel_robots.RobotsTxt.disallow_all()
            elif 400 <= status < 500:
                parser = kestrel_robots.RobotsTxt.allow_all()
            elif status >= 500:
                raise RobotsDisallowed(f"{key}/robots.txt returned {status}; try later")
            else:
                parser = kestrel_robots.parse(text)
            self._robots[key] = parser
            print(f"kestrel: robots.txt {key}: {status}", file=sys.stderr, flush=True)
        return self._robots[key]


def robots_headers(state: str) -> dict[str, dict[str, str]]:
    """The key headers for the state's robots.txt reads, from the environment; a host whose key
    is unset gets none (its robots.txt then answers 403 and the run stops)."""
    out = {}
    for host, (var, header) in ROBOTS_KEYS.get(state, {}).items():
        value = os.environ.get(var, "").strip()
        if value:
            out[host] = {header: value}
    return out


def install(rules: Rules) -> None:
    send = requests.Session.request

    def request(self: Any, method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme in ("http", "https") and host not in rules.exceptions:
            robots = rules.robots(send, self, parts.scheme, parts.netloc, host)
            if not robots.can_fetch(ROBOTS_AGENT, url):
                raise RobotsDisallowed(f"robots.txt disallows {url}")
        headers = dict(kwargs.pop("headers", None) or {})
        headers["User-Agent"] = rules.agent
        if rules.verify_tls:
            kwargs["verify"] = True
        rules.wait(host)
        return send(self, method, url, *args, headers=headers, **kwargs)

    requests.Session.request = request  # type: ignore[method-assign]
    # Scrapers that call requests.get() go through a Session too.


def main() -> int:
    exceptions = {
        h.strip().lower()
        for h in os.environ.get("KESTREL_ROBOTS_EXCEPTIONS", "").split(",")
        if h.strip()
    }
    state = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    rules = Rules(
        user_agent(),
        exceptions,
        float(os.environ.get("KESTREL_MIN_INTERVAL", "1")),
        verify_tls=state in KEYED_STATES,
        robots_headers=robots_headers(state),
    )
    install(rules)
    print(
        f"kestrel: User-Agent {rules.agent}; robots exceptions {sorted(exceptions)};"
        f" TLS verified on every request: {rules.verify_tls}",
        file=sys.stderr,
        flush=True,
    )

    from openstates.cli.update import main as os_update  # GPL zone: infra/openstates only

    sys.argv = ["os-update", *sys.argv[1:]]
    return int(os_update())


if __name__ == "__main__":
    sys.exit(main())
