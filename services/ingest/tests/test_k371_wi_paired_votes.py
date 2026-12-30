"""K-371 (decision 0441): Wisconsin Assembly paired members.

An Assembly roll call lists a pair below the table, not in it ("PAIRED AYE: TITTL",
"PAIRED NAY: RIVERA-WAGNER"), and prints "PAIRED - 2" among the counts. The parser read only the
table, so the two members had no cast, and the commit's count check did not know the "paired"
label: every Assembly vote with a pair was stored with counts_match false (23 of the 25 Wisconsin
Assembly mismatches in the 2025 session). Fixtures were recorded once from the real site
(tests/fixtures/k371_wi_paired/README.md, k369_wi_legis/README.md); no test calls the network.
"""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.wi_legis import parse
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import CastSnap, VoteSnap

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PAIRS = {
    "av0169": ("k369_wi_legis", "TITTL", "RIVERA-WAGNER"),
    "av0036": ("k371_wi_paired", "ZIMMERMAN", "MIRESSE"),
    "av0103": ("k371_wi_paired", "MURSAU", "CLANCY"),
}


def roll(vote_id: str) -> parse.RollCall:
    folder = PAIRS[vote_id][0]
    body = gzip.decompress((FIXTURES / folder / f"roll-{vote_id}.html.gz").read_bytes())
    return parse.roll_call(vote_id, body)


@pytest.mark.parametrize("vote_id", sorted(PAIRS))
def test_the_pair_below_the_table_becomes_two_casts(vote_id: str) -> None:
    _, aye, nay = PAIRS[vote_id]
    r = roll(vote_id)
    casts = dict(r.casts)
    assert casts[aye] == "paired_aye" and casts[nay] == "paired_nay"
    by = Counter(p for _, p in r.casts)
    assert by["paired_aye"] + by["paired_nay"] == r.counts["paired"] == 2
    assert by["aye"] == r.counts["aye"] and by["nay"] == r.counts["nay"]
    assert by["not_voting"] == r.counts["not voting"]
    assert len(r.casts) == len(set(casts))  # nobody twice


def test_a_paired_vote_passes_the_count_check() -> None:
    p = parse.proposal_page(
        gzip.decompress((FIXTURES / "k369_wi_legis/ab461.html.gz").read_bytes()),
        parse.bill_ref("ab461"),  # type: ignore[arg-type]
    )
    [row] = [h for h in p.history if "av0169" in h.votes]
    vote = parse.vote_snap(row, roll("av0169"))
    assert vote.reported_counts["paired"] == 2
    assert counts_match(vote) is True


def _vote(counts: dict[str, int], positions: list[str]) -> VoteSnap:
    return VoteSnap(
        source_key="x",
        chamber_id="wi-lower",
        voted_on=date(2026, 1, 15),
        motion="Read a third time and passed",
        motion_kind="passage",
        threshold="majority_voting",
        reported_counts=counts,
        casts=tuple(CastSnap(name_raw=f"M{i}", position=p) for i, p in enumerate(positions)),  # type: ignore[arg-type]
    )


def test_a_paired_count_with_no_paired_casts_still_fails() -> None:
    counts = {"aye": 1, "nay": 1, "not voting": 0, "paired": 2}
    assert counts_match(_vote(counts, ["aye", "nay", "not_voting", "not_voting"])) is False
    assert counts_match(_vote(counts, ["aye", "nay", "paired_aye", "paired_nay"])) is True


def test_paired_casts_do_not_fill_a_combined_not_voting_bucket() -> None:
    # "not voting" is a bucket here (no present, excused or absent label): the paired casts
    # have their own label and stay out of it.
    counts = {"aye": 1, "nay": 0, "not voting": 1, "paired": 2}
    assert counts_match(_vote(counts, ["aye", "not_voting", "paired_aye", "paired_nay"])) is True
    assert counts_match(_vote(counts, ["aye", "paired_aye", "paired_nay"])) is False
