"""K-957: synthetic lobbying inputs for the rollup tests and the benchmark (decision 0859). Not a
test module: it holds no test.

`seed(conn, SMALL)` writes a few thousand varied rows (merges two deep, self-filers, firms that
are clients, org-less clients, amendments, no-activity and termination reports, own funds,
subcontracted registrations, L-3 years, bill mentions and links, covered positions). `PRODUCTION`
gives the production row counts of December 2026, for the benchmark:

    KESTREL_DB_NAME=<db> uv run python services/ingest/tests/test_k957_synthetic.py seed
    KESTREL_DB_NAME=<db> uv run python services/ingest/tests/test_k957_synthetic.py bench

Names and amounts are chosen so that every order the K-939 code leaves to chance (a tie between
two rows) cannot occur, so the oracle comparison is exact.
"""

from __future__ import annotations

import sys
import time
from typing import Any

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.identity import WA

SMALL = {
    "O": 600, "MERGED": 30, "R": 40, "C": 300, "Q": 8, "A": 150, "G": 20, "L": 400, "FB": 200,
    "WB": 300, "W": 3000, "F": 60, "E": 200, "Y": 150, "LINKS": 2, "FEDLR": 0,
}  # fmt: skip
# Production on 2026-12-22: 38,625 orgs, 386,206 filings, about 681,000 activities, 1.86 million
# activity lobbyists, 638,000 mentions, 233,256 Washington and 349,958 federal lobby_reports,
# 465,000 report links.
PRODUCTION = {
    "O": 38625, "MERGED": 500, "R": 8000, "C": 45000, "Q": 8, "A": 20000, "G": 6206,
    "L": 21481, "FB": 5000, "WB": 21867, "W": 233256, "F": 5000, "E": 29804, "Y": 17646,
    "LINKS": 2, "FEDLR": 349958,
}  # fmt: skip


def _uuid(prefix: str, expr: str) -> str:
    return f"('{prefix}-0000-7000-8000-' || lpad(({expr})::text, 12, '0'))::uuid"


def org_id(n: int) -> str:
    return f"0195e000-0000-7000-8000-{n:012d}"


ORG = lambda e: _uuid("0195e000", e)  # noqa: E731
FEDBILL = lambda e: _uuid("0195e001", e)  # noqa: E731
WABILL = lambda e: _uuid("0195e002", e)  # noqa: E731
FILING = lambda e: _uuid("0195e010", e)  # noqa: E731
AMEND = lambda e: _uuid("0195e011", e)  # noqa: E731
REG = lambda e: _uuid("0195e012", e)  # noqa: E731

PERIODS = "(array['first_quarter','second_quarter','third_quarter','fourth_quarter'])"

SEED = [
    f"""
    insert into core.orgs (id, name, normalized_name, merged_into)
    select {ORG("n")}, 'Synth Org ' || n, 'synth org ' || n,
           case when n > :O - :MERGED / 10 then {ORG("n - :MERGED / 2")}
                when n > :O - :MERGED then {ORG("n - :MERGED")} end
    from generate_series(1, :O) n
    """,
    f"""
    insert into core.bills (id, jurisdiction_id, session_id, bill_type, base_number, identifier,
      title, stage, content_hash, changed_at)
    select {FEDBILL("n")}, :US, :USS, 'HR', 20000 + n, 'H.R. ' || (20000 + n),
           'Synthetic federal bill', 'introduced', '\\x78'::bytea, now()
    from generate_series(1, :FB) n
    """,
    f"""
    insert into core.bills (id, jurisdiction_id, session_id, bill_type, base_number, identifier,
      title, stage, content_hash, changed_at)
    select {WABILL("n")}, :WA, :WAS, 'HB', 20000 + n, 'HB ' || (20000 + n),
           'Synthetic Washington bill', 'introduced', '\\x78'::bytea, now()
    from generate_series(1, :WB) n
    """,
    f"""
    insert into core.lda_registrants (id, name, org_id, content_hash)
    select 100000 + r, 'Synth Registrant ' || r,
           case when r % 9 = 0 then null else {ORG("r")} end, '\\x78'::bytea
    from generate_series(1, :R) r
    """,
    # A tenth file for themselves, some by matching orgs only; some clients are firms (some of
    # them hired by a registrant with no org), some have no org.
    f"""
    insert into core.lda_clients (id, registrant_id, name, org_id, self_select, content_hash)
    select 1000000 + c, 100000 + ((c - 1) % :R) + 1, 'Synth Client ' || c,
           case when c % 10 = 0 or c % 41 = 0 then
                  case when (((c - 1) % :R) + 1) % 9 = 0 then null
                       else {ORG("((c - 1) % :R) + 1")} end
                when c % 53 = 0 then null
                when c % 37 = 0 or c % 40 = 9 then {ORG("((c * 7) % :R) + 1")}
                else {ORG(":R + ((c - 1) % (:O - :R)) + 1")} end,
           c % 10 = 0, '\\x78'::bytea
    from generate_series(1, :C) c
    """,
    """
    insert into core.lda_lobbyists (id, name, last_name, content_hash)
    select 100000 + l, 'Synth Lobbyist ' || l, 'Lobbyist ' || l, '\\x78'::bytea
    from generate_series(1, :L) l
    """,
    """
    insert into core.lda_issue_codes (code, label)
    select 'SY' || n, 'Synth issue ' || n from generate_series(0, 39) n
    on conflict do nothing
    """,
    f"""
    insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,
      filing_year, filing_period, period_start, period_end, registrant_id, client_id, income,
      expenses, posted_at, document_url, raw_object_id, content_hash)
    select {FILING("k")}, case when k % 211 = 0 then (q % 4 + 1) || 'T' else 'Q' || (q % 4 + 1) end,
           case when k % 211 = 0 then 'termination' else 'report' end, false, k % 97 = 0,
           2024 + q / 4, {PERIODS}[q % 4 + 1], make_date(2024 + q / 4, (q % 4) * 3 + 1, 1),
           (make_date(2024 + q / 4, (q % 4) * 3 + 1, 1) + interval '3 months - 1 day')::date,
           100000 + ((c - 1) % :R) + 1, 1000000 + c,
           case when c % 10 = 0 or k % 17 = 0 then null else 1000 + (k % 1000) * 10 end,
           case when c % 10 = 0 and k % 13 <> 0 then 500 + (k % 500) * 5
                when c % 10 <> 0 and k % 19 = 0 then 100 end,
           timestamptz '2024-04-15 12:00:00+00' + ((q * 91 + k % 30) || ' days')::interval,
           'https://lda.gov/filings/synth/' || k,
           case when k % 3 = 0 then :RAW + k % 5 end, '\\x78'::bytea
    from (select k, ((k - 1) % :C) + 1 as c, (k - 1) / :C as q
          from generate_series(1, :C * :Q) k) x
    """,
    # Amendments of every seventh report key, posted later with other figures.
    f"""
    insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,
      filing_year, filing_period, period_start, period_end, registrant_id, client_id, income,
      expenses, posted_at, document_url, raw_object_id, content_hash)
    select {AMEND("a")}, f.filing_type || 'A', f.kind, true, false, f.filing_year,
           f.filing_period, f.period_start, f.period_end, f.registrant_id, f.client_id,
           f.income + 500, f.expenses + 100, f.posted_at + interval '20 days',
           'https://lda.gov/filings/synth-a/' || a, f.raw_object_id, '\\x78'::bytea
    from generate_series(1, :A) a join core.lda_filings f on f.filing_uuid = {FILING("a * 7")}
    """,
    f"""
    insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,
      filing_year, filing_period, period_start, period_end, registrant_id, client_id,
      posted_at, document_url, content_hash)
    select {REG("g")}, 'RR', 'registration', false, false, 2025, 'first_quarter',
           date '2025-01-01', date '2025-03-31', 100000 + ((g - 1) % :R) + 1,
           1000000 + ((g - 1) % :C) + 1, timestamptz '2025-01-15 12:00:00+00',
           'https://lda.gov/filings/synth-r/' || g, '\\x78'::bytea
    from generate_series(1, :G) g
    """,
    # Activities, their lobbyists and the bills they name: k is the filing's number (amendments
    # count from 10,000,000).
    f"""
    create temp table synth_f as
    select {FILING("k")} as filing_uuid, k::bigint as k from generate_series(1, :C * :Q) k
    union all
    select {AMEND("a")}, 10000000 + a::bigint from generate_series(1, :A) a
    where a * 7 <= :C * :Q
    """,
    """
    insert into core.lda_activities (filing_uuid, ordinal, issue_code, description,
      government_entities)
    select f.filing_uuid, o, 'SY' || ((f.k * 3 + o * 11) % 60), '',
           case (f.k + o) % 4 when 0 then array['SENATE']
                when 1 then array['HOUSE OF REPRESENTATIVES', 'SENATE']
                when 2 then array['Treasury, Dept of'] else '{}'::text[] end
    from synth_f f cross join generate_series(1, 2) o
    where o = 1 or f.k % 5 <> 0
    """,
    """
    insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id, covered_position)
    select a.filing_uuid, a.ordinal, x.l,
           case when x.l % 10 = 0 then 'Former staffer ' || (x.l % 7)
                  -- the filings an amendment supersedes name other positions
                  || case when f.k % 7 = 0 and f.k <= :A * 7 then ' (superseded)' else '' end
                when x.l % 10 = 1 then '  ' end
    from core.lda_activities a join synth_f f on f.filing_uuid = a.filing_uuid
    cross join generate_series(0, 2) j
    cross join lateral (select 100000 + ((f.k * 13 + a.ordinal * 7 + j * 101) % :L) + 1 as l) x
    where j < 2 or (f.k + a.ordinal) % 4 <> 0
    on conflict do nothing
    """,
    f"""
    insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number,
      mention, bill_id)
    select a.filing_uuid, a.ordinal, 119, 'HR', 20000 + b, 'H.R. ' || (20000 + b),
           case when f.k % 23 = 0 then null else {FEDBILL("b")} end
    from core.lda_activities a join synth_f f on f.filing_uuid = a.filing_uuid
    cross join lateral (select ((f.k * 7919 + a.ordinal * 31) % :FB) + 1 as b) x
    where (f.k + a.ordinal) % 17 <> 0
    """,
    "drop table synth_f",
    # Washington: filer f reports month mi for several funding sources (one report each month).
    f"""
    insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,
      period_start, period_end, compensation, expenses, subjects, source_key, filer_pdc_id,
      registration_id, own_funds, report_id, lobbied, source_url, raw_object_id, content_hash,
      removed_at)
    select :WA,
           case when w % 997 = 0 or w % 89 = 0 then null
                else {ORG("((f * 13 + s) % :O) + 1")} end,
           case when w % 997 = 0 then 'Synth own funds ' || f
                else 'Synth raw client ' || w end,
           'Synth WA Lobbyist ' || f,
           make_date(2024 + mi / 12, mi % 12 + 1, 1),
           (make_date(2024 + mi / 12, mi % 12 + 1, 1) + interval '1 month - 1 day')::date,
           case when w % 11 = 0 then null else 500 + (w % 500) end,
           case when w % 7 = 0 then null else 100 + (w % 300) end,
           case w % 3 when 0 then array['Health', 'Tax'] when 1 then array['Energy']
                else '{{}}'::text[] end,
           'synth-wa-' || w, 'SP' || f,
           case when w % 997 = 0 then null else 7000000 + ((f * 3 + s) % :E) + 1 end,
           w % 997 = 0, 5000000 + f * 100 + mi,
           case w % 4 when 0 then array['SENATE', 'HOUSE'] when 1 then array['Governor']
                else '{{}}'::text[] end,
           'https://my.pdc.wa.gov/l2/synth/' || (5000000 + f * 100 + mi),
           case when w % 4 = 0 then :RAW + w % 5 end, '\\x78'::bytea,
           case when w % 301 = 0 then now() end
    from (select w, ((w - 1) % :F) + 1 as f, ((w - 1) / :F) % 24 as mi,
                 (w - 1) / (:F * 24) as s
          from generate_series(1, :W) w) x
    """,
    f"""
    insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,
      period_start, period_end, compensation, expenses, subjects, source_key, own_funds,
      report_id, lobbied, source_url, content_hash)
    select :US, {ORG("((k - 1) % :O) + 1")}, 'Synth US client ' || k, 'Synth US lobbyist ' || k,
           make_date(2024 + ((k - 1) % 8) / 4, ((k - 1) % 4) * 3 + 1, 1),
           (make_date(2024 + ((k - 1) % 8) / 4, ((k - 1) % 4) * 3 + 1, 1)
            + interval '3 months - 1 day')::date,
           1000 + k % 1000, 200 + k % 400, array['TAX'], 'synth-us-' || k, false, k,
           array['SENATE'], 'https://lda.gov/filings/synth-us/' || k, '\\x78'::bytea
    from generate_series(1, :FEDLR) k
    """,
    # Registrations: a third have two years, and the contractor differs between them.
    f"""
    insert into core.lobby_employments (source_key, jurisdiction_id, registration_id,
      lobbyist_pdc_id, lobbyist_name, employer_pdc_id, employer_name_raw, org_id,
      contractor_pdc_id, year, content_hash, changed_at)
    select 'synth-emp-' || e || '-' || y, :WA, 7000000 + e, 'SP' || (e % :F + 1),
           'Synth WA Lobbyist ' || (e % :F + 1), 'SE' || e, 'Synth employer ' || e,
           {ORG("(e % :O) + 1")},
           case when (e + y) % 5 = 0 then 'SP' || ((e + 1) % :F + 1) end, y,
           '\\x78'::bytea, now()
    from generate_series(1, :E) e cross join generate_series(2024, 2025) y
    where e % 3 = 0 or y = 2024 + e % 2
    """,
    f"""
    insert into core.lobby_employer_years (source_key, jurisdiction_id, employer_pdc_id,
      employer_name_raw, org_id, year, compensation, total_expenses, amounts, content_hash,
      changed_at)
    select 'synth-ey-' || y, :WA, 'SE' || y, 'Synth employer ' || y,
           {ORG("((y * 7) % :O) + 1")}, 2024 + y % 2,
           case when y % 6 = 0 then null else 1000 + y % 500 end,
           case when y % 4 = 0 then null else 1500 + y % 700 end, '{{}}'::jsonb,
           '\\x78'::bytea, now()
    from generate_series(1, :Y) y
    """,
    f"""
    insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
    select r.org_id, {WABILL("((x.w * 31 + i * 7) % :WB) + 1")}, r.period_start, 'report',
           jsonb_build_object('reports', jsonb_build_array(jsonb_build_object(
             'source_key', r.source_key, 'report_id', r.report_id, 'url', r.source_url))
             || case when x.w % 5 = 0 then jsonb_build_array(jsonb_build_object(
                  'source_key', 'synth-wa-' || (x.w + :F), 'report_id', 0, 'url', 'u'))
                else '[]'::jsonb end)
    from (select w from generate_series(1, :W) w) x
    join core.lobby_reports r on r.source_key = 'synth-wa-' || x.w
    cross join generate_series(1, :LINKS) i
    where r.org_id is not null
    on conflict do nothing
    """,
    "analyze",
]


def seed(conn: Any, scale: dict[str, int], *, verbose: bool = False) -> None:
    """Write the synthetic rows. Needs the 119th Congress and Washington (seed.ensure_*)."""
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('synth', %s, 'backfill', 'succeeded', 't') returning id",
        (US,),
    )
    run = cur.fetchone()[0]
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, fetched_at, bytes, sha256,"
        " object_key) select %s, 'synth', 'https://example.org/' || n,"
        " timestamptz '2026-12-01 00:00:00+00' + (n || ' hours')::interval, 1, '\\x00',"
        " 'synth/' || n from generate_series(1, 5) n returning id",
        (run,),
    )
    raw = min(int(r[0]) for r in cur.fetchall())
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '119'", (US,)
    )
    us_session = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025-2026', '2025-2026', 'biennium', true)"
        " on conflict (jurisdiction_id, identifier) do update set name = excluded.name"
        " returning id",
        (WA,),
    )
    wa_session = str(cur.fetchone()[0])
    conn.commit()
    tokens = {**{f":{k}": str(v) for k, v in scale.items()}, ":RAW": str(raw),
              ":USS": f"'{us_session}'", ":WAS": f"'{wa_session}'", ":US": f"'{US}'",
              ":WA": f"'{WA}'"}  # fmt: skip
    for sql in SEED:
        for token in sorted(tokens, key=len, reverse=True):
            sql = sql.replace(token, tokens[token])
        started = time.monotonic()
        cur.execute(sql)
        if verbose:
            print(f"  {time.monotonic() - started:6.1f}s {sql.split()[0:3]}", flush=True)
        conn.commit()


NEW_FILINGS = [
    # n new report keys in the quarter after the synthetic ones, each with activities, lobbyists
    # and bill mentions like the rest.
    f"""
    create temp table synth_new as
    select {_uuid("0195e013", "i + :BASE")} as filing_uuid, i, ((i * 223) % :C) + 1 as c
    from generate_series(1, :N) i
    """,
    """
    insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,
      filing_year, filing_period, period_start, period_end, registrant_id, client_id, income,
      expenses, posted_at, document_url, content_hash)
    select n.filing_uuid, 'Q1', 'report', false, false, 2026, 'first_quarter',
           date '2026-01-01', date '2026-03-31', 100000 + ((n.c - 1) % :R) + 1, 1000000 + n.c,
           case when n.c % 10 = 0 then null else 2000 + n.i end,
           case when n.c % 10 = 0 then 900 + n.i end, now(),
           'https://lda.gov/filings/synth-new/' || (n.i + :BASE), '\\x78'::bytea
    from synth_new n
    """,
    """
    insert into core.lda_activities (filing_uuid, ordinal, issue_code, description,
      government_entities)
    select n.filing_uuid, o, 'SY' || ((n.i + o) % 60), '', array['SENATE']
    from synth_new n cross join generate_series(1, 2) o
    """,
    """
    insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id)
    select n.filing_uuid, o, 100000 + ((n.i * 13 + o * 101 + j) % :L) + 1
    from synth_new n cross join generate_series(1, 2) o cross join generate_series(0, 2) j
    on conflict do nothing
    """,
    f"""
    insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number,
      mention, bill_id)
    select n.filing_uuid, 1, 119, 'HR', 20000 + b, 'H.R. ' || (20000 + b), {FEDBILL("b")}
    from synth_new n cross join lateral (select ((n.i * 7) % :FB) + 1 as b) x
    """,
    "drop table synth_new",
]


def add_filings(conn: Any, scale: dict[str, int], n: int) -> None:
    """n new federal report keys, as an hourly load would bring."""
    cur = conn.cursor()
    cur.execute("select count(*) from core.lda_filings where document_url like '%synth-new%'")
    base = int(cur.fetchone()[0])
    tokens = {**{f":{k}": str(v) for k, v in scale.items()}, ":N": str(n), ":BASE": str(base)}
    for sql in NEW_FILINGS:
        for token in sorted(tokens, key=len, reverse=True):
            sql = sql.replace(token, tokens[token])
        cur.execute(sql)
    conn.commit()


def _temp(conn: Any) -> tuple[int, int]:
    cur = conn.cursor()
    cur.execute("select pg_stat_clear_snapshot()")
    cur.execute(
        "select temp_bytes, temp_files from pg_stat_database where datname = current_database()"
    )
    row = cur.fetchone()
    conn.commit()
    return int(row[0]), int(row[1])


def _measure(name: str, run: Any, conn: Any, watch: Any) -> None:
    import os

    before = _temp(watch)
    load = os.getloadavg()
    started = time.monotonic()
    try:
        counts = run(conn)
        outcome = "ok"
    except Exception as err:  # noqa: BLE001 - reported
        conn.rollback()
        counts, outcome = None, f"failed: {type(err).__name__}: {str(err)[:300]}"
    seconds = time.monotonic() - started
    time.sleep(2)  # the backend flushes its statistics
    after = _temp(watch)
    print(
        f"{name}: {seconds:.1f}s {outcome}; temp {after[0] - before[0]:,} bytes in"
        f" {after[1] - before[1]} files; load {load[0]:.1f}; counts {counts}",
        flush=True,
    )


def _main(argv: list[str]) -> int:  # pragma: no cover - the benchmark, run by hand
    import importlib.util

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.seed import ensure_congress, ensure_state
    from kestrel_ingest.lobbying import rollups

    conn = connect(session=True)
    if argv[:1] == ["seed"]:
        ensure_congress(conn, 119)
        ensure_state(conn, "wa")
        conn.commit()
        rollups.register(conn, US, "us-lda")
        rollups.register(conn, WA, "wa-pdc")
        seed(conn, PRODUCTION, verbose=True)
        return 0
    watch = connect()
    if argv[:1] == ["bench"]:
        # (a) the first run, (b) unchanged inputs, (b2) a load that rewrote rows with the same
        # content, (c) 200 new filings.
        _measure("a first run", lambda c: rollups.refresh(c), conn, watch)
        _measure("b unchanged", lambda c: rollups.refresh(c), conn, watch)
        cur = conn.cursor()
        cur.execute("update core.lobby_reports set changed_at = now()"
                    " where source_key = 'synth-wa-3'")  # fmt: skip
        conn.commit()
        _measure("b2 same content", lambda c: rollups.refresh(c), conn, watch)
        add_filings(conn, PRODUCTION, 200)
        _measure("c 200 new filings", lambda c: rollups.refresh(c), conn, watch)
        return 0
    if argv[:1] == ["old"] and len(argv) in (2, 3):
        # The K-939 code from a file (git show <main>:.../rollups.py), on the same rows.
        spec = importlib.util.spec_from_file_location("rollups_old", argv[1])
        assert spec is not None and spec.loader is not None
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        _measure("old a first run", lambda c: old.refresh(c), conn, watch)
        if argv[2:] == ["a"]:
            return 0
        _measure("old b unchanged", lambda c: old.refresh(c), conn, watch)
        add_filings(conn, PRODUCTION, 200)
        _measure("old c 200 new filings", lambda c: old.refresh(c), conn, watch)
        return 0
    print("usage: test_k957_synthetic.py seed | bench | old <rollups.py> [a]", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
