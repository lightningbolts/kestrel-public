// The `query` tool's shapes (K-742, decision 0713). The model sends JSON, never SQL. Validation
// turns the JSON into a QuerySpec; compilation turns the QuerySpec into one parameterized
// statement. Nothing a model sends becomes an identifier or a statement fragment.

import type { ColumnType } from "./registry";

export type FilterOp = "eq" | "ne" | "in" | "gte" | "lte" | "between" | "contains" | "is_null" | "not_null";

export type AggregateFn = "count" | "count_distinct" | "sum" | "min" | "max";

export type Filter = {
  /** `view.column` from the registry. */
  field: string;
  op: FilterOp;
  value?: unknown;
};

export type Aggregate = {
  fn: AggregateFn;
  /** `view.column` from the registry. */
  field: string;
  /** The result column's name. */
  as: string;
};

export type OrderBy = {
  /** A `view.column` field, or an aggregate's `as` name. */
  field: string;
  dir: "asc" | "desc";
};

/** A validated query. */
export type QuerySpec = {
  from: string;
  join: string[];
  where: Filter[];
  group_by: string[];
  aggregates: Aggregate[];
  order_by: OrderBy[];
  limit: number;
};

/** One output column, in the order the statement selects it. */
export type OutputColumn = {
  name: string;
  type: ColumnType;
};

/** A join accepted by validation, with the registry's fixed ON clause. */
export type ResolvedJoin = {
  view: string;
  on: string;
};

/** A query that passed validation, ready to compile. */
export type ResolvedQuery = {
  spec: QuerySpec;
  /** `from` first, then the joins in the order given. */
  views: string[];
  joins: ResolvedJoin[];
  outputs: OutputColumn[];
};

export type QueryErrorKind = "validation" | "budget" | "cost" | "timeout" | "database";

/** An error the assistant should show the user. */
export class QueryError extends Error {
  readonly kind: QueryErrorKind;
  readonly cause?: unknown;

  constructor(message: string, kind: QueryErrorKind, cause?: unknown) {
    super(message);
    this.name = "QueryError";
    this.kind = kind;
    this.cause = cause;
  }
}
