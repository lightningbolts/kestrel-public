"""A polite HTTP client for ingestion (AGENTS.md rules 12 and 13, spec section 2).

* One request per second per host by default, across every worker process on the server. The
  text worker and the BILLSTATUS poller both fetch from govinfo.gov under different cron locks,
  so each process also takes a per-host file lock in KESTREL_RATE_DIR (default
  /tmp/kestrel-rate) and spaces its request from the last one any process sent (decision 0046).
  If the directory cannot be used, the process falls back to its own spacing.
* With KESTREL_SHARED_PACING=1 (infra/worker/run.sh sets it), the spacing is shared through the
  database instead, so the worker server and the archbox together keep one request per second
  per host (decision 0079). Each request reserves the host's next free slot in
  ingest.host_pacing with one statement and sleeps until it. If the database cannot be used, the
  process falls back to the file lock at twice the interval, so two machines together still stay
  within the limit. On the session pooler the pacing connection is closed once it has gone
  unused for `PACING_IDLE_SECONDS`, and opened again by the next request, so a process that has
  stopped fetching does not keep a second pooler connection (K-232, decision 0310). On the
  transaction pooler an idle connection holds no server connection, so it is kept (K-287,
  decision 0365). Each slot is padded by the reservation's own database round trip, measured
  (`_margin`), not by a fixed quarter second: the pad covers the reply's way back, which is what
  can bring two requests closer than the interval.
* Threads wait for their own host only: each host has its own lock, so a thread pacing a
  30-second Crawl-delay does not hold up a thread that fetches from another host.
* A host the owner approved for a faster pace has its own rate in `HOST_RATES`, with the decision
  that records the approval (decision 0327: the NY Senate's Open Legislation API at 9 requests a
  second, under the key's limit of 10). Every other host keeps one request a second. A
  `Crawl-delay` still wins where it is longer, and `KESTREL_HOST_RATES` (`host=rate,...`) may only
  lower an approved rate, never raise one or speed up any other host.
* Every request sends the Kestrel User-Agent.
* A conditional GET (`etag`, `last_modified`) sends If-None-Match and If-Modified-Since, and an
  unchanged file answers 304 with no body, so a fast adapter can poll a large file often (decision
  0149). `head` sends a HEAD for sources whose files carry only Last-Modified.
* `FtpClient` fetches from anonymous FTP sites (the Texas and Connecticut legislatures) with the
  same per-host pacing. FTP has no User-Agent header or robots.txt, so the client sends the rule 13
  string with CLNT and the contact address as the anonymous password.
* HTTPS connections are kept open per host between requests (`kestrel_ingest.keepalive`), and a
  request offers gzip unless it is conditional or the caller asked for the raw gzip body; a
  gzipped answer is decoded, so the body is byte for byte what an uncompressed answer gives and
  SHA-256 and change detection do not move (decision 0365). Redirects are followed as urllib did.
* robots.txt is read once per host and obeyed, except for hosts the owner has listed in
  ROBOTS_EXCEPTIONS with a decision file that explains why. It is read by RFC 9309
  (`kestrel_ingest.robots`, decision 0314), not by the standard library's parser, which misread
  the Oklahoma, Colorado and Puerto Rico files. A 4xx answer (no robots.txt) allows everything;
  a 5xx answer or no answer disallows everything for now: the request fails with
  `RobotsUnavailable`, a network error the job retries, and robots.txt is asked again after
  ROBOTS_RETRY_SECONDS. A `Crawl-delay` longer than the client's interval becomes that host's
  interval (legislature.vermont.gov asks for 30 seconds, decision 0098). The delay is read from
  the same groups as the rules, all of them: ilga.gov puts its `Crawl-delay: 10` in a second
  `User-agent: *` group (decision 0188). When KESTREL_RATE_DIR is set (infra/worker/run.sh sets
  it), a robots.txt answer (2xx or 4xx) is also kept on disk for ROBOTS_CACHE_SECONDS, 24 hours
  at most (RFC 9309 2.4), so each process start does not ask again. A 5xx or a failed fetch is
  never kept, so it still fails closed.
* A host that leaves an intermediate certificate out of its TLS handshake is verified with that
  intermediate added (`kestrel_ingest.tls`), still up to a system root (ilga.gov, decision 0188).

The client uses only the standard library, so it adds no dependency.
"""

from __future__ import annotations

import fcntl
import ftplib
import gzip
import json
import os
import re
import socket
import string
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlsplit

from kestrel_ingest import __version__, keepalive, robots
from kestrel_ingest.tls import context_for

# Hosts whose robots.txt the owner decided does not apply to our use, with the decision file.
ROBOTS_EXCEPTIONS = {
    # robots.txt is "Disallow: /" for every agent, but the host is the Legislature's documented
    # public web service for programs (spec section 2).
    "wslwebservices.leg.wa.gov": "docs/decisions/0003-k05-washington-fast-adapter.md",
    # robots.txt disallows the API paths for every agent, but each host is a documented public
    # geocoding API whose usage policy allows our use. Used here only to record the address
    # suggestion fixtures; the web app calls them at request time (decision 0133).
    "photon.komoot.io": "docs/decisions/0133-address-suggestions.md",
    "nominatim.openstreetmap.org": "docs/decisions/0133-address-suggestions.md",
}

_STATUTE_RATES = "docs/decisions/0677-faster-statute-hosts.md"

# Hosts the owner approved for more than one request a second (rule 12), in requests a second,
# with the decision that records the approval. The rate is the host's total across every process
# and machine that shares the pacing.
HOST_RATES: dict[str, tuple[float, str]] = {
    # The NY Senate's Open Legislation API allows 10 requests a second and 4 at once per key; the
    # owner approved about 9 on 2026-11-29, keeping a buffer. The keyless bill PDFs on the same
    # host share the one host slot, so the host's total stays at 9.
    "legislation.nysenate.gov": (9.0, "docs/decisions/0327-ny-api-rate-and-bulk-text.md"),
    # State code sites whose robots.txt sets no Crawl-delay (or that have none); the owner
    # approved a faster pace for the statute fetch on 2026-12-08. A Crawl-delay still wins.
    "mca.legmt.gov": (4.0, _STATUTE_RATES),
    "legis.la.gov": (4.0, _STATUTE_RATES),
    "webserver.rilegislature.gov": (4.0, _STATUTE_RATES),
    "www.ksrevisor.gov": (4.0, _STATUTE_RATES),
    "malegislature.gov": (4.0, _STATUTE_RATES),
    "apps.legislature.ky.gov": (4.0, _STATUTE_RATES),
    "mgaleg.maryland.gov": (4.0, _STATUTE_RATES),
    "docs.legis.wisconsin.gov": (4.0, _STATUTE_RATES),
    "www.oregonlegislature.gov": (4.0, _STATUTE_RATES),
}


def host_rates(env: Mapping[str, str] | None = None) -> dict[str, float]:
    """The approved rates, each lowered by `KESTREL_HOST_RATES` (`host=rate,...`) when that
    asks for less. A host it names that has no approved rate, or a higher or unreadable rate,
    is ignored: the variable can slow a host down, never speed one up."""
    rates = {host: rate for host, (rate, _) in HOST_RATES.items()}
    raw = (os.environ if env is None else env).get("KESTREL_HOST_RATES", "")
    for item in raw.split(","):
        host, sep, value = item.partition("=")
        host = host.strip().lower()
        if not sep or host not in rates:
            continue
        try:
            rate = float(value)
        except ValueError:
            continue
        if 0 < rate < rates[host]:
            rates[host] = rate
    return rates


# Used only to record test fixtures before the product domain and contact address exist
# (decision 0003). Live runs build the full rule 13 string from the environment.
FIXTURE_RECORDING_USER_AGENT = f"Kestrel/{__version__} (+https://github.com/lightningbolts/kestrel)"


def _rate_dir() -> str:
    return os.environ.get("KESTREL_RATE_DIR", "/tmp/kestrel-rate")


def _wait_shared(host: str, min_interval: float, send: Callable[[], None] | None = None) -> bool:
    """Space a request to `host` from the last one any process on this server sent.

    Each host has a file holding the wall-clock time of its last request. A process holds an
    exclusive lock on the file while it waits, so the processes take turns. Returns False when
    the file cannot be used, and the caller then spaces requests on its own.

    With `send`, the request goes out while the lock is still held and the file records when
    it went, not when its turn came: a process paused between its turn and its send (a loaded
    machine) would otherwise send late, close behind the next process's request (K-705). An
    error from `send` is raised as it is, after the time is recorded.
    """
    name = re.sub(r"[^A-Za-z0-9.-]", "_", host) or "_"
    try:
        os.makedirs(_rate_dir(), exist_ok=True)
        fd = os.open(os.path.join(_rate_dir(), name), os.O_RDWR | os.O_CREAT, 0o660)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        raw = os.pread(fd, 64, 0).decode("ascii", "replace").strip()
        try:
            last = float(raw)
        except ValueError:
            last = 0.0
        wait = last + min_interval - time.time()
        if wait > 0:
            time.sleep(min(wait, min_interval))
    except OSError:
        os.close(fd)
        return False
    failure: BaseException | None = None
    try:
        if send is not None:
            try:
                send()
            except BaseException as e:  # noqa: BLE001 - raised below, once the time is kept
                failure = e
        stamp = f"{time.time():.6f}".encode()
        os.ftruncate(fd, 0)
        os.pwrite(fd, stamp, 0)
    except OSError:
        pass  # the request went (or failed); a stale stamp only shortens one later wait
    finally:
        os.close(fd)  # closing the file releases the lock
    if failure is not None:
        raise failure
    return True


# One autocommit connection per process for the shared pacing, opened on first use. A request
# slot is reserved in its own statement, outside any job transaction.
_pacing: Any = None
_pacing_lock = threading.Lock()
_pacing_used = 0.0  # time.monotonic() of the last reservation
_reaper: threading.Thread | None = None
# A pacing connection unused this long is closed (decision 0310). Requests to one host come a
# second apart, so a fetching process keeps it; one that stopped fetching gives it back.
PACING_IDLE_SECONDS = 5.0


def _close_idle_pacing(now: float | None = None) -> bool:
    """Close the pacing connection when it has gone unused for PACING_IDLE_SECONDS. True when
    it closed one. A connection on the transaction pooler is kept: idle, it holds no server
    connection (decision 0365)."""
    global _pacing
    with _pacing_lock:
        now = time.monotonic() if now is None else now
        if _pacing is None or now - _pacing_used < PACING_IDLE_SECONDS:
            return False
        if getattr(_pacing, "transaction_pooled", False) is True:
            return False
        try:
            _pacing.close()
        except Exception:  # noqa: BLE001, S110 - a dead connection is closed already
            pass
        _pacing = None
        return True


def _reap() -> None:
    while True:
        time.sleep(PACING_IDLE_SECONDS / 2)
        _close_idle_pacing()


def _start_reaper() -> None:
    """Once per process (under _pacing_lock): the daemon thread that closes an idle pacing
    connection."""
    global _reaper
    if _reaper is None or not _reaper.is_alive():
        _reaper = threading.Thread(target=_reap, name="pacing-reaper", daemon=True)
        _reaper.start()


# The pad on each reserved slot (decision 0079, measured since decision 0365). A worker sleeps
# from when the reservation's reply reaches it, so its request goes out late by the reply's way
# back, which is shorter than the reservation's round trip. A slot's pad is the longest round
# trip of this process's last `_RTT_SAMPLES` reservations, between _MARGIN_MIN and _DB_MARGIN;
# before the first reply it is _DB_MARGIN. Over the transaction pooler (10 to 80 ms a round trip)
# that keeps a host at about 0.93 requests a second, not the fixed pad's 0.8.
_DB_MARGIN = 0.25
_MARGIN_MIN = 0.02
_RTT_SAMPLES = 16
_rtts: deque[float] = deque(maxlen=_RTT_SAMPLES)


def _margin() -> float:
    if not _rtts:
        return _DB_MARGIN
    return min(_DB_MARGIN, max(_MARGIN_MIN, max(_rtts)))


_RESERVE = (
    "insert into ingest.host_pacing as h (host, next_at)"
    " values (%s, clock_timestamp() + make_interval(secs => %s))"
    " on conflict (host) do update"
    " set next_at = greatest(h.next_at, clock_timestamp()) + make_interval(secs => %s)"
    " returning extract(epoch from (h.next_at - clock_timestamp()))::float8 - %s"
)


def _pacing_url() -> str | None:
    if os.environ.get("KESTREL_SHARED_PACING") != "1":
        return None
    return os.environ.get("KESTREL_NORMALIZER_DATABASE_URL") or os.environ.get(
        "KESTREL_INGEST_DATABASE_URL"
    )


def _wait_db(host: str, min_interval: float, margin: float | None = None) -> bool:
    """Reserve the host's next free slot in ingest.host_pacing, shared by every machine, and
    sleep until it. Returns False when shared pacing is off or the database cannot be used.
    `margin` pads each slot (below); None measures it (`_margin`)."""
    global _pacing, _pacing_used
    url = _pacing_url()
    if url is None:
        return False
    with _pacing_lock:
        try:
            _pacing_used = time.monotonic()
            if _pacing is None:
                from kestrel_ingest.db import connect  # pg8000 loads only when pacing is on

                _pacing = connect(url)
                _pacing.autocommit = True
                if getattr(_pacing, "transaction_pooled", False) is not True:
                    _start_reaper()
            cur = _pacing.cursor()
            # Each slot is padded (see _margin): a worker sleeps from when the reply reaches it,
            # so a slow reply for one slot and a fast one for the next could otherwise bring two
            # requests closer than the interval. A host with an approved rate gets no padding:
            # its rate already keeps a buffer under the host's own limit (decision 0327).
            step = min_interval + (_margin() if margin is None else margin)
            sent = time.monotonic()
            cur.execute(_RESERVE, (host, step, step, step))
            wait = float(cur.fetchone()[0])
            _rtts.append(time.monotonic() - sent)
        except Exception:
            try:
                if _pacing is not None:
                    _pacing.close()
            except Exception:
                pass
            _pacing = None
            return False
    if wait > 0:
        time.sleep(wait)
    return True


# The connections PoliteClient keeps open between requests, one set per process (decision 0365).
POOL = keepalive.Pool()
_REDIRECTS = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 10  # as urllib's HTTPRedirectHandler


class _Answer:
    """`_urlopen`'s answer: the parts of urllib's response that PoliteClient reads."""

    def __init__(self, reply: keepalive.Reply, url: str = "") -> None:
        self.url = url  # the address that answered, after any redirect
        self.status = reply.status
        self.headers = reply.headers
        self._body = reply.body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        return None


# A name lookup that fails for a moment: the Pennsylvania Legislature's DNS answered no address
# for www.palegis.us now and then on 2026-11-29 (EAI_NODATA), and each one failed a whole run.
# Nothing reached the server, so a pause and a second lookup keeps the per-host pacing (decision
# 0371). A lookup that still fails after these pauses is raised as before.
DNS_RETRY_SECONDS = (5.0, 30.0)


def _lookup_failed(err: urllib.error.URLError) -> bool:
    return not isinstance(err, urllib.error.HTTPError) and isinstance(err.reason, socket.gaierror)


def _open(request: urllib.request.Request, timeout: float, **extra: Any) -> _Answer:
    """`_urlopen`, asked again after a pause when the host name did not resolve."""
    for pause in DNS_RETRY_SECONDS:
        try:
            return _urlopen(request, timeout=timeout, **extra)
        except urllib.error.URLError as err:
            if not _lookup_failed(err):
                raise
            time.sleep(pause)
    return _urlopen(request, timeout=timeout, **extra)


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, parts.hostname or "", port


def _urlopen(
    request: urllib.request.Request,
    timeout: float,
    context: Any = None,
    max_bytes: int | None = None,
) -> _Answer:
    """`urllib.request.urlopen` on kept-open connections (`POOL`). Redirects are followed as
    urllib follows them: a GET or HEAD on any of 301, 302, 303, 307 and 308, a POST on 301 to
    303 as a GET with no body, at most MAX_REDIRECTS, with the request's headers except its
    content headers, and without its Cookie once a redirect leaves the origin (scheme, host and
    port) it was meant for. Every other status is returned, not raised."""
    url = request.full_url
    method = request.get_method()
    data = request.data if isinstance(request.data, bytes) else None
    headers = dict(request.header_items())
    capped: dict[str, Any] = {} if max_bytes is None else {"max_bytes": max_bytes}
    for _ in range(MAX_REDIRECTS + 1):
        reply = POOL.request(
            method, url, body=data, headers=headers, timeout=timeout, context=context, **capped
        )
        location = reply.headers.get("Location") or reply.headers.get("URI")
        follow = reply.status in _REDIRECTS and (
            method in ("GET", "HEAD") or (reply.status in (301, 302, 303) and method == "POST")
        )
        if not follow or not location:
            return _Answer(reply, url)
        before = url
        url = urljoin(url, quote(location, encoding="iso-8859-1", safe=string.punctuation))
        if urlsplit(url).scheme not in ("http", "https"):
            return _Answer(reply, before)
        if _origin(url) != _origin(before):
            headers = {k: v for k, v in headers.items() if k.lower() != "cookie"}
        method = "HEAD" if method == "HEAD" else "GET"
        data = None
        headers = {
            k: v for k, v in headers.items() if k.lower() not in ("content-length", "content-type")
        }
        host = urlsplit(url).hostname or ""
        context = context_for(host) if urlsplit(url).scheme == "https" else None
    raise urllib.error.HTTPError(url, 310, "too many redirects", reply.headers, None)


class RobotsDisallowed(Exception):
    pass


class RobotsUnavailable(OSError):
    """robots.txt answered 5xx: RFC 9309 says to assume everything is disallowed. It is an
    OSError, so a job treats it as a network error and tries again later (decision 0314)."""


# How long a host whose robots.txt answered 5xx is refused before robots.txt is asked again.
ROBOTS_RETRY_SECONDS = 600.0
# How long a robots.txt answer kept on disk is used (RFC 9309 2.4: not more than 24 hours).
ROBOTS_CACHE_SECONDS = 24 * 3600.0


def _robots_cache_path(robots_url: str) -> str | None:
    """The disk copy of a robots.txt, under KESTREL_RATE_DIR only when that is set: a test or a
    one-off command that leaves it unset never reads or writes the workers' copies."""
    base = os.environ.get("KESTREL_RATE_DIR")
    if not base:
        return None
    parts = urlsplit(robots_url)
    name = re.sub(r"[^A-Za-z0-9.-]", "_", f"{parts.scheme}_{parts.netloc}")
    return os.path.join(base, "robots", name)


def _robots_cache_read(robots_url: str) -> tuple[int, bytes] | None:
    path = _robots_cache_path(robots_url)
    if path is None:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            held = json.load(f)
        age = time.time() - float(held["fetched_at"])
        status = int(held["status"])
        body = str(held["body"]).encode("utf-8")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not 0 <= age < ROBOTS_CACHE_SECONDS or status >= 500 or held.get("url") != robots_url:
        return None
    return status, body


def _robots_cache_write(robots_url: str, status: int, body: bytes) -> None:
    path = _robots_cache_path(robots_url)
    if path is None or status >= 500:
        return
    held = {
        "url": robots_url,
        "fetched_at": time.time(),
        "status": status,
        "body": body.decode("utf-8", "replace"),
    }
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(held, f)
        os.replace(tmp, path)
    except OSError:
        pass  # the cache saves a request; without it the next start asks again


def crawl_delay(robots_txt: str, user_agent: str) -> float | None:
    """The longest `Crawl-delay` in the groups whose rules apply to this client: every group
    that names it, or else every `*` group (RFC 9309 group selection, decision 0314). ilga.gov's
    robots.txt has its Disallow lines in one `*` group and `Crawl-delay: 10` in another
    (decision 0188), and both count."""
    return robots.parse(robots_txt).crawl_delay(user_agent)


def live_user_agent() -> str:
    """`Kestrel/<version> (+https://<domain>/bot; <contact email>)` from KESTREL_BOT_DOMAIN and
    SCRAPER_CONTACT_EMAIL. A live run refuses to start without both."""
    domain = os.environ.get("KESTREL_BOT_DOMAIN", "").strip()
    email = os.environ.get("SCRAPER_CONTACT_EMAIL", "").strip()
    if not domain or not email:
        raise RuntimeError(
            "set KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL before a live run (AGENTS.md rule 13)"
        )
    return f"Kestrel/{__version__} (+https://{domain}/bot; {email})"


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    media_type: str | None
    body: bytes
    etag: str | None = None  # the ETag header, for a later conditional GET
    last_modified: str | None = None  # the Last-Modified header (FTP: the MDTM time)
    # The Content-Disposition header: the only change marker of a file whose server sends no
    # validators (the Pennsylvania bill history zip names its export time, decision 0225).
    disposition: str | None = None
    # The name=value pairs a 2xx answer set, joined as a Cookie header sends them back: an
    # application that answers a page only inside its session (Tennessee's lobbyist archive,
    # decision 0889). Empty when it set none, or when a redirect led to another origin.
    cookies: str = ""


def _set_cookies(headers: Any) -> str:
    every = getattr(headers, "get_all", None)
    found = every("Set-Cookie") if every else None
    return "; ".join(value.split(";", 1)[0] for value in found or [])


def _header(headers: Any, name: str) -> str | None:
    get = getattr(headers, "get", None)
    value = get(name) if get is not None else None
    return str(value) if value else None


# 429 Too Many Requests (K-686, decision 0680): the least pause before each retry, how long a
# Retry-After may ask us to wait before we give the 429 back instead, and the slowest gap a host
# can be slowed to.
RETRY_429 = (10.0, 30.0, 60.0)
MAX_RETRY_WAIT = 300.0
MAX_SLOWED_GAP = 60.0


def _retry_after(value: str | None) -> float | None:
    """A Retry-After header in seconds: delta-seconds or an HTTP date (RFC 9110 10.2.3)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


class _Paced:
    """Per-host request spacing shared by the HTTP and FTP clients (rule 12)."""

    def __init__(self, user_agent: str, min_interval: float = 1.0, timeout: float = 60.0) -> None:
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.timeout = timeout
        self._last: dict[str, float] = {}
        self._intervals: dict[str, float] = {}  # hosts whose robots.txt asks for a longer gap
        # Hosts that answered 429 Too Many Requests, with the longer gap they get from then on in
        # this process (K-686). An approved fast rate never outruns a host that says slow down.
        self._slowed: dict[str, float] = {}
        self._rates = host_rates()  # hosts approved for a faster pace (decision 0327)
        # One lock per host, held across that host's sleep, so threads for different hosts do
        # not wait on each other (decision 0365). `_lock` only guards the dict.
        self._lock = threading.Lock()
        self._host_locks: dict[str, threading.Lock] = {}

    def _host_lock(self, host: str) -> threading.Lock:
        with self._lock:
            lock = self._host_locks.get(host)
            if lock is None:
                lock = self._host_locks[host] = threading.Lock()
            return lock

    def _own(self, host: str) -> float:
        """The client's gap for `host` before any Crawl-delay: its own, or the host's approved
        rate when that allows a shorter one."""
        rate = self._rates.get(host)
        return self.min_interval if rate is None else min(self.min_interval, 1.0 / rate)

    def interval(self, host: str) -> float:
        """The gap between two requests to `host`: the client's own (or the host's approved
        rate), or the robots.txt Crawl-delay when that is longer."""
        return max(self._own(host), self._intervals.get(host, 0.0), self._slowed.get(host, 0.0))

    def slow_down(self, host: str, retry_after: float | None) -> float:
        """After a 429: double the host's gap (at least 1 second, at most `MAX_SLOWED_GAP`, and
        never under a Retry-After the host sent), and return the gap now in force."""
        gap = max(2 * self.interval(host), 1.0, min(retry_after or 0.0, MAX_SLOWED_GAP))
        self._slowed[host] = min(gap, MAX_SLOWED_GAP)
        return self._slowed[host]

    def _wait(self, host: str, send: Callable[[], None] | None = None) -> None:
        """Wait for `host`'s next turn. With `send`, also send the request in that turn (on the
        file lock, before the turn is passed on; see `_wait_shared`)."""
        gap = self.interval(host)
        margin = 0.0 if host in self._rates and gap < self.min_interval else _margin()
        with self._host_lock(host):
            if gap > 0 and _wait_db(host, gap, margin):
                self._last[host] = time.monotonic()
                if send is not None:
                    send()
                return
            # Without the database, another machine may be fetching from the same host, so the
            # file lock spaces requests at twice the interval (decision 0079).
            local = gap * (2 if _pacing_url() else 1)
            if gap > 0:
                try:
                    shared = (
                        _wait_shared(host, local, send)
                        if send is not None
                        else _wait_shared(host, local)
                    )
                except BaseException:
                    self._last[host] = time.monotonic()  # the request went, and failed
                    raise
                if shared:
                    self._last[host] = time.monotonic()
                    return
            now = time.monotonic()
            wait = self._last.get(host, 0.0) + gap - now
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()
            if send is not None:
                send()


class PoliteClient(_Paced):
    def __init__(
        self,
        user_agent: str,
        min_interval: float = 1.0,
        timeout: float = 60.0,
        *,
        accept: str | None = None,
    ) -> None:
        super().__init__(user_agent, min_interval, timeout)
        self._robots: dict[str, robots.RobotsTxt | None] = {}
        # Hosts whose robots.txt answered 5xx, with time.monotonic() of that answer.
        self._robots_failed: dict[str, float] = {}
        # An Accept header for every request, for a host that refuses a request without one
        # (leg.colorado.gov, K-122). None sends none, as before.
        self.accept = accept
        # Hosts whose gzip answer did not decode: asked uncompressed from then on.
        self._no_gzip: set[str] = set()
        # Whether a 429 that does not say how long to wait is asked again (K-686). A loader that
        # must end its run at a refusal turns it off (decisions 0886 and 0889).
        self.asks_after_429 = True

    def _raw_get(
        self,
        url: str,
        data: bytes | None = None,
        content_type: str | None = None,
        *,
        method: str | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        accept_gzip: bool = False,
        request_headers: Mapping[str, str] | None = None,
        max_bytes: int | None = None,
        _attempt: int = 0,
    ) -> Response:
        host = urlsplit(url).hostname or ""
        self._wait(host)
        headers = {**(request_headers or {}), "User-Agent": self.user_agent}
        # Offer gzip on the wire and decode it here, so the body is what an uncompressed answer
        # gives (decision 0365). Not on a conditional request: some servers give a gzipped
        # answer its own ETag and then never match it, which would turn every 304 into a 200.
        wire_gzip = (
            not accept_gzip
            and method != "HEAD"
            and not etag
            and not last_modified
            and host not in self._no_gzip
            and not any(k.lower() == "accept-encoding" for k in headers)
        )
        if accept_gzip or wire_gzip:
            headers["Accept-Encoding"] = "gzip"
        if self.accept:
            headers["Accept"] = self.accept
        if content_type:
            headers["Content-Type"] = content_type
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        tls = context_for(host) if urlsplit(url).scheme == "https" else None
        extra: dict[str, Any] = {} if tls is None else {"context": tls}
        if max_bytes is not None:
            extra["max_bytes"] = max_bytes
        resp_headers: Any
        try:
            with _open(request, self.timeout, **extra) as resp:
                media = resp.headers.get_content_type()
                body = resp.read()
                status = resp.status
                resp_headers = resp.headers
                answered = getattr(resp, "url", "") or url
        except urllib.error.HTTPError as err:
            media = err.headers.get_content_type()
            body = err.read()
            status = err.code
            resp_headers = err.headers
        if status == 429:
            # Too Many Requests (K-686): slow this host for the rest of the run and ask again,
            # after the Retry-After the host gave or the new gap. A long Retry-After, or one
            # retry too many, returns the 429 to the caller as before.
            retry_after = _retry_after(_header(resp_headers, "Retry-After"))
            gap = self.slow_down(host, retry_after)
            pause = gap if retry_after is None else retry_after
            stated = retry_after is not None or self.asks_after_429
            if stated and _attempt < len(RETRY_429) and pause <= MAX_RETRY_WAIT:
                time.sleep(max(pause, RETRY_429[_attempt]))
                # The pause covers the gap: the retry is not held a second time.
                self._last[host] = time.monotonic() - gap
                return self._raw_get(
                    url,
                    data,
                    content_type,
                    method=method,
                    etag=etag,
                    last_modified=last_modified,
                    accept_gzip=accept_gzip,
                    request_headers=request_headers,
                    max_bytes=max_bytes,
                    _attempt=_attempt + 1,
                )
        if wire_gzip and (_header(resp_headers, "Content-Encoding") or "").lower() == "gzip":
            try:
                body = gzip.decompress(body)
            except (OSError, EOFError, zlib.error):
                self._no_gzip.add(host)  # a broken gzip answer: ask again, uncompressed
                return self._raw_get(
                    url,
                    data,
                    content_type,
                    method=method,
                    request_headers=request_headers,
                    max_bytes=max_bytes,
                )
        if 200 <= status < 300:
            return Response(
                url,
                status,
                media,
                body,
                _header(resp_headers, "ETag"),
                _header(resp_headers, "Last-Modified"),
                _header(resp_headers, "Content-Disposition"),
                _set_cookies(resp_headers) if _origin(answered) == _origin(url) else "",
            )
        # A 304 keeps the validators it was sent when the server repeats none.
        return Response(
            url,
            status,
            media,
            body,
            _header(resp_headers, "ETag") or (etag if status == 304 else None),
            _header(resp_headers, "Last-Modified") or (last_modified if status == 304 else None),
        )

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if host in ROBOTS_EXCEPTIONS:
            return True
        if host not in self._robots:
            failed = self._robots_failed.get(host)
            if failed is not None and time.monotonic() - failed < ROBOTS_RETRY_SECONDS:
                raise RobotsUnavailable(f"{host}/robots.txt answered a server error; try later")
            robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
            held = _robots_cache_read(robots_url)
            if held is None:
                resp = self._raw_get(robots_url)
                held = (resp.status, resp.body)
                if resp.status >= 500:
                    # RFC 9309 2.3.1.4: unreachable, so everything is disallowed until it answers.
                    self._robots_failed[host] = time.monotonic()
                    raise RobotsUnavailable(f"{robots_url} returned {resp.status}; try later")
                _robots_cache_write(robots_url, resp.status, resp.body)
            status, body = held
            self._robots_failed.pop(host, None)
            if status >= 400:
                self._robots[host] = None  # no robots.txt: everything is allowed
            else:
                rules = robots.parse(body.decode("utf-8", "replace"))
                self._robots[host] = rules
                delay = rules.crawl_delay(self.user_agent)
                if delay is not None and delay > self._own(host):
                    self._intervals[host] = delay
        found = self._robots[host]
        return found is None or found.can_fetch(self.user_agent, url)

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        accept_gzip: bool = False,
        headers: Mapping[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> Response:
        """A GET. With `etag` or `last_modified` (from an earlier response) it is conditional:
        an unchanged file answers 304 with an empty body. With `accept_gzip` the server may
        answer gzipped, and the body stays exactly as received (compressed): the caller stores
        it raw and decompresses it to parse (the Ohio legislation list, decision 0231).
        `headers` adds request headers (the Georgia API's bearer token, decision 0045); it never
        replaces the User-Agent. An answer over `max_bytes` is dropped unread and raised as a
        URLError: a server that ignores a Range header sends the whole file (decision 0885)."""
        if not self.allowed(url):
            raise RobotsDisallowed(url)
        return self._raw_get(
            url,
            max_bytes=max_bytes,
            etag=etag,
            last_modified=last_modified,
            accept_gzip=accept_gzip,
            request_headers=headers,
        )

    def head(self, url: str) -> Response:
        """A HEAD: the status and validators with no body, for a file whose server ignores
        conditional GETs (the Virginia LIS CSVs, decision 0149)."""
        if not self.allowed(url):
            raise RobotsDisallowed(url)
        return self._raw_get(url, method="HEAD")

    def post(
        self,
        url: str,
        body: bytes,
        content_type: str,
        *,
        headers: dict[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> Response:
        """A POST, for a page whose list loads by POST (the Minnesota House's roll call list,
        decision 0097). The same robots.txt check, User-Agent, pacing and `max_bytes` as a GET."""
        if not self.allowed(url):
            raise RobotsDisallowed(url)
        return self._raw_get(url, body, content_type, request_headers=headers, max_bytes=max_bytes)


def _contact(user_agent: str) -> str:
    """The contact address in a rule 13 User-Agent, for the anonymous FTP password."""
    m = re.search(r";\s*([^;()\s]+@[^;()\s]+)\)", user_agent)
    return m.group(1) if m else "anonymous@"


class _PacedFTP(ftplib.FTP):
    """An ftplib.FTP that waits on the client's host limiter before every control command, so
    login (USER, PASS), CLNT, MDTM, TYPE, PASV, RETR and QUIT are each one paced request."""

    def __init__(self, pace: Callable[[Callable[[], None]], None], timeout: float) -> None:
        super().__init__(timeout=timeout)
        self.pace = pace

    def putcmd(self, line: str) -> None:
        # The command goes out inside its paced turn (K-705).
        self.pace(lambda: ftplib.FTP.putcmd(self, line))


class FtpClient(_Paced):
    """Anonymous FTP with the same pacing as PoliteClient (decision 0149).

    `get("ftp://host/path")` answers like an HTTP GET: 200 and the file, or 404 when the server
    refuses the path (550). With `last_modified` (an earlier response's MDTM time), an unchanged
    file answers 304 with no body, so polling a large file costs one MDTM. Each call opens its own
    connection; the pacing counts the connection and each control command as one request.
    """

    def __init__(
        self,
        user_agent: str,
        min_interval: float = 1.0,
        timeout: float = 60.0,
        connect: Callable[[str, float], Any] | None = None,
    ) -> None:
        super().__init__(user_agent, min_interval, timeout)
        self._connect = connect or self._paced_connect

    def _paced_connect(self, host: str, timeout: float) -> _PacedFTP:
        ftp = _PacedFTP(lambda send: self._wait(host, send), timeout)
        ftp.connect(host, timeout=timeout)
        return ftp

    def _login(self, host: str) -> Any:
        self._wait(host)  # the connection and the server's greeting
        ftp = self._connect(host, self.timeout)
        ftp.login("anonymous", _contact(self.user_agent))
        try:
            ftp.sendcmd(f"CLNT {self.user_agent}")  # optional; most servers ignore or refuse it
        except ftplib.Error:
            pass
        return ftp

    def get(self, url: str, *, last_modified: str | None = None) -> Response:
        session = self.open(_ftp_host(url))
        try:
            return session.get(url, last_modified=last_modified)
        finally:
            session.close()

    def open(self, host: str) -> FtpSession:
        """One logged-in connection for many files (K-110): a run that reads a change list and
        then each file it names pays the connection and login once, not once per file."""
        return FtpSession(self, host)


def _ftp_host(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "ftp" or not parts.hostname:
        raise ValueError(f"not an ftp URL: {url}")
    return parts.hostname


class FtpSession:
    """One FtpClient connection to one host, opened on first use and opened again once when the
    server drops it between files. Every control command is still one paced request."""

    def __init__(self, client: FtpClient, host: str) -> None:
        self.client = client
        self.host = host
        self._ftp: Any = None

    def _conn(self) -> Any:
        if self._ftp is None:
            self._ftp = self.client._login(self.host)
        return self._ftp

    def _path(self, url: str) -> str:
        if _ftp_host(url) != self.host:
            raise ValueError(f"{url} is not on {self.host}")
        return unquote(urlsplit(url).path) or "/"

    def _retry(self, call: Callable[[Any], Any]) -> Any:
        try:
            return call(self._conn())
        except (EOFError, ConnectionError, TimeoutError, ftplib.error_temp):  # dropped, timed out
            self._drop()
            return call(self._conn())

    def get(self, url: str, *, last_modified: str | None = None, mdtm: bool = True) -> Response:
        """200 and the file, 404 when the server refuses the path (550), or 304 when the file's
        MDTM time equals `last_modified`. `mdtm=False` skips the MDTM, for a file read once."""
        path = self._path(url)

        def fetch(ftp: Any) -> Response:
            stamp = None
            if mdtm:
                try:
                    stamp = ftp.sendcmd(f"MDTM {path}").split()[-1]  # '213 20261126041200'
                except ftplib.error_perm:
                    pass  # no such file, or a server without MDTM: RETR decides
            if stamp is not None and last_modified is not None and stamp == last_modified:
                return Response(url, 304, None, b"", None, stamp)
            chunks: list[bytes] = []
            try:
                ftp.retrbinary(f"RETR {path}", chunks.append)
            except ftplib.error_perm as e:
                if str(e).startswith("550"):
                    return Response(url, 404, None, b"", None, None)
                raise
            return Response(url, 200, _media_type(path), b"".join(chunks), None, stamp)

        result: Response = self._retry(fetch)
        return result

    def dir_lines(self, url: str) -> list[str]:
        """The server's LIST lines for a directory, with each file's date and size (K-249). An
        empty or missing directory gives []."""
        path = self._path(url)

        def lines(ftp: Any) -> list[str]:
            out: list[str] = []
            try:
                ftp.retrlines(f"LIST {path}", out.append)
            except ftplib.error_perm as e:
                if str(e).startswith("550"):
                    return []
                raise
            return out

        result: list[str] = self._retry(lines)
        return result

    def list(self, url: str) -> list[str]:
        """The full paths in a directory (NLST). An empty or missing directory gives []."""
        path = self._path(url)

        def names(ftp: Any) -> list[str]:
            try:
                found = ftp.nlst(path)
            except ftplib.error_perm as e:
                if str(e).startswith("550"):
                    return []
                raise
            return [n if n.startswith("/") else f"{path.rstrip('/')}/{n}" for n in found]

        result: list[str] = self._retry(names)
        return result

    def _drop(self) -> None:
        ftp, self._ftp = self._ftp, None
        if ftp is not None:
            try:
                ftp.close()
            except OSError:
                pass

    def close(self) -> None:
        ftp, self._ftp = self._ftp, None
        if ftp is None:
            return
        try:
            ftp.quit()
        except (OSError, EOFError, ftplib.Error):
            ftp.close()


def _media_type(path: str) -> str | None:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return {
        "xml": "text/xml",
        "csv": "text/csv",
        "txt": "text/plain",
        "zip": "application/zip",
        "pdf": "application/pdf",
        "htm": "text/html",
        "html": "text/html",
    }.get(ext)
