"""The ALISON GraphQL queries the Alabama adapter sends (K-120, K-400; decisions 0236, 0459).

ALISON is the Alabama Legislature's own bill system. On 2026-11-30 the Legislature moved it from
`alison.legislature.state.al.us` to `alaleg.gov`, and rebuilt its GraphQL API (decision 0459).
The API takes no key, but it is undocumented and introspection is off: every field below was
read from the public site's own JavaScript bundle on 2026-12-02 (its `legislationSearch`,
`instrumentDetailsQuery`, `instrumentHistoryVote`, `meetings` and `meetingDetails` queries), and
checked against the API's own error messages. The site may change it without notice (decision
0149, section 1, rule 9). The API also carries admin mutations; this module sends only read
queries, on the types and fields the public site itself reads.

**The header.** The API answers 403 to a request without `X-Requested-With: XMLHttpRequest`,
which the site's own pages send. The owner approved sending it on 2026-12-03 (decision 0459).
Every request carries it and no `Origin` or `Referer`, and the stored raw object keeps the
headers sent as a part of its own (rule 3).

**Only what REST lacks** (K-432, decision 0490). Since 2026-12-03 the adapter reads the
Legislature's documented REST API (`rest`) for everything it serves: sessions, instruments,
meetings and agendas. This module sends only what REST cannot answer: the change list
(`alChanges`, `alHistories`, `alNewBills`: REST has no history, and no filter by date or id) and
`alBillParts`, a bill's history rows with every roll call's member votes (`voteSummary`), and
its sponsor and cosponsors with their member ids. There is no top-level list of history rows:
the change list asks for the bills whose `lastActionDate` is on or after the day it reads from,
with their history, and the parser keeps the rows dated from that day (decision 0459).

**Pages** (K-268, K-313, decision 0386): every list is asked for with `limit`, `offset` and
`order: ["id", "ASC"]` so that the pages neither overlap nor skip a row. The new API refuses a
`limit` over 1,000.

Each request is one POST of `{"operationName", "query", "variables"}`. `post` returns the request,
the headers sent and the response as three raw parts, so a stored payload always says what was
asked (rule 3).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Protocol

from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import RawPart

URL = "https://alaleg.gov/graphql"
# Sent with every request (decision 0459). No Origin, no Referer.
HEADERS = {"X-Requested-With": "XMLHttpRequest"}


class Poster(Protocol):
    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response: ...


class FetchFailed(Exception):
    pass


# One history row. `voteSummary` carries a roll call's totals; on `alBills` it also carries every
# member's vote (`VOTES`).
_HISTORY = """
      calendarDate
      body
      matter
      amdSub
      amdSubFileUrl
      committee
      voteType
      rollCallNbr
      voteSummary {{ yeas nays abstains passes{votes} }}
"""
VOTES = " votes { vote member { id fullName } }"
HISTORY_BRIEF = _HISTORY.format(votes="")
HISTORY = _HISTORY.format(votes=VOTES)

# What `alBillParts` asks of each instrument: only what the REST API does not serve (decision
# 0490). The bill's own fields (title, dates, files, act) come from `rest`.
PARTS = f"""
    id
    sessionAbbreviation
    instrumentNbr
    sponsor {{ id fullName lastNameFirstInitial body }}
    cosponsors {{ id fullName body }}
    history {{ {HISTORY} }}
"""

QUERIES: dict[str, str] = {
    # The change list: the first page of the bills with an action on or after `since`, each with
    # its history; and the bills added after the highest instrument id already seen. The REST
    # API has neither filter, and no history (decision 0490), so the change list stays here. The
    # meetings ahead come from REST (`rest.MEETINGS_PATH`).
    "alChanges": f"""
query alChanges($session: String!, $since: DateTime!, $afterId: ID!, $limit: Int!) {{
  changed: instruments(
    where: [{{ sessionAbbreviation: {{ eq: $session }}, lastActionDate: {{ gte: $since }} }}]
    limit: $limit
    offset: 0
    order: ["id", "ASC"]
  ) {{ data {{ id instrumentNbr history {{ {HISTORY_BRIEF} }} }} count }}
  newBills: instruments(
    where: [{{ sessionAbbreviation: {{ eq: $session }}, id: {{ gt: $afterId }} }}]
    limit: $limit
    offset: 0
    order: ["id", "ASC"]
  ) {{ data {{ id instrumentNbr }} count }}
}}""",
    # The next pages of the change list's bills (K-268): the same filter and order, from
    # `offset` on.
    "alHistories": f"""
query alHistories($session: String!, $since: DateTime!, $offset: Int!, $limit: Int!) {{
  changed: instruments(
    where: [{{ sessionAbbreviation: {{ eq: $session }}, lastActionDate: {{ gte: $since }} }}]
    limit: $limit
    offset: $offset
    order: ["id", "ASC"]
  ) {{ data {{ id instrumentNbr history {{ {HISTORY_BRIEF} }} }} count }}
}}""",
    # The next pages of the change list's new bills (K-313).
    "alNewBills": """
query alNewBills($session: String!, $afterId: ID!, $offset: Int!, $limit: Int!) {
  newBills: instruments(
    where: [{ sessionAbbreviation: { eq: $session }, id: { gt: $afterId } }]
    limit: $limit
    offset: $offset
    order: ["id", "ASC"]
  ) { data { id instrumentNbr } count }
}""",
    # What REST lacks of the given bills (decision 0490): the sponsor and cosponsors with their
    # member ids, every history row, and every member's vote on each roll call.
    "alBillParts": f"""
query alBillParts($session: String!, $bills: [String!]) {{
  instruments(
    where: [{{ sessionAbbreviation: {{ eq: $session }}, instrumentNbr: {{ in: $bills }} }}]
  ) {{ data {{ {PARTS} }} count }}
}}""",
}


def request_body(operation: str, variables: dict[str, Any]) -> bytes:
    """The exact bytes posted: the same operation and variables always give the same bytes, so
    a recorded fixture answers the same request in a test."""
    doc = {"operationName": operation, "query": QUERIES[operation], "variables": variables}
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()


def headers_sent() -> dict[str, str]:
    """The headers this module sets on every request, as stored in the `headers` part."""
    return {"Content-Type": "application/json", **HEADERS}


def post(
    client: Poster, operation: str, variables: dict[str, Any]
) -> tuple[RawPart, RawPart, RawPart]:
    """One query: (request part, headers part, response part). Anything but a 200 raises
    FetchFailed."""
    body = request_body(operation, variables)
    sent = datetime.now(UTC)
    resp = client.post(URL, body, "application/json", headers=dict(HEADERS))
    if resp.status != 200:
        raise FetchFailed(f"{operation}: HTTP {resp.status}")
    request = RawPart("request", URL, sent, 200, "application/json", body)
    headers = json.dumps(headers_sent(), sort_keys=True, separators=(",", ":")).encode()
    sent_headers = RawPart("headers", URL, sent, 200, "application/json", headers)
    response = RawPart("response", URL, datetime.now(UTC), resp.status, resp.media_type, resp.body)
    return request, sent_headers, response
