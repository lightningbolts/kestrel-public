"""K-119 Oregon OData parser on payloads recorded once from the real API (rule 14).

tests/fixtures/or_olis/README.md says what each file is. `expected/batch.json` is the parsed
and normalized snapshot of every fixture bill, checked by hand against the recorded payloads; a
change to the parser that moves it must be read, not regenerated blindly.
"""

from __future__ import annotations

import gzip
import json
import random
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from kestrel_ingest.adapters.or_olis import endpoints
from kestrel_ingest.adapters.or_olis.live import OVERLAP, State, discover
from kestrel_ingest.adapters.or_olis.parse import (
    classify,
    member_name,
    parse_batch,
    reported_counts,
)
from kestrel_ingest.fast.registry import primary_sources
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import normalize
from kestrel_ingest.pipeline.precedence import is_primary, primary_source
from kestrel_ingest.pipeline.stage import bill_state

from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "or_olis"
OR = "ocd-jurisdiction/country:us/state:or/government"


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def batch() -> dict[str, object]:
    snaps, skipped = parse_batch(read("measures"), read("agenda"))
    assert skipped == []
    return {s.identifier: s for s in snaps}


def test_the_batch_matches_its_snapshot() -> None:
    snaps, _ = parse_batch(read("measures"), read("agenda"))
    got = {s.source_key: json.loads(normalize(s).model_dump_json()) for s in snaps}
    expected = json.loads((FIXTURES / "expected" / "batch.json").read_text())
    assert got == expected


def test_stages_follow_the_history() -> None:
    bills = batch()
    stages = {k: bill_state(s, date(2026, 11, 26)).stage for k, s in bills.items()}  # type: ignore[arg-type]
    assert stages == {
        "HB 4014": "dead",  # 'At Desk upon adjournment.' in the Senate on sine die
        "HB 4145": "enacted",
        "HB 4177": "vetoed",  # 'Governor vetoed.' on April 16
        "HCR 201": "passed_both",  # adopted by both chambers; no Governor
        "SB 1501": "enacted",
        "SB 1514": "dead",  # 'In committee upon adjournment.'
    }


def test_the_bill_key_matches_open_states() -> None:
    """Open States' Oregon scraper reads the same API: the session key is its session, the
    prefix its type, and each action its ActionText, ActionDate and Chamber (decision 0014)."""
    hb = batch()["HB 4145"]
    assert (hb.session_identifier, hb.bill_type, hb.base_number) == ("2026R1", "HB", 4145)  # type: ignore[attr-defined]
    assert hb.origin_chamber_id == "or-lower"  # type: ignore[attr-defined]
    concur = [a for a in hb.actions if a.classification == ("concurrence",)]  # type: ignore[attr-defined]
    assert [(a.acted_on, a.chamber_id, a.description) for a in concur] == [
        (
            date(2026, 3, 6),
            "or-lower",
            "House concurred in Senate amendments and repassed bill.",
        )
    ]


def test_every_roll_call_adds_up() -> None:
    """Vote sums (AGENTS.md section 6): the casts by position equal the reported counts."""
    votes = [v for s in batch().values() for v in s.votes]  # type: ignore[attr-defined]
    assert len(votes) == 22
    assert all(counts_match(v) is True for v in votes), [
        (v.source_key, v.reported_counts) for v in votes if counts_match(v) is not True
    ]
    positions = Counter(c.position for v in votes for c in v.casts)
    assert set(positions) <= {"aye", "nay", "excused", "absent"}  # never yes or no (rule 9)


def test_joint_ways_and_means_lists_each_vote_once() -> None:
    """JWM files each vote under two report ids with the same members: one roll call of 24."""
    sb = batch()["SB 1501"]
    jwm = [v for v in sb.votes if v.committee_source_key == "or-olis:JWM"]  # type: ignore[attr-defined]
    assert [(len(v.casts), v.reported_counts, v.chamber_id) for v in jwm] == [
        (24, {"aye": 22, "excused": 2}, "or-upper")  # the bill was in the Senate that day
    ]


def test_vote_text_counts() -> None:
    assert reported_counts(
        "Ayes, 50; Nays, 3--Gamba, Grayber, Walters; Excused, 5--Hartman, Javadi, Levy B,"
        " Owens, Valderrama; Excused for Business of the House, 2--Nelson, Speaker Fahey."
    ) == {"aye": 50, "nay": 3, "excused": 7}
    assert reported_counts("Ayes, 30.") == {"aye": 30}
    assert reported_counts(None) == {}
    assert reported_counts("Ayes, 3; Paired, 1--Smith.") == {}  # an unknown label: casts decide


def test_member_codes() -> None:
    assert member_name("Sen President Wagner") == ("Wagner", "or-upper")
    assert member_name("Rep Levy B") == ("Levy B", "or-lower")
    assert member_name("Speaker Fahey") == ("Fahey", "or-lower")
    assert member_name("Sen Manning Jr") == ("Manning Jr", "or-upper")


def test_classifier() -> None:
    assert classify("Introduction and first reading. Referred to President's desk.") == (
        "introduction",
        "reading-1",
    )
    assert classify("Referred to Rules.") == ("referral-committee",)
    assert classify("Motion to re-refer to Judiciary failed.") == ()
    assert classify("Third reading. Carried by Hudson.") == ("reading-3",)
    assert classify("Governor vetoed.") == ("executive-veto",)
    assert classify("At Desk upon adjournment.") == ("failure",)


def test_the_change_lists_name_the_changed_bills() -> None:
    """Each recorded change list parses to its bills, and the high-water marks move to the
    newest stamp each table returned."""
    since = datetime(2026, 3, 6, 14, 30)
    state = State(since={t.name: since.isoformat() for t in endpoints.CHANGE_TABLES})
    routes = {
        endpoints.changes(t, ["2026R1"], since - OVERLAP): Recorded(read(f"changes-{t.name}"))
        for t in endpoints.CHANGE_TABLES
    }
    stored: list[object] = []
    found = discover(ReplayHttp(routes), state, ["2026R1"], stored.append, date(2026, 3, 6))
    assert found.bills == {
        ("2026R1", "HB", 4014),
        ("2026R1", "HB", 4145),
        ("2026R1", "HB", 4177),
        ("2026R1", "SB", 1514),
    }
    assert len(stored) == len(endpoints.CHANGE_TABLES)  # every list stored raw first
    assert state.since["actions"] == "2026-03-06T16:41:38"
    assert state.since["measures"] == since.isoformat()  # an empty list keeps its mark


def test_batches_fit_the_servers_url_limit() -> None:
    rng = random.Random(119)
    bills = [("HB", n) for n in rng.sample(range(2001, 4400), 400)]
    bills += [("SB", n) for n in rng.sample(range(1, 1300), 150)] + [("HCR", 201)]
    out = endpoints.batches("2025R1", bills)
    assert sorted(b for chunk in out for b in chunk) == sorted(bills)
    for chunk in out:
        assert len(chunk) <= endpoints.BATCH_BILLS
        assert len(endpoints.measures("2025R1", chunk)) <= endpoints.MAX_URL
        assert len(endpoints.agenda_items("2025R1", chunk)) <= endpoints.MAX_URL
    # Consecutive numbers share one range clause, so a backfill batch holds 50 bills.
    run = endpoints.batches("2025R1", [("HB", n) for n in range(2001, 2101)])
    assert [len(c) for c in run] == [50, 50]


def test_oregon_is_the_fast_adapters_state() -> None:
    """Source precedence (decision 0014): or-olis owns Oregon's bills; Open States fills."""
    assert primary_sources()[OR] == "or-olis"
    assert primary_source(OR) == "or-olis"
    assert not is_primary("openstates", OR)
