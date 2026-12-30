"""K-978 (decision 0875): the positions a state's reports take on a bill are stored with the
filings they come from. Each stored list equals what the pages read from the reports before (kept
here word for word), a change to a report moves only the keys it touches, and a state whose reports
state no position stores none."""

from __future__ import annotations

import json
from typing import Any

import pytest
from k978_state_seed import WA, seed
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.lobbying import rollups
from test_k959_state_lobbying import co, conn, one, query  # noqa: F401

# apps/web/lib/data/lobbyingPublic.ts readPositions, before K-978's review.
LIVE = """with recursive down(root, id, depth) as (
   select id, id, 0 from core.orgs where merged_into is null
   union all
   select d.root, o.id, d.depth + 1 from core.orgs o join down d on o.merged_into = d.id
 )
 select {key} as key, l.bill_id::text as bill, p->>'position' as position,
        array_agg(distinct p->>'as_written' order by p->>'as_written' desc) as words,
        max(r.period_start)::text as last, count(distinct r.source_key)::int as reports
   from down d
   join core.lobby_bill_links l on l.org_id = d.id and l.via = 'report'
   join core.bills b on b.id = l.bill_id
   join core.sessions s on s.id = b.session_id
   cross join lateral jsonb_array_elements(l.evidence->'reports') e
   join core.lobby_reports r on r.source_key = e->>'source_key' and r.removed_at is null
   cross join lateral jsonb_array_elements(r.positions) p
  where p->>'session' = s.identifier and p->>'type' = b.bill_type
    and (p->>'number')::int = b.base_number {only}
  group by 1, 2, 3 order by 1, 2, last desc, reports desc, position"""


@pytest.fixture
def seeded(conn: Any) -> dict[str, Any]:  # noqa: F811
    ensure_state(conn, "wa")
    ids = seed(conn)
    assert rollups.refresh(conn) is not None
    return ids


def live(db: Any, key: str, only: str = "") -> dict[tuple[str, str], list[dict[str, Any]]]:
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for k, bill, position, words, last, reports in query(db, LIVE.format(key=key, only=only)):
        out.setdefault((k, bill), []).append(
            {"position": position, "words": words, "last": last, "reports": reports}
        )
    return out


def lists(db: Any, sql: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
    return {(k, bill): json.loads(v) if isinstance(v, str) else v for k, bill, v in query(db, sql)}


def assert_stored_as_reported(db: Any) -> int:
    orgs = lists(db, "select org_id::text, bill_id::text, positions from core.lobby_org_bills"
                     " where positions <> '[]'")  # fmt: skip
    assert orgs == live(db, "d.root::text")
    filers = lists(db, "select filer_key, b->>'billId', b->'positions' from"
                       " core.lobby_filer_summaries, jsonb_array_elements(bills) b"
                       " where b ? 'positions'")  # fmt: skip
    assert filers == live(db, "r.filer_key", "and r.filer_key is not null")
    top = lists(db, "select t->>'orgId', bill_id::text, t->'positions' from"
                    " core.lobby_bill_summaries, jsonb_array_elements(top_orgs) t"
                    " where t ? 'positions'")  # fmt: skip
    assert top and all(orgs[k] == v for k, v in top.items())
    return len(orgs)


def test_stored_positions_equal_the_reports(conn: Any, seeded: dict[str, Any]) -> None:  # noqa: F811
    assert assert_stored_as_reported(conn) > 60
    assert one(conn, "select count(*) from core.lobby_org_bills where jurisdiction_id <> %s"
                     " and positions <> '[]'", co().jurisdiction) == 0  # fmt: skip


def test_a_report_moves_only_what_shows_it(conn: Any, seeded: dict[str, Any]) -> None:  # noqa: F811
    org, bill = query(
        conn, "select org_id::text, bill_id::text from core.lobby_org_bills where bill_id = %s"
              " order by org_id limit 1", seeded["busy"]
    )[0]  # fmt: skip
    before = one(conn, "select positions::text from core.lobby_org_bills where org_id = %s"
                       " and bill_id = %s", org, bill)  # fmt: skip
    # A report whose words change, and nothing else about it.
    query(conn, "update core.lobby_reports set positions = jsonb_build_array(positions->0 ||"
                " '{\"position\": \"oppose\", \"as_written\": \"Changed\"}'), changed_at = now()"
                " where org_id = %s and period_start = '2026-03-01'", org)  # fmt: skip
    counts = rollups.refresh(conn)
    assert counts is not None
    assert (counts["orgs_recomputed"], counts["filers_recomputed"], counts["bills_recomputed"]) == (
        1, 1, 1,
    )  # fmt: skip
    after = one(conn, "select positions::text from core.lobby_org_bills where org_id = %s"
                      " and bill_id = %s", org, bill)  # fmt: skip
    assert after != before and "Changed" in after
    assert_stored_as_reported(conn)
    # Removed: its position goes with its filing.
    query(conn, "update core.lobby_reports set removed_at = now(), changed_at = now()"
                " where org_id = %s and period_start = '2026-03-01'", org)  # fmt: skip
    assert rollups.refresh(conn) is not None
    assert_stored_as_reported(conn)
    # Nothing moved: nothing is written.
    assert rollups.refresh(conn) is None


def test_washington_digests_do_not_know_of_positions(conn: Any, seeded: dict[str, Any]) -> None:  # noqa: F811
    """A Washington run copies no position, so its organizations' digests stay as they were."""
    query(conn, "update core.lobby_reports set compensation = 1300, changed_at = now()"
                " where source_key = 'k978:wa'")  # fmt: skip
    counts = rollups.refresh(conn, place=WA)
    assert counts is not None and counts["orgs_recomputed"] == 1
    assert_stored_as_reported(conn)
