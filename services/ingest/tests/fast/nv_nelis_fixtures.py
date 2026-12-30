"""The recorded NELIS payloads (tests/fixtures/nv_nelis), for the K-135 tests.

`record.py` stored every part the runner reads for 14 bills of the 2025 session, and both
houses' full bill trees. Two views are made from those recordings, never from the live site
(rule 14):

* `routes(bills)`: the trees cut down to the named bills, so a walk reads only recorded bills.
* `as_of(day)`: a bill as it stood at the end of `day`: history rows and roll calls after it
  taken out. NELIS keeps no history of a page, so the change pair is the recorded page and the
  same page cut to an earlier day, as the Washington replay does (K-05).
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import date, datetime
from pathlib import Path

from kestrel_ingest.adapters.nv_nelis import endpoints

from fast.kit import Recorded, ReplayHttp

SLUG = "83rd2025"
ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "nv_nelis" / SLUG
MANIFEST: dict[str, dict[str, str]] = json.loads((ROOT / "manifest.json").read_text())

# Bill -> NELIS key, for the recorded bills.
KEYS = {
    "AB 1": 11742,
    "AB 6": 11753,
    "AB 44": 11833,
    "AB 100": 11982,
    "AB 250": 12280,
    "AJR 1": 12005,
    "ACR 1": 12141,
    "AR 1": 12149,
    "SB 2": 11746,
    "SB 10": 11757,
    "SB 300": 12513,
    "SJR 1": 11969,
    "SCR 1": 12260,
    "SR 1": 12146,
}


def body(url: str) -> bytes:
    return gzip.decompress((ROOT / MANIFEST[url]["file"]).read_bytes())


def bill_urls(key: int) -> list[str]:
    return [u for u in MANIFEST if f"billKey={key}&" in u or u.endswith(f"billKey={key}")] + [
        u for u in MANIFEST if "GetBillVoteMembers" in u and _member_of(u, key)
    ]


def _member_of(url: str, key: int) -> bool:
    vote = re.search(r"voteKey=(\d+)", url)
    return vote is not None and any(
        f"voteKey={vote[1]}&" in body(u).decode()
        for u in MANIFEST
        if "GetBillVotes" in u and f"billKey={key}&" in u
    )


def tree_body(house: str, keep: set[int]) -> bytes:
    rows = json.loads(body(endpoints.tree(SLUG, endpoints.TREE_NODES[house])))
    return json.dumps([r for r in rows if int(r["Id"]) in keep]).encode()


def _cut_overview(page: str, day: date) -> str:
    def keep(m: re.Match[str]) -> str:
        when = re.search(r'data-th="Date">([^<]*)<', m[0])
        if when is None:  # the header row
            return m[0]
        on = datetime.strptime(" ".join(when[1].replace(",", " ").split()), "%b %d %Y").date()
        return m[0] if on <= day else ""

    return re.sub(r'<tr class="row p-0 m-0">.*?</tr>', keep, page, flags=re.S)


def _cut_votes(page: str, day: date) -> str:
    def keep(m: re.Match[str]) -> str:
        when = re.search(r"Date\s*<span>[A-Za-z]+, ([A-Za-z]+ \d+, \d{4})</span>", m[0])
        assert when is not None
        on = datetime.strptime(when[1], "%B %d, %Y").date()
        return m[0] if on <= day else ""

    return re.sub(
        r'<div class="col-sm-12 col-md">.*?(?=<div class="col-sm-12 col-md">|\Z)',
        keep,
        page,
        flags=re.S,
    )


def routes(bills: list[str], *, as_of: dict[str, date] | None = None) -> ReplayHttp:
    """Every recorded URL the runner reads for these bills, with trees cut to them. A bill in
    `as_of` is served as it stood at the end of that day."""
    keys = {KEYS[b] for b in bills}
    out: dict[str, Recorded] = {}
    for house, node in endpoints.TREE_NODES.items():
        out[endpoints.tree(SLUG, node)] = Recorded(tree_body(house, keys))
    for name, key in KEYS.items():
        if key not in keys:
            continue
        day = (as_of or {}).get(name)
        for url in bill_urls(key):
            raw = body(url)
            if day is not None and "selectedTab=Overview" in url:
                raw = _cut_overview(raw.decode(), day).encode()
            if day is not None and "GetBillVotes" in url:
                raw = _cut_votes(raw.decode(), day).encode()
            out[url] = Recorded(raw, "text/html")
    return ReplayHttp(out)
