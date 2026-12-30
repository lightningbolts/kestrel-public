"""K-355: every Hawaii floor roll-call member, ayes with reservations included (decision 0426).

A Hawaii floor line names only the members who did not vote a plain aye; every other member
seated that day voted aye. The status lines here are the Legislature's own, recorded once for
K-145 (tests/fixtures/hi_capitol, manifest.json): the measure pages, and the six status reports,
whose rows carry each measure's current status line. No test calls the site (rule 14).

The roster is the 2026 House and Senate as the Legislature's member list showed them on
2026-12-01 (`legislators.aspx?chamber=H` and `S`), with the changes it notes: Daniel Holt's
term ended 2026-02-13 and Cov Ratcliffe took District 28 in April (his role starts 2026-04-14,
as openstates/people gives it); Daisy Hartsfield was appointed 2026-01-12; Rachele Lamosao went
to the Senate 2025-12-03; Michelle Kidani's term ended 2026-06-30.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

from fast.hi_fixtures import measure_page, read
from kestrel_ingest.adapters.hi_capitol.parse import (
    committee_votes,
    floor_lines,
    house_floor_vote,
    parse_measure,
    parse_report,
    senate_floor_vote,
)
from kestrel_ingest.adapters.hi_capitol.roster import Role, Roster
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.legislators import member

SEATED = date(2024, 11, 5)

# (given name, family name, district, start, end) as the member list prints them.
HOUSE: list[tuple[str, str, str, date, date | None]] = [
    ("David", "Alcos", "41", SEATED, None),
    ("Terez", "Amato", "11", SEATED, None),
    ("Della", "Belatti", "26", SEATED, None),
    ("Cory", "Chun", "35", SEATED, None),
    ("Elle", "Cochran", "14", SEATED, None),
    ("Luke", "Evslin", "16", SEATED, None),
    ("Diamond", "Garcia", "42", SEATED, None),
    ("Andrew", "Garrett", "22", SEATED, None),
    ("Joe", "Gedeon", "18", date(2025, 5, 28), None),
    ("Tina", "Grandinetti", "20", SEATED, None),
    ("Daisy", "Hartsfield", "36", date(2026, 1, 12), None),
    ("Mark", "Hashem", "19", SEATED, None),
    ("Daniel", "Holt", "28", SEATED, date(2026, 2, 13)),
    ("Ikaika", "Hussey", "29", SEATED, None),
    ("Linda", "Ichiyama", "31", SEATED, None),
    ("Greggor", "Ilagan", "4", SEATED, None),
    ("Kim Coco", "Iwamoto", "25", SEATED, None),
    ("Kirstin", "Kahaloa", "6", SEATED, None),
    ("Jeanne", "Kapela", "5", SEATED, None),
    ("Sue", "Keohokapu-Lee Loy", "2", SEATED, None),
    ("Darius", "Kila", "44", SEATED, None),
    ("Lisa", "Kitagawa", "48", SEATED, None),
    ("Sam", "Kong", "33", SEATED, None),
    ("Matthias", "Kusch", "1", SEATED, None),
    ("Trish", "La Chica", "37", SEATED, None),
    ("Mike", "Lee", "50", SEATED, None),
    ("Nicole", "Lowen", "7", SEATED, None),
    ("Lisa", "Marten", "51", SEATED, None),
    ("Scot", "Matayoshi", "49", SEATED, None),
    ("Lauren", "Matsumoto", "38", SEATED, None),
    ("Tyson", "Miyake", "10", SEATED, None),
    ("Dee", "Morikawa", "17", SEATED, None),
    ("Christopher", "Muraoka", "45", SEATED, None),
    ("Nadine", "Nakamura", "15", SEATED, None),
    ("Ikaika", "Olds", "23", SEATED, None),
    ("Amy", "Perruso", "46", SEATED, None),
    ("Elijah", "Pierick", "39", SEATED, None),
    ("Mahina", "Poepoe", "13", SEATED, None),
    ("Sean", "Quinlan", "47", SEATED, None),
    ("Cov", "Ratcliffe", "28", date(2026, 4, 14), None),
    ("Julie", "Reyes Oda", "40", SEATED, None),
    ("Jackson", "Sayama", "21", SEATED, None),
    ("Garner", "Shimizu", "32", SEATED, None),
    ("Kanani", "Souza", "43", SEATED, None),
    ("Gregg", "Takayama", "34", SEATED, None),
    ("Jenna", "Takenouchi", "27", SEATED, None),
    ("Adrian", "Tam", "24", SEATED, None),
    ("David", "Tarnas", "8", SEATED, None),
    ("Shirley Ann", "Templo", "30", SEATED, None),
    ("Chris", "Todd", "3", SEATED, None),
    ("Justin", "Woodson", "9", SEATED, None),
    ("Kyle", "Yamashita", "12", SEATED, None),
]
SENATE: list[tuple[str, str, str, date, date | None]] = [
    ("Brenton", "Awa", "23", SEATED, None),
    ("Stanley", "Chang", "9", SEATED, None),
    ("Lynn", "DeCoite", "7", SEATED, None),
    ("Samantha", "DeCorte", "22", SEATED, None),
    ("Donovan", "Dela Cruz", "17", SEATED, None),
    ("Brandon", "Elefante", "16", SEATED, None),
    ("Kurt", "Fevella", "20", SEATED, None),
    ("Carol", "Fukunaga", "11", SEATED, None),
    ("Mike", "Gabbard", "21", SEATED, None),
    ("Troy", "Hashimoto", "5", SEATED, None),
    ("Les", "Ihara", "10", SEATED, None),
    ("Lorraine", "Inouye", "1", SEATED, None),
    ("Dru", "Kanuha", "3", SEATED, None),
    ("Jarrett", "Keohokalole", "24", SEATED, None),
    ("Michelle", "Kidani", "18", SEATED, date(2026, 6, 30)),
    ("Donna", "Kim", "14", SEATED, None),
    ("Ronald", "Kouchi", "8", SEATED, None),
    ("Rachele", "Lamosao", "19", date(2025, 12, 3), None),
    ("Chris", "Lee", "25", SEATED, None),
    ("Angus", "McKelvey", "6", SEATED, None),
    ("Sharon", "Moriwaki", "12", SEATED, None),
    ("Karl", "Rhoads", "13", SEATED, None),
    ("Tim", "Richards", "4", SEATED, None),
    ("Joy", "San Buenaventura", "2", SEATED, None),
    ("Glenn", "Wakai", "15", SEATED, None),
]


def person_id(chamber_id: str, family: str) -> str:
    return f"{chamber_id}:{family}"


def roster() -> Roster:
    roles = [
        Role(
            member(person_id(chamber, family), f"{given} {family}", given, family, None, None, d),
            chamber,
            start,
            end,
            True,
            d,
        )
        for chamber, rows in (("hi-lower", HOUSE), ("hi-upper", SENATE))
        for given, family, d, start, end in rows
    ]
    return Roster(roles, {"hi-lower": 51, "hi-upper": 25})


def report_line(measure_type: str, key: str) -> tuple[date, str, str]:
    """A measure's current status line in a recorded status report: (date, chamber, text)."""
    row = next(r for r in parse_report(read(f"report-{measure_type}")) if r.key == key)
    month, day, year = (int(p) for p in row.status_on.split("/"))
    return date(year, month, day), row.chamber, row.status


def positions(casts: tuple[object, ...]) -> Counter[str]:
    return Counter(c.position for c in casts)  # type: ignore[attr-defined]


# --- the two House examples from production -----------------------------------------------------


def test_a_house_floor_vote_has_an_aye_for_every_member_not_named() -> None:
    """Production showed {yes 48, no 1, "not voting" 2} with only the reservation, the no and
    the excused as casts. SB 2174's House second reading is that kind of vote: three ayes with
    reservations, one no, two excused. Open States took the ayes as 51 seats less the named;
    on 2026-03-24 District 28 was vacant (Holt left 02-13, Ratcliffe came in April), so 50
    members sat, 44 of them unnamed: 47 ayes."""
    on, chamber, text = report_line("sb", "SB2174")
    assert "voting aye with reservations" in text and chamber == "H"
    assert on == date(2026, 3, 24)
    vote = house_floor_vote(text, chamber, on, "hi-capitol:2026:SB2174", 1, roster())
    assert vote is not None
    assert vote.reported_counts == {"aye": 47, "nay": 1, "excused": 2}
    assert positions(vote.casts) == {"aye": 47, "nay": 1, "excused": 2}
    assert counts_match(vote) is True
    by_name = {c.name_raw: c for c in vote.casts}
    # Ayes with reservations are ayes (spec section 15), with the names as printed.
    for name in ("Alcos", "Cochran", "Garcia"):
        assert by_name[name].position == "aye"
    assert by_name["Pierick"].position == "nay"
    assert {by_name["Garrett"].position, by_name["Quinlan"].position} == {"excused"}
    # One cast per member, each linked to the member it names.
    assert len({c.person_id for c in vote.casts}) == 50
    assert "Holt" not in by_name and "Ratcliffe" not in by_name
    assert vote.motion.startswith("Passed Second Reading as amended in HD 1")
    assert vote.chamber_id == "hi-lower" and vote.motion_kind == "passage"


def test_a_committee_vote_with_reservations_counts_them_as_ayes() -> None:
    """Production showed {yes 4, no 0, "not voting" 2} against five aye casts: a count that
    left the ayes with reservations out. The adapter's committee votes count them in: HCR 4's
    PBS vote prints 7 Ayes, six names and one with reservations; SB 2243's HHS vote prints
    4 Aye(s), two names and two with reservations."""
    page = parse_measure(measure_page("HCR4"), "HCR", 4, 2026)
    pbs = [v for v in page.votes if v.motion_kind == "committee"]
    assert [v.reported_counts for v in pbs] == [{"aye": 7, "nay": 0, "excused": 2}]
    assert positions(pbs[0].casts) == {"aye": 7, "excused": 2}
    assert counts_match(pbs[0]) is True

    on, chamber, text = report_line("sb", "SB2243")
    (hhs,) = committee_votes(text, chamber, on, "hi-capitol:2026:SB2243", 1)
    assert hhs.reported_counts == {"aye": 4, "nay": 0, "excused": 1}
    assert positions(hhs.casts) == {"aye": 4, "excused": 1}
    assert counts_match(hhs) is True


# --- the Senate ----------------------------------------------------------------------------------


def test_a_senate_floor_vote_that_had_no_casts_gets_them() -> None:
    """SB 99's third reading, 'Ayes, 24; ... Excused, 1 (Senator(s) Gabbard)': stored with its
    counts and no names until now."""
    text = next(
        a.description
        for a in parse_measure(measure_page("SB99"), "SB", 99, 2026).actions
        if a.acted_on == date(2026, 2, 24) and "Ayes, 24" in a.description
    )
    on = date(2026, 2, 24)
    before = senate_floor_vote(text, "S", on, "k", 1)
    assert before is not None and before.casts == () and counts_match(before) is None
    vote = senate_floor_vote(text, "S", on, "k", 1, roster())
    assert vote is not None
    assert vote.reported_counts == {"aye": 24, "nay": 0, "excused": 1}
    assert positions(vote.casts) == {"aye": 24, "excused": 1}
    assert counts_match(vote) is True
    assert [c.name_raw for c in vote.casts if c.position == "excused"] == ["Gabbard"]
    assert "Lamosao" in {c.name_raw for c in vote.casts}  # seated 2025-12-03


def test_a_senate_vote_the_roster_cannot_explain_keeps_its_counts_only() -> None:
    """A roster one senator short gives 23 ayes, not the 24 printed: no casts are guessed."""
    text = (
        "Report adopted; Passed Third Reading. Ayes, 24; Aye(s) with reservations: none . "
        "Noes, 0 (none). Excused, 1 (Senator(s) Gabbard). Transmitted to House."
    )
    short = roster()
    short.roles = [r for r in short.roles if r.member.family_name != "Wakai"]
    vote = senate_floor_vote(text, "S", date(2026, 2, 24), "k", 1, short)
    assert vote is not None and vote.casts == ()
    assert vote.reported_counts == {"aye": 24, "nay": 0, "excused": 1}


# --- what the roster must agree with -------------------------------------------------------------


def test_every_2026_floor_line_in_the_recorded_pages_is_filled_and_adds_up() -> None:
    """Every 2026 floor line on the recorded pages, House and Senate: one cast per seated
    member, and the casts equal the counts (vote sums)."""
    members = roster()
    found = 0
    for key, kind, number in (
        ("HB472", "HB", 472),
        ("HCR4", "HCR", 4),
        ("HR3", "HR", 3),
        ("SB3262", "SB", 3262),
        ("SB99", "SB", 99),
        ("SCR20", "SCR", 20),
    ):
        snap = parse_measure(measure_page(key), kind, number, 2026, members)
        floor = [v for v in snap.votes if v.motion_kind != "committee"]
        lines = [line for line in floor_lines(snap) if line[1].year == 2026]
        assert {(v.chamber_id, v.voted_on, v.motion) for v in floor} >= set(lines), key
        for v in floor:
            if v.voted_on.year < 2026:
                continue
            found += 1
            assert counts_match(v) is True, (key, v.motion)
            seats = 51 if v.chamber_id == "hi-lower" else 25
            vacant = 1 if v.chamber_id == "hi-lower" and v.voted_on < date(2026, 4, 14) else 0
            assert len(v.casts) == seats - vacant, (key, v.voted_on, v.motion)
    assert found == 17


def test_a_vacant_seat_the_roster_shows_counts_toward_the_house() -> None:
    """SB 99's House second reading, 2026-03-30: District 28 was vacant (Holt left 02-13,
    Ratcliffe came 04-14), so 50 members sat and the four excused leave 46 ayes."""
    snap = parse_measure(measure_page("SB99"), "SB", 99, 2026, roster())
    (vote,) = [v for v in snap.votes if v.voted_on == date(2026, 3, 30)]
    assert vote.reported_counts == {"aye": 46, "nay": 0, "excused": 4}
    names = {c.name_raw for c in vote.casts}
    assert "Holt" not in names and "Ratcliffe" not in names


def test_a_house_line_naming_someone_off_the_roster_is_not_stored() -> None:
    """HB 472's House third reading, 2025-03-04, names Representative Ward, who is not on the
    2026 roster: the House vote is not guessed."""
    snap = parse_measure(measure_page("HB472"), "HB", 472, 2026, roster())
    lines = [line for line in floor_lines(snap) if line[1] == date(2025, 3, 4)]
    assert len(lines) == 1
    assert not [v for v in snap.votes if v.voted_on == date(2025, 3, 4)]


def test_a_house_roster_with_a_seat_missing_is_not_used() -> None:
    """Seven members missing from the roster (as production's count of current members
    suggests) would make every House line 44 members: no House vote is stored."""
    members = roster()
    gone = {"Chun", "Tam", "Matayoshi", "Marten", "Ilagan", "Nakamura", "Kong"}
    members.roles = [r for r in members.roles if r.member.family_name not in gone]
    snap = parse_measure(measure_page("SB99"), "SB", 99, 2026, members)
    assert not [
        v for v in snap.votes if v.chamber_id == "hi-lower" and v.motion_kind != "committee"
    ]


def test_without_a_roster_the_parser_writes_what_it_did_before() -> None:
    """No roster: Senate floor votes keep their counts with no casts, House floor lines stay
    actions (decision 0173)."""
    snap = parse_measure(measure_page("SB99"), "SB", 99, 2026)
    floor = [v for v in snap.votes if v.motion_kind != "committee"]
    assert {v.chamber_id for v in floor} == {"hi-upper"}
    assert all(v.casts == () for v in floor)
