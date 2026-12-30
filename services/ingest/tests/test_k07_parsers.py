"""K-07 parsers on recorded House Clerk, Senate, and govinfo payloads (no database).

Fixtures: tests/fixtures/k07 (README there). Checks the rule 9 vote mapping (yea, yes, Y, and
aye are all aye), the vote sums (casts by position equal the reported counts for every
fixture roll call), motion kinds, bill references, and the feed reader.
"""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.congress.billstatus import parse_bill
from kestrel_ingest.congress.live import FEED_URL, BillstatusAdapter, fetch, parse_feed
from kestrel_ingest.congress.votes import (
    NotPosted,
    SenateSeat,
    UnsupportedVote,
    congress_session,
    house_posted,
    house_url,
    motion_kind,
    parse_house,
    parse_senate,
    parse_senate_menu,
    position,
    senate_posted,
    senate_url,
    senator_matcher,
)
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import normalize
from kestrel_ingest.pipeline.stage import bill_state

K07 = Path(__file__).parent / "fixtures" / "k07"
TODAY = date(2026, 11, 20)


def house(n: str) -> bytes:
    return (K07 / "house" / f"roll{n}.xml").read_bytes()


def senate(n: int) -> bytes:
    return (K07 / "senate" / f"vote_119_2_{n:05d}.xml").read_bytes()


def billstatus(name: str) -> bytes:
    path = K07 / "billstatus" / name
    if path.exists():
        return path.read_bytes()
    return gzip.decompress((K07 / "billstatus" / (name + ".gz")).read_bytes())


def no_match(state: str, last: str, first: str, on: date) -> str | None:
    return None


@pytest.mark.parametrize("raw", ["Yea", "yea", "Aye", "Yes", "Y", "yes"])
def test_yea_yes_and_y_are_aye(raw: str) -> None:
    assert position(raw) == "aye"


@pytest.mark.parametrize("raw", ["Nay", "No", "N"])
def test_nay_and_no_are_nay(raw: str) -> None:
    assert position(raw) == "nay"


def test_present_not_voting_and_unknown() -> None:
    assert position("Present") == "present"
    assert position("Not Voting") == "not_voting"
    with pytest.raises(UnsupportedVote):
        position("Jeffries")  # a Speaker election cast is a name, not a position


@pytest.mark.parametrize("n", ["001", "300", "326", "327"])
def test_house_vote_sums_match(n: str) -> None:
    vote = parse_house(house(n), {}).vote
    assert counts_match(vote) is True
    assert vote.reported_counts and sum(vote.reported_counts.values()) == len(vote.casts)


@pytest.mark.parametrize("n", [225, 267, 268, 269, 270, 271, 272])
def test_senate_vote_sums_match(n: int) -> None:
    vote = parse_senate(senate(n), no_match).vote
    assert counts_match(vote) is True
    assert len(vote.casts) == 100


def test_house_roll_327() -> None:
    parsed = parse_house(house("327"), {"J000298": "jayapal"})
    vote = parsed.vote
    assert vote.source_key == "us-house-119-2-327"
    assert vote.chamber_id == "us-lower"
    assert vote.voted_on == date(2026, 11, 19)
    assert vote.voted_at is not None and vote.voted_at.isoformat() == "2026-11-19T09:43:00-05:00"
    assert vote.threshold == "two_thirds_present"
    assert vote.motion_kind == "passage" and vote.direction == 1
    assert vote.result == "pass"
    assert vote.reported_counts == {"yea": 401, "nay": 0, "present": 0, "not voting": 32}
    assert {c.position for c in vote.casts} == {"aye", "not_voting"}
    assert [c.person_id for c in vote.casts if c.person_id] == ["jayapal"]
    assert parsed.bill is not None
    assert (parsed.congress, parsed.session) == (119, 2)
    assert (parsed.bill.bill.bill_type, parsed.bill.bill.base_number) == ("HR", 4464)


def test_house_aye_no_recorded_vote_and_quorum() -> None:
    vote = parse_house(house("300"), {}).vote
    assert {c.position for c in vote.casts} <= {"aye", "nay", "present", "not_voting"}
    assert "aye" in {c.position for c in vote.casts}
    quorum = parse_house(house("001"), {})
    assert quorum.bill is None
    assert quorum.vote.motion_kind == "procedural"


def test_house_roll_not_posted() -> None:
    body = (K07 / "house" / "not-posted.xml").read_bytes()
    assert not house_posted(body)
    assert house_posted(house("327"))
    with pytest.raises(NotPosted):
        parse_house(body, {})


def test_senate_votes_on_hr_2347() -> None:
    amendment = parse_senate(senate(267), no_match)
    cloture = parse_senate(senate(268), no_match)
    passage = parse_senate(senate(270), no_match)
    for parsed in (amendment, cloture, passage):
        assert parsed.bill is not None
        assert (parsed.bill.bill.bill_type, parsed.bill.bill.base_number) == ("HR", 2347)
    assert amendment.vote.motion_kind == "amendment"
    assert cloture.vote.motion_kind == "cloture"
    assert cloture.vote.threshold == "three_fifths_elected"
    vote = passage.vote
    assert vote.source_key == "us-senate-119-2-270"
    assert vote.chamber_id == "us-upper"
    assert vote.motion_kind == "passage" and vote.result == "pass"
    assert vote.reported_counts == {"yea": 62, "nay": 33, "present": 0, "not voting": 5}
    # Eastern time on the vote date: 9:30 PM stays on November 19 (rule 7).
    assert vote.voted_on == date(2026, 11, 19)


def test_senate_concurrent_resolution_and_nominations() -> None:
    hconres = parse_senate(senate(269), no_match)
    assert hconres.bill is not None and hconres.bill.bill.bill_type == "HCONRES"
    assert hconres.vote.motion_kind == "passage"
    assert hconres.vote.result == "fail"
    for n in (225, 271, 272):
        assert parse_senate(senate(n), no_match).bill is None


def test_senator_matching() -> None:
    seats = [
        SenateSeat("murray", "WA", "Murray", "Patty", date(1993, 1, 3), None),
        SenateSeat("cantwell", "WA", "Cantwell", "Maria", date(2001, 1, 3), None),
        SenateSeat("old", "WA", "Gorton", "Slade", date(1989, 1, 3), date(2001, 1, 3)),
    ]
    vote = parse_senate(senate(270), senator_matcher(seats)).vote
    matched = {c.person_id: c.position for c in vote.casts if c.person_id}
    assert matched == {"murray": "nay", "cantwell": "nay"}
    match = senator_matcher(seats)
    assert match("WA", "Gorton", "Slade", date(2026, 11, 19)) is None  # not serving then


def test_motion_kinds() -> None:
    assert motion_kind("On Motion to Recommit") == "procedural"
    assert motion_kind("On Motion to Concur in the Senate Amendment") == "concurrence"
    assert motion_kind("On the Concurrent Resolution H.Con.Res. 93") == "passage"
    assert motion_kind("On Motion to Suspend the Rules and Pass, as Amended") == "passage"
    assert motion_kind("On Ordering the Previous Question") == "procedural"
    assert motion_kind("On Overriding the Veto") == "override"
    assert motion_kind("Referral to the Committee on Foreign Affairs") == "procedural"
    assert motion_kind("On Agreeing to the Amendment") == "amendment"


def test_session_and_urls() -> None:
    assert congress_session(date(2026, 11, 20)) == (119, 2)
    assert congress_session(date(2027, 1, 2)) == (119, 2)
    assert congress_session(date(2027, 1, 3)) == (120, 1)
    assert house_url(2026, 7) == "https://clerk.house.gov/evs/2026/roll007.xml"
    assert senate_url(119, 2, 270) == (
        "https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00270.xml"
    )
    assert parse_senate_menu((K07 / "senate" / "vote_menu_119_2.xml").read_bytes()) == (
        119,
        2,
        [267, 268, 269, 270, 271, 272],
    )


def test_feed_items_oldest_first_and_empty_batch() -> None:
    items = parse_feed((K07 / "billstatus" / "feed-b.xml").read_bytes())
    guids = [g for g, _ in items]
    assert guids == sorted(guids) and len(guids) == 5
    by_guid = dict(items)
    assert by_guid["BILLSTATUS-2026-11-19T04:13:23Z"] == []
    assert by_guid["BILLSTATUS-2026-11-18T04:16:41Z"] == [
        "https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hr/BILLSTATUS-119hr11005.xml",
        "https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hr/BILLSTATUS-119hr4261.xml",
    ]


class Feed:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def get(self, url: str) -> Response:
        assert url == FEED_URL
        return Response(url, 200, "application/rss+xml", self.body)


def test_cursor_takes_only_newer_batches_and_keeps_retries() -> None:
    adapter = BillstatusAdapter(
        Feed((K07 / "billstatus" / "feed-b.xml").read_bytes()), {}, today=TODAY
    )
    retry = "https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hr/BILLSTATUS-119hr1.xml"
    refs = adapter.changed_since(
        Cursor({"through": "BILLSTATUS-2026-11-17T04:16:29Z", "retry": {retry: 2}})
    )
    assert [r.key.rsplit("/", 1)[1] for r in refs] == [
        "BILLSTATUS-119hr11005.xml",
        "BILLSTATUS-119hr4261.xml",
        "BILLSTATUS-119hr9624.xml",
        "BILLSTATUS-119hr1.xml",
    ]
    assert not adapter.gap
    assert adapter.next_cursor().value["through"] == "BILLSTATUS-2026-11-20T04:15:01Z"
    assert adapter.record_failures([retry]) == []
    assert adapter.next_cursor().value["retry"] == {retry: 3}


def test_no_cursor_reads_every_batch_once() -> None:
    adapter = BillstatusAdapter(
        Feed((K07 / "billstatus" / "feed-b.xml").read_bytes()), {}, today=TODAY
    )
    keys = [r.key for r in adapter.changed_since(Cursor())]
    assert len(keys) == len(set(keys)) == 6  # hr9613 is in two batches


def test_gap_when_the_last_batch_read_has_left_the_feed() -> None:
    adapter = BillstatusAdapter(
        Feed((K07 / "billstatus" / "feed-b.xml").read_bytes()), {}, today=TODAY
    )
    adapter.changed_since(Cursor({"through": "BILLSTATUS-2026-10-01T00:00:00Z"}))
    assert adapter.gap


def test_retry_gives_up_after_max_attempts() -> None:
    adapter = BillstatusAdapter(Feed(b""), {}, today=TODAY)
    adapter._retry = {"u": 5}
    assert adapter.record_failures(["u"]) == ["u"]
    assert adapter.next_cursor().value["retry"] == {}


def test_fetch_retries_a_refused_request() -> None:
    answers = [403, 403, 200]
    waits: list[float] = []

    class Flaky:
        def get(self, url: str) -> Response:
            return Response(url, answers.pop(0), "text/xml", b"<ok/>")

    resp = fetch(Flaky(), "https://www.senate.gov/x.xml", sleep=waits.append)
    assert resp.status == 200
    assert waits == [5.0, 10.0]


@pytest.mark.parametrize(
    ("name", "stage"),
    [
        ("BILLSTATUS-119hr9613.before.xml", "passed_origin"),
        ("BILLSTATUS-119hr9613.xml", "in_second_chamber"),
        ("BILLSTATUS-119hr2347.xml", "passed_both"),
        ("BILLSTATUS-119hr4464.xml", "passed_origin"),
        ("BILLSTATUS-119hr1945.xml", "enacted"),
    ],
)
def test_billstatus_fixtures_parse(name: str, stage: str) -> None:
    assert bill_state(normalize(parse_bill(billstatus(name), TODAY, {}))).stage == stage


def test_senate_vote_not_posted() -> None:
    assert not senate_posted((K07 / "senate" / "not-posted.html").read_bytes())
    assert senate_posted(senate(270))
