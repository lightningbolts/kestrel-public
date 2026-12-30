"""K-371 (decision 0441): `--fill-casts` reads again a bill whose Assembly roll call printed
paired members and does not add up, even when an earlier fill read it, so the 23 Wisconsin votes
stored before the pairs were named get them. Once the counts match the bill leaves the list.
Recorded fixtures only (tests/fixtures/wi_legis); no test calls the site (rule 14).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fast import wi_fixtures as wi
from fast.kit import ReplayHttp
from kestrel_ingest.adapters.wi_legis import live, parse
from kestrel_ingest.adapters.wi_legis.parse import WI
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

FEB18 = datetime(2026, 2, 19, 5, 0, tzinfo=UTC)


@pytest.fixture
def conn() -> Iterator[Any]:
    """A scratch database copied from the migrated one, as the normalizer."""
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    c = wa_db.connect(name)
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def _one_roll_call(conn: Any) -> tuple[Any, str]:
    """A roll call this adapter stored with its casts, and its bill's code."""
    cur = conn.cursor()
    cur.execute(
        "select v.id, b.bill_type, b.base_number from core.votes v"
        " join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s and v.record_kind = 'roll_call' and v.removed_at is null"
        " and exists (select 1 from core.vote_casts c where c.vote_id = v.id)"
        " order by v.source_key limit 1",
        (WI,),
    )
    vote_id, bill_type, number = cur.fetchone()
    conn.commit()
    ref = parse.bill_ref(f"{bill_type}{number}")
    assert ref is not None
    return vote_id, ref.code


def _set(conn: Any, vote_id: Any, counts: dict[str, int], match: bool) -> None:
    cur = conn.cursor()
    cur.execute(
        "update core.votes set reported_counts = %s, counts_match = %s where id = %s",
        (json.dumps(counts), match, vote_id),
    )
    conn.commit()


def test_a_paired_vote_that_does_not_add_up_is_read_again(tmp_path: Any, conn: Any) -> None:
    http = ReplayHttp(wi.site(wi.BEFORE, last_vote=wi.LAST_VOTE_BEFORE))
    result = live.run_live(conn, http, LocalRawStore(tmp_path / "raw"), now=FEB18)
    assert result is not None and result.status == "succeeded", result and result.errors
    vote_id, code = _one_roll_call(conn)
    state = live.State.load(load_cursor(conn, parse.SOURCE, WI).value)
    state.filled = [code]  # an earlier fill already read this bill
    assert code not in live.fill_todo(conn, state)

    # As stored before K-371: the source printed a pair, the casts lack it, the check failed.
    _set(conn, vote_id, {"aye": 61, "nay": 35, "paired": 2, "not voting": 1}, False)
    assert code in live.fill_todo(conn, state)

    # Once the pair is named the counts match, and the bill is not read again.
    _set(conn, vote_id, {"aye": 61, "nay": 35, "paired": 2, "not voting": 1}, True)
    assert code not in live.fill_todo(conn, state)

    # A mismatch with no pair is not this fill's business.
    _set(conn, vote_id, {"aye": 61, "nay": 35, "not voting": 1}, False)
    assert code not in live.fill_todo(conn, state)
