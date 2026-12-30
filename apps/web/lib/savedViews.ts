// Saved views (K-940, decision 0841): the pure half. A saved view is the address's query string
// of a bill list or of the workspace bills index (All tracked bills), named. What is stored passes
// through the same parsers both folder pages use, so a stored view can only hold values the page
// would accept, and reopening one is a plain link. No `page`, `before`, `done`, `error`, or
// `remove` is ever kept: those belong to one visit.
import { DENSITIES, FOLDER_VIEWS, parseFilters, filterParams, SORTS } from "@/lib/folderView";
import { parseTopicAddress, topicQuery } from "@/lib/topics/address";
import type { SavedViewScope } from "@kestrel/schema/app";

export const MAX_VIEW_NAME = 60;
/** The most views one person keeps on one list or on the bills index. */
export const MAX_VIEWS_PER_SCOPE = 25;

const WORD = /^[a-z]{1,20}$/;

/** A view's name as stored: spaces collapsed, at most 60 characters; null when nothing is left. */
export function cleanViewName(raw: string): string | null {
  const name = raw.replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim().slice(0, MAX_VIEW_NAME).trim();
  return name || null;
}

/** The query string to store for `scope`, from untrusted address fields; "" when nothing is set. */
export function cleanViewQuery(scope: SavedViewScope, fields: Record<string, string | string[] | null | undefined>): string {
  if (scope === "topics") return topicQuery(parseTopicAddress(fields, "")).toString();
  const get = (k: string) => {
    const v = fields[k];
    return ((Array.isArray(v) ? v[0] : v) ?? "").trim();
  };
  const out = new URLSearchParams();
  const view = get("view");
  if ((FOLDER_VIEWS as readonly string[]).includes(view)) out.set("view", view);
  for (const [k, v] of Object.entries(filterParams(parseFilters(fields)))) out.set(k, v);
  const chamber = get("chamber");
  if (WORD.test(chamber)) out.set("chamber", chamber);
  const sort = get("sort");
  if ((SORTS as readonly string[]).includes(sort)) out.set("sort", sort);
  const density = get("density");
  if ((DENSITIES as readonly string[]).includes(density)) out.set("density", density);
  return out.toString();
}

/** The address that reopens a view. `base` is the list's or the index's path. */
export function viewHref(base: string, query: string): string {
  return query ? `${base}?${query}` : base;
}

/** The query of an address, as fields, for cleanViewQuery. */
export function fieldsOf(search: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of new URLSearchParams(search)) if (!(k in out)) out[k] = v;
  return out;
}

/** True when two stored queries name the same filters, whatever their order. */
export function sameView(a: string, b: string): boolean {
  const norm = (q: string) => [...new URLSearchParams(q)].map(([k, v]) => `${k}=${v}`).sort().join("&");
  return norm(a) === norm(b);
}
