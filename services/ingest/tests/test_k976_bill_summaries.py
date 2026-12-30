"""K-976 (decision 0873): core.lobby_bill_summaries holds exactly what the three queries a bill's
connections ran before it gave (kept here word for word): totals, order, names, counts, newest
period and proof links, with ties, merged organizations, amended filings and state filers. Only
the bills whose own rows changed are rebuilt, and the first fill recomputes nothing else."""

from __future__ import annotations

import json
from typing import Any

import pytest
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.lobbying import rollups
from test_k939_lobby_rollups import Q2, conn, filing, one, rows, seeded  # noqa: F401
from test_k957_oracle import ORDER
from test_k959_rollup_scope import CHANGES, OR, four, make  # noqa: F401

NOW = rollups.PERIOD_VERSION
OLD_ORGS = """with top as (
   select org_id, jurisdiction_id, filing_count, last_period, filings->0 as newest,
          count(*) over () as total
     from core.lobby_org_bills
    where bill_id = %s
    order by filing_count desc, last_period desc, org_id
    limit 8
 )
 select top.org_id::text, o.name, top.jurisdiction_id, top.filing_count, top.last_period::text,
        top.newest, top.total::int
   from top join core.orgs o on o.id = top.org_id
  order by top.filing_count desc, top.last_period desc, top.org_id"""
# `urls`: every link of the firm's newest start day. The old query took any one of them.
OLD_FIRMS = """with k as (
   select f->>'key' as key, min(f->>'filer') as name, count(*)::int as n, max(f->>'start') as start,
          array_agg(f->>'url' order by f->>'start' desc nulls last) as urls,
          array_agg(f->>'start' order by f->>'start' desc nulls last) as starts,
          min(lob.jurisdiction_id) as j
     from core.lobby_org_bills lob cross join lateral jsonb_array_elements(lob.filings) f
    where lob.bill_id = %s and f->>'key' is not null
    group by f->>'key'
 )
 select key, name, n, start, j, (count(*) over ())::int as total,
        array(select u from unnest(urls, starts) x(u, s) where s is not distinct from start)
   from k
  order by n desc, start desc nulls last, key
  limit 4"""
OLD_LOBBYISTS = """with m as (
   select filing_uuid, ordinal from core.lda_bill_mentions where bill_id = %s
 ), k as (
   select al.lobbyist_id, count(distinct f.filing_uuid)::int as n, max(f.period_start)::text as start,
          (array_agg(f.document_url order by f.posted_at desc, f.filing_uuid desc))[1] as url
     from m
     join core.lda_filings f on f.filing_uuid = m.filing_uuid and f.kind <> 'registration'
      and not exists (
       select 1 from core.lda_filings g
        where g.registrant_id = f.registrant_id and g.client_id = f.client_id
          and g.filing_year = f.filing_year and g.filing_period = f.filing_period
          and g.kind <> 'registration'
          and (g.posted_at, g.filing_uuid) > (f.posted_at, f.filing_uuid))
     join core.lda_activity_lobbyists al on al.filing_uuid = m.filing_uuid and al.ordinal = m.ordinal
    group by al.lobbyist_id
 )
 select 'lda-lobbyist-' || k.lobbyist_id as key, lb.name, k.n, k.start, k.url,
        (count(*) over ())::int as total
   from k join core.lda_lobbyists lb on lb.id = k.lobbyist_id
  order by k.n desc, k.start desc nulls last, key
  limit 4"""  # noqa: E501


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def assert_equals_the_old_queries(db: Any) -> int:
    """Every bill any report names, against the three queries. Returns how many had a row."""
    stored = {
        r[0]: r[1:]
        for r in rows(
            db,
            "select bill_id::text, jurisdiction_id, orgs, firms, lobbyists, top_orgs, top_firms,"
            " top_lobbyists from core.lobby_bill_summaries",
        )
    }
    bills = rows(
        db,
        "select bill_id::text, min(jurisdiction_id) from (select bill_id, jurisdiction_id from"
        " core.lobby_org_bills union all select m.bill_id, b.jurisdiction_id from"
        " core.lda_bill_mentions m join core.bills b on b.id = m.bill_id) x group by 1",
    )
    seen = 0
    for bill, j in bills:
        orgs = rows(db, OLD_ORGS, bill)
        firms = rows(db, OLD_FIRMS, bill)
        lobbyists = rows(db, OLD_LOBBYISTS, bill)
        if not orgs and not lobbyists:
            assert bill not in stored
            continue
        seen += 1
        got = stored.pop(bill)
        assert got[0] == j
        assert list(got[1:4]) == [
            orgs[0][6] if orgs else 0,
            firms[0][5] if firms else 0,
            lobbyists[0][5] if lobbyists else 0,
        ], bill
        want_orgs = []
        for r in orgs:
            newest = _json(r[5]) or {}
            want_orgs.append(
                {"orgId": r[0], "name": r[1], "filings": r[3], "last": r[4],
                 **{k: newest.get(k) for k in ("start", "filer", "url")}}
            )  # fmt: skip
        assert _json(got[4]) == want_orgs, bill
        found = _json(got[5])
        assert [(f["key"], f["name"], f["reports"], f["start"]) for f in found] == [
            tuple(r[:4]) for r in firms
        ], bill
        for f, r in zip(found, firms, strict=True):
            # Among reports of one start day the old query's pick was chance: now the last address.
            assert f["url"] == max((u for u in r[6] if u), default=None), bill
        assert _json(got[6]) == [
            {"key": r[0], "name": r[1], "reports": r[2], "start": r[3], "url": r[4]}
            for r in lobbyists
        ], bill
    assert stored == {}  # no row for a bill nothing names
    db.commit()
    return seen


def versions(db: Any, table: str, key: str) -> dict[str, tuple[Any, ...]]:
    found = rows(db, f"select ({key})::text, ctid::text, xmin::text from core.{table}")
    db.commit()
    return {r[0]: tuple(r[1:]) for r in found}


def add_ties(db: Any) -> None:
    """A bill 30 organizations named in the same quarter, one filing each, with the same lobbyists;
    and one whose only filing is by a client with no organization."""
    bill = str(one(db, "select id from core.bills where jurisdiction_id = %s"
                       " order by base_number desc limit 1", US))  # fmt: skip
    for sql in (
        "insert into core.lda_clients (id, registrant_id, name, org_id, content_hash)"
        " select 8800000 + n, 100001 + n %% 6, 'Tied ' || n, ('0195e000-0000-7000-8000-' ||"
        "  lpad((100 + n)::text, 12, '0'))::uuid, '\\x78'::bytea from generate_series(1, 30) n"
        " where %s <> ''",
        "insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,"
        "  filing_year, filing_period, period_start, period_end, registrant_id, client_id, income,"
        "  posted_at, document_url, content_hash)"
        " select md5('tie' || n)::uuid, 'Q3', 'report', false, false, 2025, 'third_quarter',"
        "  '2025-07-01', '2025-09-30', 100001 + n %% 6, 8800000 + n, 10, '2025-10-10 12:00:00+00',"
        "  'https://lda.gov/tie/' || n, '\\x78'::bytea from generate_series(1, 30) n"
        " where %s <> ''",
        "insert into core.lda_activities (filing_uuid, ordinal, issue_code)"
        " select md5('tie' || n)::uuid, 1, 'TAX' from generate_series(1, 30) n where %s <> ''",
        "insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id)"
        " select md5('tie' || n)::uuid, 1, 100001 + l from generate_series(1, 30) n,"
        "  generate_series(0, 6) l where %s <> ''",
        "insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type,"
        "  base_number, mention, bill_id) select md5('tie' || n)::uuid, 1, 119, 'HR', 1, 'H.R. 1',"
        "  %s::uuid from generate_series(1, 30) n",
    ):
        one(db, sql, bill)
    lone = one(
        db,
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) select jurisdiction_id, session_id, 'HR', 9976,"
        " 'H.R. 9976', 'Lone', 'introduced', '\\x78'::bytea, now() from core.bills where id = %s"
        " returning id::text",
        bill,
    )
    one(db, "update core.lda_clients set org_id = null where id = 8800001")
    one(db, "update core.lda_bill_mentions set bill_id = %s where filing_uuid = md5('tie1')::uuid",
        lone)  # fmt: skip


@pytest.fixture
def all_kinds(conn: Any, four: dict[str, str]) -> dict[str, str]:  # noqa: F811
    add_ties(conn)
    return four


def test_every_bill_equals_the_old_queries(conn: Any, all_kinds: dict[str, str]) -> None:  # noqa: F811
    counts = rollups.refresh(conn)
    assert counts is not None and counts["bills_recomputed"] > 400
    assert assert_equals_the_old_queries(conn) > 400
    # The cases are there: more organizations, firms and lobbyists than are listed; a state's own
    # filers; ties; and a bill only an organization-less client named.
    found = rows(
        conn,
        "select max(orgs), max(firms), max(lobbyists), count(*) filter (where orgs = 0),"
        " count(distinct jurisdiction_id) from core.lobby_bill_summaries",
    )[0]
    assert found[0] > 8 and found[1] > 4 and found[2] > 4 and found[3] >= 1 and found[4] == 4


def test_the_first_fill_recomputes_nothing_else(conn: Any, all_kinds: dict[str, str]) -> None:  # noqa: F811
    assert rollups.refresh(conn) is not None
    # As a database is when this version is deployed: every other row and digest, no bill summary,
    # and a cursor that names no bill version.
    one(conn, "delete from core.lobby_bill_summaries")
    one(conn, "delete from core.lobby_rollup_digests where kind = 'bill'")
    one(conn, "update ingest.cursors set cursor = jsonb_set(cursor - 'bills', '{print}', '\"old\"')"
              " where adapter = %s and jurisdiction_id <> ''", rollups.ADAPTER)  # fmt: skip
    keys = {t: k.split(",")[0] for t, k in ORDER.items()}
    before = {t: versions(conn, t, "ctid") for t in keys}
    digests = versions(conn, "lobby_rollup_digests", "jurisdiction_id || kind || key")
    # Every place was rolled up a moment ago, and still does not wait MIN_HOURS.
    counts = rollups.refresh(conn, min_hours=rollups.MIN_HOURS)
    assert counts is not None
    assert (counts["orgs_recomputed"], counts["filers_recomputed"]) == (0, 0)
    assert counts["bills_recomputed"] > 400
    assert {t: versions(conn, t, "ctid") for t in keys} == before
    after = versions(conn, "lobby_rollup_digests", "jurisdiction_id || kind || key")
    assert {k: after[k] for k in digests} == digests
    assert_equals_the_old_queries(conn)
    # Filled: it waits like any other run, and by hand it finds nothing to do.
    assert rollups.refresh(conn, min_hours=rollups.MIN_HOURS) is None
    assert rollups.refresh(conn) is None


def test_the_refill_of_the_periods_recomputes_nothing_else(
    conn: Any,  # noqa: F811
    all_kinds: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """K-978: a new PERIOD_VERSION, which came with each issue's count of organizations."""
    with monkeypatch.context() as old:
        old.setattr(rollups, "PERIOD_VERSION", "k977")
        old.setattr(rollups, "DIGESTS", [d.replace(NOW, "k977") for d in rollups.DIGESTS])
        assert rollups.refresh(conn) is not None
    # As a database is when this version is deployed: no issue has a count, no cursor a version.
    one(conn, "update core.lobby_jurisdiction_periods set issues = coalesce((select"
              " jsonb_agg(i - 'orgs' order by ord) from jsonb_array_elements(issues)"
              " with ordinality x(i, ord)), '[]')")  # fmt: skip
    one(conn, "update ingest.cursors set cursor = cursor - 'periods' where adapter = %s"
              " and jurisdiction_id <> ''", rollups.ADAPTER)  # fmt: skip
    keys = {t: k.split(",")[0] for t, k in ORDER.items() if t != "lobby_jurisdiction_periods"}
    before = {t: versions(conn, t, "ctid") for t in keys}
    periods = one(conn, "select count(*) from core.lobby_jurisdiction_periods")
    # Every place was rolled up a moment ago, and still does not wait MIN_HOURS.
    counts = rollups.refresh(conn, min_hours=rollups.MIN_HOURS)
    assert counts is not None and counts["batches"] == 0
    assert (counts["orgs_recomputed"], counts["filers_recomputed"], counts["bills_recomputed"]) == (
        0, 0, 0,
    )  # fmt: skip
    # Each period's digest and, unless it has no issue, its row, once.
    empty = one(conn, "select count(*) from core.lobby_jurisdiction_periods where issues = '[]'")
    assert counts["rows_written"] == 2 * periods - empty
    counted = rows(
        conn,
        "select p.jurisdiction_id, p.period_start, i->>'code', (i->>'orgs')::int, (select count(*)"
        " from core.lobby_org_periods o where o.jurisdiction_id = p.jurisdiction_id"
        " and o.period_start = p.period_start and i->>'code' = any(o.issues))"
        " from core.lobby_jurisdiction_periods p, jsonb_array_elements(p.issues) i",
    )
    assert len(counted) > 20 and len({r[0] for r in counted}) >= 2
    assert [r for r in counted if r[3] != r[4]] == []
    assert {t: versions(conn, t, "ctid") for t in keys} == before
    # Filled: every place waits like any other, and by hand there is nothing to do.
    assert rollups.refresh(conn, min_hours=rollups.MIN_HOURS) is None
    assert rollups.refresh(conn) is None


@pytest.mark.parametrize("change", [c for c in CHANGES if c != "place-new"])
def test_a_change_rebuilds_only_its_bills(
    conn: Any,  # noqa: F811
    all_kinds: dict[str, str],
    change: str,
) -> None:
    assert rollups.refresh(conn) is not None
    total = one(conn, "select count(*) from core.lobby_bill_summaries")
    make(conn, all_kinds, change)
    counts = rollups.refresh(conn)
    assert counts is not None
    if change not in ("place-removed", "org-merged-everywhere", "org-renamed-everywhere"):
        assert counts["bills_recomputed"] < total / 4, counts
    if change != "place-removed":
        assert_equals_the_old_queries(conn)
    else:
        assert one(conn, "select count(*) from core.lobby_bill_summaries"
                         " where jurisdiction_id = %s", OR) == 0  # fmt: skip


BILL_CHANGES = {
    "a lobbyist renamed": "update core.lda_lobbyists set name = 'New Name' where id = 100003",
    "a mention moved": "update core.lda_bill_mentions set bill_id = (select id from core.bills"
    " where identifier = 'H.R. 9976') where filing_uuid = md5('tie7')::uuid",
    "a mention gone": "update core.lda_bill_mentions set bill_id = null"
    " where filing_uuid = md5('tie1')::uuid",
    "a lobbyist off an activity": "delete from core.lda_activity_lobbyists"
    " where filing_uuid = md5('tie9')::uuid and lobbyist_id = 100002",
}


@pytest.mark.parametrize("change", list(BILL_CHANGES))
def test_a_lobbyists_change_reaches_the_bill(
    conn: Any,  # noqa: F811
    all_kinds: dict[str, str],
    change: str,
) -> None:
    assert rollups.refresh(conn) is not None
    one(conn, BILL_CHANGES[change])
    counts = rollups.refresh(conn, place=US)
    assert counts is not None and 0 < counts["bills_recomputed"] < 60
    assert_equals_the_old_queries(conn)


GONE_FOR_A_MOMENT = {
    "a mention unlinked": (
        "update core.lda_bill_mentions set bill_id = null where filing_uuid = md5('tie9')::uuid",
        "update core.lda_bill_mentions set bill_id = (select bill_id from core.lda_bill_mentions"
        " where filing_uuid = md5('tie8')::uuid) where filing_uuid = md5('tie9')::uuid",
    ),
    "a lobbyist off an activity": (
        "delete from core.lda_activity_lobbyists where filing_uuid = md5('tie9')::uuid"
        " and lobbyist_id = 100002",
        "insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id)"
        " values (md5('tie9')::uuid, 1, 100002)",
    ),
}


@pytest.mark.parametrize("step", ["_org_batch", "_bill_batch"])
@pytest.mark.parametrize("change", list(GONE_FOR_A_MOMENT))
def test_a_change_undone_during_the_run_leaves_nothing_wrong(
    conn: Any,  # noqa: F811
    all_kinds: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    change: str,
) -> None:
    """The digest is of the rows before the change and after it was undone, so no later run would
    look at the bill again: the batches must read those rows too."""
    away, back = GONE_FOR_A_MOMENT[change]
    run = getattr(rollups, step)

    def meanwhile(cur: Any, place: Any, batch: int) -> int:
        if place.federal and batch == 0:
            cur.execute(away)
        return int(run(cur, place, batch))

    monkeypatch.setattr(rollups, step, meanwhile)
    assert rollups.refresh(conn) is not None
    monkeypatch.setattr(rollups, step, run)
    one(conn, back)
    rollups.refresh(conn)
    assert_equals_the_old_queries(conn)


def test_unchanged_bills_write_nothing(conn: Any, all_kinds: dict[str, str]) -> None:  # noqa: F811
    assert rollups.refresh(conn) is not None
    before = versions(conn, "lobby_bill_summaries", "bill_id")
    one(conn, "update core.lda_filings set changed_at = now()")
    counts = rollups.refresh(conn)
    assert counts is not None and counts["bills_recomputed"] == counts["rows_written"] == 0
    forced = rollups.refresh(conn, force=True)
    assert forced is not None and forced["bills_recomputed"] > 400
    assert forced["rows_written"] == 0
    assert versions(conn, "lobby_bill_summaries", "bill_id") == before
    filing(conn, 3, 31, Q2, income="5000", posted="2025-07-20", ftype="Q2")
    assert rollups.refresh(conn) is not None
    after = versions(conn, "lobby_bill_summaries", "bill_id")
    assert sum(after.get(k) != v for k, v in before.items()) < 5


def test_a_run_stopped_in_the_bills_resumes(
    conn: Any,  # noqa: F811
    all_kinds: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rollups, "BATCH", 40)

    def stop(kind: str, number: int) -> None:
        if kind == "bill" and number == 1:
            raise KeyboardInterrupt("killed")

    monkeypatch.setattr(rollups, "_batch_done", stop)
    with pytest.raises(KeyboardInterrupt):
        rollups.refresh(conn, place=US)
    assert one(conn, "select count(*) from core.lobby_rollup_digests where kind = 'bill'") == 80
    monkeypatch.setattr(rollups, "_batch_done", lambda kind, number: None)
    counts = rollups.refresh(conn)
    assert counts is not None
    assert_equals_the_old_queries(conn)


def test_the_limits_are_the_pages(conn: Any) -> None:  # noqa: F811
    from pathlib import Path

    web = Path(__file__).parents[3] / "apps/web/lib/data/connectionsLobbyRules.ts"
    text = web.read_text()
    assert f"lobbiedOrgs: {rollups.BILL_TOP_ORGS}," in text
    assert f"billLobbyists: {rollups.BILL_TOP_FILERS}," in text
