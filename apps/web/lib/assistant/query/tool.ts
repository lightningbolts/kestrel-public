// The `query` tool's description and input schema (K-742, decision 0713). This task registers no
// MCP tool; K-735 adds this definition to the chat loop's tool list and calls runQuery.

import { VIEW_NAMES } from "./registry";
import { MAX_AGGREGATES, MAX_GROUP_BY, MAX_JOINS, MAX_LIMIT, MAX_ORDER_BY, MAX_WHERE } from "./validate";

// COPY: Neon
export const QUERY_TOOL_DESCRIPTION =
  "Run one structured query over Kestrel's bill data instead of paging through tool results. " +
  "Send JSON, never SQL. `from` names one view: bills, sponsors, referrals, hearings, actions, roll_calls, positions, committees, committee_members, cutoffs, or lobbying. " +
  "`join` may add up to three views on the registry's fixed paths. " +
  "`where` entries are {field, op, value}; ops are eq, ne, in, gte, lte, between, contains, is_null, and not_null, and every value is a parameter. " +
  "A `*.state` value is a lower-case two-letter code, such as wa, never WA. " +
  "`group_by` takes up to four fields and `aggregates` are {fn, field, as} with fn count, count_distinct, sum, min, or max. " +
  "`order_by` takes fields or aggregate names; `limit` is 1 to 10,000. " +
  "The result is {columns, rows, row_count, capped, as_of, definition?}. Votes say Aye and Nay. When a result carries a `definition`, state it first.";

// COPY: Neon
export const QUERY_TOOL = {
  name: "query",
  title: "Query Kestrel data",
  description: QUERY_TOOL_DESCRIPTION,
  inputSchema: {
    type: "object",
    properties: {
      from: {
        type: "string",
        enum: VIEW_NAMES,
        description: "The view to start from, such as bills or referrals.",
      },
      join: {
        type: "array",
        items: { type: "string", enum: VIEW_NAMES },
        maxItems: MAX_JOINS,
        description: "Views to join on the registry's fixed paths, in order. At most three.",
      },
      where: {
        type: "array",
        maxItems: MAX_WHERE,
        items: {
          type: "object",
          properties: {
            field: { type: "string", description: "A view.column field, such as bills.stage." },
            op: {
              type: "string",
              enum: ["eq", "ne", "in", "gte", "lte", "between", "contains", "is_null", "not_null"],
            },
            value: { description: "The value or values. Omit for is_null and not_null." },
          },
          required: ["field", "op"],
          additionalProperties: false,
        },
      },
      group_by: {
        type: "array",
        items: { type: "string" },
        maxItems: MAX_GROUP_BY,
        description: "View.column fields to group by, at most four.",
      },
      aggregates: {
        type: "array",
        maxItems: MAX_AGGREGATES,
        items: {
          type: "object",
          properties: {
            fn: { type: "string", enum: ["count", "count_distinct", "sum", "min", "max"] },
            field: { type: "string", description: "A view.column field." },
            as: { type: "string", description: "The result column's name." },
          },
          required: ["fn", "field", "as"],
          additionalProperties: false,
        },
      },
      order_by: {
        type: "array",
        maxItems: MAX_ORDER_BY,
        items: {
          type: "object",
          properties: {
            field: { type: "string", description: "A field or an aggregate name." },
            dir: { type: "string", enum: ["asc", "desc"] },
          },
          required: ["field"],
          additionalProperties: false,
        },
      },
      limit: {
        type: "integer",
        minimum: 1,
        maximum: MAX_LIMIT,
        description: "Rows to return, 1 to 10,000. Default 100.",
      },
    },
    required: ["from"],
    additionalProperties: false,
  },
} as const;
