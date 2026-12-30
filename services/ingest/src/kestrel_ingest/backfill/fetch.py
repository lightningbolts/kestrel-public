"""A polite HTTP fetcher (AGENTS.md rules 12 and 13).

- Sends `Kestrel/<version> (+https://<KESTREL_BOT_DOMAIN>/bot; <SCRAPER_CONTACT_EMAIL>)`.
  Both variables must be set: a fetch without a contact address is refused.
- Reads each host's robots.txt once, by RFC 9309 (`kestrel_ingest.robots`, decision 0314), and
  refuses a disallowed URL.
- Waits at least 1 second between requests to one host, or the robots.txt crawl delay if longer.

Tests never construct a Fetcher: rule 14 says a test never calls a live source.
"""

from __future__ import annotations

import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from kestrel_ingest import __version__, robots

MIN_INTERVAL = 1.0


def user_agent() -> str:
    domain = os.environ.get("KESTREL_BOT_DOMAIN", "").strip()
    email = os.environ.get("SCRAPER_CONTACT_EMAIL", "").strip()
    if not domain or not email:
        raise RuntimeError("set KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL before fetching")
    return f"Kestrel/{__version__} (+https://{domain}/bot; {email})"


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    media_type: str | None
    body: bytes


class Fetcher:
    def __init__(self, timeout: float = 120.0):
        self.ua = user_agent()
        self.timeout = timeout
        self._last: dict[str, float] = {}
        self._robots: dict[str, robots.RobotsTxt] = {}

    def _wait(self, host: str, delay: float) -> None:
        last = self._last.get(host)
        if last is not None:
            pause = delay - (time.monotonic() - last)
            if pause > 0:
                time.sleep(pause)
        self._last[host] = time.monotonic()

    def _robots_for(self, scheme: str, host: str) -> robots.RobotsTxt:
        if host not in self._robots:
            req = urllib.request.Request(
                f"{scheme}://{host}/robots.txt", headers={"User-Agent": self.ua}
            )
            self._wait(host, MIN_INTERVAL)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    parser = robots.parse(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as err:
                # 401 and 403 disallow everything, another 4xx (no robots.txt) allows
                # everything, and a 5xx disallows (RFC 9309 2.3.1.4), as before.
                allow = 400 <= err.code < 500 and err.code not in (401, 403)
                parser = robots.RobotsTxt.allow_all() if allow else robots.RobotsTxt.disallow_all()
            self._robots[host] = parser
        return self._robots[host]

    def get(self, url: str) -> Response:
        parts = urlparse(url)
        host = parts.netloc
        robots = self._robots_for(parts.scheme, host)
        if not robots.can_fetch(self.ua, url):
            raise PermissionError(f"robots.txt disallows {url}")
        crawl_delay = robots.crawl_delay(self.ua)
        self._wait(host, max(MIN_INTERVAL, float(crawl_delay or 0)))
        req = urllib.request.Request(url, headers={"User-Agent": self.ua})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = resp.read()
            media = resp.headers.get_content_type()
            return Response(resp.geturl(), resp.status, media, body)
