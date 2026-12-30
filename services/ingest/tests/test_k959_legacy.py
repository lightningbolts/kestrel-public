"""K-957's digest SQL, kept verbatim: what production stored before K-959 (decision 0861). Not a
test module: it holds no test.

`store_legacy(conn)` replaces the stored digests and cursors with the ones K-957 would have left.
"""

from __future__ import annotations

import json
from typing import Any

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.identity import WA

VERSION = "k957-1"

US_BILLS = """cross join lateral (select distinct x.bill_id from core.lda_bill_mentions x
                        where x.filing_uuid = u.filing_uuid and x.bill_id is not null) m"""

BASE = [
    """
    create temp table r_j as
    select s.jurisdiction_id as j, j.abbr, j.kind = 'federal' as federal,
           case when j.kind = 'federal' then null
                when s.adapter = 'wa-pdc' then 'pdc-l2' else 'state-reports' end as basis
    from core.lobby_sources s join core.jurisdictions j on j.id = s.jurisdiction_id
    """,
    # Each org id to the org it was merged into, following merged_into to its end.
    """
    create temp table r_canon as
    with recursive c(id, canon, depth) as (
      select id, id, 0 from core.orgs where merged_into is null
      union all
      select o.id, c.canon, c.depth + 1 from core.orgs o join c on o.merged_into = c.id
      where c.depth < 20)
    select c.id, c.canon, o.name as canon_name from c join core.orgs o on o.id = c.canon
    """,
    "create unique index on r_canon (id)",
    "analyze r_canon",
    "create temp table r_lob_names as select id, name from core.lda_lobbyists where :HAS_FED",
    "create unique index on r_lob_names (id)",
    # Federal: one row per LD-2 report key, from its latest posted filing (decision 0324), and
    # whether it is a subcontract: its client is an org that reported income that quarter from a
    # client other than itself. self_filed is null when the registrant has no org and the
    # client did not tick self_select; such a report is never a subcontract, as in K-939.
    """
    create temp table r_us as
    with l as (
      select distinct on (f.registrant_id, f.client_id, f.filing_year, f.filing_period)
        f.filing_uuid, f.registrant_id, f.client_id, f.period_start, f.period_end, f.income,
        f.expenses, f.no_activity, f.document_url, f.filing_type, f.raw_object_id
      from core.lda_filings f where f.kind <> 'registration' and :HAS_FED
      order by f.registrant_id, f.client_id, f.filing_year, f.filing_period,
               f.posted_at desc, f.filing_uuid desc),
    u as (
      select l.filing_uuid, l.registrant_id, l.client_id, l.period_start, l.period_end, l.income,
             l.expenses, l.no_activity, l.document_url, l.filing_type, ro.fetched_at as read,
             cc.canon as client_org, rc.canon as registrant_org,
             coalesce(cc.canon_name, c.name) as client_name, r.name as registrant_name,
             (coalesce(c.self_select, false) or (cc.canon is not null and cc.canon = rc.canon))
               as self_filed
      from l
      join core.lda_clients c on c.id = l.client_id
      join core.lda_registrants r on r.id = l.registrant_id
      left join r_canon cc on cc.id = c.org_id
      left join r_canon rc on rc.id = r.org_id
      left join ingest.raw_objects ro on ro.id = l.raw_object_id),
    firms as (
      select distinct registrant_org as org, period_start from u
      where not self_filed and registrant_org is not null and coalesce(income, 0) > 0)
    select u.*, coalesce(f.org is not null and not u.self_filed
                         and u.client_org is distinct from u.registrant_org, false) as sub
    from u left join firms f on f.org = u.client_org and f.period_start = u.period_start
    """,
    "create unique index on r_us (filing_uuid)",
    "create index on r_us (client_org)",
    "create index on r_us (registrant_id)",
    "analyze r_us",
    # The activities and bill mentions of those filings, read through their indexes. A batch
    # reads them after the snapshot: a filing that changed since then changes its digest too,
    # so the next run recomputes whatever read it.
    """
    create temp view r_us_act as
    select a.filing_uuid, a.ordinal, a.issue_code, coalesce(ic.label, a.issue_code) as label,
           a.government_entities as entities
    from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid
    left join core.lda_issue_codes ic on ic.code = a.issue_code
    """,
    """
    create temp view r_us_bills as
    select m.filing_uuid, m.ordinal, m.bill_id
    from r_us u join core.lda_bill_mentions m on m.filing_uuid = u.filing_uuid
    where m.bill_id is not null
    """,
    # Each state registration's contractor flag, by year, and its newest year.
    """
    create temp table r_emp as
    select e.jurisdiction_id as j, e.registration_id, e.year,
           e.contractor_pdc_id is not null as sub,
           row_number() over (partition by e.jurisdiction_id, e.registration_id
                              order by e.year desc) as newest
    from core.lobby_employments e join r_j s on s.j = e.jurisdiction_id and not s.federal
    """,
    "create index on r_emp (j, registration_id, year)",
    "analyze r_emp",
    # Every current state report row, its year, whether its registration is a subcontract, and
    # the figure it adds to spending: compensation unless subcontracted, and expenses (null when
    # it reports neither). `fid` is the report, `key` the filer's page: always under its own
    # state's prefix, so two states' filers never share a page.
    """
    create temp table r_state as
    select x.*, case
      when (x.sub or x.compensation is null) and x.expenses is null then null
      else (case when x.sub then 0 else coalesce(x.compensation, 0) end)
           + coalesce(x.expenses, 0) end as counted
    from (
      select r.jurisdiction_id as j, r.source_key,
             coalesce(case when starts_with(r.filer_key, s.abbr || '-') then r.filer_key
                           else s.abbr || '-' || r.filer_key end,
                      'pdc-' || r.filer_pdc_id) as key, r.lobbyist_name,
             cc.canon as org, coalesce(cc.canon_name, r.client_name_raw) as client_name,
             r.own_funds as own, r.compensation, r.expenses, r.period_start, r.period_end,
             coalesce(r.report_id::text, case when s.basis <> 'pdc-l2' then r.source_key end)
               as fid,
             r.source_url, r.subjects, r.lobbied, ro.fetched_at as read,
             make_date(extract(year from r.period_start)::int, 1, 1) as year_start,
             coalesce(case when same.registration_id is not null then same.sub
                           else latest.sub end, false) as sub
      from core.lobby_reports r
      join r_j s on s.j = r.jurisdiction_id and not s.federal
      left join r_emp same on same.j = r.jurisdiction_id
        and same.registration_id = r.registration_id
        and same.year = extract(year from r.period_start)::int
      left join r_emp latest on latest.j = r.jurisdiction_id
        and latest.registration_id = r.registration_id and latest.newest = 1
      left join r_canon cc on cc.id = r.org_id and not r.own_funds
      left join ingest.raw_objects ro on ro.id = r.raw_object_id
      where r.removed_at is null) x
    """,
    "create index on r_state (org)",
    "create index on r_state (key)",
    "create index on r_state (source_key)",
    "analyze r_state",
    # The employer's own annual total (Washington's L-3): total_exp already holds compensation.
    """
    create temp table r_l3 as
    select y.jurisdiction_id as j, cn.canon as org, make_date(y.year, 1, 1) as ys,
           sum(coalesce(y.total_expenses, y.compensation)) as total
    from core.lobby_employer_years y
    join r_j s on s.j = y.jurisdiction_id and not s.federal
    join r_canon cn on cn.id = y.org_id
    where y.total_expenses is not null or y.compensation is not null
    group by 1, 2, 3
    """,
    "create index on r_l3 (org)",
    "analyze r_l3",
    # Each filing that names a bill, by the client's org: federal mentions on the latest filings,
    # state report links with the reports behind them.
    """
    create temp view r_us_bill_filings as
    select u.client_org as org, m.bill_id, :FED as j, u.period_start as period_key,
           u.period_start, u.period_end, u.registrant_name as filer,
           'lda-registrant-' || u.registrant_id as key, u.document_url as url,
           u.filing_uuid::text as fid, u.registrant_id
    from r_us u :US_BILLS
    where u.client_org is not null
    """,
    """
    create temp table r_state_bills as
    select distinct cn.canon as org, l.bill_id, w.j, w.year_start as period_key,
           w.period_start, w.period_end, w.lobbyist_name as filer, w.key, w.source_url as url,
           w.fid
    from core.lobby_bill_links l
    join r_canon cn on cn.id = l.org_id
    cross join lateral jsonb_array_elements(coalesce(l.evidence->'reports', '[]'::jsonb)) e
    join r_state w on w.source_key = e->>'source_key'
    join core.bills b on b.id = l.bill_id and b.jurisdiction_id = w.j
    where l.via = 'report'
    """,
    "create index on r_state_bills (org)",
    "create index on r_state_bills (key)",
    "analyze r_state_bills",
]

# --- digests: one per organization and per filer ------------------------------------------------
# Each part is pre-summed per key; each hashes whole derived rows, so every column a rollup reads
# is in the digest.

DIGEST_PARTS = [
    "create temp table r_parts (kind text not null, key text not null, h numeric, n bigint)",
    # Each federal filing's hash: its report row, its activities and the bills they name. An
    # organization's and a registrant's federal inputs are their filings' hashes.
    """
    create temp table r_fh as
    select u.filing_uuid, u.client_org, u.registrant_id,
           hashtextextended('u' || u::text, 0) + coalesce(a.h, 0) + coalesce(m.h, 0) as fh
    from r_us u
    left join (select filing_uuid, sum(hashtextextended('a' || a::text, 0)) as h
               from r_us_act a group by 1) a on a.filing_uuid = u.filing_uuid
    left join (select filing_uuid, sum(hashtextextended('m' || b::text, 0)) as h
               from r_us_bills b group by 1) m on m.filing_uuid = u.filing_uuid
    """,
    "create unique index on r_fh (filing_uuid)",
    "analyze r_fh",
    """
    insert into r_parts
    select 'org', client_org::text, sum(fh), count(*)
    from r_fh where client_org is not null group by 2
    """,
    """
    insert into r_parts
    select 'filer', 'lda-registrant-' || registrant_id, sum(fh), count(*) from r_fh group by 2
    """,
    # In one pass over the activity lobbyists: each federal lobbyist (every activity it is named
    # on, with that filing's hash and its own name), and each organization's covered positions.
    """
    insert into r_parts
    select case when grouping(al.lobbyist_id) = 0 then 'filer' else 'org' end,
           case when grouping(al.lobbyist_id) = 0 then 'lda-lobbyist-' || al.lobbyist_id
                else f.client_org::text end,
           case when grouping(al.lobbyist_id) = 0 then sum(hashtextextended(
                  'l' || al.lobbyist_id || ':' || al.filing_uuid || ':' || al.ordinal || ':'
                  || coalesce(al.covered_position, '') || ':' || nm.name || ':' || f.fh, 0))
                else sum(hashtextextended('p' || al.lobbyist_id || ':' || al.filing_uuid || ':'
                                          || al.covered_position || ':' || nm.name, 0))
                       filter (where nullif(btrim(al.covered_position), '') is not null) end,
           case when grouping(al.lobbyist_id) = 0 then count(*)
                else count(*) filter (where nullif(btrim(al.covered_position), '') is not null)
           end
    from core.lda_activity_lobbyists al
    join r_fh f on f.filing_uuid = al.filing_uuid
    join r_lob_names nm on nm.id = al.lobbyist_id
    group by grouping sets ((al.lobbyist_id), (f.client_org))
    having grouping(al.lobbyist_id) = 0
        or (f.client_org is not null
            and count(*) filter (where nullif(btrim(al.covered_position), '') is not null) > 0)
    """,
    # A state's rows: an organization's and a filer's report rows, their bill filings, and an
    # organization's employer totals.
    """
    insert into r_parts
    select 'org', w.org::text, sum(hashtextextended('s' || w::text, 0)), count(*)
    from r_state w where w.org is not null group by 2
    """,
    """
    insert into r_parts
    select 'filer', w.key, sum(hashtextextended('s' || w::text, 0)), count(*)
    from r_state w where w.key is not null group by 2
    """,
    """
    insert into r_parts
    select k.kind, k.key, sum(hashtextextended('b' || f::text, 0)), count(*)
    from r_state_bills f
    cross join lateral (values ('org', f.org::text), ('filer', f.key)) k(kind, key)
    where k.key is not null
    group by 1, 2
    """,
    """
    insert into r_parts
    select 'org', x.org::text, sum(hashtextextended('3' || x::text, 0)), count(*)
    from r_l3 x group by 2
    """,
    """
    create temp table r_digest as
    select kind, key, decode(md5(:VERSION || ':' || sum(h)::text || ':' || sum(n)::text), 'hex')
             as digest
    from r_parts group by kind, key
    """,
    "create unique index on r_digest (kind, key)",
    "analyze r_digest",
]


def store_legacy(conn: Any) -> int:
    """The digests of the current federal and Washington inputs, one per key and no place named."""
    conn.rollback()
    cur = conn.cursor()
    for sql in BASE + DIGEST_PARTS:
        cur.execute(
            sql.replace(":US_BILLS", US_BILLS)
            .replace(":HAS_FED", "true")
            .replace(":FED", f"'{US}'")
            .replace(":VERSION", f"'{VERSION}'")
        )
    cur.execute("delete from core.lobby_rollup_digests")
    cur.execute(
        "insert into core.lobby_rollup_digests (kind, key, digest)"
        " select kind, key, digest from r_digest"
    )
    cur.execute("update ingest.cursors set cursor = '{}' where adapter = 'lobby-rollups'")
    cur.execute(
        "insert into ingest.cursors (adapter, jurisdiction_id, cursor)"
        " values ('lobby-rollups', '', %s::jsonb)"
        " on conflict (adapter, jurisdiction_id) do update set cursor = excluded.cursor",
        (json.dumps({"prints": {"shared": "a", US: "b", WA: "c"}}),),
    )
    cur.execute("select count(*) from r_digest")
    count = int(cur.fetchone()[0])
    cur.execute("drop view r_us_bill_filings, r_us_act, r_us_bills")
    cur.execute(
        "drop table r_j, r_canon, r_lob_names, r_us, r_fh, r_emp, r_state, r_l3, r_state_bills,"
        " r_parts, r_digest"
    )
    conn.commit()
    return count
