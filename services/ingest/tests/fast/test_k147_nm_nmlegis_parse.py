"""K-147 New Mexico fast adapter: the parsers on pages and PDFs recorded once from the real site.

The payloads are in tests/fixtures/nm_nmlegis (README.md there); no test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.nm_nmlegis import endpoints
from kestrel_ingest.adapters.nm_nmlegis.listing import (
    ShapeChanged,
    file_bill,
    form_fields,
    parse_folder,
    parse_list,
    split_id,
)
from kestrel_ingest.adapters.nm_nmlegis.parse import classify, page_digest, parse_bill, vote_snap
from kestrel_ingest.adapters.nm_nmlegis.record import BILLS
from kestrel_ingest.adapters.nm_nmlegis.votes import parse_roll_call
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import walk

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nm_nmlegis"
YEAR = 2026


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def vote_files() -> list[str]:
    return sorted(p.name[5:-3] for p in FIXTURES.glob("vote-*.gz"))


def votes_for(bill_type: str, number: int) -> list[tuple[str, bytes]]:
    """The roll calls the runner hands a measure: those filed by its name, and those filed by
    number (the parser keeps only the ones that name it)."""
    return [
        (n, raw(f"vote-{n}")) for n in vote_files() if file_bill(n) in ((bill_type, number), None)
    ]


def bill(bill_type: str, number: int) -> Any:
    return parse_bill(
        raw(f"bill-{bill_type}{number}.html"), YEAR, bill_type, number, votes_for(bill_type, number)
    )


# --- the parser fixtures -----------------------------------------------------------------------


def test_every_fixture_parses_to_its_expected_snapshot() -> None:
    expected = json.loads((FIXTURES / "expected" / "bills.json").read_text())
    assert sorted(expected) == sorted(f"{t} {n}" for t, n in BILLS)
    for t, n in BILLS:
        assert bill(t, n).model_dump(mode="json") == expected[f"{t} {n}"], (t, n)


def test_the_manifest_names_the_runner_urls() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    files = manifest["files"]
    assert files["list-2026.html"]["url"] == endpoints.LIST
    for folder in endpoints.FOLDERS:
        name = f"folder-{folder.replace('/', '-')}.html"
        assert files[name]["url"] == endpoints.folder(YEAR, folder)
    for t, n in BILLS:
        assert files[f"bill-{t}{n}.html"]["url"] == endpoints.bill(YEAR, t, n)
    for name in vote_files():
        assert files[f"vote-{name}"]["url"] == endpoints.vote(YEAR, name)


def test_the_listing_is_every_measure_of_the_session() -> None:
    hidden, sessions = form_fields(raw("form.html"))
    assert set(hidden) == {"__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"}
    assert sessions["2026 Regular"] == "72"
    rows = parse_list(raw("list-2026.html"), "2026 Regular")
    assert len(rows) == 812
    kinds: dict[str, int] = {}
    for r in rows:
        kinds[r.bill_type] = kinds.get(r.bill_type, 0) + 1
    assert kinds == {
        "HB": 378, "SB": 308, "HM": 66, "SM": 32, "HJR": 12, "SJR": 7,
        "SJM": 4, "HJM": 3, "HR": 1, "SR": 1,
    }  # fmt: skip
    keys = {(r.bill_type, r.number) for r in rows}
    assert len(keys) == len(rows)  # one row a measure
    assert set(BILLS) <= keys
    hb9 = next(r for r in rows if (r.bill_type, r.number) == ("HB", 9))
    assert hb9.title == "IMMIGRANT SAFETY ACT" and hb9.actions


def test_the_listing_refuses_another_session_and_a_paged_answer() -> None:
    body = raw("list-2026.html")
    with pytest.raises(ShapeChanged, match="is of '2026 Regular'"):
        parse_list(body, "2025 Regular")
    start = body.index(b'id="MainContent_gridViewLegislation"')
    end = body.index(b">", start) + 1
    paged = body[:end] + b"<tr><td>javascript:__doPostBack('x','Page$2')</td></tr>" + body[end:]
    with pytest.raises(ShapeChanged, match="paged"):
        parse_list(paged, "2026 Regular")
    with pytest.raises(ShapeChanged):
        parse_list(b"<html>Error</html>", "2026 Regular")


def test_measure_ids_and_file_names() -> None:
    assert split_id("*HB 1") == ("HB", 1)  # the star: an emergency clause, not the key
    assert split_id("HJR 12") == ("HJR", 12)
    assert file_bill("HB0009HVOTE.PDF") == ("HB", 9)
    assert file_bill("HJM02HVOTE.PDF") == ("HJM", 2)
    assert file_bill("HJR01HS.PDF") == ("HJR", 1)
    assert file_bill("010.084.PDF") is None
    assert endpoints.bill(YEAR, "HJM", 2).endswith("chamber=H&legType=JM&legNo=2&year=26")
    assert endpoints.vote(YEAR, "HB0009HVOTE.PDF").endswith(
        "/Sessions/26%20Regular/votes/HB0009HVOTE.PDF"
    )


def test_folder_listings_carry_each_file_stamp() -> None:
    entries = {e.name: e for e in parse_folder(raw("folder-votes.html"))}
    assert entries["010.084.PDF"].modified == datetime(2026, 2, 11, 12, 52)
    assert entries["010.084.PDF"].stamp == "2026-02-11T12:52 37512"
    with pytest.raises(ShapeChanged):
        parse_folder(b"<html>not a listing</html>")


# --- roll calls --------------------------------------------------------------------------------


def test_every_roll_call_adds_up() -> None:
    """Section 6, vote sums: the X marks under each column equal the printed counts."""
    for name in vote_files():
        rc = parse_roll_call(raw(f"vote-{name}"))
        assert not rc.count_failed, name
        assert len(rc.casts) == (70 if rc.chamber == "H" else 42), name
        assert counts_match(vote_snap(rc, name, YEAR)) is True, name


def test_roll_calls_say_aye_and_nay() -> None:
    house = parse_roll_call(raw("vote-HB0009HVOTE.PDF"))
    assert house.chamber == "H" and house.voted_on == date(2026, 1, 30)
    assert house.counts["aye"] == 40 and house.counts["nay"] == 29
    positions = {c.position for c in house.casts}
    assert positions <= {"aye", "nay", "not_voting", "excused", "absent"}
    senate = parse_roll_call(raw("vote-HB0009SVOTE.PDF"))
    assert senate.chamber == "S" and senate.result == "pass"
    assert senate.counts["aye"] == 24 and senate.counts["nay"] == 15


def test_a_roll_call_after_midnight_keeps_its_own_date() -> None:
    """Rule 7: the House's last roll call of the session was taken at 00:19 Mountain."""
    rc = parse_roll_call(raw("vote-SB0100HVOTE.PDF"))
    assert rc.voted_on == date(2026, 2, 19)
    assert rc.voted_at is not None and rc.voted_at.astimezone(UTC) == datetime(
        2026, 2, 19, 7, 19, 37, tzinfo=UTC
    )


def test_one_roll_call_under_two_names_is_one_vote() -> None:
    hb2 = bill("HB", 2)
    assert [v.source_key for v in hb2.votes] == ["nm-nmlegis:2026:H:44", "nm-nmlegis:2026:S:131"]
    assert [v.day_seq for v in hb2.votes] == [44, 131]
    assert bill("HB", 3).votes == ()  # HB0003HVOTE.PDF is HB 2's roll call ('HOUSE BILLS 2 AND 3')


def test_a_roll_call_filed_by_number_joins_its_measure() -> None:
    sb96 = bill("SB", 96)
    assert "nm-nmlegis:2026:S:84" in [v.source_key for v in sb96.votes]
    for t, n in BILLS:
        if (t, n) != ("SB", 96):
            assert "nm-nmlegis:2026:S:84" not in [v.source_key for v in bill(t, n).votes]


def test_senate_floor_amendment_roll_calls() -> None:
    hb9 = bill("HB", 9)
    kinds = [(v.motion_kind, v.result) for v in hb9.votes]
    assert kinds == [
        ("passage", None),
        ("amendment", "fail"),
        ("amendment", "fail"),
        ("amendment", "fail"),
        ("passage", "pass"),
    ]
    assert hb9.votes[1].motion.startswith("Senate floor amendment 1:")


# --- measures ----------------------------------------------------------------------------------


def test_each_measure_reaches_the_stage_its_actions_say() -> None:
    stages = {}
    for t, n in BILLS:
        snap = bill(t, n)
        history = walk(snap.origin_chamber_id, snap.actions)
        stages[f"{t} {n}"] = history[-1].to_stage if history else "introduced"
    assert stages == {
        "HB 2": "enacted",  # the budget
        "HB 3": "passed_committee",  # folded into HB 2
        "HB 5": "dead",  # never printed
        "HB 9": "enacted",
        "HB 96": "vetoed",  # a pocket veto
        "HB 103": "dead",  # failed in the Senate
        "HB 153": "vetoed",
        "SB 18": "dead",
        "SB 96": "enacted",
        "SB 100": "dead",  # the Senate failed to concur
        "HJR 1": "passed_both",  # goes to the voters, not the Governor
        "HM 1": "dead",
    }


def test_identity_dates_and_fields() -> None:
    hb9 = bill("HB", 9)
    assert (hb9.source_key, hb9.session_identifier, hb9.bill_type, hb9.base_number) == (
        "2026/HB9", "2026", "HB", 9,
    )  # fmt: skip
    assert hb9.identifier == "HB 9" and hb9.origin_chamber_id == "nm-lower"
    assert hb9.session_law_cite == "2026 N.M. Laws, ch. 5"
    assert hb9.introduced_on == date(2026, 1, 20)
    signed = hb9.actions[-1]
    assert signed.acted_on == date(2026, 2, 5) and signed.classification == ("executive-signature",)
    hb153 = bill("HB", 153)
    veto = hb153.actions[-1]
    # 'Vetoed by Governor' prints no day: the Governor's message gives it.
    assert veto.description == "Vetoed by Governor" and veto.acted_on == date(2026, 3, 11)
    hm1 = bill("HM", 1)
    assert hm1.simple_resolution and hm1.classification == ("memorial",)
    assert hm1.actions[0].classification == ("filing",)  # the prefile referral
    hb2 = bill("HB", 2)
    assert [v.version_label for v in hb2.versions] == [
        "Introduced",
        "HAFC Committee Substitute",
        "SFC Amendment for HB2",
        "Final Version",
    ]
    assert hb2.versions[0].url == endpoints.file(YEAR, "bills/house", "HB0002.pdf")
    assert hb2.committees and all(c.source_key.startswith("nm-nmlegis:") for c in hb2.committees)
    assert [s.kind for s in hb2.sponsors] == ["primary", "primary"]


def test_classify() -> None:
    assert classify("Passed in the Senate - Y:24 N:15") == ("passage",)
    assert classify("Failed to Pass in the Senate, Bill Has Died") == ("failure",)
    assert classify("Senate has failed to concur in House Amendments on a Senate Bill") == ()
    assert (
        classify("SCC: Reported by committee to fall within the purview of a 30 day session") == ()
    )


def test_the_page_digest_ignores_the_frame() -> None:
    body = raw("bill-HB9.html")
    moved = body.replace(b'id="__VIEWSTATE" value="', b'id="__VIEWSTATE" value="x', 1)
    assert moved != body and page_digest(moved) == page_digest(body)
    with pytest.raises(ShapeChanged):
        page_digest(b"<html>Error</html>")
    with pytest.raises(ShapeChanged, match="the page is for"):
        parse_bill(body, YEAR, "HB", 10)
