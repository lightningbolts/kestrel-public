// The queries behind find_rules, get_rule, get_organization, and get_agency (K-944, decision
// 0845): public rule and lobbying records only. Every result names its source and read time.
import type { ClientBase } from "pg";
import { BILLS_NOT_COUNTED, namesBillsSql, noBillsNote, periodBillsSql } from "@/lib/data/lobbyingLabels";
import { commentOperativeSql } from "@/lib/data/rules";
import { registerReads } from "@/lib/data/ruleDates";
import { prefixTsQuery } from "@/lib/search";
import { nameCase } from "@/lib/nameCase";

export const RULES_CAP = 25;
const LIST_CAP = 25;

export type RuleSearch = { query: string | null; state: string | null; openComments: boolean; limit: number };

const FILING = `select f.id as rule_id, f.document_number, j.abbr as state, f.kind, f.title, a.name as agency,
       f.agency_id, rm.stage, f.filed_on::text, f.published_on::text,
       f.comments_close_on::text, ${commentOperativeSql("f")} as comments_open_for_this_filing,
       f.effective_on::text, f.source_url as official_url
  from core.rule_filings f
  join core.jurisdictions j on j.id = f.jurisdiction_id
  left join core.agencies a on a.id = f.agency_id
  left join core.rulemakings rm on rm.id = f.rulemaking_id`;

const ORDER = "order by coalesce(f.filed_on, f.published_on) desc nulls last, f.document_number desc";

async function asOf(client: ClientBase): Promise<string | null> {
  const reads = await registerReads(client);
  const times = reads.map((r) => r.asOf?.getTime() ?? 0).filter((t) => t > 0);
  return times.length ? new Date(Math.max(...times)).toISOString() : null;
}

export async function findRules(client: ClientBase, s: RuleSearch) {
  const params: unknown[] = [];
  const where: string[] = [];
  if (s.state) {
    params.push(s.state);
    where.push(`j.abbr = $${params.length}`);
  }
  if (s.query) {
    const words = prefixTsQuery(s.query);
    params.push(s.query);
    const exact = `f.document_number = $${params.length}`;
    if (words) {
      params.push(words);
      where.push(`(${exact} or f.search @@ to_tsquery('english', $${params.length}))`);
    } else {
      where.push(exact);
    }
  }
  if (s.openComments) {
    where.push(`f.comments_close_on >= (now() at time zone j.timezone)::date and ${commentOperativeSql("f")}`);
  }
  params.push(s.limit + 1);
  const { rows } = await client.query(
    `${FILING} ${where.length ? `where ${where.join(" and ")}` : ""} ${ORDER} limit $${params.length}`,
    params,
  );
  return { rows: rows.slice(0, s.limit), truncated: rows.length > s.limit, asOf: await asOf(client) };
}

export async function getRule(client: ClientBase, id: string | null, number: string | null, state: string | null) {
  const { rows } = await client.query(
    `${FILING} where ${id ? "f.id = $1" : "f.document_number = $1 and ($2::text is null or j.abbr = $2)"} limit 1`,
    id ? [id] : [number, state],
  );
  const filing = rows[0];
  if (!filing) return null;
  const more = async (sql: string) => (await client.query(sql, [filing.rule_id])).rows;
  return {
    filing,
    summary: (await more("select summary from core.rule_filings where id = $1"))[0]?.summary ?? null,
    rulemaking: await more(
      `select g.id as rule_id, g.document_number, g.kind, g.filed_on::text, g.comments_close_on::text,
              g.effective_on::text, g.source_url as official_url
         from core.rule_filings f join core.rule_filings g on g.rulemaking_id = f.rulemaking_id
        where f.id = $1 order by coalesce(g.filed_on, g.published_on) nulls last, g.document_number limit ${LIST_CAP}`,
    ),
    hearings: await more(
      `select held_on::text, to_char(starts_at, 'HH24:MI') as starts_at, place, link
         from core.rule_hearings where filing_id = $1 order by ordinal limit ${LIST_CAP}`,
    ),
    sections: await more(
      `select cite, action, caption from core.rule_filing_sections where filing_id = $1 order by cite limit 50`,
    ),
    statutes: await more(
      `select cite, kind from core.rule_filing_statutes where filing_id = $1 order by kind, cite limit 50`,
    ),
    bills: await more(
      `select b.id as bill_id, b.identifier, fb.cited from core.rule_filing_bills fb
         join core.bills b on b.id = fb.bill_id where fb.filing_id = $1 order by b.identifier limit ${LIST_CAP}`,
    ),
    asOf: await asOf(client),
  };
}

export async function findOrganizations(client: ClientBase, name: string) {
  const like = `%${name.replace(/[\\%_]/g, "\\$&")}%`;
  const { rows } = await client.query<{ organization_id: string; name: string }>(
    `select id as organization_id, name from core.orgs
      where merged_into is null and name ilike $1 order by length(name), name limit 10`,
    [like],
  );
  return rows.map((r) => ({ ...r, name: nameCase(r.name) }));
}

export async function getOrganization(client: ClientBase, id: string) {
  const merged = await client.query<{ id: string; name: string }>(
    `with recursive up as (
       select id, name, merged_into from core.orgs where id = $1
       union select o.id, o.name, o.merged_into from up join core.orgs o on o.id = up.merged_into)
     select id, name from up where merged_into is null limit 1`,
    [id],
  );
  const org = merged.rows[0];
  if (!org) return null;
  const more = async (sql: string) => (await client.query(sql, [org.id])).rows;
  const read = await client.query<{ at: Date | null }>("select max(read_at) as at from core.lobby_sources");
  // A count of bills is null, never 0, where the place's reports have none to count and for a period whose
  // session Kestrel does not hold; the note says which.
  const rows = await more(
    `select (select j.name from core.jurisdictions j where j.id = p.jurisdiction_id) as place, p.jurisdiction_id,
            p.period_start::text, p.period_end::text, p.spend, p.spend_low, p.spend_high, p.reports_no_amount, p.basis, p.reports, p.filers,
            ${periodBillsSql()} as bills, ${namesBillsSql("p.jurisdiction_id")} as names, (select j.abbr from core.jurisdictions j where j.id = p.jurisdiction_id) as abbr
       from core.lobby_org_periods p where p.org_id = $1 order by p.period_start desc, p.jurisdiction_id limit ${LIST_CAP}`,
  );
  const silent = new Map<string, string>();
  const periods = rows.map(({ names, abbr, ...p }) => {
    if (names === false) silent.set(abbr, p.place);
    return names === false ? { ...p, bills: null } : p;
  });
  const reasons = [
    ...(silent.size ? [`${noBillsNote([...silent].map(([abbr, name]) => ({ abbr, name })))}.`] : []),
    ...(periods.some((p, i) => p.bills === null && rows[i].names !== false) ? [`${BILLS_NOT_COUNTED}.`] : []),
  ];
  const summary = (
    await more(
      `select array(select j.name from core.jurisdictions j where j.id = any(jurisdictions) order by j.name) as places,
              jurisdictions, first_period::text, last_period::text, reports, bill_count
         from core.lobby_org_summaries where org_id = $1`,
    )
  )[0];
  if (summary?.bill_count === 0 && periods.length > 0 && periods.every((p) => p.bills === null)) summary.bill_count = null;
  return {
    organization_id: org.id,
    name: nameCase(org.name),
    summary: summary ?? null,
    periods,
    ...(reasons.length ? { bills_note: reasons.join(" ") } : {}),
    bills: await more(
      `select b.id as bill_id, b.identifier, coalesce(b.short_title, b.title) as title, x.last_period::text
         from core.lobby_org_bills x join core.bills b on b.id = x.bill_id
        where x.org_id = $1 order by x.last_period desc, b.identifier limit ${LIST_CAP}`,
    ),
    asOf: read.rows[0]?.at?.toISOString() ?? null,
  };
}

export async function findAgencies(client: ClientBase, name: string, state: string | null) {
  const words = name.toLowerCase().match(/[a-z0-9]+/g) ?? [];
  if (words.length === 0) return [];
  const { rows } = await client.query<{ agency_id: string; name: string; state: string }>(
    `select a.id as agency_id, a.name, j.abbr as state from core.agencies a
       join core.jurisdictions j on j.id = a.jurisdiction_id
      where ($2::text is null or j.abbr = $2)
        and (select bool_and(a.normalized_name like '%' || w || '%') from unnest($1::text[]) w)
      order by length(a.name), a.name limit 10`,
    [words, state],
  );
  return rows;
}

export async function getAgency(client: ClientBase, id: string) {
  const found = await client.query<{ agency_id: string; name: string; state: string; code_titles: string[] }>(
    `select a.id as agency_id, a.name, j.abbr as state, a.code_titles from core.agencies a
       join core.jurisdictions j on j.id = a.jurisdiction_id where a.id = $1`,
    [id],
  );
  const agency = found.rows[0];
  if (!agency) return null;
  const mine = `(f.agency_id = $1 or exists (select 1 from core.rule_filing_agencies x where x.filing_id = f.id and x.agency_id = $1))`;
  const open = await client.query(
    `${FILING} where ${mine} and f.comments_close_on >= (now() at time zone j.timezone)::date
       and ${commentOperativeSql("f")} order by f.comments_close_on limit ${LIST_CAP}`,
    [id],
  );
  const recent = await client.query(`${FILING} where ${mine} ${ORDER} limit 15`, [id]);
  return { ...agency, open_comment_periods: open.rows, recent_filings: recent.rows, asOf: await asOf(client) };
}
