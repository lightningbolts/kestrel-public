// "Pick up where you left off" (K-940, decision 0841; fix round for the workspace privacy finding):
// the browser store keeps only a public bill and nothing private. A workspace list or bill is never
// written to localStorage and any stored workspace address from an older version is dropped on read.
// A signed-in workspace page offers the reader's own last bill from the session's recent views
// (app.bill_views, read under row-level security), passed down by the server. Only addresses with the
// exact public bill shape are stored or read back, so a stored value can never become a link off the site.
import { isBillRoute, sessionParam } from "@/lib/billRoute";

export const PICK_UP_KEY = "kestrel-pick-up";
const MAX_LABEL = 120;

export type PickUpKind = "list" | "bill";
export type PickUp = { href: string; label: string; kind: PickUpKind };

type Store = {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
  removeItem?: (key: string) => void;
};
type Doc = Pick<Document, "querySelector" | "title">;

function normal(path: string): boolean {
  try {
    const url = new URL(path, "https://kestrel.invalid");
    return url.origin === "https://kestrel.invalid" && url.pathname === path;
  } catch {
    return false;
  }
}

/** The kind of a public bill path, or null for any other address (including workspace paths). */
export function parsePickUpPath(path: string): PickUpKind | null {
  if (!normal(path)) return null;
  const bill = /^\/bills\/([^/]+)\/([^/]+)\/([^/]+)$/.exec(path);
  if (bill && /^[a-z]{2}$/i.test(bill[1]!) && isBillRoute(bill[1]!, sessionParam(bill[2]!), bill[3]!)) return "bill";
  return null;
}

const line = (v: unknown): string => (typeof v === "string" ? v.replace(/\s+/g, " ").trim().slice(0, MAX_LABEL) : "");

/** This browser's storage, or null where there is none or the reader turned it off. */
export function browserStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : (window.localStorage ?? null);
  } catch {
    return null;
  }
}

function clear(store: Store | null): void {
  try {
    store?.removeItem?.(PICK_UP_KEY);
  } catch {
    // Storage that cannot be written is ignored; the link is only a convenience.
  }
}

/** True when `label` is the bill number for the address's base number ("HB 1200" on hb-1200). */
function billLabel(path: string, label: string): boolean {
  const id = /([a-z0-9]+-(\d+))$/i.exec(path);
  const trailing = /(\d+)$/.exec(label);
  return Boolean(id && trailing && trailing[1] === id[2] && /[A-Za-z]/.test(label));
}

/**
 * The label of the public bill on screen. Null on every other page, workspace pages included, and
 * on a not-found or error page (which has no bill number), so only a bill that really rendered is
 * kept.
 */
export function pagePickUp(path: string, doc: Doc): PickUp | null {
  if (parsePickUpPath(path) !== "bill") return null;
  const label =
    line(doc.querySelector("main .head .bill-no")?.textContent) || line(doc.querySelector(".bill-no")?.textContent);
  if (!label || !billLabel(path, label)) return null;
  return { href: path, label, kind: "bill" };
}

/** The stored public bill, checked; anything else (a workspace address included) is dropped. */
export function readPickUp(store: Store | null = browserStorage()): PickUp | null {
  let raw: string | null = null;
  try {
    raw = store?.getItem(PICK_UP_KEY) ?? null;
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") {
      clear(store);
      return null;
    }
    const row = parsed as Record<string, unknown>;
    const href = typeof row.href === "string" ? row.href : "";
    const kind = parsePickUpPath(href);
    const label = line(row.label);
    if (!kind || kind !== "bill" || !label || !billLabel(href, label) || row.kind !== kind) {
      clear(store);
      return null;
    }
    return { href, label, kind };
  } catch {
    if (raw) clear(store);
    return null;
  }
}

/** Stores only a public bill; a workspace list or bill is refused. */
export function writePickUp(item: PickUp, store: Store | null = browserStorage()): void {
  const kind = parsePickUpPath(item.href);
  const label = line(item.label);
  if (!kind || kind !== "bill" || !label || !billLabel(item.href, label) || item.kind !== kind || !store) return;
  try {
    store.setItem(PICK_UP_KEY, JSON.stringify({ href: item.href, label, kind }));
  } catch {
    // The link is a convenience; the page works the same without it.
  }
}
