// Compile a validated query into ONE parameterized statement (K-742, decision 0713). Every value is
// a `$n` parameter. Every identifier comes from the registry: a field is `view.column` and a value
// is never concatenated into the text. The statement's LIMIT asks for one row more than the caller
// wants, so the executor can say whether the result was capped.

import { VIEWS, type ColumnType } from "./registry";
import type { Aggregate, Filter, OutputColumn, ResolvedQuery } from "./types";

const CAST: Record<ColumnType, string> = {
  text: "",
  uuid: "::uuid",
  integer: "::integer",
  numeric: "::numeric",
  boolean: "::boolean",
  date: "::date",
  timestamptz: "::timestamptz",
  text_array: "::text[]",
  jsonb: "::jsonb",
};

export type CompiledQuery = {
  /** One statement, with every value as a parameter. */
  sql: string;
  params: unknown[];
  /** The type each parameter is compared as, for the EXPLAIN call's quoted literals. */
  paramTypes: ColumnType[];
  outputs: OutputColumn[];
  /** `from` first, then each joined view. */
  views: string[];
};

function fieldType(field: string): ColumnType {
  const dot = field.indexOf(".");
  const view = field.slice(0, dot);
  const column = field.slice(dot + 1);
  const columns = Object.hasOwn(VIEWS, view) ? VIEWS[view]!.columns : null;
  const def = columns && Object.hasOwn(columns, column) ? columns[column] : undefined;
  if (!def) throw new Error(`compile: ${field} is not in the registry`);
  return def.type;
}

function subquery(view: string): string {
  if (!Object.hasOwn(VIEWS, view)) throw new Error(`compile: ${view} is not in the registry`);
  const def = VIEWS[view]!;
  const columns = Object.entries(def.columns).map(([name, column]) => {
    if (!column.expr) throw new Error(`compile: ${view}.${name} has no SQL expression`);
    return `${column.expr} as "${name}"`;
  });
  return `(select ${columns.join(", ")} from ${def.from} where ${def.where}) as ${view}`;
}

function addParam(params: unknown[], paramTypes: ColumnType[], value: unknown, type: ColumnType): string {
  params.push(type === "jsonb" ? JSON.stringify(value) : value);
  paramTypes.push(type);
  return `$${params.length}${CAST[type]}`;
}

function filterSql(filter: Filter, params: unknown[], paramTypes: ColumnType[]): string {
  const ref = filter.field;
  const type = fieldType(ref);
  switch (filter.op) {
    case "eq":
      return `${ref} = ${addParam(params, paramTypes, filter.value, type)}`;
    case "ne":
      return `${ref} <> ${addParam(params, paramTypes, filter.value, type)}`;
    case "gte":
      return `${ref} >= ${addParam(params, paramTypes, filter.value, type)}`;
    case "lte":
      return `${ref} <= ${addParam(params, paramTypes, filter.value, type)}`;
    case "between": {
      const [low, high] = filter.value as [unknown, unknown];
      return `${ref} between ${addParam(params, paramTypes, low, type)} and ${addParam(params, paramTypes, high, type)}`;
    }
    case "in": {
      const values = filter.value as unknown[];
      if (type === "text_array" || type === "jsonb") {
        // `= any(array[...])` does not keep the element type for these; an OR of equals does.
        return `(${values.map((value) => `${ref} = ${addParam(params, paramTypes, value, type)}`).join(" or ")})`;
      }
      return `${ref} in (${values.map((value) => addParam(params, paramTypes, value, type)).join(", ")})`;
    }
    case "contains":
      if (type === "text") {
        params.push(filter.value);
        paramTypes.push("text");
        return `strpos(lower(${ref}), lower($${params.length})) > 0`;
      }
      if (type === "text_array") {
        params.push(filter.value);
        paramTypes.push("text");
        return `${ref} @> array[$${params.length}]::text[]`;
      }
      params.push(JSON.stringify(filter.value));
      paramTypes.push("jsonb");
      return `${ref} @> $${params.length}::jsonb`;
    case "is_null":
      return `${ref} is null`;
    case "not_null":
      return `${ref} is not null`;
  }
}

function aggregateSql(aggregate: Aggregate): string {
  switch (aggregate.fn) {
    case "count":
      return `count(${aggregate.field})`;
    case "count_distinct":
      return `count(distinct ${aggregate.field})`;
    case "sum":
      return `sum(${aggregate.field})`;
    case "min":
      return `min(${aggregate.field})`;
    case "max":
      return `max(${aggregate.field})`;
  }
}

/** Compile one parameterized statement. */
export function compileQuery(resolved: ResolvedQuery): CompiledQuery {
  const { spec, views, joins, outputs } = resolved;
  const params: unknown[] = [];
  const paramTypes: ColumnType[] = [];

  const grouped = spec.group_by.length > 0 || spec.aggregates.length > 0;
  let select: string;
  let groupSql = "";
  if (grouped) {
    const groupSelect = spec.group_by.map((field) => `${field} as "${field}"`);
    const aggregateSelect = spec.aggregates.map((aggregate) => `${aggregateSql(aggregate)} as "${aggregate.as}"`);
    select = [...groupSelect, ...aggregateSelect].join(", ");
    if (spec.group_by.length > 0) groupSql = `group by ${spec.group_by.join(", ")}`;
  } else {
    select = outputs.map((output) => `${output.name} as "${output.name}"`).join(", ");
  }

  const fromSql = subquery(views[0]!);
  const joinSql = joins.map((join) => `join ${subquery(join.view)} on ${join.on}`).join("\n");
  const whereSql = spec.where.map((filter) => filterSql(filter, params, paramTypes));
  const where = whereSql.length > 0 ? `where ${whereSql.join(" and ")}` : "";

  const order: string[] = [];
  const ordered = new Set<string>();
  for (const entry of spec.order_by) {
    order.push(`"${entry.field}" ${entry.dir} nulls last`);
    ordered.add(entry.field);
  }
  // A stable order: the same query gives the same rows in the same order every time.
  if (grouped) {
    for (const field of spec.group_by) {
      if (!ordered.has(field)) {
        order.push(`"${field}" asc`);
        ordered.add(field);
      }
    }
  } else {
    // Preserve explicit sorts. Break ties on vote dates before the generic row id.
    const view = views[0]!;
    if (view === "roll_calls" || view === "positions") {
      const date = spec.order_by.find((entry) => entry.field === `${view}.voted_on`);
      if (date || !order.length) {
        for (const key of ["voted_on", "voted_at", "day_seq", view === "positions" ? "vote_id" : "id"]) {
          const field = `${view}.${key}`;
          if (!ordered.has(field)) order.push(`${field} ${date?.dir ?? "desc"} nulls last`);
          ordered.add(field);
        }
      }
    }
    const idColumn = VIEWS[view]?.idColumn;
    const tie = idColumn ? `${views[0]}.${idColumn}` : outputs[0]?.name;
    if (tie && !ordered.has(tie)) order.push(`"${tie}" asc`);
  }
  const orderSql = order.length > 0 ? `order by ${order.join(", ")}` : "";

  params.push(spec.limit + 1);
  paramTypes.push("integer");
  const limitSql = `limit $${params.length}`;

  const sql = [
    `select ${select}`,
    `from ${fromSql}`,
    joinSql,
    where,
    groupSql,
    orderSql,
    limitSql,
  ]
    .filter(Boolean)
    .join("\n");

  return { sql, params, paramTypes, outputs, views };
}
