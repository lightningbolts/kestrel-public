// Comment deadlines and rule hearings for what a workspace follows or lists (K-944, decision
// 0845): Needs attention and the workspace calendar feed read these. Row-level security gives a
// client guest only their own client's listed rulemakings.
import type { ClientBase } from "pg";
import type { WorkspaceTx } from "@/lib/db";
import { commentOperativeSql } from "@/lib/data/rules";
import { ruleFilingPath } from "@/lib/data/rulesKinds";

export const DEADLINE_DAYS = 14;
export const HEARING_DAYS = 30;

export type RuleDate = {
  kind: "comments" | "hearing";
  filingId: string;
  number: string;
  title: string;
  agency: string | null;
  abbr: string;
  timeZone: string;
  on: string;
  time24: string | null;
  place: string | null;
  path: string;
  ordinal: number;
};

/**
 * Deadlines and hearings from today (in the jurisdiction's zone) through the given days, for the
 * filings of a followed or listed rulemaking, a followed chapter, or a followed agency. It matches
 * what is followed to the filings with a date in the window, and asks only of those whether a later
 * filing replaced the deadline (K-1236). Asking that of every filing first took 3.8 s on production,
 * even in a workspace that follows no rule.
 */
export async function ruleDates(
  tx: WorkspaceTx,
  days: { deadlines: number; hearings: number; back?: number } = { deadlines: DEADLINE_DAYS, hearings: HEARING_DAYS },
): Promise<{ rows: RuleDate[]; reads: { adapter: string; asOf: Date | null }[] }> {
  const { rows } = await tx.client.query<Omit<RuleDate, "path">>(
    `with mine as (
       select kind, target from app.rule_follows where workspace_id = $1 and kind in ('rulemaking', 'chapter', 'agency')
       union
       select 'rulemaking', i.target from app.watchlist_rules i join app.watchlists w on w.id = i.watchlist_id
        where i.workspace_id = $1 and w.archived_at is null
     ),
     followed as (
       select kind, split_part(target, '|', 1) as place, split_part(target, '|', 2) as name, target from mine
     ),
     -- A followed chapter's own cite, and what the cite of each section in it starts with.
     chapters as (
       select place as code, name as cite,
              case when name like '% CFR part %' then replace(name, ' CFR part ', ' CFR ') || '.' else name || '-' end as sections
         from followed where kind = 'chapter'
     ),
     named as (
       select g.id, g.rulemaking_id from followed m
         join core.rule_filings g on g.jurisdiction_id = m.place and g.document_number = m.name
        where m.kind = 'rulemaking'
     ),
     agencies as (select a.id from followed m join core.agencies a on a.id::text = m.target where m.kind = 'agency'),
     here as (select id, abbr, timezone, (now() at time zone timezone)::date as today from core.jurisdictions),
     -- The dates in the window. No place's today is more than a day from the server's, so the plain
     -- bounds only let the date indexes answer; the place's own today decides.
     due as materialized (
       select 'comments' as kind, f.id as filing_id, f.agency_id, f.rulemaking_id,
              f.comments_close_on as on_date, null::time as at, null::text as place, 0 as ordinal
         from core.rule_filings f join here h on h.id = f.jurisdiction_id
        where f.comments_close_on between current_date - 1 - $4::int and current_date + 1 + $2::int
          and f.comments_close_on between h.today - $4::int and h.today + $2::int
       union all
       select 'hearing', f.id, f.agency_id, f.rulemaking_id, x.held_on, x.starts_at, x.place, x.ordinal
         from core.rule_hearings x join core.rule_filings f on f.id = x.filing_id
         join here h on h.id = f.jurisdiction_id
        where x.held_on between current_date - 1 - $4::int and current_date + 1 + $3::int
          and x.held_on between h.today - $4::int and h.today + $3::int
     ),
     wanted as materialized (
       select d.filing_id as id from named n join due d on d.filing_id = n.id
       union select d.filing_id from named n join due d on d.rulemaking_id = n.rulemaking_id
       union select d.filing_id from agencies a join due d on d.agency_id = a.id
       union select d.filing_id from agencies a cross join due d
               join core.rule_filing_agencies fa on fa.filing_id = d.filing_id and fa.agency_id = a.id
       union select d.filing_id from chapters c cross join due d
               join core.rule_filing_sections s on s.filing_id = d.filing_id and s.code = c.code
                and (s.cite = c.cite or starts_with(s.cite, c.sections))
     )
     select d.kind, f.id as "filingId", f.document_number as number,
            coalesce(f.title, 'Rule filing') as title, a.name as agency, h.abbr, h.timezone as "timeZone",
            d.on_date::text as "on", to_char(d.at, 'HH24:MI') as "time24", d.place, d.ordinal
       from wanted w
       join due d on d.filing_id = w.id
       join core.rule_filings f on f.id = d.filing_id
       join here h on h.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
      -- Last, and in a case so it stays last: it reads every filing of the rulemaking, and some have hundreds.
      where case when d.kind = 'comments' then ${commentOperativeSql("f")} else true end
      order by d.on_date, d.at nulls first, f.document_number
      limit 200`,
    [tx.ws.id, days.deadlines, days.hearings, days.back ?? 0],
  );
  return { rows: rows.map((r) => ({ ...r, path: ruleFilingPath(r.filingId) })), reads: await registerReads(tx.client) };
}

/** Every rule hearing and comment deadline of one legislature, or all, from today for `days` days. */
export async function publicRuleDates(
  client: ClientBase,
  abbr: string | null,
  days = 7,
): Promise<{ rows: RuleDate[]; reads: { adapter: string; asOf: Date | null }[] }> {
  const { rows } = await client.query<Omit<RuleDate, "path">>(
    `with here as (select id, abbr, timezone, (now() at time zone timezone)::date as today
                     from core.jurisdictions where $1::text is null or abbr = $1),
     dates as (
       select 'comments' as kind, f.id as filing_id, f.comments_close_on as on_date, null::time as at, null::text as place, 0 as ordinal
         from here h join core.rule_filings f on f.jurisdiction_id = h.id
          and f.comments_close_on between h.today and h.today + $2::int
        where ${commentOperativeSql("f")}
       union all
       select 'hearing', f.id, x.held_on, x.starts_at, x.place, x.ordinal
         from core.rule_hearings x join core.rule_filings f on f.id = x.filing_id
         join here h on h.id = f.jurisdiction_id
        where x.held_on between h.today and h.today + $2::int
     )
     select d.kind, f.id as "filingId", f.document_number as number,
            coalesce(f.title, 'Rule filing') as title, a.name as agency, h.abbr, h.timezone as "timeZone",
            d.on_date::text as "on", to_char(d.at, 'HH24:MI') as "time24", d.place, d.ordinal
       from dates d
       join core.rule_filings f on f.id = d.filing_id
       join here h on h.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
      order by d.on_date, d.at nulls first, f.document_number
      limit 100`,
    [abbr, days],
  );
  return { rows: rows.map((r) => ({ ...r, path: ruleFilingPath(r.filingId) })), reads: await registerReads(client) };
}

/** When each register was last read, for the source line. */
export async function registerReads(client: ClientBase): Promise<{ adapter: string; asOf: Date | null }[]> {
  const { rows } = await client.query<{ adapter: string; asOf: Date | null }>(
    `select adapter, max(finished_at) as "asOf" from ingest.runs
      where adapter in ('wa-wsr', 'us-fr') and status in ('succeeded', 'partial') group by adapter order by adapter`,
  );
  return rows;
}
