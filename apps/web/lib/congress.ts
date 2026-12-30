// How Kestrel names Congress (decision 0396): the legislature is "Congress", and one Congress is
// "119th Congress". Every page names it through here, not with its own inline form.

import { STATE_NAMES } from "@/lib/fips";

export const CONGRESS = "Congress";

/** True for the federal legislature: abbreviation "us" or jurisdiction kind "federal". */
export function isCongress(j: { abbr?: string | null; kind?: string | null }): boolean {
  return j.abbr === "us" || j.kind === "federal";
}

/** A legislature's name: "Congress" for the federal one, the jurisdiction's own name otherwise. */
export function legislatureName(j: { abbr?: string | null; kind?: string | null; name?: string | null }, fallback = ""): string {
  return isCongress(j) ? CONGRESS : (j.name ?? fallback);
}

/** "1st", "2nd", "3rd", "11th", "112th", "119th". */
export function ordinal(n: number): string {
  const tens = n % 100;
  const suffix = tens >= 11 && tens <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
  return `${n}${suffix}`;
}

/** "119th Congress" for 119 or "119"; null for anything that is not a whole number. */
export function congressName(n: number | string): string | null {
  const num = typeof n === "number" ? n : /^\d{1,3}$/.test(n.trim()) ? Number(n.trim()) : NaN;
  return Number.isInteger(num) && num > 0 ? `${ordinal(num)} ${CONGRESS}` : null;
}

/**
 * The place a legislature serves, as prose names it: "the United States" for Congress, "the
 * District of Columbia" for D.C., the jurisdiction's own name otherwise ("How a bill becomes law
 * in the United States", "Washington"). Decision 0406.
 */
export function placeName(j: { abbr?: string | null; kind?: string | null; name?: string | null }, fallback = ""): string {
  if (isCongress(j)) return "the United States";
  if ((j.abbr ?? "").toLowerCase() === "dc") return "the District of Columbia";
  const abbr = (j.abbr ?? "").toLowerCase();
  return j.name ?? (Object.hasOwn(STATE_NAMES, abbr) ? STATE_NAMES[abbr]! : fallback);
}

/** The same place as a label, for a crumb or a menu: "Congress", "District of Columbia", "Arizona". */
export function placeLabel(j: { abbr?: string | null; kind?: string | null; name?: string | null }): string {
  if (isCongress(j)) return CONGRESS;
  const abbr = (j.abbr ?? "").toLowerCase();
  return j.name ?? (Object.hasOwn(STATE_NAMES, abbr) ? STATE_NAMES[abbr]! : abbr.toUpperCase());
}
