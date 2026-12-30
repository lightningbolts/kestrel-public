"""K-367 (decision 0437): a lone `not voting` label that equals the not-voting casts exactly
is its own label. The Texas House journal prints "Present, not voting 1" and lists absent and
excused members with no count of their own (K-354, decision 0425); K-352's combined-bucket rule
(decision 0423) had turned that into a mismatch."""

from __future__ import annotations

from datetime import date

from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import CastSnap, VoteSnap


def casts(**by_position: int) -> tuple[CastSnap, ...]:
    return tuple(
        CastSnap(name_raw=f"{position} {i}", position=position)
        for position, n in by_position.items()
        for i in range(n)
    )


def vote(counts: dict[str, int], cast: tuple[CastSnap, ...]) -> VoteSnap:
    return VoteSnap(
        source_key="k367",
        chamber_id="tx-lower",
        voted_on=date(2025, 4, 25),
        motion="Final passage",
        motion_kind="passage",
        threshold="majority_voting",
        result="pass",
        reported_counts=counts,
        casts=cast,
    )


def test_tx_house_present_not_voting_with_uncounted_absent_and_excused() -> None:
    # HB 491, 2025-04-25: Yeas 132, Nays 0, Present, not voting 1; 9 excused and 8 absent listed.
    v = vote(
        {"aye": 132, "nay": 0, "not voting": 1},
        casts(aye=132, excused=9, absent=8, not_voting=1),
    )
    assert counts_match(v) is True


def test_the_combined_reading_still_matches() -> None:
    # Florida: not voting 2 over 1 excused and 1 not voting (K-352).
    v = vote({"yes": 36, "no": 1, "not voting": 2}, casts(aye=36, nay=1, excused=1, not_voting=1))
    assert counts_match(v) is True


def test_neither_reading_fails() -> None:
    v = vote({"aye": 132, "nay": 0, "not voting": 2}, casts(aye=132, excused=9, not_voting=1))
    assert counts_match(v) is False


def test_other_is_always_combined() -> None:
    # `other` never matches the not-voting casts alone.
    v = vote({"yes": 95, "no": 15, "other": 4}, casts(aye=95, nay=15, excused=10, not_voting=4))
    assert counts_match(v) is False


def test_aye_and_nay_still_match_exactly() -> None:
    v = vote({"aye": 131, "nay": 0, "not voting": 1}, casts(aye=132, absent=8, not_voting=1))
    assert counts_match(v) is False
