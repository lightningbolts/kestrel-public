"""Source order is display metadata, independent of content and identity."""

import json
from pathlib import Path

from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import Org, _Chambers, _vote, vote_sequence


def test_openstates_michigan_roll_call() -> None:
    path = Path(__file__).parent / "fixtures/openstates/mi_k338_votes.json"
    row = json.loads(path.read_bytes())["opencivicdata_voteevent"][0]
    j = JURISDICTIONS["mi"]
    org = Org(row["organization_id"], "Senate", "upper", None)
    vote = _vote(
        j,
        _Chambers(j, {org.id: org}),
        row["id"],
        row["motion_text"],
        row["motion_classification"],
        row["start_date"],
        row["result"],
        org.id,
        {"yes": 20},
        [],
        {},
        row["dedupe_key"],
        row["identifier"],
        row["extras"],
        None,
        row["order"],
    )
    assert vote.day_seq == 698
    assert vote.voted_at is None


def test_openstates_prefers_explicit_numbers_and_ignores_opaque_ids() -> None:
    assert vote_sequence("Roll Call No. 27", {}, "", 5, 1) == 27
    assert vote_sequence("0042", {}, "", None, 0) == 42
    assert vote_sequence("", {"roll_call_number": "11"}, "", 2, 1) == 11
    assert vote_sequence("", {}, "", 4, 1) == 4
    assert vote_sequence("", {}, "", None, 3) == 3
    assert vote_sequence("HB1234", {}, "Passage 53-12", None, 0) is None


def test_key_backfill() -> None:
    from kestrel_ingest.backfill.vote_order import key_order

    for adapter, key, seq in (
        ("wa-wslws", "wa-wslws:2025-26:Senate:15:2026-03-12", 15),
        ("al-alison", "al-alison:2026RS:Senate:1267:SB361", 1267),
        ("ms-billstatus", "ms-billstatus:2026:house:0030002:HC2", 30002),
        ("ne-legislature", "ne-legislature/vote/11438", 11438),
        ("sd-legislature", "sd-legislature/vote/82647", 82647),
        ("id-legislature", "2025/H0003/10", 10),
        ("ak-basis", "34/H0003", 3),
        ("md-mgaleg", "2026RS/votes/house/0062", 62),
        ("md-mgaleg", "2026RS/votes_comm/hb0003_eee", None),
        ("ma-malegislature-votes", "ma-malegislature:193:Senate:23", 23),
        ("nm-nmlegis", "nm-nmlegis:2025:H:102", 102),
        ("wi-legis", "av0001", 1),
        ("fl-flhouse", "2026/HB 103/vote/24451", 24451),
    ):
        assert key_order(adapter, key) == (seq, None)
    seq, at = key_order(
        "ca-leginfo", "ca-leginfo:202520260AB1:AFLOOR|2025-06-02 13:44:03|1007|184855"
    )
    assert seq == 1007 and at is not None
    assert at.isoformat() == "2025-06-02T13:44:03-07:00"


def test_stored_journals_and_totals() -> None:
    import gzip

    from kestrel_ingest.backfill.vote_order import raw_sequences

    def raw(name: str) -> bytes:
        return gzip.decompress((Path(__file__).parent / "fixtures" / (name + ".gz")).read_bytes())

    house = raw_sequences(
        raw("mn_legislature/house/304-HF0001.html"),
        "mn-legislature-votes",
        "mn-legislature:house:2025s1:HF0001",
    )
    assert list(house.values()) == [13, 14]
    senate = raw_sequences(
        raw("mn_legislature/senate/20250410020.pdf"),
        "mn-legislature-votes",
        "mn-legislature:senate:2025-2026:20250410020",
    )
    assert senate["mn-legislature:senate:2025-2026:20250410020:HF0124:1"] == 2
    journal = raw_sequences(
        raw("mo_legislature/house-journal-046"), "mo-legislature-journal", "mo-lower"
    )
    assert journal["mo-journal/H/20260402/HB1740/1"] == 21
    totals = raw_sequences(raw("nj_njleg/totals-A4071.json"), "nj-njleg-votes", "222:A4071")
    assert totals["nj-njleg:222:A:2026-03-23:A4071:motion-tab-motion:2"] == 23
    nh = raw_sequences(raw("nh_gencourt/RollCallSummary.txt"), "nh-gencourt", "")
    assert nh["2026/S/HB1369/20260819/24-0"] == 88
    assert nh["2026/H/HB1217/20260305/168-180"] == 115
    assert nh["2026/H/HB1217/20260305/168-180/2"] == 116
    me = raw_sequences(raw("me_legislature/items-live.json"), "me-legislature", "")
    assert me["rollcall/15860"] == 900


def test_sequence_survives_normalization_without_changing_content() -> None:
    from datetime import date

    from kestrel_ingest.adapters.ny_nysenate.parse import parse_bill
    from kestrel_ingest.pipeline.normalize import content_hash, normalize

    fixture = Path(__file__).parent / "fixtures/ny_nysenate/shape/bill-2025-S1234-after.json"
    snap = parse_bill(fixture.read_bytes(), today=date(2026, 1, 1))
    original = normalize(snap)
    changed = normalize(
        snap.model_copy(update={"votes": (snap.votes[0].model_copy(update={"day_seq": 42}),)})
    )
    assert original.votes[0].day_seq == 2
    assert changed.votes[0].day_seq == 42
    assert content_hash(original) == content_hash(changed)
