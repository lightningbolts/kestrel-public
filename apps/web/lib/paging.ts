// Paging (design spec section 4, "Pages and lists"). A long list shows one page at a time and
// says so. Lists that can grow without bound (public bills, a person's bills, the activity feed)
// page in SQL by a keyset cursor, the id of the last row shown, so a deep page costs no more than
// the first. Workspace bill tables are bounded by what a team tracks, and the board needs every
// row, so they page in memory by page number.
import { formatCount } from "@/lib/format";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Rows per page for SQL-paged lists. */
export const PAGE_SIZE = 50;
/** Rows per page for workspace bill tables. */
export const TABLE_PAGE_SIZE = 100;

/** A cursor from the query string: a row id, or null when it is missing or malformed. */
export function uuidCursor(value: string | string[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v && UUID.test(v) ? v.toLowerCase() : null;
}

/** A numeric cursor (event ids are bigints). */
export function idCursor(value: string | string[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v && /^[0-9]{1,19}$/.test(v) ? v : null;
}

/** A 1-based page number, 1 when missing or malformed. */
export function pageNumber(value: string | string[] | undefined): number {
  const v = Array.isArray(value) ? value[0] : value;
  const n = v && /^[0-9]{1,6}$/.test(v) ? Number(v) : 1;
  return n >= 1 ? n : 1;
}

/** Split a query that fetched `size + 1` rows into the page and whether another follows. */
export function keysetPage<T>(rows: T[], size: number): { rows: T[]; more: boolean } {
  return rows.length > size ? { rows: rows.slice(0, size), more: true } : { rows, more: false };
}

/** One page of rows already in memory. A page past the end shows the last page. */
export function slicePage<T>(
  rows: T[],
  page: number,
  size = TABLE_PAGE_SIZE,
): { rows: T[]; page: number; pages: number; first: number; last: number } {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const p = Math.min(Math.max(1, page), pages);
  const start = (p - 1) * size;
  const slice = rows.slice(start, start + size);
  return {
    rows: slice,
    page: p,
    pages,
    first: slice.length ? start + 1 : 0,
    last: start + slice.length,
  };
}

/** A link to the same page with some query values changed; null or "" removes a value. */
export function withQuery(path: string, current: Record<string, string | undefined>, changes: Record<string, string | null>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...current, ...changes })) if (v) q.set(k, v);
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

/**
 * The orders a bill list can take (K-31, K-49). "latest" is the order every bill list uses by
 * default: latest action first, bills with no action last, then the printed number, then the id so
 * the order is total. "earliest" is the reverse on the date, with bills with no action still last.
 * "introduced" and "oldest" are the same two on the introduction date. "number" groups bills by
 * legislature, then type and number. "title" and "title-desc" go by the title the list shows (its
 * first 200 characters), then the id. Each order has a matching index on core.bills (migrations
 * 0004 and 0007) for every legislature, for one, and for one session, so a page reads only its own
 * rows.
 */
export type BillOrder = "latest" | "earliest" | "introduced" | "oldest" | "number" | "title" | "title-desc";

type DateOrder = "latest" | "earliest" | "introduced" | "oldest";

const DATE_ORDERS: Record<DateOrder, { column: string; desc: boolean }> = {
  latest: { column: "last_action_on", desc: true },
  earliest: { column: "last_action_on", desc: false },
  introduced: { column: "introduced_on", desc: true },
  oldest: { column: "introduced_on", desc: false },
};

/**
 * The date key: a missing date becomes -infinity in a newest-first order and +infinity in an
 * oldest-first one, so bills with no date sort last either way and the date stays comparable.
 */
function dateKey(b: string, order: DateOrder): string {
  const { column, desc } = DATE_ORDERS[order];
  return `coalesce(${b}.${column}, '${desc ? "-infinity" : "infinity"}'::date)`;
}

/** The title key: the title the list shows, cut to 200 characters so it always fits an index. */
export function titleKey(b: string): string {
  return `left(coalesce(${b}.short_title, ${b}.title), 200)`;
}

/**
 * `oneLegislature` says the list is already held to one legislature (or one session), so the
 * number order can leave out the legislature, which every row shares, and a per-session index can
 * deliver it.
 */
export function billOrder(b: string, order: BillOrder = "latest", oneLegislature = false): string {
  if (order === "number") {
    return `${oneLegislature ? "" : `${b}.jurisdiction_id, `}${b}.bill_type, ${b}.base_number, ${b}.id`;
  }
  if (order === "title") return `${titleKey(b)}, ${b}.id`;
  if (order === "title-desc") return `${titleKey(b)} desc, ${b}.id desc`;
  return `${dateKey(b, order)}${DATE_ORDERS[order].desc ? " desc" : ""}, ${b}.identifier, ${b}.id`;
}

/**
 * Rows after the bill whose id is parameter `$n`, in `billOrder(b, order, oneLegislature)`. A
 * cursor naming no bill gives no rows. The cursor's values come from scalar subqueries, so
 * Postgres reads them once and starts the index scan at the cursor: a deep page costs no more
 * than the first.
 */
export function billAfter(b: string, n: number, order: BillOrder = "latest", oneLegislature = false): string {
  const cur = (expr: string) => `(select ${expr} from core.bills cur where cur.id = $${n}::uuid)`;
  if (order === "number" && oneLegislature) {
    return `(${b}.bill_type, ${b}.base_number, ${b}.id) > ${cur("cur.bill_type, cur.base_number, cur.id")}`;
  }
  if (order === "number") {
    return `(${b}.jurisdiction_id, ${b}.bill_type, ${b}.base_number, ${b}.id)
            > ${cur("cur.jurisdiction_id, cur.bill_type, cur.base_number, cur.id")}`;
  }
  if (order === "title" || order === "title-desc") {
    return `(${titleKey(b)}, ${b}.id) ${order === "title" ? ">" : "<"} ${cur(`${titleKey("cur")}, cur.id`)}`;
  }
  const d = dateKey(b, order);
  const c = cur(dateKey("cur", order));
  const [bound, past] = DATE_ORDERS[order].desc ? ["<=", "<"] : [">=", ">"];
  // The first condition bounds the index scan; the second breaks ties on the cursor's date.
  return `${d} ${bound} ${c} and (${d} ${past} ${c} or (${b}.identifier, ${b}.id) > ${cur("cur.identifier, cur.id")})`;
}

/**
 * The number of the first row on a keyset page, carried in the query next to the cursor so the
 * pager can say where the page sits. It only labels the page; the cursor alone picks the rows.
 */
export function rowNumber(value: string | string[] | undefined): number {
  return pageNumber(value);
}

/**
 * The pager's summary in the design spec's form: "Bills 101 to 150 of 312." The total is left
 * out when counting would cost a query of its own, such as for a search.
 */
export function rangeSummary(noun: { one: string; many: string }, first: number, shown: number, total?: number | null): string | null {
  if (shown <= 0) return null;
  const n = formatCount;
  const of = total != null ? ` of ${n(total)}` : "";
  if (shown === 1) return `${noun.one} ${n(first)}${of}.`;
  return `${noun.many} ${n(first)} to ${n(first + shown - 1)}${of}.`;
}

/**
 * The query fields a folder may carry back after Mark all as seen (decision 0040): its view and
 * its place in the pages. Each has its own pattern, and any other field is dropped.
 */
const RETURN_FIELDS: Record<string, RegExp> = {
  view: /^(table|board|activity|timeline)$/,
  page: /^[0-9]{1,6}$/,
  // The folder's menus (lib/folderView.ts), so a form returns to the same chamber, order, density,
  // and zoom, not only the same view and page (K-198).
  chamber: /^[a-z]{1,20}$/,
  sort: /^(latest|number|stage)$/,
  density: /^(comfortable|compact)$/,
  zoom: /^(2|4)$/,
  // An event id, or the Followed legislators cursor "<microseconds>.<event id>.<person id>".
  before: /^([0-9]{1,19}|[0-9]{1,18}\.[0-9]{1,19}\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i,
};
export const RETURN_KEYS = Object.keys(RETURN_FIELDS);

/**
 * Where a folder form returns to: `back` when it is this workspace's own folder path (letters,
 * digits, dashes, and slashes only, so never another site, a query, or a parent path), else the
 * workspace home, with the allowlisted fields that pass their patterns and then `extra`.
 */
export function folderReturn(
  slug: string,
  back: string,
  fields: Record<string, string | null | undefined>,
  extra: Record<string, string> = {},
): string {
  const safe = (p: string) => /^\/w(\/[A-Za-z0-9_-]+)+$/.test(p);
  const home = `/w/${slug}`;
  const path = safe(back) && (back === home || back.startsWith(`${home}/`)) ? back : safe(home) ? home : "/";
  const q = new URLSearchParams();
  for (const [key, pattern] of Object.entries(RETURN_FIELDS)) {
    const v = fields[key];
    if (typeof v === "string" && pattern.test(v)) q.set(key, v);
  }
  for (const [key, v] of Object.entries(extra)) q.set(key, v);
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}
