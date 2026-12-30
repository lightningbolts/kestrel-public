// Checkers for the query and path values a public page reads (K-413, decision 0471). Each one takes
// the raw value from the address and returns it in its one canonical form, or null when it is not
// in its allowed set, so a page checks a value before it reaches SQL or names a shared cache entry.
// A page drops a null query value and shows itself as if the value were absent; a null path value
// is a 404. Nothing here reads the database.
import { CHAMBER_KINDS, parseDay, type ChamberKind } from "@/lib/bill-filters";
import { pageNumber } from "@/lib/paging";

type Raw = string | string[] | undefined | null;

const first = (v: Raw): string | undefined => (Array.isArray(v) ? v[0] : (v ?? undefined));

/**
 * A legislature code's shape: two letters, in lower case ("WA" and " wa " are "wa"). "constructor"
 * and a 40-letter string are null. The list itself is core.jurisdictions: a page checks a value
 * of this shape with `knownLegislature` (lib/data/known.ts) before it names a cache entry.
 */
export function legislatureParam(v: Raw): string | null {
  const s = first(v)?.trim().toLowerCase();
  return s && /^[a-z]{2}$/.test(s) ? s : null;
}

/** True for a code `legislatureParam` accepts as it is. */
export const isLegislature = (s: string): boolean => legislatureParam(s) === s;

/** A chamber by kind, "lower" or "upper"; anything else is null. */
export function chamberParam(v: Raw): ChamberKind | null {
  const s = first(v)?.trim().toLowerCase();
  return (CHAMBER_KINDS as readonly string[]).includes(s ?? "") ? (s as ChamberKind) : null;
}

/** A YYYY-MM-DD date moved by whole days. */
export function addDays(day: string, n: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/**
 * A real calendar date as YYYY-MM-DD (`parseDay`, which /bills uses), inside `[min, max]` when
 * given. "2026-13-45" and "2026-02-31" are null, so they never reach a `::date` cast.
 */
export function dayParam(v: Raw, window: { min?: string; max?: string } = {}): string | null {
  const day = parseDay(first(v));
  if (!day) return null;
  if (window.min && day < window.min) return null;
  if (window.max && day > window.max) return null;
  return day;
}

/** A page number of 1 or more (at most six digits); anything else is page 1. */
export function pageParam(v: Raw): number {
  return pageNumber(first(v));
}

/**
 * The page to show: `asked` when it is within the list, else the last page. `read(1)` comes first,
 * since the first page is the entry most readers share and it carries the total, so a page past
 * the end never names a cache entry of its own. A miss (null) on the first page is returned as it
 * is, for the caller's 404.
 */
export async function clampedPage<R>(
  asked: number,
  read: (page: number) => Promise<R>,
  lastPage: (first: NonNullable<R>) => number,
): Promise<{ page: number; data: R }> {
  const head = await read(1);
  if (asked <= 1 || head === null || head === undefined) return { page: 1, data: head };
  const page = Math.max(1, Math.min(asked, lastPage(head)));
  return { page, data: page === 1 ? head : await read(page) };
}

/** The last page of `total` rows at `size` a page; an empty list has one page. */
export const lastPageOf = (total: number, size: number): number => Math.max(1, Math.ceil(total / size));

/**
 * An executive order's number as sources write them ("14438", "25-01", "06-05-43", "JBE 2016-01"):
 * letters, digits, and a few separators, at most 40 characters. Anything else is null, a 404.
 */
export function orderNumberParam(v: Raw): string | null {
  let s = first(v);
  if (!s) return null;
  try {
    s = decodeURIComponent(s);
  } catch {
    // Already decoded, with a bare "%" left in it; the pattern below refuses it.
  }
  s = s.trim();
  return /^[\p{L}\p{N}][\p{L}\p{N} .\-/_()#:]{0,39}$/u.test(s) ? s : null;
}
