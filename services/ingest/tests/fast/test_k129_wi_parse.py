"""K-129 Wisconsin parsers on the payloads recorded once from docs.legis.wisconsin.gov and
committeeschedule.legis.wisconsin.gov (tests/fixtures/wi_legis, rule 14). No test calls the site.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.wi_legis import parse
from kestrel_ingest.pipeline.commit import counts_match

from fast import wi_fixtures as wi

CT = ZoneInfo("America/Chicago")
ROLLS = sorted(
    p.name.removeprefix("roll-").removesuffix(".html.gz") for p in wi.FIXTURES.glob("roll-*")
)


def test_bill_codes_round_trip() -> None:
    ab = wi.ref("ab604")
    assert (ab.identifier, ab.chamber_id, ab.code) == ("AB 604", "wi-lower", "ab604")
    assert wi.ref("SJR12").identifier == "SJR 12" and wi.ref("sjr12").chamber_id == "wi-upper"
    assert parse.bill_ref("hb1") is None and parse.bill_ref("ab") is None
    assert parse.proposal_url(2025, ab) == "https://docs.legis.wisconsin.gov/2025/proposals/ab604"
    assert parse.named_bills("Assembly Bill 3 and Senate Joint Resolution 7") == {
        wi.ref("ab3"),
        wi.ref("sjr7"),
    }


def test_session_year_is_the_odd_year_of_the_biennium() -> None:
    assert parse.session_year(date(2025, 1, 6)) == 2025
    assert parse.session_year(date(2026, 11, 26)) == 2025
    assert parse.session_year(date(2027, 1, 4)) == 2027


def test_vote_lists() -> None:
    assembly = parse.vote_list(wi.raw("votes-assembly.html"))
    assert [r.number for r in assembly] == list(range(1, 303))
    av285 = next(r for r in assembly if r.vote_id == "av0285")
    assert (av285.session, av285.bill, av285.question) == ("REG", wi.ref("ab670"), "PASSAGE")
    # A roll call on no proposal, and the special session's (left to Open States).
    assert assembly[0].bill is None and assembly[0].session == ""
    assert assembly[-1].session == "MY6"
    senate = parse.vote_list(wi.raw("votes-senate.html"))
    assert len(senate) == 260 and senate[-1].vote_id == "sv0261"
    with pytest.raises(parse.ShapeChanged):
        parse.vote_list(b"<html><body>Not found</body></html>")


@pytest.mark.parametrize(
    ("name", "day"),
    [
        ("assembly_calendar_26_02_19_2", date(2026, 2, 19)),
        ("assembly_calendar_25_01_06", date(2025, 1, 6)),
        ("senate_calendar_2026_03_17", date(2026, 3, 17)),
        ("assembly_calendar_lrb_cc_2_19_26", date(2026, 2, 19)),
        ("assembly_calendar_26_02_30", None),
        ("senate_journal", None),
    ],
)
def test_calendar_day(name: str, day: date | None) -> None:
    assert parse.calendar_day(name) == day


def test_calendars() -> None:
    names = parse.calendar_list(wi.raw("calendars-assembly.html"))
    assert len(names) == 30 and all(h == "assembly" for h, _ in names)
    assert ("assembly", wi.CALENDAR) in names
    assert all(parse.calendar_day(n) is not None for _, n in names)
    bills = parse.calendar_bills(wi.raw(f"calendar-{wi.CALENDAR}.html"))
    assert sorted(b.code for b in bills) == ["ab604", "ab670", "ab759", "ab905", "ar15", "sb439"]
    with pytest.raises(parse.ShapeChanged):
        parse.calendar_bills(b"<html></html>")


def test_the_committee_schedule() -> None:
    meetings = parse.schedule(wi.raw("schedule-2026-02-19.html"))
    on_day = [(m.committee, sorted(b.code for b in m.bills)) for m in meetings if m.day == wi.DAY]
    assert on_day == [
        ("Senate - Natural Resources, Veteran and Military Affairs", ["sb628", "sb929"]),
        (
            "Senate - Transportation and Local Government",
            ["sb1006", "sb1024", "sb1025", "sb976", "sb977", "sb996", "sb997"],
        ),
        ("Assembly - Agriculture", ["ab493"]),
    ]
    cancelled = [(m.day, m.committee) for m in meetings if m.cancelled]
    assert cancelled == [(date(2026, 2, 17), "Assembly - State and Federal Relations")]


def test_the_proposal_lists() -> None:
    sizes = {f"{h}-{k}": len(parse.listing(wi.raw(f"list-{h}-{k}.html"))) for h, k in parse.LISTS}
    assert sizes == {
        "asm-bill": 1238,
        "asm-joint_resolution": 153,
        "asm-resolution": 17,
        "sen-bill": 1185,
        "sen-joint_resolution": 149,
        "sen-resolution": 7,
    }
    listed = parse.listing(wi.raw("list-asm-bill.html"))
    assert listed["ab604"] == "A - Enacted into Law" and listed["ab3"] == "S - Education"


def test_a_proposal_page() -> None:
    page = parse.proposal_page(wi.raw("ab604.html"), wi.ref("ab604"))
    assert page.title.startswith("coverage under the Medical Assistance program")
    assert page.status == "A - Enacted into Law" and page.act == "2025 Wisconsin Act 233"
    assert page.versions == (
        (
            "/document/proposaltext/2025/REG/AB604",
            "Bill Text",
            "https://docs.legis.wisconsin.gov/document/proposaltext/2025/REG/AB604.pdf",
        ),
    )
    assert page.sponsors[0] == ("Moses", "2875", True, "wi-lower") and len(page.sponsors) == 35
    assert page.history[-1].description == "Published 4-9-2026"
    # A simple resolution's author is a committee, with no member id.
    ar15 = parse.proposal_page(wi.raw("ar15.html"), wi.ref("ar15"))
    assert ar15.sponsors == (("Committee on Rules", None, True, None),)
    # A page for another bill is a shape change, not a snapshot.
    with pytest.raises(parse.ShapeChanged):
        parse.proposal_page(wi.raw("ab604.html"), wi.ref("ab670"))


@pytest.mark.parametrize(
    ("description", "classes"),
    [
        (
            "Read first time and referred to Committee on Education",
            ("reading-1", "referral-committee"),
        ),
        (
            "Report passage recommended by Committee on Education, Ayes 8, Noes 5",
            ("committee-passage-favorable",),
        ),
        ("Read a third time and passed, Ayes 51, Noes 46", ("reading-3", "passage")),
        ("Read a third time and concurred in, Ayes 32, Noes 1", ("reading-3", "passage")),
        ("Received from Assembly", ("receipt",)),
        ("Failed to concur in pursuant to Senate Joint Resolution 1", ("failure",)),
        ("Presented to the Governor on 4-2-2026", ("executive-receipt",)),
        (
            "Report approved by the Governor on 4-8-2026. 2025 Wisconsin Act 233",
            ("executive-signature",),
        ),
        ("Published 4-9-2026", ("became-law",)),
        ("Assembly Amendment 1 adopted", ("amendment-passage",)),
        ("Report adoption of Senate Amendment 1 recommended by Committee on Health", ()),
        ("Fiscal estimate received", ()),
        (
            "Passed notwithstanding the objections of the Governor, Ayes 66, Noes 33",
            ("veto-override-passage",),
        ),
        (
            "Failed to pass notwithstanding the objections of the Governor",
            ("veto-override-failure",),
        ),
    ],
)
def test_classify(description: str, classes: tuple[str, ...]) -> None:
    assert parse.classify(description) == classes


def test_committee_named() -> None:
    assert (
        parse.committee_named("Read first time and referred to Committee on Education")
        == "Education"
    )
    assert parse.committee_named("Read a second time") is None


@pytest.mark.parametrize("vote_id", ROLLS)
def test_every_recorded_roll_call_adds_up(vote_id: str) -> None:
    roll = parse.roll_call(vote_id, wi.raw(f"roll-{vote_id}.html"))
    assert roll.chamber_id == ("wi-lower" if vote_id.startswith("av") else "wi-upper")
    by_position: dict[str, int] = {}
    for _, position in roll.casts:
        by_position[position] = by_position.get(position, 0) + 1
    assert by_position.get("aye", 0) == roll.counts["aye"]
    assert by_position.get("nay", 0) == roll.counts["nay"]
    assert by_position.get("not_voting", 0) == roll.counts.get("not voting", 0) + roll.counts.get(
        "paired", 0
    )


def test_a_roll_call() -> None:
    roll = parse.roll_call("av0285", wi.raw("roll-av0285.html"))
    assert roll.bill == wi.ref("ab670") and roll.question == "PASSAGE"
    assert roll.counts == {"aye": 89, "nay": 7, "not voting": 3, "paired": 0}
    assert roll.voted_on == date(2026, 2, 20)
    assert roll.voted_at == datetime(2026, 2, 20, 12, 23, tzinfo=CT)
    senate = parse.roll_call("sv0241", wi.raw("roll-sv0241.html"))
    assert senate.counts == {"aye": 32, "nay": 1, "not voting": 0} and len(senate.casts) == 33
    with pytest.raises(parse.ShapeChanged):
        parse.roll_call("av0001", b"<html></html>")


def test_a_snapshot_carries_its_roll_calls() -> None:
    page = parse.proposal_page(wi.raw("ab670.html"), wi.ref("ab670"))
    rolls = {v: wi.raw(f"roll-{v}.html") for v in ROLLS}
    snap = parse.snapshot(2025, page, rolls)
    assert snap.source_key == "2025/ab670" and snap.session_identifier == "2025"
    assert [
        (v.source_key, v.motion, v.motion_kind, v.result, v.reported_counts) for v in snap.votes
    ] == [
        (
            "av0285",
            "Read a third time and passed",
            "passage",
            "pass",
            {"aye": 89, "nay": 7, "not voting": 3},
        ),
        (
            "sv0247",
            "Read a third time and concurred in",
            "passage",
            "pass",
            {"aye": 32, "nay": 1, "not voting": 0},
        ),
    ]


def test_every_recorded_bill_s_votes_pass_the_sum_check() -> None:
    rolls = {v: wi.raw(f"roll-{v}.html") for v in ROLLS}
    votes = [
        vote
        for code in wi.BILLS
        for vote in parse.snapshot(
            2025, parse.proposal_page(wi.raw(f"{code}.html"), wi.ref(code)), rolls
        ).votes
    ]
    assert sorted(v.source_key for v in votes) == ROLLS
    assert all(v.day_seq == int(v.source_key[2:]) for v in votes)
    assert all(counts_match(v) is True for v in votes)


def test_a_roll_call_past_midnight_keeps_its_date_and_drops_its_time() -> None:
    # av0285 is dated 2/19 in AB 670's history and "Friday, February 20, 2026 12:23 PM" on its
    # own page: the 9:30 PM calendar ran past midnight, and the page prints the hour as PM.
    page = parse.proposal_page(wi.raw("ab670.html"), wi.ref("ab670"))
    snap = parse.snapshot(2025, page, {v: wi.raw(f"roll-{v}.html") for v in ROLLS})
    times = {v.source_key: (v.voted_on, v.voted_at) for v in snap.votes}
    assert times["av0285"] == (date(2026, 2, 20), None)
    assert times["sv0247"] == (date(2026, 3, 17), datetime(2026, 3, 17, 16, 4, tzinfo=CT))
