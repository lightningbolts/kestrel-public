"""K-110 Texas Legislature Online parser on fixtures recorded once from the TLC's FTP site
(tests/fixtures/tx_tlo, decision 0230). No database, no network."""

from __future__ import annotations

import gzip
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from kestrel_ingest.adapters.tx_tlo.parse import (
    LOWER,
    SOURCE,
    TX,
    UPPER,
    NotABill,
    bill_path,
    check_path,
    classify,
    list_url,
    parse_bill,
    parse_change_list,
)
from kestrel_ingest.pipeline.commit import action_hash
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tx_tlo"
TODAY = date(2026, 11, 27)


def body(session: str, name: str) -> bytes:
    return gzip.decompress((FIXTURES / session / f"{name}.gz").read_bytes())


def bill(session: str, bill_id: str):  # type: ignore[no-untyped-def]
    return parse_bill(body(session, f"{bill_id}.xml"), session)


# --- change lists and paths ---------------------------------------------------------------------


def test_the_periodic_list_names_each_bill_of_the_batch() -> None:
    lines = parse_change_list(body("891", "history_periodic.xml"))
    assert [x.bill_id for x in lines] == [
        "HB 164", "HB 309", "HB 84", "HJR 20", "SR 93", "SR 95", "SR 96",
    ]  # fmt: skip
    assert {x.stamp for x in lines} == {datetime(2025, 8, 15, 10, 0)}
    assert (
        lines[3].path
        == "/bills/891/billhistory/house_joint_resolutions/HJR00001_HJR00099/HJR 20.xml"
    )


def test_the_daily_list_and_an_interim_day() -> None:
    daily = parse_change_list(body("891", "history.xml"))
    assert len(daily) == 14 and daily[0].stamp == datetime(2025, 8, 15, 2, 0)
    # Out of session both lists are an empty <bills /> (the 90th Legislature, November 2026).
    assert parse_change_list(body("90R", "history.xml")) == []
    assert parse_change_list(body("90R", "history_periodic.xml")) == []
    with pytest.raises(ValueError, match="not a TLO change list"):
        parse_change_list(body("90R", "HB 1208.xml"))


def test_every_recorded_path_is_the_computed_one() -> None:
    for session in ("891", "89R", "90R"):
        stamps = json.loads((FIXTURES / session / "stamps.json").read_text())
        for name, s in stamps.items():
            if name.startswith("history"):
                assert s["path"] == list_url(session, name == "history.xml").split(".us", 1)[1]
                continue
            bill_id = name.removesuffix(".xml")
            assert bill_path(session, bill_id) == s["path"]
            assert check_path(s["path"], session) == bill_id


def test_a_list_path_outside_the_session_is_refused() -> None:
    good = "/bills/891/billhistory/house_bills/HB00100_HB00199/HB 164.xml"
    assert check_path(good, "891") == "HB 164"
    for bad in (
        good.replace("/891/", "/89R/"),  # another session
        "/bills/891/billhistory/house_bills/HB00100_HB00199/../../../../etc/passwd",
        "/bills/891/billtext/HTML/house_bills/HB00100_HB00199/HB00164I.HTM",
        "/bills/891/billhistory/senate_bills/HB00100_HB00199/HB 164.xml",  # wrong folder
        "/bills/891/billhistory/house_bills/HB00200_HB00299/HB 164.xml",  # wrong group
    ):
        assert check_path(bad, "891") is None, bad


# --- bills --------------------------------------------------------------------------------------


def test_an_enacted_bill() -> None:
    hb2 = bill("89R", "HB 2")
    assert (hb2.source, hb2.source_key, hb2.jurisdiction_id) == (SOURCE, "89R/HB 2", TX)
    assert (hb2.bill_type, hb2.base_number, hb2.identifier) == ("HB", 2, "HB 2")
    assert hb2.session_identifier == "89R" and hb2.origin_chamber_id == LOWER
    assert hb2.title == "Relating to public education and public school finance."
    assert hb2.classification == ("bill",)
    assert hb2.introduced_on == date(2025, 2, 20)
    assert len(hb2.actions) == 151
    assert bill_state(hb2, TODAY).stage == "enacted"
    signed = [a for a in hb2.actions if a.description == "Signed by the Governor"]
    assert [(a.acted_on, a.chamber_id, a.actor) for a in signed] == [
        (date(2025, 6, 20), None, "executive")
    ]
    referral = hb2.actions[2]
    assert referral.committee_ref == "Public Education"
    assert referral.classification == ("referral-committee",)
    # Authors and coauthors in the House, the sponsor and cosponsors in the Senate.
    first, sponsor = hb2.sponsors[0], next(s for s in hb2.sponsors if s.chamber_id == UPPER)
    assert (first.name_raw, first.kind) == ("Buckley", "primary")
    assert (sponsor.name_raw, sponsor.kind) == ("Creighton", "primary")
    assert [v.source_version_key for v in hb2.versions][:2] == [
        "Introduced|",
        "House Committee Report|",
    ]
    assert all(v.url.endswith(".PDF") and v.media_type == "application/pdf" for v in hb2.versions)


def test_record_votes_keep_the_source_text_and_repeat_as_occurrences() -> None:
    """The comment (RV#226) stays out of the description, as Open States stores it from the same
    file, so both sources give each action one hash (rule 8, decision 0014). The repeats on one
    day are told apart by occurrence, never by the source's ordinal."""
    hb2 = bill("89R", "HB 2")
    votes = [
        a for a in hb2.actions if a.acted_on == date(2025, 4, 16) and a.description == "Record vote"
    ]
    assert len(votes) == 15
    assert len({action_hash(a.acted_on, a.chamber_id, a.description) for a in votes}) == 1


@pytest.mark.parametrize(
    ("session", "bill_id", "stage"),
    [
        ("89R", "SB 3", "vetoed"),
        ("89R", "HJR 1", "passed_both"),  # a constitutional amendment goes to the voters
        ("89R", "HCR 10", "enacted"),
        ("89R", "HB 1003", "in_committee"),
        ("89R", "SR 1", "passed_origin"),
        ("891", "SR 95", "passed_origin"),
        ("891", "HB 5", "in_committee"),
        ("90R", "HB 1208", "introduced"),  # prefiled in November 2026
        ("90R", "SB 31", "introduced"),
    ],
)
def test_stages(session: str, bill_id: str, stage: str) -> None:
    assert bill_state(bill(session, bill_id), TODAY).stage == stage


def test_resolutions() -> None:
    sr = bill("89R", "SR 1")
    assert sr.simple_resolution and sr.classification == ("resolution",)
    assert bill("89R", "HJR 1").classification == ("joint resolution",)
    hcr = bill("89R", "HCR 10")
    assert hcr.classification == ("concurrent resolution",) and not hcr.simple_resolution


def test_a_file_of_another_session_is_not_a_bill() -> None:
    with pytest.raises(NotABill, match="is not a bill of 90R"):
        parse_bill(body("891", "HB 5.xml"), "90R")
    with pytest.raises(NotABill):
        parse_bill(b"<bills />", "891")


def test_parsing_is_stable() -> None:
    assert bill("89R", "SB 3") == bill("89R", "SB 3")


@pytest.mark.parametrize(
    ("description", "classes"),
    [
        ("Filed", ("filing", "introduction")),
        ("Read first time", ("reading-1",)),
        ("Reported favorably w/o amendment(s)", ("committee-passage-favorable",)),
        ("Passed", ("passage",)),
        ("Passed to engrossment as amended", ()),  # second reading, not passage
        ("Passed to 3rd reading as amended", ()),
        ("Read & adopted", ("passage",)),
        ("Amendment adopted as amended", ("amendment-passage",)),
        ("House concurs in Senate amendment(s)", ("concurrence",)),
        ("House concurs in Senate amendment(s)-reported", ()),  # the other chamber's note
        ("Sent to the Governor", ("executive-receipt",)),
        ("Vetoed by the Governor", ("executive-veto",)),
        ("Filed without the Governor's signature", ("became-law",)),
        ("Record vote", ()),
    ],
)
def test_classify(description: str, classes: tuple[str, ...]) -> None:
    assert classify(description) == classes
