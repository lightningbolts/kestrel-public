// The values of a multi-select list filter (decision 0074). Pure, with no server imports, so
// client components and shared modules such as lib/bill-filters.ts can use it.

/** The most values one multi-select filter takes from the address. */
export const MAX_FILTER_VALUES = 20;

/**
 * Every value of a multi-select filter, in order, without repeats: the address writes several as
 * one comma-separated parameter (`leg=wa,or`), and a form with scripts off may repeat it
 * (`leg=wa&leg=or`). Values are lower-cased unless `lower` is false; values that fail `valid`
 * are dropped; at most MAX_FILTER_VALUES are kept. A value may not hold a comma.
 */
export function many(
  v: string | string[] | undefined,
  valid: (s: string) => boolean = () => true,
  lower = true,
): string[] {
  const parts = (Array.isArray(v) ? v : v === undefined ? [] : [v]).flatMap((s) => s.split(","));
  const out: string[] = [];
  for (const raw of parts) {
    const s = lower ? raw.trim().toLowerCase() : raw.trim();
    if (s && valid(s) && !out.includes(s)) out.push(s);
    if (out.length === MAX_FILTER_VALUES) break;
  }
  return out;
}

/** The address value for a multi-select filter: comma-separated, or null for none. */
export function manyParam(values: readonly string[]): string | null {
  return values.length ? values.join(",") : null;
}
