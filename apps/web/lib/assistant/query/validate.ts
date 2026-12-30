// Strict validation of the `query` tool's JSON (K-742, decision 0713). Unknown keys, views, fields,
// joins, operations, and values are refused before any database work. Validation failures do not
// count against the daily budget; every check here runs first.

import { joinEdge, VIEWS, type ColumnDef, type ColumnType } from "./registry";
import {
  QueryError,
  type Aggregate,
  type AggregateFn,
  type Filter,
  type FilterOp,
  type OrderBy,
  type OutputColumn,
  type QuerySpec,
  type ResolvedJoin,
  type ResolvedQuery,
} from "./types";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const FIELD = /^([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)$/;
const ALIAS = /^[a-z][a-z0-9_]{0,39}$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

const TOP_KEYS = new Set(["from", "join", "where", "group_by", "aggregates", "order_by", "limit"]);
const FILTER_KEYS = new Set(["field", "op", "value"]);
const AGGREGATE_KEYS = new Set(["fn", "field", "as"]);
const ORDER_KEYS = new Set(["field", "dir"]);

const OPS: readonly FilterOp[] = ["eq", "ne", "in", "gte", "lte", "between", "contains", "is_null", "not_null"];
const AGGREGATE_FNS: readonly AggregateFn[] = ["count", "count_distinct", "sum", "min", "max"];

const ORDERABLE = new Set<ColumnType>(["integer", "numeric", "date", "timestamptz", "text"]);
const CONTAINABLE = new Set<ColumnType>(["text", "text_array", "jsonb"]);

export const MAX_JOINS = 3;
export const MAX_WHERE = 50;
export const MAX_GROUP_BY = 4;
export const MAX_AGGREGATES = 10;
export const MAX_ORDER_BY = 10;
export const MAX_LIMIT = 10_000;
export const DEFAULT_LIMIT = 100;

function invalid(message: string): QueryError {
  return new QueryError(message, "validation");
}

function plainObject(value: unknown, what: string): Record<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    // COPY: Neon
    throw invalid(`${what} must be an object.`);
  }
  return value as Record<string, unknown>;
}

function arrayOf(value: unknown, what: string, max: number): unknown[] {
  // COPY: Neon
  if (!Array.isArray(value)) throw invalid(`${what} must be a list.`);
  // COPY: Neon
  if (value.length > max) throw invalid(`${what} holds at most ${max} entries.`);
  return value;
}

function checkKeys(value: Record<string, unknown>, allowed: Set<string>, what: string): void {
  for (const key of Object.keys(value)) {
    // COPY: Neon
    if (!allowed.has(key)) throw invalid(`${what} has an unknown key "${key}".`);
  }
}

function fieldOf(value: unknown, views: readonly string[], what: string): { view: string; column: string; def: ColumnDef } {
  // COPY: Neon
  if (typeof value !== "string") throw invalid(`${what} must be a field such as bills.stage.`);
  const match = FIELD.exec(value);
  // COPY: Neon
  if (!match) throw invalid(`${what} must be a field such as bills.stage.`);
  const view = match[1]!;
  const column = match[2]!;
  if (!views.includes(view)) {
    // COPY: Neon
    throw invalid(`${what} names ${view}, which is not in this query. Add it to join or use a view the query reads.`);
  }
  const columns = Object.hasOwn(VIEWS, view) ? VIEWS[view]!.columns : null;
  const def = columns && Object.hasOwn(columns, column) ? columns[column] : undefined;
  // COPY: Neon
  if (!def) throw invalid(`${what} names ${value}, which is not an available field.`);
  return { view, column, def };
}

const isDate = (value: unknown): value is string => {
  if (typeof value !== "string" || !DATE.test(value)) return false;
  const day = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === value;
};

const isTimestamp = (value: unknown): value is string =>
  typeof value === "string" && value.trim() !== "" && !Number.isNaN(Date.parse(value));

const isStringArray = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");

function checkScalar(type: ColumnType, value: unknown, what: string): void {
  switch (type) {
    case "text":
      // COPY: Neon
      if (typeof value !== "string") throw invalid(`${what} must be text.`);
      return;
    case "uuid":
      // COPY: Neon
      if (typeof value !== "string" || !UUID.test(value)) throw invalid(`${what} must be an id.`);
      return;
    case "integer":
      // COPY: Neon
      if (typeof value !== "number" || !Number.isInteger(value)) throw invalid(`${what} must be a whole number.`);
      // COPY: Neon
      if (value < -2_147_483_648 || value > 2_147_483_647) {
        throw invalid(`${what} must be between -2147483648 and 2147483647.`);
      }
      return;
    case "numeric":
      // COPY: Neon
      if (typeof value !== "number" || !Number.isFinite(value)) throw invalid(`${what} must be a number.`);
      return;
    case "boolean":
      // COPY: Neon
      if (typeof value !== "boolean") throw invalid(`${what} must be true or false.`);
      return;
    case "date":
      // COPY: Neon
      if (!isDate(value)) throw invalid(`${what} must be a date, such as 2027-02-01.`);
      return;
    case "timestamptz":
      // COPY: Neon
      if (!isTimestamp(value)) throw invalid(`${what} must be a date and time.`);
      return;
    case "text_array":
      // COPY: Neon
      if (!isStringArray(value)) throw invalid(`${what} must be a list of text values.`);
      return;
    case "jsonb":
      return;
  }
}

function checkFilterValue(filter: { op: FilterOp; value?: unknown }, type: ColumnType, field: string): void {
  if (filter.op === "is_null" || filter.op === "not_null") {
    if (filter.value !== undefined && filter.value !== null) {
      // COPY: Neon
      throw invalid(`${field} with ${filter.op} takes no value.`);
    }
    return;
  }
  // COPY: Neon
  if (filter.value === undefined) throw invalid(`${field} with ${filter.op} needs a value.`);
  // COPY: Neon
  if (filter.value === null) throw invalid(`${field} with ${filter.op} cannot compare to null; use is_null.`);

  switch (filter.op) {
    case "eq":
    case "ne":
      checkScalar(type, filter.value, `${field} with ${filter.op}`);
      return;
    case "gte":
    case "lte":
      // COPY: Neon
      if (!ORDERABLE.has(type)) throw invalid(`${field} is ${type}, so it cannot be compared with ${filter.op}.`);
      checkScalar(type, filter.value, `${field} with ${filter.op}`);
      return;
    case "between":
      // COPY: Neon
      if (!ORDERABLE.has(type)) throw invalid(`${field} is ${type}, so it cannot use between.`);
      if (!Array.isArray(filter.value) || filter.value.length !== 2) {
        // COPY: Neon
        throw invalid(`${field} with between takes two values.`);
      }
      checkScalar(type, filter.value[0], `${field} with between`);
      checkScalar(type, filter.value[1], `${field} with between`);
      return;
    case "in": {
      if (!Array.isArray(filter.value) || filter.value.length === 0) {
        // COPY: Neon
        throw invalid(`${field} with in takes a nonempty list.`);
      }
      // COPY: Neon
      if (filter.value.length > 100) throw invalid(`${field} with in takes at most 100 values.`);
      for (const item of filter.value) checkScalar(type, item, `${field} with in`);
      return;
    }
    case "contains":
      // COPY: Neon
      if (!CONTAINABLE.has(type)) throw invalid(`${field} is ${type}, so it cannot use contains.`);
      if (type === "text") {
        if (typeof filter.value !== "string" || filter.value === "") {
          // COPY: Neon
          throw invalid(`${field} with contains takes words.`);
        }
      } else if (type === "text_array") {
        if (typeof filter.value !== "string" || filter.value === "") {
          // COPY: Neon
          throw invalid(`${field} with contains takes one text value.`);
        }
      }
      // A jsonb value is any JSON value.
      return;
  }
}

/**
 * A validated timestamp is bound as the ISO text Postgres reads, never as whatever string the model
 * sent: `Date.parse` accepts forms the database rejects.
 */
function normalizedValue(value: unknown, type: ColumnType): unknown {
  if (type !== "timestamptz") return value;
  if (typeof value === "string") return new Date(value).toISOString();
  if (Array.isArray(value)) return value.map((item) => (typeof item === "string" ? new Date(item).toISOString() : item));
  return value;
}

function aggregateType(fn: AggregateFn, def: ColumnDef): ColumnType {
  if (fn === "count" || fn === "count_distinct") return "integer";
  if (fn === "sum") return "numeric";
  return def.type;
}

function outputsFor(
  spec: QuerySpec,
  views: readonly string[],
  groupDefs: readonly { field: string; def: ColumnDef }[],
  aggregates: readonly { agg: Aggregate; def: ColumnDef }[],
): OutputColumn[] {
  if (spec.group_by.length > 0 || spec.aggregates.length > 0) {
    return [
      ...groupDefs.map(({ field, def }) => ({ name: field, type: def.type })),
      ...aggregates.map(({ agg, def }) => ({ name: agg.as, type: aggregateType(agg.fn, def) })),
    ];
  }
  return views.flatMap((view) =>
    Object.entries(VIEWS[view]!.columns).map(([column, def]) => ({ name: `${view}.${column}`, type: def.type })),
  );
}

/**
 * Validate the model's JSON and resolve its joins to the registry's fixed paths. Throws a
 * validation QueryError on the first problem.
 */
export function validateQuery(input: unknown): ResolvedQuery {
  const raw = plainObject(input, "The query");
  checkKeys(raw, TOP_KEYS, "The query");

  if (typeof raw.from !== "string" || !Object.hasOwn(VIEWS, raw.from)) {
    // COPY: Neon
    throw invalid("from must name a view: bills, sponsors, referrals, hearings, actions, roll_calls, positions, committees, committee_members, cutoffs, or lobbying.");
  }
  const from = raw.from;

  const rawJoin = raw.join === undefined ? [] : arrayOf(raw.join, "join", MAX_JOINS);
  const join: string[] = [];
  const joins: ResolvedJoin[] = [];
  const views = [from];
  for (const value of rawJoin) {
    // COPY: Neon
    // COPY: Neon
    if (typeof value !== "string" || !Object.hasOwn(VIEWS, value)) {
      throw invalid("join must name views from the registry.");
    }
    // COPY: Neon
    if (join.includes(value) || value === from) throw invalid(`join names ${value} twice.`);
    let edge: ResolvedJoin | null = null;
    for (const accepted of views) {
      const found = joinEdge(accepted, value);
      if (found) {
        edge = { view: value, on: found.on };
        break;
      }
    }
    if (!edge) {
      // COPY: Neon
      throw invalid(`The ${value} view cannot be joined from ${views.join(", ")}. Check the registry's fixed join paths.`);
    }
    join.push(value);
    joins.push(edge);
    views.push(value);
  }

  const rawWhere = raw.where === undefined ? [] : arrayOf(raw.where, "where", MAX_WHERE);
  const where: Filter[] = [];
  for (const item of rawWhere) {
    const filter = plainObject(item, "Each where entry");
    checkKeys(filter, FILTER_KEYS, "A where entry");
    const field = typeof filter.field === "string" ? filter.field : "";
    const op = filter.op;
    if (typeof op !== "string" || !OPS.includes(op as FilterOp)) {
      // COPY: Neon
      throw invalid("An op must be eq, ne, in, gte, lte, between, contains, is_null, or not_null.");
    }
    const { def } = fieldOf(filter.field, views, "A where field");
    const typed = { op: op as FilterOp, value: filter.value };
    checkFilterValue(typed, def.type, field);
    const normalized = normalizedValue(typed.value, def.type);
    where.push({ field, op: typed.op, ...(normalized !== undefined ? { value: normalized } : {}) });
  }

  const rawGroup = raw.group_by === undefined ? [] : arrayOf(raw.group_by, "group_by", MAX_GROUP_BY);
  const group_by: string[] = [];
  const groupDefs: { field: string; def: ColumnDef }[] = [];
  for (const value of rawGroup) {
    const { def } = fieldOf(value, views, "A group_by field");
    // COPY: Neon
    if (group_by.includes(value as string)) throw invalid(`group_by names ${String(value)} twice.`);
    group_by.push(value as string);
    groupDefs.push({ field: value as string, def });
  }

  const rawAggregates = raw.aggregates === undefined ? [] : arrayOf(raw.aggregates, "aggregates", MAX_AGGREGATES);
  const aggregates: Aggregate[] = [];
  const aggregateDefs: { agg: Aggregate; def: ColumnDef }[] = [];
  const aliases = new Set<string>();
  for (const item of rawAggregates) {
    const agg = plainObject(item, "Each aggregate");
    checkKeys(agg, AGGREGATE_KEYS, "An aggregate");
    if (typeof agg.fn !== "string" || !AGGREGATE_FNS.includes(agg.fn as AggregateFn)) {
      // COPY: Neon
      throw invalid("An aggregate fn must be count, count_distinct, sum, min, or max.");
    }
    const { def } = fieldOf(agg.field, views, "An aggregate field");
    if (typeof agg.as !== "string" || !ALIAS.test(agg.as)) {
      // COPY: Neon
      throw invalid("An aggregate as must be a lower-case name, such as blocked_bills.");
    }
    // COPY: Neon
    if (aliases.has(agg.as)) throw invalid(`An aggregate as name is used twice: ${agg.as}.`);
    const fn = agg.fn as AggregateFn;
    if (fn === "sum" && def.type !== "integer" && def.type !== "numeric") {
      // COPY: Neon
      throw invalid(`sum needs a number field; ${String(agg.field)} is ${def.type}.`);
    }
    if ((fn === "min" || fn === "max") && !ORDERABLE.has(def.type)) {
      // COPY: Neon
      throw invalid(`${fn} needs a number, date, time, or text field; ${String(agg.field)} is ${def.type}.`);
    }
    aliases.add(agg.as);
    const typed: Aggregate = { fn, field: agg.field as string, as: agg.as };
    aggregates.push(typed);
    aggregateDefs.push({ agg: typed, def });
  }

  const rawOrder = raw.order_by === undefined ? [] : arrayOf(raw.order_by, "order_by", MAX_ORDER_BY);
  const order_by: OrderBy[] = [];
  const ordered = new Set<string>();
  for (const item of rawOrder) {
    const order = plainObject(item, "Each order_by entry");
    checkKeys(order, ORDER_KEYS, "An order_by entry");
    // COPY: Neon
    if (typeof order.field !== "string") throw invalid("An order_by field must be a field or an aggregate name.");
    const dir = order.dir === undefined ? "asc" : order.dir;
    // COPY: Neon
    if (dir !== "asc" && dir !== "desc") throw invalid("An order_by dir must be asc or desc.");
    const isAlias = aliases.has(order.field);
    if (!isAlias) {
      fieldOf(order.field, views, "An order_by field");
      if (group_by.length > 0 || aggregates.length > 0) {
        if (!group_by.includes(order.field)) {
          // COPY: Neon
          throw invalid(`${order.field} is not grouped or aggregated, so it cannot be an order_by field.`);
        }
      }
    }
    // COPY: Neon
    if (ordered.has(order.field)) throw invalid(`order_by names ${order.field} twice.`);
    ordered.add(order.field);
    order_by.push({ field: order.field, dir });
  }

  const limit = raw.limit === undefined ? DEFAULT_LIMIT : raw.limit;
  if (typeof limit !== "number" || !Number.isInteger(limit) || limit < 1 || limit > MAX_LIMIT) {
    // COPY: Neon
    throw invalid(`limit must be a whole number from 1 to ${MAX_LIMIT}.`);
  }

  const spec: QuerySpec = { from, join, where, group_by, aggregates, order_by, limit };
  return { spec, views, joins, outputs: outputsFor(spec, views, groupDefs, aggregateDefs) };
}
