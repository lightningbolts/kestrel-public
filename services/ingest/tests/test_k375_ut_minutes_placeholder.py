"""K-375: a Utah committee meeting whose `minutesURL` names no page has no minutes yet
(decision 0445).

The K-372 fill of 2026GS failed 14 bills on every pass with `ShapeChanged: not a committee
minutes page`. Each has a Senate committee meeting whose agenda entry links `minutesURL: "/"`;
the runner fetched `https://le.utah.gov/`, the site's home page, and the parse refused it, so the
whole bill failed and its other meetings' votes stayed without casts too. The payloads are H.B. 59
of 2026GS, the House minutes it links (00001845), and the home page, recorded once for K-375
(tests/fixtures/k375_ut_minutes); no test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.test_k132_ut_legislature_db import _ITEM, T0, listing_at, routes, run
from fast.test_k132_ut_legislature_db import BILLS as K132_BILLS
from fast.test_k132_ut_legislature_db import read as k132_read
from kestrel_ingest.adapters.ut_legislature import live
from kestrel_ingest.adapters.ut_legislature.parse import (
    SOURCE,
    UT,
    ShapeChanged,
    bill_url,
    listing_url,
    meeting_minutes,
    parse_bill,
    parse_minutes,
    wanted_minutes,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "k375_ut_minutes"
TODAY = date(2026, 12, 1)
LATER = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
HOUSE_MINUTES = "/interim/2026/html/00001845.htm"
HOME = "https://le.utah.gov/"


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def hb59() -> bytes:
    return read("HB0059.json")


def committee_votes(minutes: dict[str, bytes]) -> dict[str, Any]:
    snap = parse_bill(hb59(), today=TODAY, minutes=minutes)
    return {v.source_key: v for v in snap.votes if v.motion_kind == "committee"}


# --- parsing --------------------------------------------------------------------------------------


def test_the_recorded_senate_meeting_links_no_minutes_page() -> None:
    data = json.loads(hb59())
    links = {a["mtgID"]: a["minutesURL"] for a in data["agendaList"]}
    assert links == {
        "20496": "/interim/2026/html/00001781.htm",
        "20497": HOUSE_MINUTES,
        "20507": "/",
    }
    # The Senate Business and Labor meeting of 2026-03-02 (roll calls 41542, 41543, 41544)
    # links "/": no minutes, so nothing is fetched for it.
    senate = next(r for r in data["actionHistoryList"] if str(r.get("voteID")) == "41542")
    assert meeting_minutes(data, senate) is None
    assert wanted_minutes(hb59()) == [HOUSE_MINUTES]


def test_a_link_that_names_no_page_is_no_minutes() -> None:
    raw = {"owner": "Senate Business and Labor Committee", "actionDate": "2026-03-02 17:53:42"}
    for link in ("/", "", "https://le.utah.gov/", "/interim/2026/html/"):
        item = {
            "committeeName": "Senate Business and Labor Committee",
            "mtgDate": "2026-03-02 16:00:00.0",
            "minutesURL": link,
        }
        assert meeting_minutes({"agendaList": [item]}, raw) is None, link
    item = {
        "committeeName": "Senate Business and Labor Committee",
        "mtgDate": "2026-03-02 16:00:00.0",
        "minutesURL": "/interim/2026/html/00001999.htm",
    }
    assert meeting_minutes({"agendaList": [item]}, raw) == "/interim/2026/html/00001999.htm"


def test_the_house_vote_takes_its_members_and_the_senate_votes_keep_their_counts() -> None:
    votes = committee_votes({HOUSE_MINUTES: read("minutes-00001845.htm")})
    house = votes["2026GS/committee/40662"]
    # House Business, Labor, and Commerce, 2026-02-20, "House Comm - Favorable
    # Recommendation", 13-0-3.
    assert house.voted_on == date(2026, 2, 20)
    assert house.reported_counts == {"aye": 13, "nay": 0, "absent": 3}
    assert Counter(c.position for c in house.casts) == {"aye": 13, "absent": 3}
    assert not house.count_failed
    assert all(". " in c.name_raw and not c.name_raw.startswith("Rep.") for c in house.casts)
    for key in ("41542", "41543", "41544"):
        senate = votes[f"2026GS/committee/{key}"]
        assert senate.casts == () and not senate.count_failed, key


def test_a_page_of_an_unknown_shape_still_raises() -> None:
    # The home page, as the runner fetched it for "/": not minutes.
    with pytest.raises(ShapeChanged):
        parse_minutes(read("minutes-root.htm"))
    # A real minutes link that serves such a page still fails the bill, so it is retried.
    with pytest.raises(ShapeChanged):
        parse_bill(hb59(), today=TODAY, minutes={HOUSE_MINUTES: read("minutes-root.htm")})


# --- the fill (database) ---------------------------------------------------------------------


@pytest.fixture
def scratch() -> Iterator[str]:
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(scratch: str) -> Iterator[Any]:
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Any) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def hb59_at(at: datetime) -> bytes:
    """H.B. 59 as le.utah.gov showed it at `at` (the K-132 replay's time)."""
    data = json.loads(hb59())
    stamp = datetime.fromisoformat
    data["actionHistoryList"] = [
        a for a in data["actionHistoryList"] if stamp(a["actionDate"].strip()) <= at
    ]
    for version in data["billVersionList"]:
        version["billDocs"] = [d for d in version["billDocs"] if stamp(d["fileDate"].strip()) <= at]
    return json.dumps(data).encode()


def with_hb59(minutes: bool) -> dict[str, Recorded]:
    """The K-132 replay with H.B. 59 added; with its House minutes and the home page, or (as
    production's backfill had them) with no minutes at all."""
    out = routes(T0)
    if not minutes:
        out = {u: r for u, r in out.items() if "/interim/" not in u}
    body = hb59_at(T0)
    out[bill_url("2026GS", "HB0059")] = Recorded(
        body, etag='"' + hashlib.sha256(body).hexdigest()[:16] + '"'
    )
    listing = listing_at(T0, K132_BILLS).decode("latin-1")
    # H.B. 59's entry in the K-132 recording of billlist.jsp.
    page = k132_read("listing.html").decode("latin-1")
    item = next(m[0] for m in _ITEM.finditer(page) if m["num"] == "HB0059")
    out[listing_url("2026GS")] = Recorded(
        listing.replace("</UL>", item + "</UL>").encode("latin-1"), "text/html"
    )
    if minutes:
        out[f"https://le.utah.gov{HOUSE_MINUTES}"] = Recorded(
            read("minutes-00001845.htm"), "text/html"
        )
        out[HOME] = Recorded(read("minutes-root.htm"), "text/html")
    return out


def hb59_casts(conn: Any) -> dict[str, Counter[str]]:
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, c.position from core.votes v"
        " left join core.vote_casts c on c.vote_id = v.id"
        " where v.source_key like '2026GS/committee/%%' and v.removed_at is null"
        " and v.bill_id = (select id from core.bills where jurisdiction_id = %s"
        " and bill_type = 'HB' and base_number = 59)",
        (UT,),
    )
    out: dict[str, Counter[str]] = {}
    for key, position in cur.fetchall():
        out.setdefault(key.rsplit("/", 1)[1], Counter())
        if position:
            out[key.rsplit("/", 1)[1]][position] += 1
    conn.commit()
    return out


def test_the_fill_names_the_house_members_and_the_bill_does_not_fail(conn: Any, store: Any) -> None:
    # Production's backfill: H.B. 59's committee roll calls with counts and no casts.
    run(conn, store, T0, ReplayHttp(with_hb59(minutes=False)))
    assert "backfill" not in load_cursor(conn, SOURCE, UT).value
    before = hb59_casts(conn)
    assert set(before) == {"40662", "41542", "41543", "41544"}
    assert all(not c for c in before.values())
    state = live.State.load(load_cursor(conn, SOURCE, UT).value)
    assert "HB0059" in live.fill_todo(conn, state)
    votes = count(conn, "select count(*) from core.votes")

    http = ReplayHttp(with_hb59(minutes=True))
    result = live.fill_casts(conn, http, store, now=LATER, session="2026GS")
    assert result.status == "succeeded", result.errors
    assert result.errors == []
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []  # no events, so no delivery (rule 5)
    assert count(conn, "select count(*) from core.votes") == votes
    assert HOME not in http.urls  # the "/" link is not fetched

    after = hb59_casts(conn)
    assert after["40662"] == {"aye": 13, "absent": 3}
    for key in ("41542", "41543", "41544"):
        assert not after[key], key  # no minutes linked yet: counts only
    filled = load_cursor(conn, SOURCE, UT).value["filled"]["2026GS"]
    assert "HB0059" in filled

    # A second fill reads nothing for it.
    http = ReplayHttp(with_hb59(minutes=True))
    again = live.fill_casts(conn, http, store, now=LATER, session="2026GS")
    assert again.status == "succeeded" and http.urls == []
    state = live.State.load(load_cursor(conn, SOURCE, UT).value)
    assert live.fill_todo(conn, state, "2026GS") == []
