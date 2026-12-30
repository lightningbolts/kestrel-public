// The `query` tool's guards and execution (K-742, decision 0713). In order: validation, the daily
// budget, a generic-plan EXPLAIN against QUERY_COST_CEILING, then one run with a 2 s statement
// timeout. The read is the same read-only path the MCP tools use: the shared public cache on a free
// plan, otherwise a read-only transaction as the user. It never writes.

import type { ClientBase } from "pg";
import { asUser } from "@/lib/db";
import type { KV } from "@/lib/mcp/kv";
import { isPaid } from "@/lib/mcp/tiers";
import type { ToolContext } from "@/lib/mcp/tools";
import { kvQueryUsage, queryBudgetError, QUERY_DAILY_CAP } from "./budget";
import { compileQuery, type CompiledQuery } from "./compile";
import { QUERY_DEFINITIONS } from "./definitions";
import { validateQuery } from "./validate";
import { QueryError, type OutputColumn, type ResolvedQuery } from "./types";
import type { ColumnType } from "./registry";
import { nameCase } from "@/lib/nameCase";

/**
 * The estimated total cost above which a query is refused. The supervisor tuned it from production
 * measurements on 2026-12-10 (decision 0713): realistic one-state and one-person questions cost
 * 5,000 to 110,000, while a whole-state positions join that seq scans 13.4M vote_casts costs
 * 570,000 and must be refused. A query that passes still has a 2 s statement timeout, because a
 * generic plan prices every state at the average size and the largest states cost more.
 */
export const QUERY_COST_CEILING = 150_000;
/** The read's ceiling once the plan passes. */
export const QUERY_STATEMENT_TIMEOUT = "2s";

/** The context the chat loop passes: the MCP ToolContext plus the KV namespace for the budget. */
export type QueryContext = ToolContext & { kv: KV };

export type QueryResult = {
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  capped: boolean;
  as_of: string | null;
  /** A plain-language definition the answer must state first, when the query uses a derived measure. */
  definition?: string;
  /** Coverage gaps that explain an empty or partial result, such as a state with no stored cutoffs. */
  notes?: string[];
};

export type QueryOptions = {
  /** A definition from QUERY_DEFINITIONS, such as blockedInCommittee's. */
  definition?: string;
  /** A clock for tests. */
  now?: () => number;
};

type RawResult = {
  columns: string[];
  rows: Record<string, unknown>[];
  capped: boolean;
  notes: string[];
};

function planCost(explained: unknown): number {
  const rows = explained as Record<string, unknown>[] | undefined;
  const plan = rows?.[0]?.["QUERY PLAN"];
  if (!Array.isArray(plan)) return Number.NaN;
  const first = plan[0] as { Plan?: { "Total Cost"?: unknown } } | undefined;
  const cost = first?.Plan?.["Total Cost"];
  return typeof cost === "number" ? cost : Number.NaN;
}

/** Which small coverage tables this query depends on. */
function coverageNeeds(resolved: ResolvedQuery): { cutoffs: boolean; chairs: boolean } {
  const { spec, views } = resolved;
  const fields = [
    ...spec.where.map((filter) => filter.field),
    ...spec.group_by,
    ...spec.aggregates.map((aggregate) => aggregate.field),
    ...spec.order_by.map((order) => order.field),
  ];
  const cutoffs =
    views.includes("cutoffs") ||
    (views.includes("referrals") &&
      fields.some(
        (field) => field === "referrals.heard_before_cutoff" || field === "referrals.committee_cutoff_on",
      ));
  const chairs = fields.includes("committee_members.role");
  return { cutoffs, chairs };
}

/** The lower-case state codes a query names in a filter, or the ones its rows returned. */
function queriedStates(resolved: ResolvedQuery, rows: Record<string, unknown>[]): string[] {
  const seen = new Set<string>();
  const add = (value: unknown) => {
    if (typeof value === "string" && value.trim() !== "") seen.add(value.trim().toLowerCase());
  };
  for (const filter of resolved.spec.where) {
    if (!filter.field.endsWith(".state")) continue;
    if (Array.isArray(filter.value)) for (const value of filter.value) add(value);
    else add(filter.value);
  }
  if (seen.size === 0) {
    const stateColumns = resolved.outputs.filter((output) => output.name.endsWith(".state"));
    for (const row of rows) for (const output of stateColumns) add(row[output.name]);
  }
  return [...seen];
}

/**
 * One small read of `core.session_cutoffs` and `core.committee_members`, scoped to the states the
 * query asked about, so an empty result can say why it is empty. Both tables are small.
 */
async function coverageNotes(
  client: ClientBase,
  resolved: ResolvedQuery,
  rows: Record<string, unknown>[],
): Promise<string[]> {
  const needs = coverageNeeds(resolved);
  if (!needs.cutoffs && !needs.chairs) return [];
  const states = queriedStates(resolved, rows);
  if (states.length === 0) return [];
  const result = await client.query<{
    abbr: string;
    name: string;
    has_cutoffs: boolean;
    has_chairs: boolean;
  }>(
    `select j.abbr, j.name,
            exists (select 1
                      from core.sessions s
                      join core.session_cutoffs c on c.session_id = s.id
                     where s.jurisdiction_id = j.id) as has_cutoffs,
            exists (select 1
                      from core.committees co
                      join core.committee_members cm on cm.committee_id = co.id
                     where co.jurisdiction_id = j.id
                       and cm.role in ('chair', 'vice_chair')) as has_chairs
       from core.jurisdictions j
      where j.abbr = any ($1::text[])
      order by j.abbr`,
    [states],
  );
  const notes: string[] = [];
  for (const row of result.rows) {
    if (needs.cutoffs && !row.has_cutoffs) {
      // COPY: Neon
      notes.push(
        `No committee cutoffs are stored for ${row.name} (${row.abbr}), so heard_before_cutoff and committee_cutoff_on are null there.`,
      );
    }
    if (needs.chairs && !row.has_chairs) {
      // COPY: Neon
      notes.push(
        `No chair or vice chair is recorded for a ${row.name} (${row.abbr}) committee, so a chairs question returns no rows there.`,
      );
    }
  }
  return notes;
}

async function executeOn(client: ClientBase, compiled: CompiledQuery, resolved: ResolvedQuery): Promise<RawResult> {
  await client.query("set local plan_cache_mode = force_generic_plan");
  // A generic plan needs no parameter values, so the cost check never writes a prepared statement
  // and never leaves session state on a pooled Hyperdrive connection (decision 0340).
  const explained = await client.query(`explain (generic_plan, format json) ${compiled.sql}`);
  const cost = planCost(explained.rows);
  if (!Number.isFinite(cost)) {
    // COPY: Neon
    throw new QueryError("The query's plan could not be read, so it was not run.", "database");
  }
  if (cost > QUERY_COST_CEILING) {
    // COPY: Neon
    throw new QueryError(
      `That query would read too much data (estimated cost ${Math.round(cost).toLocaleString("en-US")}; the limit is ${QUERY_COST_CEILING.toLocaleString("en-US")}). Narrow the filters, add a date range, or ask for fewer rows.`,
      "cost",
    );
  }
  await client.query(`set local statement_timeout = '${QUERY_STATEMENT_TIMEOUT}'`);
  // The one parameterized statement, with every value bound (never its text). The plan above is
  // the generic plan decision 0687 asks for; this run is one statement and never a write.
  const result = await client.query(compiled.sql, compiled.params);
  const allRows = result.rows as Record<string, unknown>[];
  const capped = allRows.length > resolved.spec.limit;
  const rows = capped ? allRows.slice(0, resolved.spec.limit) : allRows;
  const notes = await coverageNotes(client, resolved, rows);
  return {
    columns: result.fields.map((field) => field.name),
    rows,
    capped,
    notes,
  };
}

function normalizeValue(value: unknown, type: ColumnType | undefined): unknown {
  if (value === null || value === undefined) return null;
  switch (type) {
    case "timestamptz": {
      const time = value instanceof Date ? value : new Date(String(value));
      return Number.isNaN(time.getTime()) ? null : time.toISOString();
    }
    case "date":
      return value instanceof Date ? value.toISOString().slice(0, 10) : value;
    case "integer":
    case "numeric": {
      if (typeof value === "bigint") return Number(value);
      if (typeof value === "string") {
        const n = Number(value);
        return Number.isFinite(n) ? n : value;
      }
      return value;
    }
    default:
      return value;
  }
}

const LOBBY_NAMES = new Set(["lobbying.client", "lobbying.filer"]);

function normalizeRows(rows: Record<string, unknown>[], outputs: OutputColumn[], grouped: boolean): Record<string, unknown>[] {
  const types = new Map(outputs.map((output) => [output.name, output.type]));
  return rows.map((row) => {
    const out: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(row)) {
      // A lobbying report's client and filer read as they do on the site (K-1098).
      out[key] = !grouped && LOBBY_NAMES.has(key) && typeof value === "string" ? nameCase(value) : normalizeValue(value, types.get(key));
    }
    return out;
  });
}

/** The newest source time among the returned time columns, or null when none was read. */
function newestTime(rows: Record<string, unknown>[], outputs: OutputColumn[]): string | null {
  const timeColumns = outputs.filter((output) => output.type === "timestamptz").map((output) => output.name);
  if (timeColumns.length === 0) return null;
  let newest = Number.NEGATIVE_INFINITY;
  for (const row of rows) {
    for (const column of timeColumns) {
      const value = row[column];
      const time =
        typeof value === "string" ? Date.parse(value) : typeof value === "number" ? value : Number.NaN;
      if (Number.isFinite(time)) newest = Math.max(newest, time);
    }
  }
  return Number.isFinite(newest) ? new Date(newest).toISOString() : null;
}

const FIELD_DEFINITIONS: readonly { field: string; definition: string }[] = [
  { field: "referrals.heard_before_cutoff", definition: QUERY_DEFINITIONS.blocked_in_committee },
  { field: "positions.position", definition: QUERY_DEFINITIONS.positions },
  { field: "committee_members.role", definition: QUERY_DEFINITIONS.committee_chair },
];

/** Every definition the query's own fields require, with the caller's first and no repeats. */
function definitionsFor(resolved: ResolvedQuery, extra: string | undefined): string | undefined {
  const fields = new Set([
    ...resolved.spec.where.map((filter) => filter.field),
    ...resolved.spec.group_by,
    ...resolved.spec.aggregates.map((aggregate) => aggregate.field),
    ...resolved.spec.order_by.map((order) => order.field),
  ]);
  const definitions: string[] = [];
  const seen = new Set<string>();
  const add = (value: string | undefined) => {
    const text = value?.trim();
    if (text && !seen.has(text)) {
      seen.add(text);
      definitions.push(text);
    }
  };
  add(extra);
  for (const entry of FIELD_DEFINITIONS) if (fields.has(entry.field)) add(entry.definition);
  return definitions.length > 0 ? definitions.join(" ") : undefined;
}

/**
 * Validate, budget, plan-check, and run one query. Validation failures are free; a query that
 * passes validation counts against the day even when the cost guard refuses it.
 */
export async function runQuery(ctx: QueryContext, input: unknown, options: QueryOptions = {}): Promise<QueryResult> {
  const resolved = validateQuery(input);

  const usage = kvQueryUsage(ctx.kv, options.now ?? Date.now);
  const used = await usage.used(ctx.userId);
  if (used >= QUERY_DAILY_CAP[ctx.tier]) {
    throw new QueryError(queryBudgetError(ctx.tier, ctx.origin), "budget");
  }
  await usage.record(ctx.userId, used);

  const compiled = compileQuery(resolved);
  const key = ["assistant", "query", compiled.sql, JSON.stringify(compiled.params)];

  let raw: RawResult;
  try {
    if (!isPaid(ctx.tier) && ctx.shared) {
      let missed = false;
      raw = await ctx.shared(
        key,
        (client) => {
          missed = true;
          return executeOn(client, compiled, resolved);
        },
        {},
      );
      ctx.cached = !missed;
    } else {
      ctx.cached = null;
      raw = await asUser(ctx.userId, (_db, client) => executeOn(client, compiled, resolved), {
        ...ctx.tx,
        readOnly: true,
      });
    }
  } catch (error) {
    if (error instanceof QueryError) throw error;
    const code = (error as { code?: string } | null)?.code;
    if (code === "57014") {
      // COPY: Neon
      throw new QueryError("That query took too long. Narrow the filters or add a date range.", "timeout", error);
    }
    // COPY: Neon
    throw new QueryError("The query could not run. Narrow the filters or try again.", "database", error);
  }

  // Grouped rows were grouped on the stored spelling, so they keep it: two spellings stay two names.
  const grouped = resolved.spec.group_by.length > 0 || resolved.spec.aggregates.length > 0;
  const rows = normalizeRows(raw.rows, resolved.outputs, grouped);
  const definition = definitionsFor(resolved, options.definition);
  return {
    columns: raw.columns,
    rows,
    row_count: rows.length,
    capped: raw.capped,
    as_of: newestTime(rows, resolved.outputs),
    ...(definition ? { definition } : {}),
    ...(raw.notes.length > 0 ? { notes: raw.notes } : {}),
  };
}
