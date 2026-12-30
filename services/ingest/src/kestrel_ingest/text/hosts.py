"""Version URLs the text job never fetches (decisions 0091 and 0221, K-184).

Kept apart from `fetch` so the committer (`pipeline/commit.py`) can ask, without importing the
text job, whether a new version's URL is worth a `fetch_text` job at all.
"""

from __future__ import annotations

import errno
import socket
import urllib.error
from urllib.parse import urlsplit

# --- Sites that do not answer (K-210, decision 0293) ---------------------------------------------
# A fetch whose site does not answer at all (the connection times out, is refused, or the name
# does not resolve) says so in its error with NO_ANSWER. The job gets NO_ANSWER_TRIES tries, not
# the usual six, and every other pending fetch from the site waits NO_ANSWER_PAUSE_MINUTES, so a
# site that is down costs one request an hour, not one per version. The web app reads NO_ANSWER
# in ingest.jobs.last_error and tells the reader the official site is not answering (keep in step
# with NO_ANSWER in apps/web/lib/data/textRequests.ts). The backlog queues such a version again a
# day after its job died (text/backfill.py), so a site that comes back is read again.
NO_ANSWER = "site not answering"
NO_ANSWER_TRIES = 2
NO_ANSWER_PAUSE_MINUTES = 60

_NO_ANSWER_ERRNOS = frozenset(
    {errno.ETIMEDOUT, errno.ECONNREFUSED, errno.ECONNRESET, errno.EHOSTUNREACH, errno.ENETUNREACH}
)


class SiteNotAnswering(RuntimeError):
    """The site did not answer the request at all. The job tries again, NO_ANSWER_TRIES times."""

    def __init__(self, url: str, message: str) -> None:
        super().__init__(message)
        self.url = url


def pause_note(url: str) -> str:
    """The last error of a fetch held because another fetch from its site got no answer."""
    host = urlsplit(url).hostname or url
    return (
        f"{NO_ANSWER}: held for {NO_ANSWER_PAUSE_MINUTES} minutes"
        f" after a fetch from {host} got no answer"
    )


def no_answer(exc: BaseException) -> bool:
    """Whether a fetch failed because the site never answered, as opposed to an answer Kestrel
    could not use (an HTTP error, a bad certificate, a body it cannot read)."""
    if isinstance(exc, urllib.error.HTTPError):
        return False
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, BaseException):
            return no_answer(reason)
        return "timed out" in str(reason)
    if isinstance(exc, (TimeoutError, ConnectionError, socket.gaierror)):
        return True
    return isinstance(exc, OSError) and exc.errno in _NO_ANSWER_ERRNOS


def no_answer_error(url: str, exc: BaseException) -> SiteNotAnswering:
    return SiteNotAnswering(url, f"{url}: {NO_ANSWER} ({type(exc).__name__}: {exc})")


# Pages Open States lists as a version that hold no version's text: California's bill page
# (`billNavClient.xhtml`), which leginfo answers with a Cloudflare challenge (HTTP 403) and
# which, past it, is the bill's status page. Its versions' texts are the `billPdf.xhtml` links.
# The job fails these for good without a fetch (decision 0091).
_NOT_VERSION_TEXT = (("leginfo.legislature.ca.gov", "/faces/billNavClient.xhtml"),)


def not_version_text(url: str) -> bool:
    parts = urlsplit(url)
    return ((parts.hostname or "").lower(), parts.path) in _NOT_VERSION_TEXT


# Sites that answer every automated request with a bot challenge (HTTP 403 "Just a moment...",
# even for robots.txt). Kestrel never passes a challenge. California's text comes from the
# Legislature's free pubinfo zips instead (decisions 0221 and 0272).
BOT_CHALLENGE_HOSTS = frozenset({"leginfo.legislature.ca.gov"})

# Sites whose robots.txt disallows every path to every crawler (rule 12): www.oklegislature.gov
# disallows `/` and `/cf_pdf/`, where Oklahoma's bill PDFs are (decisions 0301 and 0392), and
# Tennessee's capitol.tn.gov hosts end `User-agent: *` / `Disallow: /` (decisions 0420, 0429 and
# 0440).
ROBOTS_DISALLOWED_HOSTS = frozenset(
    {
        "www.oklegislature.gov",
        "oklegislature.gov",
        "capitol.tn.gov",
        "www.capitol.tn.gov",
        "wapp.capitol.tn.gov",
    }
)

# Hosts Kestrel may not or cannot fetch text from: the job fails for good without a request, the
# backlog queues none, and the page says so at once and links to the official text. Keep in step
# with BLOCKED_SITES in apps/web/lib/blockedSites.ts (decision 0392).
UNREACHABLE_HOSTS = BOT_CHALLENGE_HOSTS | ROBOTS_DISALLOWED_HOSTS


# Every host on which `no_text_job` can refuse a URL (the cleanup command's scan, K-234).
NO_TEXT_JOB_HOSTS = UNREACHABLE_HOSTS | frozenset(h for h, _ in _NOT_VERSION_TEXT)


def unreachable(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower() in UNREACHABLE_HOSTS


def robots_disallowed(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower() in ROBOTS_DISALLOWED_HOSTS


def no_text_job(url: str | None) -> bool:
    """A version URL no `fetch_text` job may read: a bill page listed as a version, or a host
    that answers every automated request with a bot challenge or whose robots.txt disallows us.
    California's text comes from the Legislature's pubinfo zips instead
    (`adapters/ca_leginfo/text.py`, decision 0272)."""
    return not url or not_version_text(url) or unreachable(url)
