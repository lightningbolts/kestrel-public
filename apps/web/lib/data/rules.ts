// Server reads for the rules pages (K-941, decision 0842): the WAC browse tree and section texts,
// the State Register filings, hearings, rulemakings, and agencies in core.rule_* and core.agencies.
// Every page reads through one sharedRead entry (three at most), on the web app's public
// read-only connection. Dates are legislative dates (strings) in the jurisdiction's own zone.
import type { ClientBase } from "pg";
import { prefixTsQuery } from "@/lib/search";
import { statutePath } from "@/lib/data/statutes";
import {
  type FilingKind,
  type RulesFilters,
  commentState,
  isFilingKind,
  isUuid,
  kindInfo,
  localDay,
  parseRuleCiteSlug,
} from "@/lib/data/rulesKinds";

export type RuleRead = {
  adapter: string | null;
  asOf: Date | null;
  /** No finished run yet; the time is the latest stored filing while older filings load. */
  loadingOlder?: boolean;
};

/** Filings shown per page on /rules (K-954); the other rule lists show at most LIST_LIMIT. */
export const RULE_FILINGS_PAGE_SIZE = 50;
const RULE_LIST_LIMIT = 200;

const WAC_SOURCE = "wa-wac";
const WSR_SOURCE = "wa-wsr";
const CFR_SOURCE = "us-cfr";
const FR_SOURCE = "us-fr";

const CODE_SOURCES: Record<string, string> = { wa: WAC_SOURCE, us: CFR_SOURCE };
export const REGISTER_SOURCES: Record<string, string> = { wa: WSR_SOURCE, us: FR_SOURCE };

/**
 * Whether a filing's own comment deadline is the rulemaking's operative comment period. A later
 * filing in the same rulemaking that sets a new deadline supersedes it, and a withdrawal closes
 * it; a withdrawn rulemaking has no operative comment period. A filing without a rulemaking
 * stands on its own.
 */
export function commentOperativeSql(alias = "f"): string {
  return `(
    ${alias}.comments_close_on is not null
    and ${alias}.kind <> 'withdrawal'
    and not exists (
      select 1 from core.rulemakings ocrm
       where ocrm.id = ${alias}.rulemaking_id and ocrm.stage = 'withdrawn'
    )
    and (
      ${alias}.rulemaking_id is null
      or not exists (
        select 1 from core.rule_filings g
         where g.rulemaking_id = ${alias}.rulemaking_id
           and g.id <> ${alias}.id
           and (g.kind = 'withdrawal' or g.comments_close_on is not null)
           and (
             coalesce(g.filed_on, g.published_on, date '0001-01-01'),
             g.document_number,
             g.id
           ) > (
             coalesce(${alias}.filed_on, ${alias}.published_on, date '0001-01-01'),
             ${alias}.document_number,
             ${alias}.id
           )
      )
    )
  )`;
}

export const FILING_COLS = `f.id, f.jurisdiction_id as "jurisdictionId", f.document_number as "documentNumber",
  f.issue, f.kind, f.source_kind as "sourceKind", f.agency_id as "agencyId",
  a.name as "agencyName", f.rulemaking_id as "rulemakingId", rm.key as "rulemakingKey",
  rm.stage as "rulemakingStage", f.title, f.summary, f.action,
  f.filed_on::text as "filedOn", f.published_on::text as "publishedOn",
  f.comments_close_on::text as "commentsCloseOn",
  ${commentOperativeSql("f")} as "commentsOperative",
  f.intended_adoption_on::text as "intendedAdoptionOn",
  f.effective_on::text as "effectiveOn", f.expires_on::text as "expiresOn",
  f.prior_numbers as "priorNumbers", f.source_url as "sourceUrl"`;

/** A code (`rc`) and its jurisdiction (`j`). */
export const CODE_COLS = `rc.code, rc.name, rc.short, rc.source, rc.time_zone as "timeZone",
  rc.home_url as "homeUrl", rc.section_count as "sectionCount", rc.loaded_at as "loadedAt",
  rc.jurisdiction_id as "jurisdictionId", j.abbr, j.name as "jurisdictionName", j.timezone`;

export type RuleFilingRow = {
  id: string;
  jurisdictionId: string;
  documentNumber: string;
  issue: string | null;
  kind: FilingKind;
  sourceKind: string;
  agencyId: string | null;
  agencyName: string | null;
  rulemakingId: string | null;
  rulemakingKey: string | null;
  rulemakingStage: string | null;
  title: string | null;
  summary: string | null;
  action: string | null;
  filedOn: string | null;
  publishedOn: string | null;
  commentsCloseOn: string | null;
  commentsOperative: boolean;
  intendedAdoptionOn: string | null;
  effectiveOn: string | null;
  expiresOn: string | null;
  priorNumbers: string[];
  sourceUrl: string;
};

export type RuleHearingRow = {
  ordinal: number;
  filingId: string;
  documentNumber: string;
  kind: FilingKind;
  title: string | null;
  action: string | null;
  agencyId: string | null;
  agencyName: string | null;
  heldOn: string;
  time24: string | null;
  place: string | null;
  link: string | null;
  sourceUrl: string;
};

export type RuleCode = {
  code: string;
  name: string;
  short: string;
  source: string;
  timeZone: string;
  homeUrl: string;
  sectionCount: number;
  loadedAt: Date;
  jurisdictionId: string;
  abbr: string;
  jurisdictionName: string;
  timezone: string;
};

export type RuleJurisdiction = {
  id: string;
  abbr: string;
  name: string;
  timezone: string;
};

export type RuleAgencyOption = { id: string; name: string; filings: number };

export type RuleReads = {
  code: RuleRead;
  filings: RuleRead;
};

/**
 * An adapter's newest finished run for a legislature. `offset 0` keeps Postgres from walking
 * runs_finished back from now until it meets the adapter: that read 32,600 runs for a register read
 * once a day. It takes the adapter's own few runs through runs_adapter_started instead (K-1087).
 */
const finishedSql = (adapter: string, jid: string): string => `(select max(d.finished_at) from (
      select r.finished_at from ingest.runs r
       where r.adapter = ${adapter} and r.status in ('succeeded', 'partial') and r.finished_at is not null
         and (r.jurisdiction_id = ${jid} or r.jurisdiction_id is null) offset 0) d)`;

/** How many of the filings stored last are looked at for one legislature's latest. */
const LAST_STORED = 2000;

/**
 * The read times of a legislature's code and register, as lateral joins that give `times` (register,
 * codeAt, filingsAt, storedAt). Every page that shows them reads them here, so two never differ (K-1049).
 *
 * `storedAt` is only looked for while the register has no finished run: a first load stores filings as it
 * goes, and its latest is the time the source has been read to (K-954). No index orders filings by that
 * time, and a scan of them grows with the load, so it is the latest among the last LAST_STORED filings
 * stored of any legislature (their ids are in the order they were stored), which a running load is
 * always among; for a load that stopped before others stored more, it is its newest filing's own time.
 * A register that `known` (abbreviation to adapter) does not name is the one that stored that filing.
 */
export const readTimesSql = (t: { jid: string; abbr: string; codeSource: string; known: string }): string => `
       left join lateral (
         select f.changed_at, f.last_run_id from core.rule_filings f where f.jurisdiction_id = ${t.jid}
          order by f.filed_on desc nulls last, f.published_on desc nulls last, f.document_number desc limit 1) newest on true
       left join lateral (
         select coalesce(${t.known}::jsonb ->> ${t.abbr}, (select r.adapter from ingest.runs r where r.id = newest.last_run_id)) as adapter) reg on true
       left join lateral (
         select ${finishedSql(t.codeSource, t.jid)} as "codeAt", ${finishedSql("reg.adapter", t.jid)} as "filingsAt") done on true
       left join lateral (
         select reg.adapter as register, done."codeAt", done."filingsAt",
                case when done."filingsAt" is null and reg.adapter is not null and newest.changed_at is not null
                     then greatest(newest.changed_at, (
                       select max(l.changed_at) from (
                         select f.jurisdiction_id, f.changed_at from core.rule_filings f order by f.id desc limit ${LAST_STORED}) l
                        where l.jurisdiction_id = ${t.jid})) end as "storedAt") times on true`;
export type ReadTimesRow = { register: string | null; codeAt: Date | null; filingsAt: Date | null; storedAt: Date | null };

export const ruleReads = (codeSource: string | null, t: ReadTimesRow): RuleReads => ({
  code: { adapter: codeSource, asOf: t.codeAt },
  filings: { adapter: t.register, asOf: t.filingsAt ?? t.storedAt, ...(!t.filingsAt && t.storedAt ? { loadingOlder: true } : {}) },
});

/** The newest finished read of the jurisdiction's code loader and register loader. */
export async function readTimes(
  client: ClientBase,
  jurisdictionId: string | null,
  abbr: string | null = null,
  codeSource: string | null = null,
): Promise<RuleReads> {
  const key = abbr?.toLowerCase() ?? null;
  const known = codeSource ?? (key ? (CODE_SOURCES[key] ?? null) : null);
  if (!jurisdictionId) {
    return { code: { adapter: known, asOf: null }, filings: { adapter: key ? (REGISTER_SOURCES[key] ?? null) : null, asOf: null } };
  }
  const { rows } = await client.query<ReadTimesRow & { codeSource: string | null }>(
    `select s."codeSource", times.*
       from (select $1::text as id, $2::text as abbr,
                    coalesce($3::text, (select rc.source from core.rule_codes rc where rc.jurisdiction_id = $1 order by rc.code limit 1)) as "codeSource") s
       ${readTimesSql({ jid: "s.id", abbr: "s.abbr", codeSource: 's."codeSource"', known: "$4" })}`,
    [jurisdictionId, key, known, JSON.stringify(REGISTER_SOURCES)],
  );
  const row = rows[0] ?? { codeSource: known, register: null, codeAt: null, filingsAt: null, storedAt: null };
  return ruleReads(row.codeSource, row);
}

export function addFilingFilters(where: string[], params: unknown[], f: RulesFilters) {
  if (f.agency) {
    params.push(f.agency);
    const id = `$${params.length}::uuid`;
    where.push(
      `(f.agency_id = ${id} or exists (
         select 1 from core.rule_filing_agencies fa
          where fa.filing_id = f.id and fa.agency_id = ${id}
       ))`,
    );
  }
  if (f.stage) {
    params.push(f.stage);
    where.push(`f.kind = $${params.length}`);
  }
  if (f.date) {
    params.push(f.date);
    where.push(`f.filed_on = $${params.length}::date`);
  }
  if (f.bill) {
    params.push(f.bill);
    where.push(
      `exists (select 1 from core.rule_filing_bills rfb
                where rfb.filing_id = f.id and rfb.bill_id = $${params.length}::uuid)`,
    );
  }
  const titleQuery = prefixTsQuery(f.title);
  if (titleQuery) {
    params.push(titleQuery);
    where.push(`f.search @@ to_tsquery('english', $${params.length})`);
  }
}

function openCommentWhere(jurisdictionId: string, today: string, f: RulesFilters) {
  const params: unknown[] = [jurisdictionId, today];
  const where = [
    "f.jurisdiction_id = $1",
    "f.comments_close_on is not null",
    "f.comments_close_on >= $2::date",
    commentOperativeSql("f"),
  ];
  addFilingFilters(where, params, f);
  return { where, params };
}

export async function queryOpenComments(
  client: ClientBase,
  jurisdictionId: string,
  today: string,
  f: RulesFilters,
  limit: number | null = RULE_LIST_LIMIT,
): Promise<RuleFilingRow[]> {
  const { where, params } = openCommentWhere(jurisdictionId, today, f);
  const { rows } = await client.query<RuleFilingRow>(
    `select ${FILING_COLS}
       from core.rule_filings f
       join core.jurisdictions j on j.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
       left join core.rulemakings rm on rm.id = f.rulemaking_id
      where ${where.join(" and ")}
      order by f.comments_close_on asc, f.document_number asc${limit == null ? "" : `\n      limit ${limit}`}`,
    params,
  );
  return rows;
}

export async function countOpenComments(
  client: ClientBase,
  jurisdictionId: string,
  today: string,
  f: RulesFilters,
): Promise<number> {
  const { where, params } = openCommentWhere(jurisdictionId, today, f);
  const { rows } = await client.query<{ total: number }>(
    `select count(*)::int as total from core.rule_filings f where ${where.join(" and ")}`,
    params,
  );
  return rows[0]?.total ?? 0;
}

export async function queryUpcomingHearings(
  client: ClientBase,
  jurisdictionId: string,
  today: string,
  f: RulesFilters,
  limit: number | null = RULE_LIST_LIMIT,
): Promise<RuleHearingRow[]> {
  const params: unknown[] = [jurisdictionId, today];
  const where = ["f.jurisdiction_id = $1", "h.held_on >= $2::date"];
  addFilingFilters(where, params, f);
  const { rows } = await client.query<RuleHearingRow>(
    `select h.ordinal, f.id as "filingId", f.document_number as "documentNumber", f.kind,
            f.title, f.action, f.agency_id as "agencyId", a.name as "agencyName",
            h.held_on::text as "heldOn", to_char(h.starts_at, 'HH24:MI') as "time24",
            h.place, h.link, f.source_url as "sourceUrl"
       from core.rule_hearings h
       join core.rule_filings f on f.id = h.filing_id
       join core.jurisdictions j on j.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
      where ${where.join(" and ")}
      order by h.held_on asc, h.starts_at asc nulls last, h.ordinal, f.document_number${limit == null ? "" : `\n      limit ${limit}`}`,
    params,
  );
  return rows;
}

export async function countUpcomingHearings(
  client: ClientBase,
  jurisdictionId: string,
  today: string,
  f: RulesFilters,
): Promise<number> {
  const params: unknown[] = [jurisdictionId, today];
  const where = ["f.jurisdiction_id = $1", "h.held_on >= $2::date"];
  addFilingFilters(where, params, f);
  const { rows } = await client.query<{ total: number }>(
    `select count(*)::int as total
       from core.rule_hearings h
       join core.rule_filings f on f.id = h.filing_id
      where ${where.join(" and ")}`,
    params,
  );
  return rows[0]?.total ?? 0;
}

export async function queryFilings(
  client: ClientBase,
  jurisdictionId: string,
  f: RulesFilters,
  opts: { limit?: number; offset?: number } = {},
): Promise<RuleFilingRow[]> {
  const params: unknown[] = [jurisdictionId];
  const where = ["f.jurisdiction_id = $1"];
  addFilingFilters(where, params, f);
  const limit = opts.limit ?? RULE_FILINGS_PAGE_SIZE;
  const offset = opts.offset ?? (Math.max(1, f.page || 1) - 1) * RULE_FILINGS_PAGE_SIZE;
  const { rows } = await client.query<RuleFilingRow>(
    `select ${FILING_COLS}
       from core.rule_filings f
       join core.jurisdictions j on j.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
       left join core.rulemakings rm on rm.id = f.rulemaking_id
      where ${where.join(" and ")}
      order by f.filed_on desc nulls last, f.published_on desc nulls last, f.document_number desc
      limit ${limit} offset ${offset}`,
    params,
  );
  return rows;
}

export async function countFilings(
  client: ClientBase,
  jurisdictionId: string,
  f: RulesFilters,
): Promise<number> {
  const params: unknown[] = [jurisdictionId];
  const where = ["f.jurisdiction_id = $1"];
  addFilingFilters(where, params, f);
  const { rows } = await client.query<{ total: number }>(
    `select count(*)::int as total from core.rule_filings f where ${where.join(" and ")}`,
    params,
  );
  return rows[0]?.total ?? 0;
}

async function agenciesFor(client: ClientBase, jurisdictionId: string): Promise<RuleAgencyOption[]> {
  const { rows } = await client.query<RuleAgencyOption>(
    `select a.id, a.name, count(distinct x.filing_id)::int as filings
       from core.agencies a
       join (
         select f.id as filing_id, f.agency_id as agency_id
           from core.rule_filings f
          where f.jurisdiction_id = $1 and f.agency_id is not null
         union
         select fa.filing_id, fa.agency_id
           from core.rule_filing_agencies fa
           join core.rule_filings f on f.id = fa.filing_id
          where f.jurisdiction_id = $1
       ) x on x.agency_id = a.id
      where a.jurisdiction_id = $1
      group by a.id, a.name
      order by a.name`,
    [jurisdictionId],
  );
  return rows;
}

const EMPTY_FILTERS = (state: string | null): RulesFilters => ({
  state,
  agency: null,
  stage: null,
  title: "",
  date: null,
  bill: null,
  page: 1,
});

export type RulesIndexData = {
  filters: RulesFilters;
  codes: RuleCode[];
  jurisdiction: RuleJurisdiction | null;
  code: RuleCode | null;
  today: string;
  timezone: string;
  reads: RuleReads;
  agencies: RuleAgencyOption[];
  openComments: RuleFilingRow[];
  openCommentsTotal: number;
  hearings: RuleHearingRow[];
  hearingsTotal: number;
  filings: RuleFilingRow[];
  filingsTotal: number;
  /** The filings page shown: an address past the end is clamped to the last page. */
  page: number;
};

/** The /rules index: a jurisdiction's open comment periods, upcoming hearings, and new filings. */
export async function loadRulesIndex(
  client: ClientBase,
  filters: RulesFilters,
  now: Date = new Date(),
  opts: { all?: boolean } = {},
): Promise<RulesIndexData> {
  const [codeRes, jurisdictionRes] = await Promise.all([
    client.query<RuleCode>(
      `select ${CODE_COLS}
         from core.rule_codes rc
         join core.jurisdictions j on j.id = rc.jurisdiction_id
        order by j.name, rc.code`,
    ),
    filters.state
      ? client.query<RuleJurisdiction>(
          `select id, abbr, name, timezone from core.jurisdictions where abbr = $1
            order by (kind in ('state', 'district', 'territory', 'federal')) desc, id limit 1`,
          [filters.state],
        )
      : Promise.resolve({ rows: [] as RuleJurisdiction[] }),
  ]);
  const codes = codeRes.rows;
  let jurisdiction: RuleJurisdiction | null = jurisdictionRes.rows[0] ?? null;
  let code: RuleCode | null = null;
  if (filters.state) {
    code = codes.find((c) => c.abbr === filters.state) ?? null;
    if (code) jurisdiction = { id: code.jurisdictionId, abbr: code.abbr, name: code.jurisdictionName, timezone: code.timezone };
  } else if (codes.length > 0) {
    code = codes[0]!;
    jurisdiction = { id: code.jurisdictionId, abbr: code.abbr, name: code.jurisdictionName, timezone: code.timezone };
  }
  const timezone = jurisdiction?.timezone ?? "America/Los_Angeles";
  const today = localDay(timezone, now);
  const reads = await readTimes(client, jurisdiction?.id ?? null, jurisdiction?.abbr ?? filters.state, code?.source ?? null);
  if (!jurisdiction || !code) {
    return {
      filters,
      codes,
      jurisdiction,
      code: null,
      today,
      timezone,
      reads,
      agencies: [],
      openComments: [],
      openCommentsTotal: 0,
      hearings: [],
      hearingsTotal: 0,
      filings: [],
      filingsTotal: 0,
      page: 1,
    };
  }
  const all = opts.all === true;
  const [agencies, openComments, openTotalRows, hearings, hearingTotalRows, filingsTotalRows, filingsPage] =
    await Promise.all([
      agenciesFor(client, jurisdiction.id),
      queryOpenComments(client, jurisdiction.id, today, filters, all ? null : RULE_LIST_LIMIT),
      countOpenComments(client, jurisdiction.id, today, filters),
      queryUpcomingHearings(client, jurisdiction.id, today, filters, all ? null : RULE_LIST_LIMIT),
      countUpcomingHearings(client, jurisdiction.id, today, filters),
      countFilings(client, jurisdiction.id, filters),
      queryFilings(client, jurisdiction.id, filters),
    ]);
  const openCommentsTotal = openTotalRows;
  const hearingsTotal = hearingTotalRows;
  const filingsTotal = filingsTotalRows;
  const lastPage = Math.max(1, Math.ceil(filingsTotal / RULE_FILINGS_PAGE_SIZE));
  const asked = Math.max(1, filters.page || 1);
  const page = Math.min(asked, lastPage);
  let filings = filingsPage;
  if (filingsTotal === 0) filings = [];
  else if (page !== asked) filings = await queryFilings(client, jurisdiction.id, { ...filters, page });
  return {
    filters: { ...filters, page },
    codes,
    jurisdiction,
    code,
    today,
    timezone,
    reads,
    agencies,
    openComments,
    openCommentsTotal,
    hearings,
    hearingsTotal,
    filings,
    filingsTotal,
    page,
  };
}

export type RuleNodeRow = {
  /** The node's id, on the page of one node (its link to the connections explorer). */
  id?: string;
  cite: string;
  level: "title" | "chapter" | "section";
  parentCite: string | null;
  heading: string | null;
  status: "current" | "repealed";
  disposition: string | null;
  sourceUrl: string;
  officialUrl: string;
  depth: number;
  sectionCount: number;
  childCount: number;
  removed: boolean;
  sortKey?: string;
};

export type RuleStateData = {
  jurisdiction: RuleJurisdiction;
  code: RuleCode | null;
  today: string;
  reads: RuleReads;
  titles: RuleNodeRow[];
  agencies: RuleAgencyOption[];
};

export async function loadRuleState(client: ClientBase, abbr: string, now: Date = new Date()): Promise<RuleStateData | null> {
  const [codeRes, jurisdictionRes] = await Promise.all([
    client.query<RuleCode>(
      `select ${CODE_COLS}
         from core.rule_codes rc
         join core.jurisdictions j on j.id = rc.jurisdiction_id
        where j.abbr = $1
        order by rc.code limit 1`,
      [abbr],
    ),
    client.query<RuleJurisdiction>(
      `select id, abbr, name, timezone from core.jurisdictions where abbr = $1
        order by (kind in ('state', 'district', 'territory', 'federal')) desc, id limit 1`,
      [abbr],
    ),
  ]);
  const code = codeRes.rows[0] ?? null;
  const jurisdiction = code
    ? { id: code.jurisdictionId, abbr: code.abbr, name: code.jurisdictionName, timezone: code.timezone }
    : (jurisdictionRes.rows[0] ?? null);
  if (!jurisdiction) return null;
  const today = localDay(jurisdiction.timezone, now);
  const reads = await readTimes(client, jurisdiction.id, jurisdiction.abbr, code?.source ?? null);
  if (!code) return { jurisdiction, code: null, today, reads, titles: [], agencies: [] };
  const [titles, agencies] = await Promise.all([
    client.query<RuleNodeRow>(
      `select n.cite, n.level, n.parent_cite as "parentCite", n.heading, n.status, n.disposition,
              n.source_url as "sourceUrl", n.official_url as "officialUrl", n.depth,
              n.section_count as "sectionCount", n.child_count as "childCount",
              n.removed_at is not null as removed, n.sort_key as "sortKey"
         from core.rule_nodes n
        where n.code = $1 and n.level = 'title' and n.removed_at is null
        order by n.sort_key`,
      [code.code],
    ),
    agenciesFor(client, jurisdiction.id),
  ]);
  return { jurisdiction, code, today, reads, titles: titles.rows, agencies };
}

export type RuleTextRow = {
  title: string | null;
  body: string;
  history: string | null;
  asOf: string;
  url: string;
  firstSeenAt: Date;
};

export type RuleStatuteRef = {
  statuteCite: string;
  kind: "authority" | "cites";
  statuteExists: boolean;
  statuteAbbr: string;
  statuteLevel: string | null;
  heading: string | null;
};

/** A filing in a rule page's table: only what the table prints. A section can carry 200 filings,
 * and their summaries were most of what the page read from the database (K-1194). */
export type RuleFilingChange = Pick<
  RuleFilingRow,
  "id" | "documentNumber" | "kind" | "sourceKind" | "agencyId" | "agencyName" | "title" | "action" | "filedOn"
> & {
  actions: string[];
  sectionCites: string[];
};

export type RuleNodeData = {
  jurisdiction: RuleJurisdiction;
  code: RuleCode;
  today: string;
  reads: RuleReads;
  path: RuleNodeRow[];
  node: RuleNodeRow;
  children: RuleNodeRow[];
  text: { current: RuleTextRow | null; earlier: string[] };
  statuteRefs: RuleStatuteRef[];
  statuteRefsTotal: number;
  filings: RuleFilingChange[];
  filingsTotal: number;
};

export async function loadRuleNode(
  client: ClientBase,
  abbr: string,
  slug: string,
  now: Date = new Date(),
  opts: { all?: boolean } = {},
): Promise<RuleNodeData | null> {
  const cite = parseRuleCiteSlug(slug);
  if (!cite) return null;
  const { rows: codeRows } = await client.query<RuleCode>(
    `select ${CODE_COLS}
       from core.rule_codes rc
       join core.jurisdictions j on j.id = rc.jurisdiction_id
      where j.abbr = $1
      order by rc.code limit 1`,
    [abbr],
  );
  const code = codeRows[0] ?? null;
  if (!code) return null;
  const jurisdiction: RuleJurisdiction = {
    id: code.jurisdictionId,
    abbr: code.abbr,
    name: code.jurisdictionName,
    timezone: code.timezone,
  };
  const { rows: pathRows } = await client.query<RuleNodeRow & { hops: number }>(
    `with recursive up as (
       select n.*, 0 as hops from core.rule_nodes n
        where n.code = $1 and n.cite = $2
       union all
       select p.*, up.hops + 1 from core.rule_nodes p
         join up on p.code = up.code and p.cite = up.parent_cite
        where up.hops < 10
     )
     select id, cite, level, parent_cite as "parentCite", heading, status, disposition,
            source_url as "sourceUrl", official_url as "officialUrl", depth,
            section_count as "sectionCount", child_count as "childCount",
            removed_at is not null as removed, sort_key as "sortKey", hops
       from up order by hops desc`,
    [code.code, cite],
  );
  if (pathRows.length === 0) return null;
  const node = pathRows[pathRows.length - 1]!;
  const today = localDay(jurisdiction.timezone, now);
  const structural = node.level !== "section";
  // A structural node covers its descendants through parent_cite (WAC and CFR alike); a section
  // inherits its ancestors' authority and applicable part-level filings (for example a CFR part's
  // authority and the Register documents that amend that part).
  let scopeCites: string[];
  if (structural) {
    const { rows: descendantRows } = await client.query<{ cite: string }>(
      `with recursive down as (
         select n.cite from core.rule_nodes n
          where n.code = $1 and n.cite = $2
         union
         select c.cite from core.rule_nodes c
           join down d on c.parent_cite = d.cite
          where c.code = $1 and c.removed_at is null
       )
       select cite from down`,
      [code.code, node.cite],
    );
    scopeCites = descendantRows.map((r) => r.cite);
  } else {
    scopeCites = pathRows.map((r) => r.cite);
  }

  const all = opts.all === true;
  const [reads, childrenRes, textRes, refsRes, refsTotalRes, changesRes, changesTotalRes] = await Promise.all([
    readTimes(client, jurisdiction.id, jurisdiction.abbr, code.source),
    structural
      ? client.query<RuleNodeRow>(
          `select n.cite, n.level, n.parent_cite as "parentCite", n.heading, n.status,
                  n.disposition, n.source_url as "sourceUrl", n.official_url as "officialUrl",
                  n.depth, n.section_count as "sectionCount", n.child_count as "childCount",
                  n.removed_at is not null as removed, n.sort_key as "sortKey"
             from core.rule_nodes n
            where n.code = $1 and n.parent_cite = $2 and n.removed_at is null
            order by n.sort_key`,
          [code.code, node.cite],
        )
      : Promise.resolve({ rows: [] as RuleNodeRow[] }),
    structural
      ? Promise.resolve({ rows: [] as RuleTextRow[] })
      : client.query<RuleTextRow>(
          `select title, body, history, as_of::text as "asOf", url, first_seen_at as "firstSeenAt"
             from core.rule_texts
            where code = $1 and cite = $2
            order by as_of desc`,
          [code.code, node.cite],
        ),
    client.query<RuleStatuteRef>(
      `select rr.statute_cite as "statuteCite", rr.kind,
              (sn.id is not null) as "statuteExists",
              sj.abbr as "statuteAbbr", sn.level as "statuteLevel", sn.heading
         from core.rule_statute_refs rr
         join core.jurisdictions sj on sj.id = rr.statute_jurisdiction_id
         left join core.statute_nodes sn
                on sn.jurisdiction_id = rr.statute_jurisdiction_id and sn.cite = rr.statute_cite
               and sn.removed_at is null
        where rr.code = $1 and rr.cite = any($2::text[])
        order by case rr.kind when 'authority' then 0 else 1 end, rr.statute_cite${all ? "" : "\n        limit 100"}`,
      [code.code, scopeCites],
    ),
    client.query<{ total: number }>(
      `select count(*)::int as total from (
         select distinct rr.statute_cite, rr.kind
           from core.rule_statute_refs rr
          where rr.code = $1 and rr.cite = any($2::text[])
       ) x`,
      [code.code, scopeCites],
    ),
    client.query<
      Omit<RuleFilingChange, "actions" | "sectionCites"> & {
        changeAction: string;
        sectionCite: string;
      }
    >(
      `select f.id, f.document_number as "documentNumber", f.kind, f.source_kind as "sourceKind",
              f.agency_id as "agencyId", a.name as "agencyName", f.title, f.action,
              f.filed_on::text as "filedOn", s.action as "changeAction", s.cite as "sectionCite"
         from core.rule_filing_sections s
         join core.rule_filings f on f.id = s.filing_id
         left join core.agencies a on a.id = f.agency_id
        where s.code = $1 and s.cite = any($2::text[])
        order by f.filed_on desc nulls last, f.document_number desc, s.cite${all ? "" : "\n        limit 200"}`,
      [code.code, scopeCites],
    ),
    client.query<{ total: number }>(
      `select count(distinct s.filing_id)::int as total
         from core.rule_filing_sections s
        where s.code = $1 and s.cite = any($2::text[])`,
      [code.code, scopeCites],
    ),
  ]);

  const byFiling = new Map<string, RuleFilingChange>();
  for (const row of changesRes.rows) {
    const have = byFiling.get(row.id);
    if (have) {
      if (!have.actions.includes(row.changeAction)) have.actions.push(row.changeAction);
      if (!have.sectionCites.includes(row.sectionCite)) have.sectionCites.push(row.sectionCite);
    } else {
      const { changeAction, sectionCite, ...filing } = row;
      byFiling.set(row.id, {
        ...filing,
        actions: [changeAction],
        sectionCites: [sectionCite],
      });
    }
  }
  const textRows = textRes.rows;
  const refs = new Map<string, RuleStatuteRef>();
  for (const r of refsRes.rows) {
    const key = `${r.statuteCite}|${r.kind}`;
    if (!refs.has(key)) refs.set(key, r);
  }
  const cleanPath: RuleNodeRow[] = pathRows.map((row) => {
    const { hops: _hops, ...rest } = row;
    void _hops;
    return { ...rest, sortKey: rest.sortKey ?? undefined };
  });
  return {
    jurisdiction,
    code,
    today,
    reads,
    path: cleanPath,
    node: { ...node, sortKey: node.sortKey ?? undefined },
    children: childrenRes.rows,
    text: { current: textRows[0] ?? null, earlier: textRows.slice(1).map((r) => r.asOf) },
    statuteRefs: [...refs.values()],
    statuteRefsTotal: refsTotalRes.rows[0]?.total ?? refs.size,
    filings: [...byFiling.values()],
    filingsTotal: changesTotalRes.rows[0]?.total ?? byFiling.size,
  };
}

export type RuleFilingDetail = RuleFilingRow & {
  jurisdictionAbbr: string;
  jurisdictionName: string;
  timezone: string;
  agencyParentId: string | null;
  agencyParentName: string | null;
  changedAt: Date;
};

export type RuleChainRow = {
  id: string;
  documentNumber: string;
  kind: FilingKind;
  title: string | null;
  action: string | null;
  filedOn: string | null;
  publishedOn: string | null;
  commentsCloseOn: string | null;
  commentsOperative: boolean;
  effectiveOn: string | null;
  intendedAdoptionOn: string | null;
  sourceUrl: string;
  priorNumbers: string[];
};

export type RuleFilingSection = {
  code: string;
  short: string | null;
  cite: string;
  action: string;
  caption: string | null;
  level: string | null;
  heading: string | null;
  status: string | null;
  nodeExists: boolean;
};

export type RuleFilingStatute = {
  cite: string;
  kind: "authority" | "implements";
  statuteExists: boolean;
  statuteAbbr: string;
  level: string | null;
  heading: string | null;
};

export type RuleFilingBill = {
  billId: string;
  identifier: string;
  title: string;
  path: string;
  cited: string;
  how: string;
  session: string;
  sessionName: string;
};

export type RuleCommentResolution = {
  /** This filing's own deadline is the rulemaking's operative comment period. */
  operative: boolean;
  /** The operative deadline when `operative` is true. */
  closeOn: string | null;
  /** The later filing whose deadline replaced this filing's own deadline, if any. */
  supersededBy: { id: string; documentNumber: string; closeOn: string } | null;
  /** A withdrawal closed the rulemaking before any comment deadline could be operative. */
  withdrawn: boolean;
};

function compareChainRows(
  a: { filedOn: string | null; publishedOn: string | null; documentNumber: string; id: string },
  b: { filedOn: string | null; publishedOn: string | null; documentNumber: string; id: string },
): number {
  const da = a.filedOn ?? a.publishedOn ?? "0001-01-01";
  const db = b.filedOn ?? b.publishedOn ?? "0001-01-01";
  if (da !== db) return da < db ? -1 : 1;
  if (a.documentNumber !== b.documentNumber) return a.documentNumber < b.documentNumber ? -1 : 1;
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

/** Resolve each filing's comment period against its rulemaking's filing history. */
export function resolveCommentPeriods(
  history: RuleChainRow[],
  filingId: string,
  filingKind: string,
  ownCloseOn: string | null,
  rulemakingStage: string | null,
): RuleCommentResolution {
  const ordered = [...history].sort(compareChainRows);
  if (ordered.length === 0) {
    ordered.push({
      id: filingId,
      documentNumber: "",
      kind: "other",
      title: null,
      action: null,
      filedOn: null,
      publishedOn: null,
      commentsCloseOn: ownCloseOn,
      commentsOperative: true,
      effectiveOn: null,
      intendedAdoptionOn: null,
      sourceUrl: "",
      priorNumbers: [],
    });
  }
  let operativeId: string | null = null;
  let withdrawnAt: string | null = null;
  for (const row of ordered) {
    if (row.kind === "withdrawal") {
      operativeId = null;
      withdrawnAt = row.id;
    } else if (row.commentsCloseOn) {
      operativeId = row.id;
      withdrawnAt = null;
    }
  }
  const stageWithdrawn = rulemakingStage === "withdrawn";
  const own = ordered.find((r) => r.id === filingId);
  const rawOwn = own ? own.commentsCloseOn : ownCloseOn;
  if (filingKind === "withdrawal") {
    return { operative: false, closeOn: null, supersededBy: null, withdrawn: true };
  }
  if (rawOwn && operativeId === filingId && !stageWithdrawn && !withdrawnAt) {
    return { operative: true, closeOn: rawOwn, supersededBy: null, withdrawn: false };
  }
  if (!rawOwn) {
    return { operative: false, closeOn: null, supersededBy: null, withdrawn: stageWithdrawn || withdrawnAt !== null };
  }
  const withdrawn = stageWithdrawn || withdrawnAt !== null;
  if (withdrawn) {
    return { operative: false, closeOn: null, supersededBy: null, withdrawn: true };
  }
  const at = ordered.findIndex((r) => r.id === filingId);
  const later = at < 0 ? [] : ordered.slice(at + 1);
  const replacement = later.find((r) => r.kind !== "withdrawal" && r.commentsCloseOn);
  return {
    operative: false,
    closeOn: null,
    supersededBy: replacement
      ? { id: replacement.id, documentNumber: replacement.documentNumber, closeOn: replacement.commentsCloseOn! }
      : null,
    withdrawn: false,
  };
}

export type RuleFilingData = {
  filing: RuleFilingDetail;
  comment: RuleCommentResolution;
  rulemaking: {
    id: string;
    key: string;
    stage: string;
    stageOn: string | null;
    nextKind: string | null;
    nextOn: string | null;
    firstFiledOn: string | null;
    filingCount: number;
  } | null;
  stageFilings: RuleChainRow[];
  sections: RuleFilingSection[];
  statutes: RuleFilingStatute[];
  bills: RuleFilingBill[];
  hearings: {
    ordinal: number;
    heldOn: string;
    time24: string | null;
    place: string | null;
    link: string | null;
  }[];
  today: string;
  reads: RuleReads;
};

/**
 * commentOperativeSql for one whole rulemaking ($1): the operative period is the last filing's that sets
 * a deadline or withdraws. One ordering of the rows gives it; asking per row compares every filing with
 * every other, and a rulemaking can hold thousands (K-1087).
 */
const CHAIN_OPERATIVE = `(
                    f.comments_close_on is not null and f.kind <> 'withdrawal'
                    and f.id = first_value(f.id) over (
                      order by (f.kind = 'withdrawal' or f.comments_close_on is not null) desc,
                               coalesce(f.filed_on, f.published_on, date '0001-01-01') desc,
                               f.document_number desc, f.id desc)
                    and (select rm.stage from core.rulemakings rm where rm.id = $1) is distinct from 'withdrawn'
                  )`;

export async function loadRuleFiling(client: ClientBase, id: string, now: Date = new Date()): Promise<RuleFilingData | null> {
  if (!isUuid(id)) return null;
  const { rows } = await client.query<RuleFilingDetail>(
    `select ${FILING_COLS}, f.changed_at as "changedAt",
            j.abbr as "jurisdictionAbbr", j.name as "jurisdictionName", j.timezone,
            a.parent_id as "agencyParentId", pa.name as "agencyParentName"
       from core.rule_filings f
       join core.jurisdictions j on j.id = f.jurisdiction_id
       left join core.agencies a on a.id = f.agency_id
       left join core.agencies pa on pa.id = a.parent_id
       left join core.rulemakings rm on rm.id = f.rulemaking_id
      where f.id = $1`,
    [id],
  );
  const filing = rows[0] ?? null;
  if (!filing) return null;
  const today = localDay(filing.timezone, now);
  const [reads, rulemakingRes, chainRes, sectionsRes, statutesRes, billsRes, hearingsRes] = await Promise.all([
    readTimes(client, filing.jurisdictionId, filing.jurisdictionAbbr, null),
    filing.rulemakingId
      ? client.query<NonNullable<RuleFilingData["rulemaking"]>>(
          `select id, key, stage, stage_on::text as "stageOn", next_kind as "nextKind",
                  next_on::text as "nextOn", first_filed_on::text as "firstFiledOn",
                  filing_count as "filingCount"
             from core.rulemakings where id = $1`,
          [filing.rulemakingId],
        )
      : Promise.resolve({ rows: [] as NonNullable<RuleFilingData["rulemaking"]>[] }),
    filing.rulemakingId
      ? client.query<RuleChainRow>(
          `select f.id, f.document_number as "documentNumber", f.kind, f.title,
                  f.filed_on::text as "filedOn", f.published_on::text as "publishedOn",
                  f.comments_close_on::text as "commentsCloseOn",
                  ${CHAIN_OPERATIVE} as "commentsOperative",
                  f.action,
                  f.effective_on::text as "effectiveOn",
                  f.intended_adoption_on::text as "intendedAdoptionOn",
                  f.source_url as "sourceUrl", f.prior_numbers as "priorNumbers"
             from core.rule_filings f
            where f.rulemaking_id = $1
            order by f.filed_on asc nulls last, f.document_number asc`,
          [filing.rulemakingId],
        )
      : Promise.resolve({ rows: [] as RuleChainRow[] }),
    client.query<RuleFilingSection>(
      `select s.code, rc.short, s.cite, s.action, s.caption, n.level, n.heading, n.status,
              (n.id is not null) as "nodeExists"
         from core.rule_filing_sections s
         left join core.rule_codes rc on rc.code = s.code
         left join core.rule_nodes n on n.code = s.code and n.cite = s.cite
        where s.filing_id = $1
        order by s.action, s.cite`,
      [id],
    ),
    client.query<RuleFilingStatute>(
      `select rs.cite, rs.kind, (sn.id is not null) as "statuteExists",
              sj.abbr as "statuteAbbr", sn.level, sn.heading
         from core.rule_filing_statutes rs
         join core.jurisdictions sj on sj.id = rs.jurisdiction_id
         left join core.statute_nodes sn
                on sn.jurisdiction_id = rs.jurisdiction_id and sn.cite = rs.cite
               and sn.removed_at is null
        where rs.filing_id = $1
        order by case rs.kind when 'authority' then 0 else 1 end, rs.cite`,
      [id],
    ),
    client.query<RuleFilingBill>(
      `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
              '/bills/' || bj.abbr || '/' || bs.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path,
              rb.cited, rb.how, bs.identifier as session, bs.name as "sessionName"
         from core.rule_filing_bills rb
         join core.bills b on b.id = rb.bill_id
         join core.jurisdictions bj on bj.id = b.jurisdiction_id
         join core.sessions bs on bs.id = b.session_id
        where rb.filing_id = $1
        order by b.identifier`,
      [id],
    ),
    client.query<RuleFilingData["hearings"][number]>(
      `select ordinal, held_on::text as "heldOn", to_char(starts_at, 'HH24:MI') as "time24",
              place, link
         from core.rule_hearings
        where filing_id = $1
        order by held_on, ordinal`,
      [id],
    ),
  ]);
  const rulemaking = rulemakingRes.rows[0] ?? null;
  const stageFilings = chainRes.rows;
  const comment = resolveCommentPeriods(
    stageFilings,
    filing.id,
    filing.kind,
    filing.commentsCloseOn,
    rulemaking?.stage ?? null,
  );
  return {
    filing,
    comment,
    rulemaking,
    stageFilings,
    sections: sectionsRes.rows,
    statutes: statutesRes.rows,
    bills: billsRes.rows,
    hearings: hearingsRes.rows,
    today,
    reads,
  };
}

export type RuleAgencyData = {
  agency: {
    id: string;
    name: string;
    jurisdictionId: string;
    jurisdictionAbbr: string;
    jurisdictionName: string;
    timezone: string;
    parentId: string | null;
    parentName: string | null;
    codeTitles: string[];
    sourceUrl: string | null;
    changedAt: Date;
  };
  code: RuleCode | null;
  titles: { cite: string; title: string; exists: boolean }[];
  today: string;
  reads: RuleReads;
  openComments: RuleFilingRow[];
  openCommentsTotal: number;
  hearings: RuleHearingRow[];
  hearingsTotal: number;
  filings: RuleFilingRow[];
  filingsTotal: number;
};

export async function loadRuleAgency(
  client: ClientBase,
  id: string,
  now: Date = new Date(),
  opts: { all?: boolean } = {},
): Promise<RuleAgencyData | null> {
  if (!isUuid(id)) return null;
  const { rows } = await client.query<{
    id: string;
    name: string;
    jurisdictionId: string;
    jurisdictionAbbr: string;
    jurisdictionName: string;
    timezone: string;
    parentId: string | null;
    parentName: string | null;
    codeTitles: string[];
    sourceUrl: string | null;
    changedAt: Date;
  }>(
    `select a.id, a.name, a.jurisdiction_id as "jurisdictionId", j.abbr as "jurisdictionAbbr",
            j.name as "jurisdictionName", j.timezone, a.parent_id as "parentId",
            pa.name as "parentName", a.code_titles as "codeTitles",
            a.source_url as "sourceUrl", a.changed_at as "changedAt"
       from core.agencies a
       join core.jurisdictions j on j.id = a.jurisdiction_id
       left join core.agencies pa on pa.id = a.parent_id
      where a.id = $1`,
    [id],
  );
  const agency = rows[0] ?? null;
  if (!agency) return null;
  const today = localDay(agency.timezone, now);
  const [codeRes, reads] = await Promise.all([
    client.query<RuleCode>(
      `select ${CODE_COLS}
         from core.rule_codes rc
         join core.jurisdictions j on j.id = rc.jurisdiction_id
        where rc.jurisdiction_id = $1
        order by rc.code limit 1`,
      [agency.jurisdictionId],
    ),
    readTimes(client, agency.jurisdictionId, agency.jurisdictionAbbr, null),
  ]);
  const code = codeRes.rows[0] ?? null;
  const filters: RulesFilters = { ...EMPTY_FILTERS(agency.jurisdictionAbbr), agency: id };
  const all = opts.all === true;
  const [openComments, openCommentsTotal, hearings, hearingsTotal, filings, filingsTotal, titleRes] =
    await Promise.all([
      queryOpenComments(client, agency.jurisdictionId, today, filters, all ? null : RULE_LIST_LIMIT),
      countOpenComments(client, agency.jurisdictionId, today, filters),
      queryUpcomingHearings(client, agency.jurisdictionId, today, filters, all ? null : RULE_LIST_LIMIT),
      countUpcomingHearings(client, agency.jurisdictionId, today, filters),
      queryFilings(client, agency.jurisdictionId, filters, { limit: RULE_LIST_LIMIT, offset: 0 }),
      countFilings(client, agency.jurisdictionId, filters),
      code && agency.codeTitles.length > 0
        ? client.query<{ cite: string; heading: string | null }>(
            `select cite, heading from core.rule_nodes
              where code = $1 and level = 'title' and removed_at is null
                and cite = any($2::text[])`,
            [code.code, agency.codeTitles.map((t) => `${code.short} ${t}`)],
          )
        : Promise.resolve({ rows: [] as { cite: string; heading: string | null }[] }),
    ]);
  const existing = new Map(titleRes.rows.map((r) => [r.cite, r.heading]));
  const titles = agency.codeTitles.map((num) => {
    const cite = `${code?.short ?? "WAC"} ${num}`;
    return { cite, title: existing.get(cite) ?? `Title ${num}`, exists: existing.has(cite) };
  });
  return {
    agency,
    code,
    titles,
    today,
    reads,
    openComments,
    openCommentsTotal,
    hearings,
    hearingsTotal,
    filings,
    filingsTotal,
  };
}

export type StatuteRulesSection = {
  code: string;
  short: string | null;
  codeName: string | null;
  cite: string;
  kind: "authority" | "cites";
  level: string | null;
  heading: string | null;
  status: string | null;
};

export type StatuteRuleFiling = {
  id: string;
  documentNumber: string;
  kind: FilingKind;
  title: string | null;
  action: string | null;
  filedOn: string | null;
  publishedOn: string | null;
  commentsCloseOn: string | null;
  agencyId: string | null;
  agencyName: string | null;
  jurisdictionAbbr: string;
  kinds: string[];
};

export type StatuteRulesData = {
  sections: StatuteRulesSection[];
  sectionsTotal: number;
  filings: StatuteRuleFiling[];
  filingsTotal: number;
  reads: RuleReads;
};

/** The rule sections and filings that name a stored statute (or, for a structural node, any under it). */
export async function loadStatuteRules(
  client: ClientBase,
  statuteJurisdictionId: string,
  abbr: string,
  cite: string,
  structural: boolean,
  /** The read times, when the caller already has them (K-1052). */
  known: RuleReads | null = null,
): Promise<StatuteRulesData> {
  // "Starts with X." as the byte range [X., X/), read from the text_pattern_ops indexes. `like`
  // could not use them and read every law any rule names (K-991, decision 0880).
  const under = (column: string) =>
    structural ? `(${column} = $2 or (${column} ~>=~ ($2 || '.') and ${column} ~<~ ($2 || '/')))` : `${column} = $2`;
  const match = under("rr.statute_cite");
  const filingMatch = under("rs.cite");
  const params = [statuteJurisdictionId, cite];
  const [sectionsRes, sectionsTotalRes, filingsRes, filingsTotalRes, reads] = await Promise.all([
    client.query<StatuteRulesSection>(
      `select rr.code, rc.short, rc.name as "codeName", rr.cite, rr.kind, n.level, n.heading, n.status
         from core.rule_statute_refs rr
         join core.rule_codes rc on rc.code = rr.code
         left join core.rule_nodes n on n.code = rr.code and n.cite = rr.cite and n.removed_at is null
        where rr.statute_jurisdiction_id = $1 and ${match}
        order by rr.statute_cite, rr.code, rr.cite,
                 case rr.kind when 'authority' then 0 else 1 end
        limit 100`,
      params,
    ),
    client.query<{ total: number }>(
      `select count(*)::int as total from (
         select distinct rr.code, rr.cite, rr.kind
           from core.rule_statute_refs rr
          where rr.statute_jurisdiction_id = $1 and ${match}
       ) x`,
      params,
    ),
    client.query<StatuteRuleFiling & { kindName: string }>(
      `select f.id, f.document_number as "documentNumber", f.kind, f.title, f.action,
              f.filed_on::text as "filedOn", f.published_on::text as "publishedOn",
              f.comments_close_on::text as "commentsCloseOn",
              f.agency_id as "agencyId", a.name as "agencyName",
              j.abbr as "jurisdictionAbbr", rs.kind as "kindName"
         from core.rule_filing_statutes rs
         join core.rule_filings f on f.id = rs.filing_id
         join core.jurisdictions j on j.id = f.jurisdiction_id
         left join core.agencies a on a.id = f.agency_id
        where rs.jurisdiction_id = $1 and ${filingMatch}
        order by f.filed_on desc nulls last, f.document_number desc
        limit 100`,
      params,
    ),
    client.query<{ total: number }>(
      `select count(distinct rs.filing_id)::int as total
         from core.rule_filing_statutes rs
        where rs.jurisdiction_id = $1 and ${filingMatch}`,
      params,
    ),
    known ?? readTimes(client, statuteJurisdictionId, abbr, null),
  ]);
  const seenSections = new Set<string>();
  const sections: StatuteRulesSection[] = [];
  for (const row of sectionsRes.rows) {
    const key = `${row.code}|${row.cite}|${row.kind}`;
    if (seenSections.has(key)) continue;
    seenSections.add(key);
    sections.push(row);
  }
  const byFiling = new Map<string, StatuteRuleFiling>();
  for (const row of filingsRes.rows) {
    const have = byFiling.get(row.id);
    if (have) {
      if (!have.kinds.includes(row.kindName)) have.kinds.push(row.kindName);
    } else {
      const { kindName, ...filing } = row;
      byFiling.set(row.id, { ...filing, kinds: [kindName] });
    }
  }
  return {
    sections,
    sectionsTotal: sectionsTotalRes.rows[0]?.total ?? sections.length,
    filings: [...byFiling.values()],
    filingsTotal: filingsTotalRes.rows[0]?.total ?? byFiling.size,
    reads,
  };
}

export type BillRuleRow = RuleFilingRow & {
  jurisdictionAbbr: string;
  jurisdictionName: string;
  timezone: string;
  cited: string;
  how: string;
};

export type BillRulesData = {
  rows: BillRuleRow[];
  total: number;
  reads: RuleReads;
  timeZone: string;
};

/** The filings that name one bill (for the bill page's deferred Rules section). */
export async function loadRulesForBill(client: ClientBase, billId: string): Promise<BillRulesData> {
  if (!isUuid(billId)) {
    return {
      rows: [],
      total: 0,
      reads: await readTimes(client, null),
      timeZone: "America/Los_Angeles",
    };
  }
  const [{ rows }, totalRes] = await Promise.all([
    client.query<BillRuleRow>(
      `select ${FILING_COLS}, j.abbr as "jurisdictionAbbr", j.name as "jurisdictionName", j.timezone,
              rb.cited, rb.how
         from core.rule_filing_bills rb
         join core.rule_filings f on f.id = rb.filing_id
         join core.jurisdictions j on j.id = f.jurisdiction_id
         left join core.agencies a on a.id = f.agency_id
         left join core.rulemakings rm on rm.id = f.rulemaking_id
        where rb.bill_id = $1
        order by f.filed_on desc nulls last, f.document_number desc
        limit 50`,
      [billId],
    ),
    client.query<{ total: number }>(
      `select count(*)::int as total from core.rule_filing_bills rb where rb.bill_id = $1`,
      [billId],
    ),
  ]);
  const total = totalRes.rows[0]?.total ?? rows.length;
  const first = rows[0] ?? null;
  const reads = await readTimes(client, first?.jurisdictionId ?? null, first?.jurisdictionAbbr ?? null, null);
  return {
    rows,
    total,
    reads,
    timeZone: first?.timezone ?? "America/Los_Angeles",
  };
}

/** Exported for pages that render the state root path with the rule cite builder. */
export function statuteLawPath(abbr: string, cite: string): string {
  return statutePath(abbr, cite);
}

/** The comment state of a filing on the jurisdiction's today. */
export function filingCommentState(filing: { commentsCloseOn: string | null }, today: string) {
  return commentState(filing.commentsCloseOn, today);
}

export function filingKindInfo(kind: string, abbr: string) {
  return kindInfo(isFilingKind(kind) ? kind : "other", abbr);
}
