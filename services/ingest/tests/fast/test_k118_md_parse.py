"""K-118 Maryland parser tests on fixtures recorded once from mgaleg.maryland.gov (rule 14).

The fixtures (tests/fixtures/md_mgaleg, README there) are the whole 2026 master list, thirteen
bill pages chosen for their outcomes, and every roll call PDF those pages link.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from kestrel_ingest.adapters.md_mgaleg.adapter import is_floor_sheet
from kestrel_ingest.adapters.md_mgaleg.history import ShapeChanged, parse_history, vote_links
from kestrel_ingest.adapters.md_mgaleg.parse import (
    bill_numbers_in,
    bill_parts,
    classify,
    master_digests,
    master_records,
    record_digest,
    regular_session_dates,
    session_code,
    session_identifier,
    snapshot,
)
from kestrel_ingest.adapters.md_mgaleg.votes import parse_committee, parse_floor

from fast import md_kit as k

TODAY = date(2026, 11, 26)


def snap(number: str):  # type: ignore[no-untyped-def]
    records = {r["BillNumber"]: r for r in k.master((number,))}
    sheets = {
        h: (parse_floor(b) if is_floor_sheet(h) else parse_committee(b))
        for h, b in k.sheets_of(number).items()
    }
    return snapshot(k.CODE, records[number], k.rows(number), sheets, TODAY)


# --- sessions and bill numbers -------------------------------------------------------------------


def test_session_codes_and_constitutional_dates() -> None:
    assert session_code(date(2026, 11, 26)) == "2026RS"
    assert session_code(date(2026, 12, 1)) == "2027RS"  # prefiling for the next session
    assert session_identifier("2026RS") == "2026"
    assert session_identifier("2026S1") == "2026s1"
    # The second Wednesday of January, for 90 days (Constitution, Article III, section 14).
    assert regular_session_dates(2026) == (date(2026, 1, 14), date(2026, 4, 13))
    assert regular_session_dates(2027) == (date(2027, 1, 13), date(2027, 4, 12))
    # The 2026 first readings fall on the first day.
    assert k.rows("HB0007")[1].calendar_on == date(2026, 1, 14)


def test_bill_numbers() -> None:
    assert bill_parts("HB0001") == ("HB", 1, "md-lower")
    assert bill_parts("SJ0005") == ("SJ", 5, "md-upper")
    assert bill_parts("HS0002") == ("HS", 2, "md-lower")
    with pytest.raises(ValueError):
        bill_parts("XB0001")
    text = "HB 1 (Delegate Korman) ... SB0002 and HJ 5; not HB0 or ABC HB12345"
    assert bill_numbers_in(text) == ["HB0001", "SB0002", "HJ0005"]


# --- the master list -----------------------------------------------------------------------------


def test_the_master_list_reads_every_record() -> None:
    body = k.unpack("2026RS/legislation.json.xz")
    records = master_records(body)
    assert len(records) == 2671
    assert set(k.SAMPLE) <= set(records)
    assert records["HB0007"]["ChapterNumber"] == "CH0030"
    # The next session's list, before prefiling, is an empty body: no bills, not an error.
    assert master_records(k.unpack("2027RS/legislation.json")) == {}


def test_the_record_digest_ignores_the_status_stamp() -> None:
    # Every record carries the same StatusCurrentAsOf, rewritten on each publish, so the digest
    # leaves it out (decision 0254): a republished list with no change queues no bill.
    (record,) = k.master(("HB0001",))
    restamped = {**record, "StatusCurrentAsOf": "2027-01-01T00:00:00"}
    assert record_digest(restamped) == record_digest(record)
    assert record_digest({**record, "ChapterNumber": "CH0001"}) != record_digest(record)
    digests = master_digests({r["BillNumber"]: r for r in k.master()})
    assert len(digests) == len(k.SAMPLE) and len(set(digests.values())) == len(k.SAMPLE)


def test_a_changed_master_list_shape_is_refused() -> None:
    (record,) = k.master(("HB0001",))
    for broken in (
        b"<html>maintenance</html>",
        b'{"bills": []}',
        json.dumps([{k_: v for k_, v in record.items() if k_ != "Sponsors"}]).encode(),
    ):
        with pytest.raises(ShapeChanged):
            master_records(broken)


# --- the bill page -------------------------------------------------------------------------------


def test_the_history_table() -> None:
    rows = k.rows("HB0007")
    assert [r.chamber for r in rows][:3] == ["House", "House", ""]
    assert rows[0].action == "Pre-filed" and rows[0].calendar_on == date(2025, 9, 30)
    post = [r for r in rows if r.chamber == "Post Passage"]
    assert [r.action for r in post] == ["Approved by the Governor - Chapter 30"]
    # The roll calls, in the order the page lists them, each once.
    assert vote_links(rows) == [
        "/2026RS/votes_comm/hb0007_hlt.pdf",
        "/2026RS/votes/house/0100.pdf",
        "/2026RS/votes_comm/hb0007_fin.pdf",
        "/2026RS/votes/senate/0804.pdf",
    ]
    links = all_vote_links()
    assert all(link.startswith("/2026RS/votes") for link in links)


def test_a_changed_page_shape_is_refused() -> None:
    with pytest.raises(ShapeChanged):
        parse_history(b"<html><body>No history</body></html>")
    with pytest.raises(ShapeChanged):
        parse_history(
            b'<table id="detailsHistory"><tbody><tr><td>House</td><td>1/14/2026</td>'
            b"</tr></tbody></table>"
        )


def test_classification() -> None:
    cases = {
        "Pre-filed": (("filing",), "chamber", None),
        "First Reading Health": (("reading-1", "referral-committee"), "chamber", "Health"),
        "Referred Finance": (("referral-committee",), "chamber", "Finance"),
        "Favorable with Amendments Report by Judicial Proceedings": (
            ("committee-passage", "committee-passage-favorable"),
            "committee",
            "Judicial Proceedings",
        ),
        "Third Reading Passed (97-30)": (("reading-3", "passage"), "chamber", None),
        "Approved by the Governor - Chapter 30": (("executive-signature",), "executive", None),
        "Vetoed by the Governor (Policy)": (("executive-veto",), "executive", None),
        "Overridden (99-30)": (("veto-override-passage",), "chamber", None),
        "Hearing 1/27 at 3:00 p.m.": ((), "chamber", None),
    }
    for text, expected in cases.items():
        assert classify(text) == expected, text


# --- roll calls ----------------------------------------------------------------------------------


def all_vote_links() -> list[str]:
    return sorted({h for n in k.SAMPLE for h in vote_links(k.rows(n))})


def test_every_recorded_roll_call_adds_up() -> None:
    links = all_vote_links()
    assert len(links) == 43
    for href in links:
        body = k.vote_pdf(href)
        sheet = parse_floor(body) if is_floor_sheet(href) else parse_committee(body)
        assert not sheet.count_failed, href
        by_position = {p: sum(1 for c in sheet.casts if c.position == p) for p in sheet.counts}
        assert by_position == sheet.counts, href  # the vote sum check, section 15
        assert all(c.name and not c.name.startswith("*") for c in sheet.casts), href


def test_a_floor_tally_sheet() -> None:
    sheet = parse_floor(k.vote_pdf("/2026RS/votes/house/0062.pdf"))
    assert sheet.chamber == "house" and sheet.sequence == 62
    assert sheet.voted_on == date(2026, 2, 6)
    assert sheet.voted_at is not None and (sheet.voted_at.hour, sheet.voted_at.minute) == (12, 30)
    assert sheet.counts == {"aye": 97, "nay": 30, "not_voting": 3, "excused": 0, "absent": 11}
    assert sheet.casts[0].name == "Speaker" and sheet.casts[0].position == "aye"


def test_a_reprinted_sheet_skips_its_copy_stamp() -> None:
    sheet = parse_floor(k.vote_pdf("/2026RS/votes/senate/1393.pdf"))
    assert not sheet.count_failed
    assert all("COPY" not in c.name for c in sheet.casts)


def test_a_committee_voting_record() -> None:
    sheet = parse_committee(k.vote_pdf("/2026RS/votes_comm/hb0001_ent.pdf"))
    assert sheet.chamber == "committee" and sheet.final_action == "FWA"
    assert sheet.voted_on == date(2026, 1, 30)
    assert sheet.counts == {"aye": 12, "nay": 5, "present": 0, "excused": 2, "absent": 0}
    # The chair and vice chair are named without their titles.
    assert sheet.casts[0].name == "Guyton, M."
    assert not any(c.name.endswith(("Chair", "Vice")) for c in sheet.casts)


def test_a_sheet_that_does_not_add_up_keeps_its_counts_and_drops_its_casts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kestrel_ingest.adapters.md_mgaleg import votes

    body = k.vote_pdf("/2026RS/votes/house/0062.pdf")
    real = votes._segments

    def one_name_short(b: bytes) -> list[list[str]]:
        lines = real(b)
        for i, line in enumerate(lines):
            if " ".join(line).startswith("Voting Nay"):
                lines[i + 1] = lines[i + 1][1:]
                break
        return lines

    monkeypatch.setattr(votes, "_segments", one_name_short)
    sheet = parse_floor(body)
    assert sheet.count_failed and sheet.casts == ()
    assert sheet.counts["nay"] == 30


# --- snapshots -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("HB0001", ("HB 1", "bill", None, 19, 2, 7, date(2025, 9, 15))),
        ("SB0002", ("SB 2", "bill", None, 3, 1, 0, date(2025, 9, 3))),
        ("HB0007", ("HB 7", "bill", "Chapter 30", 13, 3, 4, date(2025, 9, 30))),
        ("HB0014", ("HB 14", "bill", "Chapter 775", 30, 4, 6, date(2025, 8, 22))),
        ("HB0107", ("HB 107", "bill", "Chapter 870", 28, 4, 6, date(2025, 10, 24))),
        ("HB0862", ("HB 862", "bill", "Chapter 879", 18, 3, 6, date(2026, 2, 4))),
        ("HB0344", ("HB 344", "bill", None, 5, 1, 1, date(2026, 1, 19))),
        ("HB0039", ("HB 39", "bill", None, 5, 1, 1, date(2025, 10, 15))),
        ("HB0390", ("HB 390", "bill", None, 1, 1, 0, date(2026, 1, 21))),
        ("SB0001", ("SB 1", "bill", "Chapter 612", 24, 4, 11, date(2025, 9, 15))),
        ("HJ0005", ("HJ 5", "joint resolution", None, 4, 2, 0, date(2026, 1, 27))),
        ("HS0002", ("HS 2", "resolution", None, 3, 1, 1, date(2026, 3, 18))),
        ("SJ0005", ("SJ 5", "joint resolution", None, 1, 1, 0, date(2026, 2, 23))),
    ],
)
def test_each_sample_bill_snapshot(number: str, expected: tuple[object, ...]) -> None:
    s = snap(number)
    got = (
        s.identifier,
        s.classification[0],
        s.session_law_cite,
        len(s.actions),
        len(s.versions),
        len(s.votes),
        s.introduced_on,
    )
    assert got == expected
    assert s.session_identifier == "2026" and s.source_key == f"2026RS/{number}"
    assert s.session_ended  # after sine die, a bill short of passage is dead
    assert s.simple_resolution == number.startswith(("HS", "SR"))


def test_hb1_actions_and_votes() -> None:
    s = snap("HB0001")
    first = s.actions[1]
    assert first.classification == ("introduction", "reading-1", "referral-committee")
    assert first.committee_ref == "Environment and Transportation"
    assert first.acted_on == date(2026, 1, 14) and first.chamber_id == "md-lower"
    passage = [a for a in s.actions if "passage" in a.classification]
    assert [(a.acted_on, a.chamber_id) for a in passage] == [(date(2026, 2, 6), "md-lower")]
    by_key = {v.source_key: v for v in s.votes}
    third = by_key["2026RS/votes/house/0062"]
    assert third.day_seq == 62
    assert (third.motion_kind, third.result, third.threshold) == (
        "passage",
        "pass",
        "majority_elected",
    )
    committee = by_key["2026RS/votes_comm/hb0001_ent"]
    assert committee.day_seq is None
    assert committee.motion_kind == "committee" and committee.committee_source_key is None
    assert committee.reported_counts["aye"] == 12


def test_post_passage_actions() -> None:
    signed = snap("HB0007").actions[-1]
    assert (signed.chamber_id, signed.actor, signed.classification) == (
        None,
        "executive",
        ("executive-signature",),
    )
    overridden = [a.classification for a in snap("HB0862").actions if a.classification]
    assert overridden[-4:] == [
        ("executive-veto",),
        ("veto-override-passage",),
        ("veto-override-passage",),
        ("became-law",),
    ]
    assert snap("HB0107").actions[-1].classification == ("became-law",)  # without signature


def test_a_session_in_progress_is_not_ended() -> None:
    records = {r["BillNumber"]: r for r in k.master(("HB0390",))}
    s = snapshot(k.CODE, records["HB0390"], k.rows("HB0390"), {}, date(2026, 3, 1))
    assert not s.session_ended
