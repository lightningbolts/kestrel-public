"""A stand-in for the Georgia site API, answering from responses recorded once (rule 14).

The fixtures (tests/fixtures/ga_legis) were recorded on 2026-11-28 from `www.legis.ga.gov/api`
with `adapters.ga_legis.record`: the session list, eight of the 2025-2026 session's search pages,
both chambers' vote lists, seven roll calls (four House, three Senate) and fifteen bills.

`FakeGeorgia` is the http under `GeorgiaClient`. It issues a token and refuses a call without
it, like the site. The search sweep sees one page holding the recorded bills' rows (taken from
the recorded pages) and then the site's 204; the vote lists hold only the recorded roll calls.
A test makes an earlier day by editing the recorded answers (`before`), as the K-111 tests do:
the site keeps no history of its own.
"""

from __future__ import annotations

import copy
import gzip
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ga_legis import api
from kestrel_ingest.http import Response

from fast.kit import Unrecorded

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ga_legis"
SESSION_ID = 1033
PAGES = (0, 2, 5, 6, 15, 16, 17)


def recorded(name: str) -> bytes:
    path = FIXTURES / f"{name}.json.gz"
    if not path.exists():
        raise Unrecorded(f"no recorded {name} (rule 14)")
    return gzip.decompress(path.read_bytes())


def recorded_json(name: str) -> Any:
    return json.loads(recorded(name))


def detail_ids() -> list[int]:
    return sorted(int(f.name.split("-")[1].split(".")[0]) for f in FIXTURES.glob("detail-*"))


def vote_ids() -> list[int]:
    return sorted(int(f.name.split("-")[1].split(".")[0]) for f in FIXTURES.glob("vote-[0-9]*"))


def search_rows() -> dict[int, dict[str, Any]]:
    """The recorded search row of every recorded bill, by legislation id."""
    want = set(detail_ids())
    out: dict[int, dict[str, Any]] = {}
    for page in PAGES:
        for row in recorded_json(f"search-{page}")["results"]:
            if row["legislationId"] in want:
                out[row["legislationId"]] = row
    assert set(out) == want, want - set(out)
    return out


Edit = Callable[[dict[str, Any]], None]


class FakeGeorgia:
    """`rows` and `details` may be edited by a test before the run; `votes` lists the roll call
    ids each chamber's list holds."""

    def __init__(self) -> None:
        self.rows = search_rows()
        self.details: dict[int, dict[str, Any]] = {
            i: recorded_json(f"detail-{i}") for i in detail_ids()
        }
        self.missing: set[int] = set()  # bills the site lists but whose detail fails
        lists = {n: recorded_json(f"vote-list-{n}") for n in ("House", "Senate")}
        have = set(vote_ids())
        self.lists = {
            api.HOUSE: [v for v in lists["House"] if v["id"] in have],
            api.SENATE: [v for v in lists["Senate"] if v["id"] in have],
        }
        self.calls: list[str] = []
        self.tokens = 0
        self.meetings: list[dict[str, Any]] = []

    # -- earlier days ----------------------------------------------------------------------

    def before(self, lid: int, newest: int, row: Edit) -> None:
        """Bill `lid` as it stood before its `newest` status lines: they are taken out of its
        detail, and `row` edits its search row to match."""
        d = self.details[lid]
        d["statusHistory"] = d["statusHistory"][newest:]
        row(self.rows[lid])

    def without_votes(self, *ids: int) -> None:
        for chamber, rows in self.lists.items():
            self.lists[chamber] = [v for v in rows if v["id"] not in ids]

    # -- the http --------------------------------------------------------------------------

    def _ok(self, url: str, body: Any) -> Response:
        return Response(url, 200, "application/json", json.dumps(body).encode())

    def _authorized(self, headers: dict[str, str] | None) -> bool:
        return (headers or {}).get("Authorization") == f"Bearer token-{self.tokens}"

    def get(self, url: str, *, headers: dict[str, str] | None = None, **_: Any) -> Response:
        if "authentication/token" in url:
            self.tokens += 1
            return self._ok(url, f"token-{self.tokens}")
        self.calls.append(url)
        if not self._authorized(headers):
            return Response(url, 401, None, b"")
        if url == api.sessions_url():
            return Response(url, 200, "application/json", recorded("sessions"))
        if url.startswith(f"{api.API}meetings?"):
            return self._ok(url, self.meetings)
        for chamber, rows in self.lists.items():
            if url == api.vote_list_url(chamber, SESSION_ID):
                return self._ok(url, rows)
        for lid, detail in self.details.items():
            if url == api.detail_url(lid):
                if lid in self.missing:
                    return Response(url, 500, "text/html", b"<html>")
                return self._ok(url, detail)
        for vid in vote_ids():
            if url == api.vote_detail_url(vid):
                return Response(url, 200, "application/json", recorded(f"vote-{vid}"))
        raise Unrecorded(f"GET {url} (rule 14)")

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        self.calls.append(url)
        if not self._authorized(headers):
            return Response(url, 401, None, b"")
        assert json.loads(body) == {"sessionId": SESSION_ID}, body
        if url == api.search_url(0):
            rows = [copy.deepcopy(r) for _, r in sorted(self.rows.items())]
            return self._ok(url, {"results": rows, "resultCount": len(rows)})
        if url == api.search_url(1):
            return Response(url, 204, None, b"")
        raise Unrecorded(f"POST {url} (rule 14)")
