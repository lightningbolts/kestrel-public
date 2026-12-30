"""The New York sources (K-107, decision 0207) and the legislature-issued key (decision 0045).

* The NY Senate's Open Legislation API (`legislation.nysenate.gov/api/3`) covers the bills of
  both houses. Every call needs the key in the `key` query parameter. The key is a free key the
  Senate issues to anyone who asks (AGENTS.md rule 1), stored only as the `NEW_YORK_API_KEY`
  GitHub secret. On the worker the deploy writes it to the Open States key file (decision 0045,
  `/var/lib/kestrel/openstates-keys.env`), so the runner reads the variable first and that
  file second. A missing key skips the state.
* The Assembly's bill page (`nyassembly.gov/leg/`) lists the Assembly's committee and floor
  votes, which Open Legislation does not carry. No key.

The key never leaves this module in a stored or printed string: `KeyedClient` adds it to the
request and gives back the response with the key-free URL, and `redact` scrubs any error text.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from kestrel_ingest.fast.live import FetchFailed
from kestrel_ingest.http import Response

API = "https://legislation.nysenate.gov/api/3"
ASSEMBLY = "https://nyassembly.gov/leg/"
KEY_VAR = "NEW_YORK_API_KEY"
KEYS_FILE_VAR = "OPENSTATES_KEYS_FILE"
KEYS_FILE = "/var/lib/kestrel/openstates-keys.env"
PAGE = 1000  # the most the API returns per page
_PRINT_NO = re.compile(r"^([A-Z])(\d+)$")


def _stamp(at: datetime) -> str:
    """Open Legislation's local date-time form, to the second: '2026-11-26T10:05:00'."""
    return at.replace(tzinfo=None, microsecond=0).isoformat()


def updates(start: datetime, end: datetime, offset: int = 1) -> str:
    """Bills Open Legislation processed in [start, end], oldest first, without `fullBill`
    (removed on December 1, 2026; decision 0045). Both times are New York local."""
    return (
        f"{API}/bills/updates/{_stamp(start)}/{_stamp(end)}"
        f"?type=processed&order=asc&limit={PAGE}&offset={offset}"
    )


def listing(session: int, offset: int = 1) -> str:
    """Every bill id of a session year, without `full=true` (decision 0045)."""
    return f"{API}/bills/{session}?idsOnly=true&limit={PAGE}&offset={offset}"


def bill(session: int, base_print_no: str) -> str:
    """One bill with every amendment version, its actions and its Senate votes, without the
    full text."""
    return f"{API}/bills/{session}/{base_print_no}?view=no_fulltext"


def bill_text(session: int, base_print_no: str) -> str:
    """One bill with the plain full text of every amendment version (K-247, decision 0327). The
    bulk listing with `full=true` is removed on December 1, 2026 (decision 0045), so text comes
    one bill at a time: one request gives every version's text."""
    return f"{API}/bills/{session}/{base_print_no}?view=default&fullTextFormat=PLAIN"


def assembly_votes(session: int, base_print_no: str) -> str:
    """The Assembly page with only the committee and floor votes. The Assembly writes the number
    with five digits: A03005."""
    m = _PRINT_NO.match(base_print_no)
    if not m:
        raise ValueError(f"not a base print number: {base_print_no!r}")
    return (
        f"{ASSEMBLY}?default_fld=&leg_video=&bn={m[1]}{int(m[2]):05d}&term={session}"
        "&Committee%26nbspVotes=Y&Floor%26nbspVotes=Y"
    )


def version_pdf(session: int, print_no: str) -> str:
    """One version's text as a PDF, which Open Legislation serves with no key: a stable URL
    for core.bill_versions and the text worker."""
    return f"https://legislation.nysenate.gov/pdf/bills/{session}/{print_no}"


def _day(value: date) -> str:
    """Open Legislation's local date-time form for a whole day: '2025-03-03T00:00:00'."""
    return f"{value.year:04d}-{value.month:02d}-{value.day:02d}T00:00:00"


def meetings(start: date, end: date) -> str:
    """Every Senate committee meeting whose meeting time falls in [start, end], local time."""
    return f"{API}/agendas/meetings/{_day(start)}/{_day(end)}"


def agenda(year: int, number: int, committee: str) -> str:
    """One committee's agenda for one week: every addendum, its meeting and its bills."""
    return f"{API}/agendas/{year}/{number}/{quote(committee, safe='')}"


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


def keyed(url: str, key: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}key={quote(key, safe='')}"


def redact(text: str, key: str) -> str:
    for form in {key, quote(key, safe="")}:
        if form:
            text = text.replace(form, "<key>")
    return text


class KeyRejected(Exception):
    """Open Legislation refused the key (HTTP 401 or 403)."""


class KeyedClient:
    """Adds the key to every Open Legislation request. The response carries the URL without
    the key, so the raw object row and every log line hold no key. Other hosts pass through."""

    def __init__(self, client: Any, key: str) -> None:
        self.client = client
        self.key = key

    def get(self, url: str, **kw: Any) -> Response:
        if not url.startswith(API):
            result: Response = self.client.get(url, **kw)
            return result
        try:
            resp: Response = self.client.get(keyed(url, self.key), **kw)
        except Exception as e:  # the message may quote the keyed URL
            raise FetchFailed(f"{type(e).__name__}: {redact(str(e), self.key)}") from None
        if resp.status in (401, 403):
            raise KeyRejected(f"{url}: HTTP {resp.status}")
        return Response(url, resp.status, resp.media_type, resp.body, resp.etag, resp.last_modified)
