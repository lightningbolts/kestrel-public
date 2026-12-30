"""K-354: the Texas House and Senate journals parse into roll calls whose casts add up to the
printed counts (decision 0425).

The journals are tests/fixtures/tx_tlo/journals (README.md, "Journals"), recorded once from
journals.house.texas.gov and journals.senate.texas.gov; no test calls them (rule 14)."""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.tx_tlo.journal import house_url, senate_url
from kestrel_ingest.adapters.tx_tlo.journals import (
    BillRef,
    RollCall,
    house_names,
    page,
    parse_journal,
    parse_senate,
    senate_names,
)
from kestrel_ingest.adapters.tx_tlo.parse import LOWER, UPPER
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import VoteSnap

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "tx_tlo" / "journals"


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def as_vote(rc: RollCall) -> VoteSnap:
    return VoteSnap(
        source_key="k",
        chamber_id=rc.chamber_id,
        voted_on=rc.voted_on,
        motion=rc.motion,
        motion_kind="passage",
        threshold="other",
        reported_counts=rc.counts,
        casts=rc.casts,
        count_failed=rc.count_failed,
    )


def positions(rc: RollCall) -> Counter[str]:
    return Counter(c.position for c in rc.casts)


def record(name: str, number: int) -> RollCall:
    journal = parse_journal(fixture(name), LOWER)
    return next(rc for rc in journal.roll_calls if rc.record == number)


# --- the House ----------------------------------------------------------------------------------


def test_the_house_tally_with_the_speaker_and_17_absent_members_adds_up() -> None:
    """Production holds Open States' copy of this roll call (HB 491, April 25, 2025, Record 561)
    as {yes 132, no 0, "not voting" 1} with casts {aye 132, absent 18, not_voting 2}: the list
    labels "Present" and "Absent" became names. The journal's own counts and lists agree."""
    rc = record("89RDAY50FINAL.HTM", 561)
    assert rc.voted_on == date(2025, 4, 25)
    assert rc.bill == BillRef("HB", 491)
    # Only what the tally prints: it never prints the absent or excused members' number.
    assert rc.counts == {"aye": 132, "nay": 0, "not voting": 1}
    assert positions(rc) == Counter({"aye": 132, "excused": 9, "absent": 8, "not_voting": 1})
    assert not rc.count_failed
    assert counts_match(as_vote(rc)) is True
    names = {c.name_raw: c.position for c in rc.casts}
    assert names["Mr. Speaker(C)"] == "not_voting"
    assert names["Jones, J."] == "excused" and names["Simmons"] == "absent"
    assert not {"Present", "Absent", "Excused"} & set(names)


def test_the_house_tally_with_nays_adds_up() -> None:
    """Production: {yes 114, no 26, "not voting" 4} with casts {aye 114, nay 26, absent 7,
    not_voting 5} (SB 293, June 2, 2025, Record 4171)."""
    rc = record("89RDAY81FINAL.HTM", 4171)
    assert rc.voted_on == date(2025, 6, 2)
    assert rc.bill == BillRef("SB", 293)
    assert rc.counts == {"aye": 114, "nay": 26, "not voting": 4}
    assert positions(rc) == Counter({"aye": 114, "nay": 26, "excused": 6, "not_voting": 4})
    assert counts_match(as_vote(rc)) is True


def test_every_house_record_vote_in_the_fixtures_adds_up() -> None:
    for name, expected in (("89RDAY50FINAL.HTM", 36), ("89RDAY81FINAL.HTM", 5)):
        journal = parse_journal(fixture(name), LOWER)
        # Quorum calls ("a quorum was announced present (Record 4)") print no tally.
        assert len(journal.roll_calls) == expected
        for rc in journal.roll_calls:
            assert rc.record is not None
            # One record vote stands for the whole local and consent calendar: no one bill.
            assert (rc.bill is None) == (rc.record == 552), rc.record
            assert not rc.count_failed, rc.motion
            assert counts_match(as_vote(rc)) is True, rc.motion
            # Every member of the House is on the roll: 150 seats.
            assert len(rc.casts) == 150, (rc.record, len(rc.casts))


def test_house_names_keep_shared_name_initials() -> None:
    assert house_names(" Bell, C.; Bell, K.; Davis, A.; Wu.") == [
        "Bell, C.",
        "Bell, K.",
        "Davis, A.",
        "Wu",
    ]
    assert house_names("Mr. Speaker(C); Hunter(C).") == ["Mr. Speaker(C)", "Hunter"]


# --- the Senate ---------------------------------------------------------------------------------


def test_a_senate_vote_with_no_named_yeas_gets_the_roll_call_minus_its_lists() -> None:
    """SB 1394 (April 8, 2025): "Yeas 30, Nays 0." names only the excused senator, and the
    passage is "(Same as previous roll call)" with no list at all. Open States stores both with
    no casts; the day's roll call names all 31 senators."""
    journal = parse_journal(fixture("89RSJ04-08-F.HTM"), UPPER)
    assert journal.day == date(2025, 4, 8)
    assert len(journal.roster) == 31 and "King" in journal.roster
    assert "A. Hinojosa" in journal.roster and "J. Hinojosa" in journal.roster
    sb1394 = [rc for rc in journal.roll_calls if rc.bill == BillRef("SB", 1394)]
    assert len(sb1394) == 2
    for rc in sb1394:
        assert rc.counts == {"aye": 30, "nay": 0}
        assert positions(rc) == Counter({"aye": 30, "excused": 1})
        assert [c.name_raw for c in rc.casts if c.position == "excused"] == ["King"]
        assert counts_match(as_vote(rc)) is True
    assert sb1394[0].casts == sb1394[1].casts


def test_every_senate_roll_call_in_the_fixture_adds_up() -> None:
    journal = parse_journal(fixture("89RSJ04-08-F.HTM"), UPPER)
    assert len(journal.roll_calls) == 27
    for rc in journal.roll_calls:
        assert not rc.count_failed, rc.motion
        assert counts_match(as_vote(rc)) is True, rc.motion
        assert len(rc.casts) == 31


def sb1394_part() -> tuple[str, list[str]]:
    """The April 8 journal cut down to SB 1394's third reading: as a journal that continues a
    day after a recess, it prints no roll call and no vote that names every senator."""
    title, paragraphs = page(fixture("89RSJ04-08-F.HTM"))
    start = paragraphs.index("SENATE BILL 1394 ON THIRD READING")
    end = paragraphs.index("SENATE BILL 1814 ON SECOND READING")
    return title, paragraphs[start:end]


def test_a_continued_day_takes_the_senators_from_an_earlier_journal() -> None:
    roster = parse_journal(fixture("89RSJ04-08-F.HTM"), UPPER).roster
    title, part = sb1394_part()
    assert parse_senate(title, part).roster == ()
    journal = parse_senate(title, part, roster)
    assert len(journal.roll_calls) == 2
    for rc in journal.roll_calls:
        assert not rc.count_failed
        assert positions(rc) == Counter({"aye": 30, "excused": 1})


def test_unnamed_yeas_that_do_not_add_up_give_no_casts() -> None:
    """Handed a roster one senator short, the yeas the lists leave out are 29, not the printed
    30: the roll call keeps its counts and gets no casts. With no roster at all, the same."""
    roster = parse_journal(fixture("89RSJ04-08-F.HTM"), UPPER).roster
    title, part = sb1394_part()
    for given in (tuple(n for n in roster if n != "Zaffirini"), ()):
        journal = parse_senate(title, part, given)
        assert [rc.counts for rc in journal.roll_calls] == [{"aye": 30, "nay": 0}] * 2
        assert all(rc.count_failed and rc.casts == () for rc in journal.roll_calls)


def test_a_journal_with_no_roll_call_takes_the_senators_from_a_named_vote() -> None:
    """Without its opening roll call, the April 8 journal still names every senator in its
    first vote with a yeas list (CSSB 1948's 27 to 3)."""
    body = fixture("89RSJ04-08-F.HTM").replace(
        b"following Senators were present", b"following Senators were seated"
    )
    journal = parse_journal(body, UPPER)
    assert len(journal.roster) == 31
    assert all(not rc.count_failed for rc in journal.roll_calls)


def test_senate_names_split_before_a_leading_initial() -> None:
    assert senate_names(" Hall, Hancock, A. Hinojosa, J. Hinojosa, Huffman.") == [
        "Hall",
        "Hancock",
        "A. Hinojosa",
        "J. Hinojosa",
        "Huffman",
    ]


# --- addresses ----------------------------------------------------------------------------------


def test_journal_urls() -> None:
    assert house_url("89R", 50) == (
        "https://journals.house.texas.gov/HJRNL/89R/HTML/89RDAY50FINAL.HTM"
    )
    assert house_url("89R", 7, True) == (
        "https://journals.house.texas.gov/HJRNL/89R/HTML/89RDAY07CFINAL.HTM"
    )
    assert house_url("891", 1) == (
        "https://journals.house.texas.gov/HJRNL/891/HTML/89C1DAY01FINAL.HTM"
    )
    assert senate_url("89R", date(2025, 4, 8)) == (
        "https://journals.senate.texas.gov/SJRNL/89R/HTML/89RSJ04-08-F.HTM"
    )
    assert senate_url("891", date(2025, 8, 8), True) == (
        "https://journals.senate.texas.gov/SJRNL/891/HTML/89S1SJ08-08-F1.HTM"
    )
