// The signed-out shortlist (K-919, decision 0820): up to 25 bills a visitor saves in this browser.
// It lives in localStorage alone. It writes no cookie and sends no request, so a public page stays
// the same document for every signed-out reader and lib/edgeCache.ts keeps serving it. What storage
// returns is never trusted: another tab, an extension, or an old release may have written it, so
// every read is parsed, checked, and capped. The pure functions here hold the rules; the component
// (components/LocalShortlist.tsx) only draws them.

/** The Free plan's bill limit (PUBLIC_BILL_LIMIT), so a full shortlist fits in a new Watchlist. */
export const SHORTLIST_LIMIT = 25;
/** From this many saved bills the drawer invites a free sign-up. */
export const INVITE_AT = 2;
export const SHORTLIST_KEY = "kestrel.shortlist.v1";
/** Fired in this tab after a change; the browser's own `storage` event reaches only other tabs. */
const CHANGED = "kestrel:shortlist";

export type SavedBill = { billId: string; identifier: string; title: string; href: string };
export type SaveResult = { bills: SavedBill[]; saved: boolean; full: boolean };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** A public bill page on this site, and nothing else: a stored value must never become another link. */
const BILL_HREF = /^\/bills\/[a-z]{2,10}\/([^/?#\\\s]{1,60})\/[a-z0-9-]{1,40}$/i;
/** "." or "..", plain or percent-encoded: a browser resolves it away, so the link would go elsewhere. */
const DOT_SEGMENT = /^(?:\.|%2e){1,2}$/i;

function isBillHref(href: string): boolean {
  const session = BILL_HREF.exec(href)?.[1];
  return session !== undefined && !DOT_SEGMENT.test(session);
}
const NONE: SavedBill[] = [];

const clip = (value: unknown, max: number) => (typeof value === "string" ? value.trim().slice(0, max) : "");

/** One stored bill, checked, or null when any part of it is not what this file writes. */
function checked(value: unknown): SavedBill | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  const identifier = clip(v.identifier, 40);
  if (typeof v.billId !== "string" || !UUID.test(v.billId) || !identifier) return null;
  if (typeof v.href !== "string" || !isBillHref(v.href)) return null;
  return { billId: v.billId.toLowerCase(), identifier, title: clip(v.title, 200), href: v.href };
}

/** The bills in a stored value: checked, without repeats, at most 25. Anything else is no bills. */
export function parseShortlist(raw: string | null | undefined): SavedBill[] {
  if (!raw) return NONE;
  let list: unknown;
  try {
    list = JSON.parse(raw);
  } catch {
    return NONE;
  }
  if (!Array.isArray(list)) return NONE;
  const out: SavedBill[] = [];
  for (const item of list) {
    const bill = checked(item);
    if (bill && !out.some((b) => b.billId === bill.billId)) out.push(bill);
    if (out.length === SHORTLIST_LIMIT) break;
  }
  return out.length ? out : NONE;
}

/** The list with one more bill, newest first. A full list keeps what it has and says so. */
export function withBill(bills: SavedBill[], bill: SavedBill): SaveResult {
  const next = checked(bill);
  if (!next) return { bills, saved: false, full: false };
  if (bills.some((b) => b.billId === next.billId)) return { bills, saved: true, full: false };
  if (bills.length >= SHORTLIST_LIMIT) return { bills, saved: false, full: true };
  return { bills: [next, ...bills], saved: true, full: false };
}

export function withoutBills(bills: SavedBill[], ids: readonly string[]): SavedBill[] {
  const gone = new Set(ids.map((id) => id.toLowerCase()));
  return bills.filter((b) => !gone.has(b.billId));
}

/** Bill ids posted by the browser, checked again on the server: ids only, no repeats, at most 25. */
export function shortlistIds(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const ids = value.filter((v): v is string => typeof v === "string" && UUID.test(v)).map((v) => v.toLowerCase());
  return [...new Set(ids)].slice(0, SHORTLIST_LIMIT);
}

/** Storage may be missing or refuse (private mode, blocked site data); then nothing is saved. */
function store(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

// One parsed array per stored string, so a reader of the snapshot sees a new array only on a change.
let last: { raw: string | null; bills: SavedBill[] } = { raw: null, bills: NONE };

export function readShortlist(): SavedBill[] {
  let raw: string | null = null;
  try {
    raw = store()?.getItem(SHORTLIST_KEY) ?? null;
  } catch {
    raw = null;
  }
  if (raw !== last.raw) last = { raw, bills: parseShortlist(raw) };
  return last.bills;
}

/** What the server and the first client frame draw: nothing saved, the same for every reader. */
export const serverShortlist = (): SavedBill[] => NONE;

/** Write the list, or clear the key when it is empty. False when the browser refused. */
function write(bills: SavedBill[]): boolean {
  const s = store();
  if (!s) return false;
  try {
    if (bills.length) s.setItem(SHORTLIST_KEY, JSON.stringify(bills));
    else s.removeItem(SHORTLIST_KEY);
  } catch {
    return false;
  }
  window.dispatchEvent(new Event(CHANGED));
  return true;
}

/** Save a bill in this browser. `saved` is false when the list is full or the browser refused. */
export function saveBill(bill: SavedBill): SaveResult {
  const before = readShortlist();
  const next = withBill(before, bill);
  if (!next.saved || next.bills === before) return next;
  return write(next.bills) ? next : { bills: before, saved: false, full: false };
}

/** Take bills out of this browser. False when the browser refused, and they are all still saved. */
export function removeBills(ids: readonly string[]): boolean {
  return write(withoutBills(readShortlist(), ids));
}

/** Hear changes from this tab and from the reader's other tabs. */
export function subscribeShortlist(changed: () => void): () => void {
  const other = (e: StorageEvent) => {
    // A null key is a clear of the whole store.
    if (e.key === null || e.key === SHORTLIST_KEY) changed();
  };
  window.addEventListener("storage", other);
  window.addEventListener(CHANGED, changed);
  return () => {
    window.removeEventListener("storage", other);
    window.removeEventListener(CHANGED, changed);
  };
}
