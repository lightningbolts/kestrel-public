"""Requests to the Alaska Legislature's BASIS public service API (K-136, decision 0240).

The API is documented (`https://www.akleg.gov/basis/BasisPublicServiceAPI.pdf`) and keyless.
A request names its section in the path and its query in headers:

    GET https://www.akleg.gov/publicservice/basis/bills?session=34&json=true
    X-Alaska-Legislature-Basis-Version: 1.4
    X-Alaska-Legislature-Basis-Query: Actions;startdate=2026-05-10

Several query headers combine into one query, which the server echoes back joined by commas
("Bills;bill=HB10,Actions,Votes"). This module writes that joined form as the query, sends
each part as its own header, and stores the payload under the URL with the query as its
fragment (`...json=true#Bills;bill=HB10,Actions,Votes`). A fragment is never sent to a server,
so the stored URL still names the resource, and the raw object row records what was asked
(rule 3).

An error comes back as HTTP 200 with a body such as
`{"Basis":{"Error":{"Code":"BaoSystemFault","Description":"Invalid Session Number."},}}`, which
is not valid JSON (the trailing comma), so `decode` looks for the error before it parses.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, Protocol

from kestrel_ingest.fast.live import FetchFailed
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import RawPart

BASE = "https://www.akleg.gov/publicservice/basis"
VERSION = "1.4"
QUERY_HEADER = "X-Alaska-Legislature-Basis-Query"
VERSION_HEADER = "X-Alaska-Legislature-Basis-Version"

# What a changed bill's fetch asks for: the bill, its actions, roll calls, sponsors, and the
# versions with their document links but not their text.
BILL_INCLUDES = ("Actions", "Votes", "Sponsors", "Versions;fulltext=urlonly")

_ERROR = re.compile(
    rb'"Error"\s*:\s*\{\s*"Code"\s*:\s*"([^"]*)"\s*,\s*"Description"\s*:\s*"([^"]*)"'
)


class Client(Protocol):
    def get(self, url: str, *, headers: Mapping[str, str] | None = None) -> Response: ...


class BasisError(Exception):
    """The API answered with an Error element (a failure, per the API's section 2.3.1)."""

    def __init__(self, code: str, description: str) -> None:
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


class ShapeChanged(Exception):
    """A payload that does not look as recorded: stop rather than write bad rows."""


def section_url(section: str, session: int | None) -> str:
    query = "json=true" if session is None else f"session={session}&json=true"
    return f"{BASE}/{section}?{query}"


def bills_url(session: int) -> str:
    return section_url("bills", session)


def changes_query(since: date) -> tuple[str, ...]:
    """Every bill with an action whose journal date is on or after `since`, with only those
    actions: the change list."""
    return (f"Actions;startdate={since.isoformat()}",)


def bill_query(bill: str) -> tuple[str, ...]:
    """One bill ('HB 10', 'HB1001') with everything a snapshot needs. The API matches the
    number with or without the padding it prints ('HB  10')."""
    return (f"Bills;bill={''.join(bill.split())}", *BILL_INCLUDES)


def request(client: Client, name: str, url: str, query: tuple[str, ...] = ()) -> RawPart:
    """One paced GET (the client honors robots.txt and sends the rule 13 User-Agent). Returns
    the payload as a raw part whose URL carries the query as its fragment."""
    headers = {VERSION_HEADER: VERSION}
    if query:
        # One header line with the parts joined by commas is what HTTP makes of repeated
        # headers, and what the API documents (section 2.2.3).
        headers[QUERY_HEADER] = ",".join(query)
    resp = client.get(url, headers=headers)
    if resp.status != 200:
        raise FetchFailed(f"{url} [{','.join(query)}]: HTTP {resp.status}")
    stored = f"{url}#{','.join(query)}" if query else url
    return RawPart(name, stored, datetime.now(UTC), resp.status, resp.media_type, resp.body)


def decode(body: bytes) -> dict[str, Any]:
    """The `Basis` object of a JSON payload. Raises BasisError for an Error answer and
    ShapeChanged for anything that is not a Basis object."""
    m = _ERROR.search(body[:2000])
    if m:
        raise BasisError(m[1].decode(), m[2].decode())
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    basis = data.get("Basis") if isinstance(data, dict) else None
    if not isinstance(basis, dict):
        raise ShapeChanged("no Basis object")
    return basis


def bills_of(body: bytes) -> list[dict[str, Any]]:
    """The Bills list of a bills payload. An empty result has no list (or a null one)."""
    basis = decode(body)
    bills = basis.get("Bills")
    if bills is None:
        return []
    if not isinstance(bills, list) or not all(isinstance(b, dict) for b in bills):
        raise ShapeChanged("Bills is not a list of objects")
    for b in bills:
        if not isinstance(b.get("BillNumber"), str):
            raise ShapeChanged("a bill has no BillNumber")
    return bills
