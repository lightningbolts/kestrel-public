// The bills, votes, and legislators a signed-out reader opened last, for the search dialog (K-920,
// decision 0821). They live in this browser's localStorage and nowhere else: never in a cookie, so
// the public pages stay in the shared edge cache (lib/edgeCache.ts), and never sent to Kestrel. A
// signed-in reader's visits are not kept here; their history is on their account (decision 0155).
import { isBillRoute, sessionParam } from "@/lib/billRoute";
import type { SearchItem } from "@/lib/search";

export const RECENT_PUBLIC_KEY = "kestrel-recent-public";
/** The most pages kept; the oldest goes first. */
export const RECENT_PUBLIC_MAX = 10;
const MAX_TEXT = 200;

export type RecentKind = "bills" | "votes" | "legislators";
type Store = Pick<Storage, "getItem" | "setItem">;
type Doc = Pick<Document, "querySelector">;

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const PATHS: [RegExp, RecentKind][] = [
  [/^\/bills\/([^/]+)\/([^/]+)\/([^/]+)$/, "bills"],
  [new RegExp(`^/votes/(${UUID})$`, "i"), "votes"],
  [new RegExp(`^/people/(${UUID})$`, "i"), "legislators"],
];

/**
 * True when a browser opens `path` as it is written. A "." or ".." part, plain or escaped as
 * "%2e", moves the address to another page, so the browser's own parser is the test.
 */
function isNormal(path: string): boolean {
  try {
    const url = new URL(path, "https://kestrel.invalid");
    return url.origin === "https://kestrel.invalid" && url.pathname === path;
  } catch {
    return false;
  }
}

/** A real bill address (lib/billRoute.ts). A session still escaped after one decoding is not one. */
function isBill(state: string, session: string, id: string): boolean {
  const name = sessionParam(session);
  return !name.includes("%") && isBillRoute(state, name, id);
}

/** The kind of page a public path is, and its own last part; null for any page not kept. */
export function parseRecentPath(path: string): { kind: RecentKind; id: string } | null {
  if (!isNormal(path)) return null;
  for (const [shape, kind] of PATHS) {
    const m = shape.exec(path);
    if (!m) continue;
    if (kind === "bills" && !isBill(m[1]!, m[2]!, m[3]!)) return null;
    return { kind, id: m.at(-1)! };
  }
  return null;
}

/** This browser's storage, or null where there is none or the reader turned it off. */
export function browserStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : (window.localStorage ?? null);
  } catch {
    return null;
  }
}

const line = (v: unknown): string => (typeof v === "string" ? v.replace(/\s+/g, " ").trim().slice(0, MAX_TEXT) : "");

/** A stored row, checked: its address must be a page this list keeps, so no other link gets in. */
function stored(raw: unknown): SearchItem | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const path = typeof r.href === "string" ? parseRecentPath(r.href) : null;
  const title = line(r.title);
  const id = line(r.id);
  if (!path || path.kind !== r.kind || !title || !id) return null;
  return { kind: path.kind, id, href: r.href as string, number: line(r.number) || null, title, context: line(r.context) };
}

/** The kept pages, newest first. Broken or missing storage reads as none. */
export function readRecentPublic(store: Store | null = browserStorage()): SearchItem[] {
  try {
    const rows: unknown = JSON.parse(store?.getItem(RECENT_PUBLIC_KEY) ?? "[]");
    if (!Array.isArray(rows)) return [];
    const seen = new Set<string>();
    const out: SearchItem[] = [];
    for (const row of rows) {
      const item = stored(row);
      if (!item || seen.has(item.href)) continue;
      seen.add(item.href);
      out.push(item);
      if (out.length === RECENT_PUBLIC_MAX) break;
    }
    return out;
  } catch {
    return [];
  }
}

/** Put a page at the front of the list, once. Storage that is full or off changes nothing. */
export function addRecentPublic(item: SearchItem, store: Store | null = browserStorage()): void {
  const next = stored(item);
  if (!next || !store) return;
  const rows = [next, ...readRecentPublic(store).filter((r) => r.href !== next.href)].slice(0, RECENT_PUBLIC_MAX);
  try {
    store.setItem(RECENT_PUBLIC_KEY, JSON.stringify(rows));
  } catch {
    // The list is a convenience; the page works the same without it.
  }
}

const digits = (s: string): string => s.replace(/\D/g, "");

/**
 * The page at `path` as a list row, read from the head it already drew. Null until that page is on
 * screen: a skeleton and a "not found" page carry no subject id, and a head left from the page
 * before names another vote, person, or bill number.
 */
export function pageRecentItem(path: string, doc: Doc): SearchItem | null {
  const at = parseRecentPath(path);
  const id = doc.querySelector("main[data-subject-id]")?.getAttribute("data-subject-id");
  if (!at || !id) return null;
  const read = (selector: string) => line(doc.querySelector(selector)?.textContent);
  const heading = read("main .head h1");
  const above = read("main .head .eyebrow");
  if (!heading) return null;
  if (at.kind === "bills") {
    const number = read("main .head .eyebrow .bill-no");
    if (!number || digits(number) !== digits(at.id)) return null;
    const session = above.startsWith(number) ? above.slice(number.length).replace(/^[,\s]+/, "") : above;
    const state = path.split("/")[2]!.toUpperCase();
    return { kind: "bills", id, href: path, number, title: heading, context: [state, session].filter(Boolean).join(", ") };
  }
  if (id.toLowerCase() !== at.id.toLowerCase()) return null;
  if (at.kind === "votes") {
    const number = read("main .head h1 .bill-no");
    // With a bill, the heading is the bill and the lede is the motion (the vote page's head).
    const motion = number ? read("main .head .lede") : "";
    return { kind: "votes", id, href: path, number: number || null, title: motion || heading, context: above };
  }
  return { kind: "legislators", id, href: path, number: null, title: heading, context: above };
}

/** How long a slow page may take to draw its head before its visit goes unrecorded. */
const WAIT_MS = 10_000;

/** Record the visit to `path` once its page is on screen. Returns the cleanup. */
export function watchRecentView(path: string): () => void {
  const tryRecord = () => {
    const item = pageRecentItem(path, document);
    if (item) addRecentPublic(item);
    return item !== null;
  };
  if (!parseRecentPath(path) || tryRecord()) return () => undefined;
  const watch = new MutationObserver(() => {
    if (tryRecord()) stop();
  });
  const timer = window.setTimeout(() => stop(), WAIT_MS);
  const stop = () => {
    watch.disconnect();
    window.clearTimeout(timer);
  };
  watch.observe(document.body, { childList: true, subtree: true });
  return stop;
}
