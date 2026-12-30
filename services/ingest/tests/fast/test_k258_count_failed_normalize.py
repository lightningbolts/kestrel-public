"""K-258: a vote that fails the count check keeps `count_failed` through normalize.

`VoteSnap.count_failed` is left out of the dump (and so of the content hash). `normalize`
rebuilt the snapshot from that dump, so the flag was lost, `counts_match` saw a vote with no
casts and returned None, and the vote's alerts did not wait for review (spec section 15).

The California fixture (tests/fixtures/ca_leginfo, recorded once, rule 14) has one roll call
whose member rows disagree with its summary: AB 1117's committee vote of July 15, 2025.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest.adapters.ca_leginfo import parse
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import BillSnapshot, VoteSnap

from fast.kit import count
from fast.test_k109_ca_db import backfill
from fast.test_k109_ca_parse import full

AB1117 = "202520260AB1117"
FAILED = "ca-leginfo:202520260AB1117:CS71|2025-07-15 00:00:00|1|147504"


def _vote(source_key: str, *, failed: bool) -> VoteSnap:
    return VoteSnap(
        source_key=source_key,
        chamber_id="ocd-chamber/upper",
        voted_on=date(2026, 3, 2),
        motion="Do pass",
        motion_kind="committee",
        threshold="majority_committee",
        reported_counts={"aye": 5, "nay": 2},
        count_failed=failed,
    )


def _with_votes(snap: BillSnapshot, votes: tuple[VoteSnap, ...]) -> BillSnapshot:
    return snap.model_copy(update={"votes": votes})


def _ab1117() -> BillSnapshot:
    docs, codes = full()
    return parse.parse_bill(AB1117, docs[AB1117], codes)


def test_count_failed_survives_normalize_and_fails_the_count_check() -> None:
    base = _ab1117()
    # Listed out of order, so normalize re-sorts them: the flag follows its vote's key.
    snap = _with_votes(base, (_vote("z-failed", failed=True), _vote("a-fine", failed=False)))
    out = normalize(snap)
    by_key = {v.source_key: v for v in out.votes}
    assert by_key["z-failed"].count_failed and not by_key["a-fine"].count_failed
    assert counts_match(by_key["z-failed"]) is False
    assert counts_match(by_key["a-fine"]) is None  # counts but no casts: nothing to compare


def test_count_failed_stays_out_of_the_content_hash() -> None:
    base = _ab1117()
    flagged = normalize(_with_votes(base, (_vote("k", failed=True),)))
    plain = normalize(_with_votes(base, (_vote("k", failed=False),)))
    assert content_hash(flagged) == content_hash(plain)
    assert normalize(flagged) == flagged  # normalize is idempotent with the flag set


def test_the_california_fixture_vote_that_fails_its_count_stays_flagged() -> None:
    out = normalize(_ab1117())
    (failed,) = [v for v in out.votes if v.count_failed]
    assert failed.source_key == FAILED and failed.casts == ()
    assert counts_match(failed) is False


def test_the_stored_california_vote_fails_its_count_check(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    assert count(conn, "select count(*) from core.votes where source_key = %s", FAILED) == 1
    stored = count(
        conn,
        "select count(*) from core.votes where source_key = %s and counts_match is false",
        FAILED,
    )
    assert stored == 1
