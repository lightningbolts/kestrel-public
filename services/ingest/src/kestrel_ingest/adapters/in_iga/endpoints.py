"""The IGA API (`api.iga.in.gov`) and Indiana's legislature-issued key (K-127, decision 0163).

Every call needs the key in the `x-api-key` header, robots.txt included (decision 0076). The
key is a free key the Indiana General Assembly issues to anyone who asks (AGENTS.md rule 1,
decision 0045), stored only as the `INDIANA_API_KEY` GitHub secret. On the worker the deploy
writes it to the Open States key file (`/var/lib/kestrel/openstates-keys.env`), so the runner
reads the variable first and that file second. A missing key skips the state.

The endpoints here are the ones the pinned Open States Indiana scraper already reads in
production (`OPENSTATES_SCRAPERS_SHA` 7760a72f, read for its URLs and field names only; nothing
is imported or copied, rule 22). The API's documentation (`docs.api.iga.in.gov`) is a script
app whose robots.txt answers 403, so it was not read; decision 0163 lists what is unverified.

`IgaHttp` sends the key only to `api.iga.in.gov`, only over verified TLS, and never follows a
redirect there (urllib would carry the header to the new host). The key never appears in a URL,
so no raw object row, error or log line can hold it.
"""

from __future__ import annotations

import os
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from kestrel_ingest import robots
from kestrel_ingest.http import PoliteClient, Response, RobotsDisallowed, RobotsUnavailable

API_HOST = "api.iga.in.gov"
API = f"https://{API_HOST}"
KEY_VAR = "INDIANA_API_KEY"
KEYS_FILE_VAR = "OPENSTATES_KEYS_FILE"
KEYS_FILE = "/var/lib/kestrel/openstates-keys.env"
MAX_PAGES = 200  # a listing longer than this is a pagination loop, not a session


def session_root(session: str) -> str:
    """`/{session}`: the session's name ('First Regular Session 125th General Assembly')."""
    return f"{API}/{session}"


def bills(session: str) -> str:
    """Every bill and resolution of a session: `{"items": [{billName, displayName, link,
    type}], "nextLink": ...}`."""
    return f"{API}/{session}/bills"


def meetings(session: str) -> str:
    """The session's committee meetings, the source of the day's agendas (unverified shape)."""
    return f"{API}/{session}/meetings"


def calendars(session: str) -> str:
    """The session's floor calendars. Not in the scraper's resource list; unverified."""
    return f"{API}/{session}/calendars"


def absolute(link: str) -> str:
    """An API `link` ('/2027/bills/hb1001') as a URL."""
    return urljoin(API + "/", link)


def next_page(link: str) -> str:
    """A listing's `nextLink` as a URL. The scraper drops `per_page=50` from it because the
    API's paging misbehaves with it; so do we."""
    parts = urlsplit(absolute(link))
    query = [(k, v) for k, v in parse_qsl(parts.query) if not (k == "per_page" and v == "50")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def general_assembly(year: int) -> int:
    """The General Assembly that sits in a year: 2025 and 2026 are the 124th."""
    return (year - 1) // 2 - 888


def version_pdf(year: int, origin: str, resolution: bool, bill_name: str, print_name: str) -> str:
    """A version's PDF on the public site, with no key: a stable URL for core.bill_versions and
    the text worker. 'https://iga.in.gov/pdf-documents/125/2027/house/bills/HB1001/
    HB1001.01.INTR.pdf'."""
    kind = "resolutions" if resolution else "bills"
    return (
        f"https://iga.in.gov/pdf-documents/{general_assembly(year)}/{year}/{origin}/{kind}/"
        f"{bill_name}/{print_name}.pdf"
    )


# --- the key --------------------------------------------------------------------------------------


def api_key(env: dict[str, str] | None = None) -> str | None:
    """The key from the environment, else from the Open States key file. Read as text: the
    file is never sourced, and its other lines are ignored."""
    env = dict(os.environ) if env is None else env
    value = env.get(KEY_VAR, "").strip()
    if value:
        return value
    path = Path(env.get(KEYS_FILE_VAR, KEYS_FILE))
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        name, sep, found = line.partition("=")
        if sep and name.strip() == KEY_VAR and found.strip():
            return found.strip()
    return None


def redact(text: str, key: str) -> str:
    return text.replace(key, "<key>") if key else text


class KeyRejected(Exception):
    """The API refused the key (HTTP 401 or 403)."""


class RedirectRefused(Exception):
    """The API answered a redirect. The keyed request is not followed (decision 0076)."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str):  # type: ignore[no-untyped-def]
        raise RedirectRefused(f"{req.full_url}: HTTP {code} to {urlsplit(newurl).netloc}")


Opener = Callable[[urllib.request.Request, float], Any]


def _default_opener() -> Opener:
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    return lambda request, timeout: opener.open(request, timeout=timeout)


class IgaHttp(PoliteClient):
    """PoliteClient with the key for `api.iga.in.gov`: same pacing, User-Agent and robots.txt
    rules, plus `x-api-key` and `Accept: application/json` on every request to that host,
    robots.txt included. A 401 or 403 on robots.txt disallows the whole host, as the Open States
    wrapper does (decisions 0045 and 0076). Other hosts go through PoliteClient unchanged."""

    def __init__(
        self,
        user_agent: str,
        key: str,
        min_interval: float = 1.0,
        timeout: float = 60.0,
        opener: Opener | None = None,
    ) -> None:
        super().__init__(user_agent, min_interval, timeout)
        self.key = key
        self._open = opener or _default_opener()

    def _keyed_get(self, url: str) -> Response:
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname != API_HOST:
            raise ValueError(f"the key goes only to {API} over TLS: {url}")
        self._wait(API_HOST)
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "x-api-key": self.key,
        }
        request = urllib.request.Request(url, headers=headers)
        try:
            with self._open(request, self.timeout) as resp:
                return Response(url, resp.status, resp.headers.get_content_type(), resp.read())
        except urllib.error.HTTPError as err:
            return Response(url, err.code, err.headers.get_content_type(), err.read())
        except RedirectRefused:
            raise
        except Exception as e:  # the message never holds the header, but be sure
            raise OSError(f"{type(e).__name__}: {redact(str(e), self.key)}") from None

    def allowed(self, url: str) -> bool:
        if urlsplit(url).hostname != API_HOST:
            return super().allowed(url)
        if API_HOST not in self._robots:
            resp = self._keyed_get(f"{API}/robots.txt")
            if resp.status in (401, 403):
                rules = robots.RobotsTxt.disallow_all()
            elif resp.status >= 500:
                raise RobotsUnavailable(f"{API}/robots.txt returned {resp.status}; try later")
            elif resp.status >= 400:
                rules = robots.RobotsTxt.allow_all()  # no robots.txt: everything is allowed
            else:
                rules = robots.parse(resp.body.decode("utf-8", "replace"))
                delay = rules.crawl_delay(self.user_agent)
                if delay is not None and delay > self.min_interval:
                    self._intervals[API_HOST] = delay
            self._robots[API_HOST] = rules
        found = self._robots[API_HOST]
        return found is None or found.can_fetch(self.user_agent, url)

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        accept_gzip: bool = False,
        headers: Mapping[str, str] | None = None,
        max_bytes: int | None = None,  # not applied to the keyed host, whose answers are small
    ) -> Response:
        if urlsplit(url).hostname != API_HOST:
            return super().get(
                url,
                etag=etag,
                last_modified=last_modified,
                accept_gzip=accept_gzip,
                headers=headers,
                max_bytes=max_bytes,
            )
        if not self.allowed(url):
            raise RobotsDisallowed(url)
        resp = self._keyed_get(url)
        if resp.status in (401, 403):
            raise KeyRejected(f"{url}: HTTP {resp.status}")
        return resp
