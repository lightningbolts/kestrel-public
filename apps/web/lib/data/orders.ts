// Executive orders from the President and governors (K-60, decision 0071). Reads core.executive_orders,
// which the normalizer writes from the Federal Register and the Washington Governor's table, on a
// public read-only connection. Every row carries the adapter of the run that last changed it, for
// the "as of ... from ..." line.
import type { ClientBase } from "pg";
import { parseDay } from "@/lib/bill-filters";
import { many, manyParam } from "@/lib/filter-values";
import { pageNumber } from "@/lib/paging";
import { isLegislature } from "@/lib/params";
import { likePattern } from "@/lib/search";

export const ORDER_STATUSES = [
  { value: "in_effect", label: "In effect" },
  { value: "rescinded", label: "Rescinded" },
  { value: "superseded", label: "Superseded" },
  { value: "expired", label: "Expired" },
] as const;
export type OrderStatus = (typeof ORDER_STATUSES)[number]["value"];

export const ORDER_SORTS = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "title", label: "Title, A to Z" },
] as const;
export type OrderSort = (typeof ORDER_SORTS)[number]["value"];

export const ORDER_PAGE_SIZE = 50;

export function statusLabel(status: string): string {
  return ORDER_STATUSES.find((s) => s.value === status)?.label ?? status;
}

export type OrderFilters = {
  /** An order number ("14439", "EO 26-07") or words in the title. Empty: no search. */
  q: string;
  /** Jurisdictions' abbreviations: 'us', 'wa'. Empty: every jurisdiction. Several are OR. */
  j: string[];
  /** Empty: any status. Several are OR. */
  status: OrderStatus[];
  /** Signed on or after / on or before, YYYY-MM-DD. */
  from: string | null;
  to: string | null;
  sort: OrderSort;
  page: number;
};

type Params = Record<string, string | string[] | undefined>;
const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

const isStatus = (s: string): s is OrderStatus => ORDER_STATUSES.some((x) => x.value === s);

/** The longest order search kept, as on the bill list. */
export const MAX_ORDER_QUERY = 100;
/** At most this many words of a search each have to appear in the title. */
const MAX_ORDER_WORDS = 8;

/**
 * The order number a search names, or null when it names none: "14439", "26-07", "EO 14439",
 * "E.O. 26-07", "Executive Order No. 26-07", "#26-07". Numbers match exactly as the source prints
 * them (decision 0071).
 */
export function orderNumberOf(q: string): string | null {
  const m = q.trim().match(/^(?:(?:executive\s+order|e\.?\s?o\.?)\s*)?(?:no\.?\s*|#\s*)?(\d[\d-]*)\.?$/i);
  return m ? m[1]! : null;
}

/** The words of a search, each to be found in an order's title. */
export function orderWords(q: string): string[] {
  return q.toLowerCase().split(/\s+/).filter(Boolean).slice(0, MAX_ORDER_WORDS);
}

/**
 * The SQL condition for an order search, its parameters numbered from `next`: the number exactly,
 * or every word somewhere in the title. The list and the global search both use it. A seq scan of
 * the table is fine at its size (decision 0598).
 */
export function orderMatch(q: string, next: number): { sql: string; params: unknown[] } {
  const params: unknown[] = [];
  const at = () => `$${next + params.length - 1}`;
  const words = orderWords(q).map((w) => {
    params.push(likePattern(w));
    return `o.title ilike ${at()}`;
  });
  const parts: string[] = [];
  const number = orderNumberOf(q);
  if (number) {
    params.push(number);
    parts.push(`o.number = ${at()}`);
  }
  if (words.length) parts.push(`(${words.join(" and ")})`);
  return { sql: parts.length ? `(${parts.join(" or ")})` : "true", params };
}

/** The filters from the query string. `j` and `status` take several values, comma-separated
 * (`j=us,wa`) or repeated; a single value, as old links have it, still works. Junk values are
 * dropped or fall back to the default; a typed date that is not a day is reported in `errors` and
 * left out. */
export function parseOrderFilters(sp: Params): { filters: OrderFilters; typed: { from: string; to: string }; errors: string[] } {
  const sort = first(sp.sort);
  const typed = { from: (first(sp.from) ?? "").trim().slice(0, 20), to: (first(sp.to) ?? "").trim().slice(0, 20) };
  const errors: string[] = [];
  const q = (first(sp.q) ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_ORDER_QUERY);
  const from = typed.from ? parseDay(typed.from) : null;
  const to = typed.to ? parseDay(typed.to) : null;
  if (typed.from && !from) errors.push(`“${typed.from}” is not a date. Use YYYY-MM-DD.`);
  if (typed.to && !to) errors.push(`“${typed.to}” is not a date. Use YYYY-MM-DD.`);
  // `state` names the same filter as `j`, so the dashboards map's law links read the same as the
  // hearings list's (K-594). `j` wins when both are present, as the older name.
  const selected = many(sp.j, isLegislature);
  return {
    filters: {
      q,
      j: selected.length > 0 ? selected : many(sp.state, isLegislature),
      status: many(sp.status, isStatus) as OrderStatus[],
      from,
      to,
      sort: ORDER_SORTS.some((s) => s.value === sort) ? (sort as OrderSort) : "newest",
      page: pageNumber(sp.page),
    },
    typed,
    errors,
  };
}

/** The query string for a set of filters, defaults left out. */
export function orderQuery(f: OrderFilters): Record<string, string | undefined> {
  return {
    q: f.q || undefined,
    j: manyParam(f.j) ?? undefined,
    status: manyParam(f.status) ?? undefined,
    from: f.from ?? undefined,
    to: f.to ?? undefined,
    sort: f.sort === "newest" ? undefined : f.sort,
    page: f.page > 1 ? String(f.page) : undefined,
  };
}

export function hasOrderFilters(f: OrderFilters): boolean {
  return Boolean(f.q || f.j.length || f.status.length || f.from || f.to);
}

export type OrderJurisdiction = {
  abbr: string;
  name: string;
  kind: string;
  timezone: string;
  /** Orders on file; 0 for a legislature Kestrel covers but has no orders for. */
  orders: number;
};

/** Congress, then every state, D.C., and territory, with how many orders each has on file. */
export async function orderJurisdictions(client: ClientBase): Promise<OrderJurisdiction[]> {
  const { rows } = await client.query<OrderJurisdiction>(
    `select j.abbr, j.name, j.kind, j.timezone,
            (select count(*) from core.executive_orders o where o.jurisdiction_id = j.id)::int as orders
       from core.jurisdictions j
      where j.kind in ('federal', 'state', 'district', 'territory')
      order by j.kind = 'federal' desc, j.name`,
  );
  return rows;
}

/** Whether any executive order is on file for a legislature: one indexed lookup, for the dashboard's
 * link (K-322). */
export async function hasOrders(client: ClientBase, abbr: string): Promise<boolean> {
  const { rows } = await client.query<{ any: boolean }>(
    `select exists (select from core.executive_orders o join core.jurisdictions j on j.id = o.jurisdiction_id
                     where j.abbr = $1) as any`,
    [abbr],
  );
  return rows[0]?.any === true;
}

export type OrderRow = {
  abbr: string;
  jurisdictionName: string;
  kind: string;
  number: string;
  title: string;
  signedOn: string;
  issuedBy: string | null;
  status: OrderStatus;
  sourceStatus: string | null;
  adapter: string | null;
  asOf: Date | null;
  timezone: string;
};

const ROW = `j.abbr, j.name as "jurisdictionName", j.kind, o.number, o.title, to_char(o.signed_on, 'YYYY-MM-DD') as "signedOn",
       o.issued_by as "issuedBy", o.status, o.source_status as "sourceStatus", r.adapter, j.timezone,
       (select max(x.finished_at) from ingest.runs x where x.adapter = r.adapter and x.status in ('succeeded', 'partial')
          and (x.jurisdiction_id = o.jurisdiction_id or x.jurisdiction_id is null)) as "asOf"`;

const ORDER_BY: Record<OrderSort, string> = {
  newest: "o.signed_on desc, j.abbr, o.number desc",
  oldest: "o.signed_on, j.abbr, o.number",
  title: "lower(o.title), o.signed_on desc, o.number",
};

/** One page of orders and the count of all that match. */
export async function orderList(client: ClientBase, f: OrderFilters): Promise<{ rows: OrderRow[]; total: number; page: number }> {
  const where = ["j.kind in ('federal', 'state', 'district', 'territory')"];
  const params: unknown[] = [];
  const add = (sql: string, v: unknown) => {
    params.push(v);
    where.push(sql.replace("?", `$${params.length}`));
  };
  if (f.q) {
    const m = orderMatch(f.q, params.length + 1);
    params.push(...m.params);
    where.push(m.sql);
  }
  if (f.j.length) add("j.abbr = any(?)", f.j);
  if (f.status.length) add("o.status = any(?)", f.status);
  if (f.from) add("o.signed_on >= ?::date", f.from);
  if (f.to) add("o.signed_on <= ?::date", f.to);
  const from = `from core.executive_orders o join core.jurisdictions j on j.id = o.jurisdiction_id
                left join ingest.runs r on r.id = o.last_run_id
               where ${where.join(" and ")}`;
  const counted = await client.query<{ n: number }>(`select count(*)::int as n ${from}`, params);
  const total = counted.rows[0]?.n ?? 0;
  const pages = Math.max(1, Math.ceil(total / ORDER_PAGE_SIZE));
  const page = Math.min(f.page, pages);
  const { rows } = await client.query<OrderRow>(
    `select ${ROW} ${from} order by ${ORDER_BY[f.sort]} limit ${ORDER_PAGE_SIZE} offset ${(page - 1) * ORDER_PAGE_SIZE}`,
    params,
  );
  return { rows, total, page };
}

export type OrderDetail = OrderRow & {
  notes: string | null;
  publishedOn: string | null;
  citation: string | null;
  sourceUrl: string;
  textUrl: string | null;
  fullText: string | null;
  changedAt: Date;
  /** When Kestrel last read the text file: the text's source line (decision 0407). */
  textFetchedAt: Date | null;
};

export async function orderDetail(client: ClientBase, abbr: string, number: string): Promise<OrderDetail | null> {
  const { rows } = await client.query<OrderDetail>(
    `select ${ROW}, o.notes, to_char(o.published_on, 'YYYY-MM-DD') as "publishedOn", o.citation,
            o.source_url as "sourceUrl", o.text_url as "textUrl", o.full_text as "fullText", o.changed_at as "changedAt",
            o.text_fetched_at as "textFetchedAt"
       from core.executive_orders o join core.jurisdictions j on j.id = o.jurisdiction_id
       left join ingest.runs r on r.id = o.last_run_id
      where j.abbr = $1 and j.kind in ('federal', 'state', 'district', 'territory') and o.number = $2`,
    [abbr, number],
  );
  return rows[0] ?? null;
}

/** The path of an order's page. */
export function orderPath(abbr: string, number: string): string {
  return `/executive-orders/${abbr}/${encodeURIComponent(number)}`;
}

/** Who issues a jurisdiction's orders, for headings: "the President", "the Governor". */
export function issuerWord(kind: string): string {
  return kind === "federal" ? "the President" : kind === "district" ? "the Mayor" : "the Governor";
}
