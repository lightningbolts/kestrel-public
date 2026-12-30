"""K-957: the K-939 one-transaction lobbying rollup, kept verbatim as the oracle the batched
rollup must equal row for row (decision 0859). Not a test module: it holds no test.

`oracle_rows(conn)` computes every rollup row in temp tables, as the K-939 `refresh` did, reads
them back, and rolls back, so it writes nothing.
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.identity import WA

SOURCES = {US: "us-lda", WA: "wa-pdc"}
FILINGS_PER_ORG = 60
TOP_ISSUES = 20
# A loader refreshes at most this often. A full pass takes about two minutes and writes gigabytes of
# temp files, and the federal load runs every hour; these filings are quarterly and monthly.
MIN_HOURS = 20
BILLS_PER_FILER = 500

# Each rollup table and its primary key.
TABLES: dict[str, tuple[str, ...]] = {
    "lobby_org_periods": ("org_id", "jurisdiction_id", "period_start"),
    "lobby_org_bills": ("org_id", "bill_id"),
    "lobby_org_summaries": ("org_id",),
    "lobby_filer_periods": ("filer_key", "period_start"),
    "lobby_filer_summaries": ("filer_key",),
    "lobby_jurisdiction_periods": ("jurisdiction_id", "period_start"),
}


def _sql(text: str) -> str:
    """The jurisdiction ids are constants with no quote in them."""
    return text.replace(":US", f"'{US}'").replace(":WA", f"'{WA}'")


# --- the rows every rollup reads ---------------------------------------------------------------

BASE = [
    # Each org id to the org it was merged into, following merged_into to its end.
    """
    create temp table r_canon on commit drop as
    with recursive c(id, canon, depth) as (
      select id, id, 0 from core.orgs where merged_into is null
      union all
      select o.id, c.canon, c.depth + 1 from core.orgs o join c on o.merged_into = c.id
      where c.depth < 20)
    select c.id, c.canon, o.name as canon_name from c join core.orgs o on o.id = c.canon
    """,
    "create unique index on r_canon (id)",
    "analyze r_canon",
    # Federal: one row per LD-2 report key, from its latest posted filing (decision 0324).
    """
    create temp table r_us on commit drop as
    select l.filing_uuid, l.registrant_id, l.client_id, l.period_start, l.period_end, l.income,
           l.expenses, l.no_activity, l.document_url, l.filing_type, ro.fetched_at as read,
           cc.canon as client_org, rc.canon as registrant_org,
           coalesce(cc.canon_name, c.name) as client_name, r.name as registrant_name,
           (coalesce(c.self_select, false) or (cc.canon is not null and cc.canon = rc.canon))
             as self_filed,
           false as sub
    from (select distinct on (f.registrant_id, f.client_id, f.filing_year, f.filing_period)
            f.filing_uuid, f.registrant_id, f.client_id, f.period_start, f.period_end, f.income,
            f.expenses, f.no_activity, f.document_url, f.filing_type, f.raw_object_id
          from core.lda_filings f where f.kind <> 'registration'
          order by f.registrant_id, f.client_id, f.filing_year, f.filing_period,
                   f.posted_at desc, f.filing_uuid desc) l
    join core.lda_clients c on c.id = l.client_id
    join core.lda_registrants r on r.id = l.registrant_id
    left join r_canon cc on cc.id = c.org_id
    left join r_canon rc on rc.id = r.org_id
    left join ingest.raw_objects ro on ro.id = l.raw_object_id
    """,
    "create unique index on r_us (filing_uuid)",
    "create index on r_us (client_org, period_start)",
    # The firms of each quarter: registrant orgs with income from a client other than themselves.
    """
    create temp table r_us_firms on commit drop as
    select distinct registrant_org as org, period_start from r_us
    where not self_filed and registrant_org is not null and coalesce(income, 0) > 0
    """,
    "create unique index on r_us_firms (org, period_start)",
    "analyze r_us_firms",
    # A report whose client is itself a lobbying firm that period is a subcontract.
    """
    update r_us u set sub = true from r_us_firms f
    where f.org = u.client_org and f.period_start = u.period_start and not u.self_filed
      and u.client_org is distinct from u.registrant_org
    """,
    "analyze r_us",
    # Each registration's contractor: the employment of the report's year, else its newest.
    """
    create temp table r_emp on commit drop as
    select registration_id, year, contractor_pdc_id,
           row_number() over (partition by registration_id order by year desc) as newest
    from core.lobby_employments
    """,
    "create index on r_emp (registration_id, year)",
    "analyze r_emp",
    # Washington: every current L-2 row, its year, and whether its registration is a subcontract.
    """
    create temp table r_wa on commit drop as
    select r.source_key, r.filer_pdc_id, r.lobbyist_name, cc.canon as org,
           coalesce(cc.canon_name, r.client_name_raw) as client_name, r.own_funds,
           r.compensation, r.expenses, r.period_start, r.period_end, r.report_id, r.source_url,
           r.subjects, r.lobbied, ro.fetched_at as read,
           make_date(extract(year from r.period_start)::int, 1, 1) as year_start,
           coalesce(case when same.registration_id is not null
                         then same.contractor_pdc_id is not null
                         else latest.contractor_pdc_id is not null end, false) as sub
    from core.lobby_reports r
    left join r_emp same on same.registration_id = r.registration_id
      and same.year = extract(year from r.period_start)::int
    left join r_emp latest on latest.registration_id = r.registration_id and latest.newest = 1
    left join r_canon cc on cc.id = r.org_id and not r.own_funds
    left join ingest.raw_objects ro on ro.id = r.raw_object_id
    where r.jurisdiction_id = :WA and r.removed_at is null
    """,
    "create index on r_wa (source_key)",
    "create index on r_wa (org, year_start)",
    # The figure a Washington row adds to spending: compensation unless subcontracted, and
    # expenses. Null when it reports neither.
    "alter table r_wa add column counted numeric",
    """
    update r_wa set counted = case
      when (sub or compensation is null) and expenses is null then null
      else (case when sub then 0 else coalesce(compensation, 0) end) + coalesce(expenses, 0) end
    """,
    "analyze r_wa",
    # Each filing that names a bill, by the client's org: federal mentions on the latest filings,
    # Washington report links with the reports behind them.
    """
    create temp table r_bill_filings on commit drop as
    select distinct u.client_org as org, m.bill_id, :US as j, u.period_start as period_key,
           u.period_start, u.period_end, u.registrant_name as filer,
           'lda-registrant-' || u.registrant_id as key, u.document_url as url,
           u.filing_uuid::text as fid
    from r_us u join core.lda_bill_mentions m on m.filing_uuid = u.filing_uuid
    where m.bill_id is not null and u.client_org is not null
    union
    select cn.canon, l.bill_id, :WA, w.year_start, w.period_start, w.period_end, w.lobbyist_name,
           'pdc-' || w.filer_pdc_id, w.source_url, w.report_id::text
    from core.lobby_bill_links l
    join r_canon cn on cn.id = l.org_id
    cross join lateral jsonb_array_elements(coalesce(l.evidence->'reports', '[]'::jsonb)) e
    join r_wa w on w.source_key = e->>'source_key'
    join core.bills b on b.id = l.bill_id and b.jurisdiction_id = :WA
    where l.via = 'report'
    """,
    "create index on r_bill_filings (org, bill_id)",
    "analyze r_bill_filings",
    # One row per filer, period, client and filing.
    """
    create temp table r_filer on commit drop as
    select 'pdc-' || w.filer_pdc_id as key, :WA as j, w.year_start as ps,
           (w.year_start + interval '1 year - 1 day')::date as pe, w.lobbyist_name as name,
           w.period_start as named_on, w.org, w.client_name, w.compensation as amount,
           w.expenses, w.sub, w.own_funds as own, null::text as via, null::text as via_key,
           w.report_id::text as fid
    from r_wa w
    union all
    select 'lda-registrant-' || u.registrant_id, :US, u.period_start, u.period_end,
           u.registrant_name, u.period_start, u.client_org, u.client_name,
           case when u.self_filed then null else u.income end,
           case when u.self_filed then u.expenses end, u.sub, u.self_filed, null, null,
           u.filing_uuid::text
    from r_us u
    union all
    select distinct 'lda-lobbyist-' || al.lobbyist_id, :US, u.period_start, u.period_end, lb.name,
           u.period_start, u.client_org, u.client_name, null::numeric, null::numeric, u.sub,
           u.self_filed, u.registrant_name, 'lda-registrant-' || u.registrant_id,
           u.filing_uuid::text
    from r_us u
    join core.lda_activity_lobbyists al on al.filing_uuid = u.filing_uuid
    join core.lda_lobbyists lb on lb.id = al.lobbyist_id
    """,
    "create index on r_filer (key, ps)",
    "analyze r_filer",
    """
    create temp table r_filer_bills on commit drop as
    select key, bill_id, period_key as ps, fid from r_bill_filings
    union
    select 'lda-lobbyist-' || al.lobbyist_id, m.bill_id, u.period_start, u.filing_uuid::text
    from r_us u
    join core.lda_activity_lobbyists al on al.filing_uuid = u.filing_uuid
    join core.lda_bill_mentions m on m.filing_uuid = al.filing_uuid and m.ordinal = al.ordinal
    where m.bill_id is not null
    """,
    "create index on r_filer_bills (key, bill_id)",
    "analyze r_filer_bills",
]

# --- the new rows, in temp tables shaped like the core tables ----------------------------------

NEW_TABLES = [
    f"create temp table n_{t} (like core.{t} including defaults) on commit drop" for t in TABLES
]

ORG_PERIODS = [
    # Federal. An org's own reports give its spend when they give expenses; otherwise its firms'
    # income does. A no-activity report of its own gives no figure.
    """
    insert into n_lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name,
      spend, basis, income, expenses, reports, filers, bills)
    select org, :US, period_start, pe, name, coalesce(own, firms),
           case when own is not null then 'lda-expenses' else 'lda-income' end,
           firms, own, reports, filers, 0
    from (select u.client_org as org, u.period_start, max(u.period_end) as pe,
                 min(u.client_name) as name,
                 sum(u.expenses) filter (where u.self_filed and not u.no_activity) as own,
                 sum(u.income) filter (where not u.self_filed and not u.sub) as firms,
                 count(*) as reports, count(distinct u.registrant_id) as filers
          from r_us u where u.client_org is not null
          group by u.client_org, u.period_start) s
    """,
    """
    insert into n_lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name,
      spend, basis, income, expenses, reports, filers, bills)
    select w.org, :WA, w.year_start, (w.year_start + interval '1 year - 1 day')::date,
           min(w.client_name), sum(w.counted), 'pdc-l2',
           sum(w.compensation) filter (where not w.sub), sum(w.expenses),
           count(distinct w.report_id), count(distinct w.filer_pdc_id), 0
    from r_wa w where w.org is not null
    group by w.org, w.year_start
    """,
    "create index on n_lobby_org_periods (org_id, jurisdiction_id, period_start)",
    "analyze n_lobby_org_periods",
    # The L-3 total_exp already includes compensation, so it is the employer's whole figure.
    """
    update n_lobby_org_periods p set employer_total = x.total
    from (select cn.canon as org, make_date(y.year, 1, 1) as ys,
                 sum(coalesce(y.total_expenses, y.compensation)) as total
          from core.lobby_employer_years y join r_canon cn on cn.id = y.org_id
          where y.jurisdiction_id = :WA
            and (y.total_expenses is not null or y.compensation is not null)
          group by 1, 2) x
    where p.org_id = x.org and p.jurisdiction_id = :WA and p.period_start = x.ys
    """,
    """
    update n_lobby_org_periods p set bills = x.n
    from (select org, j, period_key, count(distinct bill_id) as n from r_bill_filings
          group by 1, 2, 3) x
    where p.org_id = x.org and p.jurisdiction_id = x.j and p.period_start = x.period_key
    """,
    """
    update n_lobby_org_periods p set issues = x.issues
    from (select u.client_org as org, u.period_start,
                 array_agg(distinct a.issue_code order by a.issue_code) as issues
          from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid
          where u.client_org is not null group by 1, 2) x
    where p.org_id = x.org and p.jurisdiction_id = :US and p.period_start = x.period_start
    """,
    """
    update n_lobby_org_periods p set issues = x.issues
    from (select w.org, w.year_start, array_agg(distinct s order by s) as issues
          from r_wa w, unnest(w.subjects) s where w.org is not null group by 1, 2) x
    where p.org_id = x.org and p.jurisdiction_id = :WA and p.period_start = x.year_start
    """,
    """
    update n_lobby_org_periods p set filer_list = x.list
    from (select org, j, ps, jsonb_agg(jsonb_build_object('key', key, 'name', name,
                 'amount', amount, 'sub', sub, 'self', self) order by amount desc nulls last, name)
                 as list
          from (select u.client_org as org, :US as j, u.period_start as ps,
                       'lda-registrant-' || u.registrant_id as key, min(u.registrant_name) as name,
                       sum(case when u.self_filed then u.expenses else u.income end) as amount,
                       bool_or(u.sub) as sub, bool_or(u.self_filed) as self
                from r_us u where u.client_org is not null group by 1, 2, 3, 4
                union all
                select w.org, :WA, w.year_start, 'pdc-' || w.filer_pdc_id,
                       (array_agg(w.lobbyist_name order by w.period_start desc))[1],
                       sum(w.compensation), bool_or(w.sub), false
                from r_wa w where w.org is not null group by 1, 2, 3, 4) f
          group by 1, 2, 3) x
    where p.org_id = x.org and p.jurisdiction_id = x.j and p.period_start = x.ps
    """,
]

# Every filing that names the bill, newest first: the bill pages link to each one.
ORG_BILLS = """
insert into n_lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period,
  last_period_end, periods, filing_count, filings)
select org, bill_id, min(j), min(period_start), max(period_start), max(period_end),
       count(distinct period_key), count(*),
       jsonb_agg(jsonb_build_object('start', period_start, 'end', period_end,
         'filer', filer, 'key', key, 'url', url) order by period_start desc, filer, fid)
from (select distinct on (org, bill_id, fid) * from r_bill_filings
      order by org, bill_id, fid, period_start desc) f
group by org, bill_id
"""

ORG_SUMMARIES = [
    "create unique index on n_lobby_org_bills (org_id, bill_id)",
    "analyze n_lobby_org_bills",
    """
    insert into n_lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period,
      reports, bill_count, bill_counts)
    select p.org_id, p.name, p.jurisdictions, p.first_period, p.last_period, p.reports,
           coalesce(b.n, 0), coalesce(b.counts, '{}'::jsonb)
    from (select org_id, (array_agg(name order by period_start desc))[1] as name,
                 array_agg(distinct jurisdiction_id order by jurisdiction_id) as jurisdictions,
                 min(period_start) as first_period, max(period_start) as last_period,
                 sum(reports) as reports
          from n_lobby_org_periods group by org_id) p
    left join (select org_id, sum(n) as n,
                      jsonb_object_agg(case when j = :US then 'us' else 'wa' end, n) as counts
               from (select org_id, jurisdiction_id as j, count(*) as n from n_lobby_org_bills
                     group by 1, 2) c
               group by org_id) b on b.org_id = p.org_id
    """,
    "create unique index on n_lobby_org_summaries (org_id)",
    "analyze n_lobby_org_summaries",
    f"""
    update n_lobby_org_summaries s set issues = x.list
    from (select org, jsonb_agg(jsonb_build_object('j', j, 'code', code, 'label', label,
                 'reports', n) order by j, n desc, code) as list
          from (select t.*, row_number() over (partition by org, j order by n desc, code) as rk
                from (select u.client_org as org, 'us' as j, a.issue_code as code,
                             coalesce(ic.label, a.issue_code) as label,
                             count(distinct u.filing_uuid) as n
                      from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid
                      left join core.lda_issue_codes ic on ic.code = a.issue_code
                      where u.client_org is not null group by 1, 2, 3, 4
                      union all
                      select w.org, 'wa', s, s, count(distinct w.report_id)
                      from r_wa w, unnest(w.subjects) s where w.org is not null
                      group by 1, 2, 3, 4) t) t
          where rk <= {TOP_ISSUES} group by org) x
    where s.org_id = x.org
    """,
    f"""
    update n_lobby_org_summaries s set agencies = x.list
    from (select org, jsonb_agg(jsonb_build_object('j', j, 'name', name, 'reports', n)
                 order by j, n desc, name) as list
          from (select t.*, row_number() over (partition by org, j order by n desc, name) as rk
                from (select u.client_org as org, 'us' as j, g as name,
                             count(distinct u.filing_uuid) as n
                      from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid,
                           unnest(a.government_entities) g
                      where u.client_org is not null group by 1, 2, 3
                      union all
                      select w.org, 'wa', g, count(distinct w.report_id)
                      from r_wa w, unnest(w.lobbied) g where w.org is not null
                      group by 1, 2, 3) t) t
          where rk <= {TOP_ISSUES} group by org) x
    where s.org_id = x.org
    """,
    """
    update n_lobby_org_summaries s set positions = x.list
    from (select org, jsonb_agg(jsonb_build_object('key', key, 'name', name,
                 'position', position, 'last', last) order by last desc, name, position) as list
          from (select t.*, row_number() over (partition by org order by last desc, name) as rk
                from (select u.client_org as org, 'lda-lobbyist-' || al.lobbyist_id as key,
                             lb.name, al.covered_position as position,
                             max(u.period_start) as last
                      from r_us u
                      join core.lda_activity_lobbyists al on al.filing_uuid = u.filing_uuid
                      join core.lda_lobbyists lb on lb.id = al.lobbyist_id
                      where u.client_org is not null
                        and nullif(btrim(al.covered_position), '') is not null
                      group by 1, 2, 3, 4) t) t
          where rk <= 50 group by org) x
    where s.org_id = x.org
    """,
    f"""
    update n_lobby_org_summaries s set filings = x.list
    from (select org, jsonb_agg(jsonb_build_object('j', j, 'start', ps, 'end', pe,
                 'filer', filer, 'key', key, 'amount', amount, 'url', url, 'form', form,
                 'read', read) order by ps desc, filer, url) as list
          from (select t.*, row_number() over (partition by org order by ps desc, filer, url)
                  as rk
                from (select u.client_org as org, 'us' as j, u.period_start as ps,
                             u.period_end as pe, u.registrant_name as filer,
                             'lda-registrant-' || u.registrant_id as key,
                             case when u.self_filed then u.expenses else u.income end as amount,
                             u.document_url as url, u.filing_type as form, u.read
                      from r_us u where u.client_org is not null
                      union all
                      select w.org, 'wa', w.period_start, max(w.period_end),
                             min(w.lobbyist_name), 'pdc-' || w.filer_pdc_id, sum(w.counted),
                             min(w.source_url), 'L-2', max(w.read)
                      from r_wa w where w.org is not null
                      group by w.org, w.period_start, w.filer_pdc_id, w.report_id) t) t
          where rk <= {FILINGS_PER_ORG} group by org) x
    where s.org_id = x.org
    """,
]

# --- lobbyists and firms ------------------------------------------------------------------------

FILERS = [
    # Per filer, period and client first, then per filer and period: two grouped passes, each
    # count joined in from its own grouped pass rather than counted per row.
    """
    insert into n_lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end,
      name, clients, compensation, expenses, reports, bills, client_list)
    select c.key, min(c.j), c.ps, max(c.pe), (array_agg(c.name order by c.named_on desc))[1],
           count(*), sum(c.amount), sum(c.expenses), min(fr.n), coalesce(min(fb.n), 0),
           jsonb_agg(jsonb_build_object('orgId', c.org, 'name', c.client_name,
             'amount', c.amount, 'expenses', c.expenses, 'sub', c.sub, 'own', c.own,
             'via', c.via, 'viaKey', c.via_key) order by c.amount desc nulls last, c.client_name)
    from (select key, j, ps, max(pe) as pe, max(name) as name, max(named_on) as named_on, org,
                 client_name, sum(amount) as amount, sum(expenses) as expenses,
                 bool_or(sub) as sub, bool_or(own) as own, min(via) as via,
                 min(via_key) as via_key
          from r_filer group by key, j, ps, org, client_name) c
    join (select key, ps, count(distinct fid) as n from r_filer group by 1, 2) fr
      on fr.key = c.key and fr.ps = c.ps
    left join (select key, ps, count(distinct bill_id) as n from r_filer_bills group by 1, 2) fb
      on fb.key = c.key and fb.ps = c.ps
    group by c.key, c.ps
    """,
    "create unique index on n_lobby_filer_periods (filer_key, period_start)",
    "analyze n_lobby_filer_periods",
    f"""
    insert into n_lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period,
      last_period, reports, bill_count, bills)
    select p.filer_key, p.j, p.name, p.first_period, p.last_period, p.reports,
           coalesce(b.n, 0), coalesce(b.list, '[]'::jsonb)
    from (select filer_key, min(jurisdiction_id) as j,
                 (array_agg(name order by period_start desc))[1] as name,
                 min(period_start) as first_period, max(period_start) as last_period,
                 sum(reports) as reports
          from n_lobby_filer_periods group by filer_key) p
    left join (select key, count(*) as n,
                      jsonb_agg(jsonb_build_object('billId', bill_id, 'last', last,
                        'reports', reports) order by last desc, bill_id)
                        filter (where rk <= {BILLS_PER_FILER}) as list
               from (select key, bill_id, max(ps) as last, count(distinct fid) as reports,
                            row_number() over (partition by key
                                               order by max(ps) desc, bill_id) as rk
                     from r_filer_bills group by key, bill_id) bb
               group by key) b on b.key = p.filer_key
    """,
    "create unique index on n_lobby_filer_summaries (filer_key)",
    "analyze n_lobby_filer_summaries",
    f"""
    update n_lobby_filer_summaries s set issues = x.list
    from (select key, jsonb_agg(jsonb_build_object('code', code, 'label', label, 'reports', n)
                 order by n desc, code) as list
          from (select t.*, row_number() over (partition by key order by n desc, code) as rk
                from (select 'pdc-' || w.filer_pdc_id as key, s as code, s as label,
                             count(distinct w.report_id) as n
                      from r_wa w, unnest(w.subjects) s group by 1, 2, 3
                      union all
                      select 'lda-registrant-' || u.registrant_id, a.issue_code,
                             coalesce(ic.label, a.issue_code), count(distinct u.filing_uuid)
                      from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid
                      left join core.lda_issue_codes ic on ic.code = a.issue_code
                      group by 1, 2, 3
                      union all
                      select 'lda-lobbyist-' || al.lobbyist_id, a.issue_code,
                             coalesce(ic.label, a.issue_code), count(distinct u.filing_uuid)
                      from r_us u
                      join core.lda_activity_lobbyists al on al.filing_uuid = u.filing_uuid
                      join core.lda_activities a on a.filing_uuid = al.filing_uuid
                        and a.ordinal = al.ordinal
                      left join core.lda_issue_codes ic on ic.code = a.issue_code
                      group by 1, 2, 3) t) t
          where rk <= {TOP_ISSUES} group by key) x
    where s.filer_key = x.key
    """,
    """
    update n_lobby_filer_summaries s set positions = x.list
    from (select 'lda-lobbyist-' || al.lobbyist_id as key,
                 jsonb_agg(distinct btrim(al.covered_position)) as list
          from r_us u join core.lda_activity_lobbyists al on al.filing_uuid = u.filing_uuid
          where nullif(btrim(al.covered_position), '') is not null group by 1) x
    where s.filer_key = x.key
    """,
]

# --- jurisdictions ------------------------------------------------------------------------------

JURISDICTIONS = [
    # Federal totals: each spender once, by the same rule as its own row.
    """
    insert into n_lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend,
      reports, orgs, filers, bills)
    select :US, s.period_start, max(s.pe), sum(coalesce(s.own, s.firms)), sum(s.reports),
           count(distinct s.client_org), 0, 0
    from (select coalesce(u.client_org::text, 'c' || u.client_id) as spender, u.client_org,
                 u.period_start, max(u.period_end) as pe, count(*) as reports,
                 sum(u.expenses) filter (where u.self_filed and not u.no_activity) as own,
                 sum(u.income) filter (where not u.self_filed and not u.sub) as firms
          from r_us u group by 1, 2, 3) s
    group by s.period_start
    """,
    """
    insert into n_lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend,
      reports, orgs, filers, bills)
    select :WA, w.year_start, (w.year_start + interval '1 year - 1 day')::date, sum(w.counted),
           count(distinct w.report_id), count(distinct w.org), count(distinct w.filer_pdc_id), 0
    from r_wa w group by w.year_start
    """,
    "create unique index on n_lobby_jurisdiction_periods (jurisdiction_id, period_start)",
    "analyze n_lobby_jurisdiction_periods",
    """
    update n_lobby_jurisdiction_periods p set filers = x.n
    from (select period_start, count(distinct registrant_id) as n from r_us group by 1) x
    where p.jurisdiction_id = :US and p.period_start = x.period_start
    """,
    """
    update n_lobby_jurisdiction_periods p set bills = x.n
    from (select j, period_key, count(distinct bill_id) as n from r_bill_filings group by 1, 2) x
    where p.jurisdiction_id = x.j and p.period_start = x.period_key
    """,
    """
    update n_lobby_jurisdiction_periods p set issues = x.list
    from (select j, ps, jsonb_agg(jsonb_build_object('code', code, 'label', label, 'reports', n,
                 'orgs', (select count(*) from n_lobby_org_periods o where o.jurisdiction_id = t.j
                          and o.period_start = t.ps and t.code = any(o.issues)))
                 order by n desc, code) as list
          from (select t.*, row_number() over (partition by j, ps order by n desc, code) as rk
                from (select :US as j, u.period_start as ps, a.issue_code as code,
                             coalesce(ic.label, a.issue_code) as label,
                             count(distinct u.filing_uuid) as n
                      from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid
                      left join core.lda_issue_codes ic on ic.code = a.issue_code
                      group by 1, 2, 3, 4
                      union all
                      select :WA, w.year_start, s, s, count(distinct w.report_id)
                      from r_wa w, unnest(w.subjects) s group by 1, 2, 3, 4) t) t
          where rk <= 15 group by j, ps) x
    where p.jurisdiction_id = x.j and p.period_start = x.ps
    """,
    # Federal: each quarter against the one before it, in one pass over the org rows.
    """
    update n_lobby_jurisdiction_periods p set changes = jsonb_build_object(
      'basis', 'quarter', 'through', p.period_end, 'rows', coalesce(x.list, '[]'::jsonb))
    from (select ps, jsonb_agg(jsonb_build_object('orgId', org_id, 'name', name,
                 'now', now_spend, 'before', before_spend) order by rk) as list
          from (select d.*, row_number() over (partition by ps order by abs(
                         coalesce(now_spend, 0) - coalesce(before_spend, 0)) desc, name) as rk
                from (select coalesce(a.period_start,
                                      (b.period_start + interval '3 months')::date) as ps,
                             coalesce(a.org_id, b.org_id) as org_id,
                             coalesce(a.name, b.name) as name,
                             a.spend as now_spend, b.spend as before_spend
                      from (select * from n_lobby_org_periods where jurisdiction_id = :US) a
                      full join (select * from n_lobby_org_periods where jurisdiction_id = :US) b
                        on b.org_id = a.org_id
                       and b.period_start = (a.period_start - interval '3 months')::date
                      where coalesce(a.spend, 0) <> coalesce(b.spend, 0)) d) r
          where rk <= 10 group by ps) x
    where p.jurisdiction_id = :US and p.period_start = x.ps
    """,
    """
    update n_lobby_jurisdiction_periods p
    set changes = jsonb_build_object('basis', 'quarter', 'through', p.period_end,
                                     'rows', '[]'::jsonb)
    where p.jurisdiction_id = :US and p.changes = '{}'::jsonb
    """,
    # Washington: the year so far against the same months of the year before.
    """
    create temp table r_wa_month on commit drop as
    select org, date_trunc('month', period_start)::date as m, min(client_name) as name,
           sum(counted) as spend
    from r_wa where org is not null group by 1, 2
    """,
    """
    create temp table r_wa_through on commit drop as
    select year_start, (date_trunc('month', max(period_start))
                        + interval '1 month - 1 day')::date as through
    from r_wa group by year_start
    """,
    """
    update n_lobby_jurisdiction_periods p set changes = jsonb_build_object(
      'basis', 'year-to-date', 'through', t.through, 'rows', coalesce(x.list, '[]'::jsonb))
    from r_wa_through t
    left join (
      select ys, jsonb_agg(jsonb_build_object('orgId', org, 'name', name, 'now', now_spend,
               'before', before_spend) order by rk) as list
      from (select d.*, row_number() over (partition by ys order by abs(
                     coalesce(now_spend, 0) - coalesce(before_spend, 0)) desc, name) as rk
            from (select t.year_start as ys, m.org, min(m.name) as name,
                         sum(m.spend) filter (where m.m >= t.year_start) as now_spend,
                         sum(m.spend) filter (where m.m < t.year_start) as before_spend
                  from r_wa_through t
                  join r_wa_month m
                    on (m.m >= t.year_start and m.m <= t.through)
                    or (m.m >= (t.year_start - interval '1 year')::date
                        and m.m <= (t.through - interval '1 year')::date)
                  group by t.year_start, m.org) d
            where coalesce(now_spend, 0) <> coalesce(before_spend, 0)) r
      where rk <= 10 group by ys) x on x.ys = t.year_start
    where p.jurisdiction_id = :WA and p.period_start = t.year_start
    """,
]


ORDER = {
    "lobby_org_periods": "org_id, jurisdiction_id, period_start",
    "lobby_org_bills": "org_id, bill_id",
    "lobby_org_summaries": "org_id",
    "lobby_filer_periods": "filer_key, period_start",
    "lobby_filer_summaries": "filer_key",
    "lobby_jurisdiction_periods": "jurisdiction_id, period_start",
}


def columns(conn: Any, table: str) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select column_name from information_schema.columns where table_schema = 'core'"
        " and table_name = %s order by ordinal_position",
        (table,),
    )
    return [str(r[0]) for r in cur.fetchall()]


def read(conn: Any, prefix: str) -> dict[str, list[tuple[Any, ...]]]:
    """Every rollup table's rows, as text, in key order. `prefix` is 'core.' or 'n_'."""
    cur = conn.cursor()
    out: dict[str, list[tuple[Any, ...]]] = {}
    for table, order in ORDER.items():
        cols = ", ".join(f"{c}::text" for c in columns(conn, table))
        cur.execute(f"select {cols} from {prefix}{table} order by {order}")
        out[table] = [tuple(r) for r in cur.fetchall()]
    return out


def oracle_rows(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    """The K-939 rollup's rows for the current inputs. Writes nothing."""
    conn.rollback()
    cur = conn.cursor()
    try:
        for sql in BASE + NEW_TABLES + ORG_PERIODS:
            cur.execute(_sql(sql))
        cur.execute(_sql(ORG_BILLS))
        for sql in ORG_SUMMARIES + FILERS + JURISDICTIONS:
            cur.execute(_sql(sql))
        return read(conn, "n_")
    finally:
        conn.rollback()
