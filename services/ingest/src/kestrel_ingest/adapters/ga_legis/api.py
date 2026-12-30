"""The Georgia General Assembly's own JSON API, `www.legis.ga.gov/api` (K-115, decision 0149).

The public site is an Angular app that reads this API. Every call carries a bearer token, which
the site gets from `authentication/token` with a key it computes from constants in its own public
JavaScript (`main.<hash>.js`, read 2026-11-26):

    key = SHA-512("QFpCwKfd7f" + environment.obscureKey + "letvarconst" + ms), in hex
    GET api/authentication/token?key=<key>&ms=<ms>   -> a JSON string, the token
    every other call: Authorization: Bearer <token>

No key is issued to anyone or stored, so rule 1 allows it (decision 0045). When a call answers
401, the client derives a new token once and repeats the call, as the site does. When the site
changes its constants, the token call fails and the run stops with `TokenFailed`.

The endpoints the adapter reads (paths from the same JavaScript; the site builds each URL as
`api/<Base>/<arg>/<arg>`):

* `sessions`: the sessions and their ids.
* `Vote/list/<chamber>/<sessionId>`: a chamber's roll calls in a session; the chamber is the
  site's `ChamberType` number, 1 for the House and 2 for the Senate.
* `Vote/detail/<voteId>`: one roll call with each member's vote.
* `Legislation/Search/<pageSize>/<pageIndex>` (POST `{"sessionId": n}`, page index from 0): the
  status sweep. 204 means an empty page.
* `Legislation/detail/<legislationId>`: one bill with its status history.

The site does not serve a robots.txt: `/robots.txt` returns the app's HTML page, which allows
everything. The client still goes through `PoliteClient`, at 1 request per second (rule 12).
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any, Protocol

from kestrel_ingest.http import Response

SOURCE = "ga-legis"
TZ = "America/New_York"
HOST = "www.legis.ga.gov"
API = f"https://{HOST}/api/"

# From the site's public JavaScript (environment.ts and the token interceptor). If the site
# rotates them, `authentication/token` stops answering 200 and `TokenFailed` names this module.
KEY_PREFIX = "QFpCwKfd7f"
OBSCURE_KEY = "jVEXFFwSu36BwwcP83xYgxLAhLYmKk"
KEY_SALT = "letvarconst"

SEARCH_PAGE = 250  # the largest page the site itself asks for (a member's sponsored bills)


class TokenFailed(Exception):
    """The token call did not answer a token: the site's constants changed."""


class ShapeChanged(Exception):
    """A response no longer has the fields the parser reads. The run stops (K-115)."""


def token_key(ms: int) -> str:
    return hashlib.sha512(f"{KEY_PREFIX}{OBSCURE_KEY}{KEY_SALT}{ms}".encode()).hexdigest()


def token_url(ms: int) -> str:
    return f"{API}authentication/token?key={token_key(ms)}&ms={ms}"


def sessions_url() -> str:
    return f"{API}sessions"


HOUSE, SENATE = 1, 2  # the site's ChamberType enum; the vote list takes the number


def vote_list_url(chamber: int, session_id: int) -> str:
    return f"{API}Vote/list/{chamber}/{session_id}"


def vote_detail_url(vote_id: int) -> str:
    return f"{API}Vote/detail/{vote_id}"


def search_url(page_index: int, page_size: int = SEARCH_PAGE) -> str:
    return f"{API}Legislation/Search/{page_size}/{page_index}"


def search_body(session_id: int) -> bytes:
    return json.dumps({"sessionId": session_id}).encode()


def detail_url(legislation_id: int) -> str:
    return f"{API}Legislation/detail/{legislation_id}"


class Http(Protocol):
    def get(self, url: str, *, headers: dict[str, str] | None = None) -> Response: ...
    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response: ...


def parse_token(resp: Response) -> str:
    if resp.status != 200:
        raise TokenFailed(f"authentication/token: HTTP {resp.status} (see {__name__})")
    try:
        token = json.loads(resp.body)
    except ValueError as e:
        raise TokenFailed(f"authentication/token: not JSON ({e})") from e
    if not isinstance(token, str) or not token:
        raise TokenFailed("authentication/token: no token in the response")
    return token


class GeorgiaClient:
    """`PoliteClient` with the site's bearer token. `get` and `post` answer like `PoliteClient`,
    so `fast.get_part` and `CountingClient` work on it. A 401 derives a new token once and
    repeats the call; a second 401 is returned as it is."""

    def __init__(self, http: Any, clock: Callable[[], float] = time.time) -> None:
        self.http = http
        self.clock = clock
        self.token: str | None = None
        self.tokens = 0  # token calls made, for the run's counts

    def _token(self, fresh: bool = False) -> str:
        if self.token is None or fresh:
            self.tokens += 1
            self.token = parse_token(self.http.get(token_url(int(self.clock() * 1000))))
        return self.token

    def _auth(self, fresh: bool = False) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token(fresh)}", "Accept": "application/json"}

    def get(self, url: str, **_: Any) -> Response:
        resp: Response = self.http.get(url, headers=self._auth())
        if resp.status == 401:
            resp = self.http.get(url, headers=self._auth(fresh=True))
        return resp

    def post(self, url: str, body: bytes, content_type: str = "application/json") -> Response:
        resp: Response = self.http.post(url, body, content_type, headers=self._auth())
        if resp.status == 401:
            resp = self.http.post(url, body, content_type, headers=self._auth(fresh=True))
        return resp
