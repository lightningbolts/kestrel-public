// A bill number typed with more words ("hr 1 one big beautiful", K-1037, decision 0907). One rule,
// read by global search (lib/data/search.ts) and the bill list (billListWhere and Best match in
// lib/data/public.ts), so "See all bill results" lists what the dialog found.
import { BILL_PREFIXES } from "@/lib/identifiers";
import { billKeys, prefixTsQuery, type BillKey } from "@/lib/search";

/** The bill types a number with words may name: "tax 2025" is words, not a bill. */
const NUMBER_TYPES = new Set<string>([...BILL_PREFIXES, "H", "A", "LD"]);

/** Whether a key read from a number with words names a known bill type. */
export function knownNumberType(k: { wa: boolean | null; billType: string | null }): boolean {
  return k.billType !== null && (k.wa === true || NUMBER_TYPES.has(k.billType));
}

/**
 * The number and the other words of a query that starts or ends with a typed bill number ("HR 1",
 * "H.R.1") of a known type and has more words. Null for a query that is a number on its own, a bare
 * number with words, or words alone. `keys` are the number's keys in global search's form.
 */
export function splitNumberWords(q: string): { number: string; rest: string; keys: BillKey[] } | null {
  const text = q.trim().replace(/\s+/g, " ");
  if (billKeys(text).length) return null;
  const tokens = text.split(" ").filter(Boolean);
  if (tokens.length < 2) return null;
  const tries: [number, number][] = [
    [0, 2],
    [0, 1],
    [tokens.length - 2, tokens.length],
    [tokens.length - 1, tokens.length],
  ];
  for (const [from, to] of tries) {
    if (from < 0 || to - from >= tokens.length) continue;
    const number = tokens.slice(from, to).join(" ");
    const keys = billKeys(number).filter((k) => !k.abbr && knownNumberType(k));
    if (!keys.length) continue;
    const rest = [...tokens.slice(0, from), ...tokens.slice(to)].join(" ");
    if (prefixTsQuery(rest)) return { number, rest, keys };
  }
  return null;
}
