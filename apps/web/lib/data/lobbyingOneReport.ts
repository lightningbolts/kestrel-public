// The one report behind most of an organization's total for a period (K-978, decision 0875): a mistyped
// or a very large report can be nearly all of a year's figure, and the page says which one it is. The
// total is never changed. Only an exact total: a range has no half.
//
// The read is bounded. The stored period row says whether one could exist (its largest filer has more
// than half), and only then are the organization's reports of that period read, through
// lobby_reports_org. Where the amounts are the organization's own expenses (Oregon), no filer has one,
// so the reports of every total that is large enough are read. A report counts as the rollup counted it: never one that was removed, that an
// amendment replaced, or that changed after the totals were read, and never pay that is already
// inside a firm's own report.
import type { ClientBase } from "pg";
import { OWN_EXPENSES_IN_PARTS } from "@/lib/data/lobbyingLabels";

/** `start` and `end` are the first and last day the report covers; `url` is null when the source publishes no page. */
export type OneReport = { amount: number; start: string; end: string; url: string | null };

/** Below these a note says nothing new: two reports, or a small total, are easily read as they are. */
export const ONE_REPORT_MIN_TOTAL = 10_000;
export const ONE_REPORT_MIN_REPORTS = 3;

export const oneKey = (orgId: string, jid: string, start: string): string => `${orgId}:${jid}:${start}`;

/** Whether a listed total is large enough to look at all. */
export const mayBeOneReport = (s: { spend: number | null; reports: number }): boolean =>
  s.spend !== null && s.spend >= ONE_REPORT_MIN_TOTAL && s.reports >= ONE_REPORT_MIN_REPORTS;

/** By oneKey, for every period of `orgIds`, or for the one period `at`. */
export async function readOneReports(client: ClientBase, orgIds: string[], at?: { jid: string; start: string }): Promise<Map<string, OneReport>> {
  if (orgIds.length === 0) return new Map();
  const { rows } = await client.query<OneReport & { orgId: string; jid: string; period: string }>(
    `with recursive want as materialized (
       select p.org_id, p.jurisdiction_id as jid, p.period_start as ps, p.period_end as pe, p.spend, p.basis, p.filer_list, s.read_at
         from core.lobby_org_periods p
         join core.lobby_sources s on s.jurisdiction_id = p.jurisdiction_id
        where p.org_id = any($1::uuid[])${at ? " and p.jurisdiction_id = $2 and p.period_start = $3::date" : ""}
          and p.spend >= ${ONE_REPORT_MIN_TOTAL} and p.reports >= ${ONE_REPORT_MIN_REPORTS} and p.basis <> 'lda-expenses'
          and coalesce((select max((f->>'amount')::numeric) from jsonb_array_elements(p.filer_list) f),
                       case when p.jurisdiction_id = any(${at ? "$4" : "$2"}::text[]) then 0 end) + coalesce(p.expenses, 0) > p.spend / 2
     ), down(root, id, depth) as (
       select distinct org_id, org_id, 0 from want
       union all
       select d.root, o.id, d.depth + 1 from core.orgs o join down d on o.merged_into = d.id where d.depth < 20
     ), each as (
       select w.org_id, w.jid, w.ps, w.spend, x.report, sum(x.amount) as amount, min(x.period_start) as start,
              max(x.period_end) as "end",
              min(x.url) as url, bool_and(x.changed_at <= w.read_at) as counted
         from want w
         join down d on d.root = w.org_id
         cross join lateral (
           -- One New York report fills a row for each lobbyist: its key is the row's without the last part.
           select coalesce(r.report_id::text, case when starts_with(r.source_key, 'ny:')
                    then regexp_replace(r.source_key, ':[^:]*$', '') else r.source_key end) as report, r.period_start, r.period_end,
                  case when w.basis = 'lda-income' then lf.income
                       else coalesce(r.compensation, 0) + coalesce(r.expenses, 0) end as amount,
                  coalesce(lf.document_url, r.source_url) as url, coalesce(lf.changed_at, r.changed_at) as changed_at
             from core.lobby_reports r
             left join lateral (
               select f.registrant_id, f.income, f.document_url, f.changed_at from core.lda_filings f
                where w.basis = 'lda-income' and f.report_id = r.id and f.kind <> 'registration'
                order by f.posted_at desc, f.filing_uuid desc limit 1) lf on true
            where r.org_id = d.id and r.period_start between w.ps and w.pe and r.jurisdiction_id = w.jid
              and r.removed_at is null and not r.own_funds and not r.passed_through
              and (r.filer_key is not null or not exists (
                select 1 from jsonb_array_elements(w.filer_list) f
                 where f->>'key' = coalesce('lda-registrant-' || lf.registrant_id, 'pdc-' || r.filer_pdc_id)
                   and ((f->>'sub')::boolean or (f->>'self')::boolean)))
           offset 0) x
        where x.amount > 0
        group by w.org_id, w.jid, w.ps, w.spend, x.report
     )
     select org_id as "orgId", jid, ps::text as period, amount::float8 as amount, start::text as start, "end"::text as "end", url
       from (select e.*, count(*) over (partition by org_id, jid, ps) as n from each e) e
      where n >= ${ONE_REPORT_MIN_REPORTS} and counted and amount > spend / 2 and amount <= spend`,
    at ? [orgIds, at.jid, at.start, OWN_EXPENSES_IN_PARTS] : [orgIds, OWN_EXPENSES_IN_PARTS],
  );
  return new Map(rows.map(({ orgId, jid, period, ...one }) => [oneKey(orgId, jid, period), one]));
}
