"""K-128 Florida fast adapter: the parser on fixtures recorded once from flhouse.gov and Online
Sunshine (tests/fixtures/fl_flhouse, decision 0168). No test calls a live source (rule 14)."""

from __future__ import annotations

import gzip
import html
import re
from datetime import date, datetime
from pathlib import Path

import pytest
from kestrel_ingest.adapters.fl_flhouse.parse import (
    LOWER,
    UPPER,
    PageChanged,
    action_text,
    citator_bills,
    classify,
    named_days,
    parse_name,
    read_bill_page,
    read_floor_vote,
    snapshot,
    sponsors,
    vote_snap,
    waiting_since,
)
from kestrel_ingest.pipeline.normalize import action_hash

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "fl_flhouse"


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def page(bill_id: int):  # type: ignore[no-untyped-def]
    p = read_bill_page(body(f"bill-{bill_id}.html"), bill_id)
    assert p is not None
    return p


def snap(bill_id: int):  # type: ignore[no-untyped-def]
    p = page(bill_id)
    floor = {v.vote_id: read_floor_vote(body(f"vote-{v.vote_id}.html")) for v in p.votes}
    return snapshot(p, floor)


# --- names and identity (rule 6, decision 0144) -------------------------------------------------


def test_bill_names_and_special_session_letters() -> None:
    hb1 = parse_name("HB 1D (2026D)")
    assert (hb1.session, hb1.bill_type, hb1.number, hb1.identifier, hb1.key) == (
        "2026D",
        "HB",
        1,
        "HB 1D",
        "2026D/HB 1",
    )
    sb8 = parse_name("SB 8-D (2026D)")
    assert sb8.key == "2026D/SB 8" and sb8.chamber_id == UPPER
    cs = parse_name("CS/CS/SB 536 (2026)")
    assert (cs.key, cs.label, cs.identifier) == ("2026/SB 536", "CS/CS/", "SB 536")
    # The current session's pages name no session: the page title's year gives it.
    assert parse_name("SB 22", "2027").key == "2027/SB 22"
    org = parse_name("SCR 2-Org. (2026O)")
    assert org.organization and org.session == "2026O"
    with pytest.raises(PageChanged):
        parse_name("HB 1D (2026E)")  # a letter that is not the session's


def test_hb_1d_page() -> None:
    p = page(84427)
    assert p.name.key == "2026D/HB 1" and p.kind == "General Bill"
    s = snap(84427)
    assert (s.source, s.source_key, s.session_identifier, s.identifier) == (
        "fl-flhouse",
        "2026D/HB 1",
        "2026D",
        "HB 1D",
    )
    assert s.origin_chamber_id == LOWER and s.introduced_on == date(2026, 4, 27)
    assert s.session_law_cite == "2026-229"
    texts = [(a.acted_on, a.chamber_id, a.description) for a in s.actions]
    # Both chambers' history, in order, with the executive rows under no chamber.
    assert texts[0] == (date(2026, 4, 27), LOWER, "Filed")
    assert (date(2026, 4, 29), UPPER, "Passed; YEAS 21 NAYS 17") in texts
    assert (date(2026, 5, 4), None, "Approved by Governor") in texts
    assert (date(2026, 4, 28), LOWER, "1st Reading (Original Filed Version)") in texts
    assert [a.acted_on for a in s.actions] == sorted(a.acted_on for a in s.actions)
    # Two floor votes, one per chamber; the Senate's motion comes from its history line.
    assert [(v.chamber_id, v.motion, v.result, v.reported_counts["yea"]) for v in s.votes] == [
        (LOWER, "Passage", "pass", 83),
        (UPPER, "Passage", "pass", 21),
    ]
    assert all(not v.count_failed and v.casts for v in s.votes)
    assert [v.day_seq for v in s.votes] == [25140, 25141]
    assert named_days(s) == [date(2026, 4, 29)]
    assert waiting_since(s) is None


def test_versions_link_the_official_text() -> None:
    s = snap(83593)
    assert s.identifier == "HB 967"
    urls = [v.url for v in s.versions]
    assert "https://www.flsenate.gov/Session/Bill/2026/967/BillText/Filed/PDF" in urls
    assert len({v.source_version_key for v in s.versions}) == len(s.versions)


def test_sponsors() -> None:
    hb967 = [(x.name_raw, x.kind) for x in snap(83593).sponsors]
    # A list naming a committee stays one name: committee names hold 'and' too.
    assert hb967 == [
        ("State Affairs Committee and Buchanan", "primary"),
        ("McFarland", "cosponsor"),
        ("Salzman", "cosponsor"),
    ]
    sb536 = [x.name_raw for x in snap(83030).sponsors]
    assert sb536 == [
        "Appropriations Committee on Criminal and Civil Justice and Criminal Justice and Martin"
    ]
    two = [x.name_raw for x in sponsors("by Eskamani and Tramont", LOWER)]
    assert two == ["Eskamani", "Tramont"]


def test_classification() -> None:
    assert classify("CS by Criminal Justice read 1st time") == ("reading-1",)
    assert classify("CS by Criminal Justice; YEAS 6 NAYS 2") == ("committee-passage-favorable",)
    assert classify("CS passed; YEAS 110, NAYS 0") == ("passage",)
    assert classify("Chapter No. 2026-169") == ("became-law",)
    assert action_text("S Read 2nd time -SJ 742") == (UPPER, "Read 2nd time")
    assert action_text("Approved by Governor") == (None, "Approved by Governor")


def test_simple_resolution_and_one_line_bills() -> None:
    sr = snap(84421)
    assert sr.identifier == "SR 1816" and sr.simple_resolution
    sb18 = snap(84458)
    assert sb18.source_key == "2027/SB 18" and [a.description for a in sb18.actions] == ["Filed"]


def test_missing_and_organization_pages() -> None:
    assert read_bill_page(body("bill-84475.html"), 84475) is None  # the site map
    assert page(84472).name.organization


def test_agenda_days_and_waiting() -> None:
    s = snap(83030)
    assert date(2026, 3, 10) in named_days(s) and date(2026, 3, 2) in named_days(s)


# --- floor votes and the vote-sum check (section 15) --------------------------------------------


def test_floor_vote_sums() -> None:
    for vote_id in (24369, 24813, 25136, 25137, 25139, 25140, 25141):
        f = read_floor_vote(body(f"vote-{vote_id}.html"))
        positions = [c.position for c in f.casts]
        assert positions.count("aye") == f.counts["yea"]
        assert positions.count("nay") == f.counts["nay"]
        assert set(positions) <= {"aye", "nay", "present", "not_voting"}


def test_a_vote_that_does_not_add_up_keeps_no_casts() -> None:
    p = page(84427)
    row = p.votes[0]
    floor = read_floor_vote(body(f"vote-{row.vote_id}.html"))
    good = vote_snap(p, row, floor)
    assert not good.count_failed and good.casts
    broken = type(floor)(floor.casts[1:], floor.counts)  # one name lost
    bad = vote_snap(p, row, broken)
    assert bad.count_failed and bad.casts == ()


def test_an_unknown_vote_label_is_a_page_change() -> None:
    raw = body("vote-25140.html").replace(b"Voted Yes", b"Voted Maybe", 1)
    with pytest.raises(PageChanged):
        read_floor_vote(raw)


# --- the citators -------------------------------------------------------------------------------


def test_citators() -> None:
    sen = citator_bills(body("2026D-senhist.pdf"), "2026D")
    assert set(sen) == {"2026D/SB 2", "2026D/SB 4", "2026D/SB 6", "2026D/SB 8"}
    hse = citator_bills(body("2026D-hsehist.pdf"), "2026D")
    assert set(hse) == {"2026D/HB 1", "2026D/HJR 23"}
    s27 = citator_bills(body("2027-senhist.pdf"), "2027")
    assert len(s27) == 17 and "2027/SB 22" in s27
    assert citator_bills(body("2027-hsehist.pdf"), "2027") == {}  # 'No Data Available'
    # Digests are stable.
    assert citator_bills(body("2026D-senhist.pdf"), "2026D") == sen


# --- wording: the House page against flsenate.gov (what Open States reads) ----------------------


def senate_history(raw: bytes) -> list[tuple[date, str | None, str]]:
    """The flsenate.gov history table, read as the Open States Florida scraper reads it: each
    row's actions split on the bullet, the journal reference taken off."""
    text = raw.decode("utf-8")
    table = text[text.index("<h4>Bill History</h4>") :]
    table = table[: table.index("</table>")]
    out = []
    for day, chamber, cell in re.findall(
        r"<td[^>]*>(\d+/\d+/\d{4})</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>(.*?)</td>", table, re.S
    ):
        on = datetime.strptime(day, "%m/%d/%Y").date()
        ch = {"House": LOWER, "Senate": UPPER}.get(chamber.strip())
        for part in html.unescape(re.sub(r"<[^>]+>", " ", cell)).split("•"):
            action = re.sub(r"\s+", " ", part).strip()
            action = re.sub(r"-(H|S)J\s+(\d+)$", "", action).strip()
            if action:
                out.append((on, ch, action))
    return out


def test_action_wording_matches_open_states() -> None:
    """Every action Open States reads for HB 967 hashes the same from the House page, so the
    two sources share rows and nothing alerts twice (decision 0168)."""
    ours = {action_hash(a.acted_on, a.chamber_id, a.description) for a in snap(83593).actions}
    theirs = senate_history(body("senate-2026-967.html"))
    assert len(theirs) >= 30
    missing = [t for t in theirs if action_hash(*t) not in ours]
    assert missing == []
