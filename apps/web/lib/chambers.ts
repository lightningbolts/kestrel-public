// Chamber and district names as the reader sees them (decision 0124). Every state screen names a
// chamber by its own name from core.chambers.name: the House in Washington, the Assembly in
// California, the House of Delegates in Virginia, Maryland, and West Virginia, the Legislature in
// Nebraska. An at-large seat (district code "AL", or "AK-AL" for the U.S. House) reads "At large",
// never "District AL". Congress-only words ("U.S. House", "U.S. Senate") stay where they are.

import { ordinal } from "@/lib/congress";
import { STATE_NAMES } from "@/lib/fips";

export type Side = "lower" | "upper";

/**
 * The lower-chamber label when the legislatures in view name it three or more ways, or when none is
 * chosen (the whole country). Every lower chamber is a House or an Assembly (Neon).
 */
export const MIXED_LOWER = "House / Assembly";
/** The upper-chamber label when none is named: every bicameral upper chamber is the Senate. */
export const MIXED_UPPER = "Senate";
/** An at-large seat's district. */
export const AT_LARGE = "At large";

/** A chamber's name as a label: "House" for "House of Representatives", any other name as it is. */
export function chamberShortName(name: string): string {
  const n = name.trim();
  return /^house of representatives$/i.test(n) ? "House" : n;
}

/**
 * One side's label for the legislatures in view: the one name they share ("Assembly"), two names
 * joined ("House / Assembly"), or the mixed label for none or three or more. Both sides come from
 * here, so a filter never puts a generic word beside a named chamber (F-05).
 */
export function sideLabel(names: Iterable<string | null | undefined>, side: Side): string {
  const distinct = [...new Set([...names].filter((n): n is string => !!n && !!n.trim()).map(chamberShortName))];
  if (distinct.length === 1) return distinct[0]!;
  if (distinct.length === 2) return distinct.join(" / ");
  return side === "lower" ? MIXED_LOWER : MIXED_UPPER;
}

/** Both sides' labels for the legislatures in view, from each one's chamber names by side. */
export function sideLabels(
  legislatures: Iterable<{ chamberNames?: { lower?: string | null; upper?: string | null } | null }>,
): Record<Side, string> {
  const list = [...legislatures];
  return {
    lower: sideLabel(list.map((l) => l.chamberNames?.lower), "lower"),
    upper: sideLabel(list.map((l) => l.chamberNames?.upper), "upper"),
  };
}

/** True for an at-large seat: "AL", "AK-AL", or a source's "At Large". */
export function isAtLarge(code: string | null | undefined): boolean {
  return !!code && /^(?:[A-Z]{2}-)?(?:AL|at[- ]?large)$/i.test(code.trim());
}

/** The seat part of a U.S. House code: "7" for "WA-7", "AL" for "AK-AL". */
export function congressSeat(code: string): string {
  return /^[A-Z]{2}-(.+)$/i.exec(code)?.[1] ?? code;
}

/** The state of a U.S. House code: "California" for "CA-33", null for a code with no known state. */
export function congressState(code: string): string | null {
  const abbr = /^([A-Z]{2})-/i.exec(code.trim())?.[1]?.toLowerCase();
  return abbr && Object.hasOwn(STATE_NAMES, abbr) ? STATE_NAMES[abbr]! : null;
}

/**
 * A member's district on a card or member page: "District 34" or "At large" for a state seat; for
 * the U.S. House the state with the seat, "California's 33rd Congressional District" or "Alaska,
 * at large" (decision 0407), and "Congressional District 7" or "At large" when the code names no
 * state.
 */
export function districtLabel(kind: string | null | undefined, code: string): string {
  if (kind === "congress") {
    const state = congressState(code);
    const seat = congressSeat(code);
    if (state) {
      if (isAtLarge(code)) return `${state}, at large`;
      if (/^\d+$/.test(seat)) return `${state}'s ${ordinal(Number(seat))} Congressional District`;
    }
  }
  if (isAtLarge(code)) return AT_LARGE;
  if (kind === "congress") return `Congressional District ${congressSeat(code)}`;
  return `District ${code}`;
}

/**
 * The district inside a line of words, as in a search result's "Representative, at large,
 * Alaska": "District 34", "at large", "Congressional District 7", "at-large congressional district".
 */
export function districtInLine(kind: string | null | undefined, code: string): string {
  if (kind === "congress") return isAtLarge(code) ? "at-large congressional district" : `Congressional District ${congressSeat(code)}`;
  return isAtLarge(code) ? "at large" : `District ${code}`;
}

/**
 * The district in a member's name suffix (design spec section 4, "Name link"; decision 0396): the
 * state seat's code ("15"), the U.S. House state and seat ("WA-9", "AK-AL"), or a U.S. senator's
 * state ("WA", from the seat label "WA, class 1"). Null when the record has none.
 */
export function suffixDistrict(m: { kind?: string | null; district?: string | null; seatLabel?: string | null }): string | null {
  if (m.kind === "us-senate") {
    const state = /^([A-Za-z]{2})(?:,|$)/.exec((m.seatLabel ?? m.district ?? "").trim())?.[1];
    return state ? state.toUpperCase() : null;
  }
  if (m.kind === "congress") return m.district ? m.district.toUpperCase() : null;
  return m.district ?? null;
}

/** The U.S. House seat on "Your legislators": "Congressional District 7." or "At-large congressional district." */
export function congressLine(code: string): string {
  const words = districtInLine("congress", code);
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}.`;
}

/** One chamber's seat in a heading: "Assembly District 12", or "Assembly at large". */
export function seatHeading(chamberName: string, code: string): string {
  const chamber = chamberShortName(chamberName);
  return isAtLarge(code) ? `${chamber} at large` : `${chamber} District ${code}`;
}

/**
 * The district as the source stores it, short enough for a heading: "Merrimack 18" from "New
 * Hampshire State House District Merrimack 18", or "34" from "Washington State House District 34".
 * A code with no name keeps the code (K-605, finding F18).
 */
export function districtDisplayName(name: string | null | undefined, code: string): string {
  const found = name?.trim();
  if (!found) return code;
  const after = /\bDistrict\s+(.+)$/i.exec(found)?.[1]?.trim();
  return after || found;
}

/**
 * The "Your legislators" heading: "California Senate District 5, Assembly District 12", each seat
 * under its chamber's own name, or "Washington Legislative District 34" when both chambers share
 * the district. `districtNames` maps "kind:code" to the district's stored name, so a New Hampshire
 * seat reads "House District Merrimack 18" rather than "House District 618" (finding F18).
 */
export function districtsHeading(
  choice: { districts: readonly { kind: string; code: string }[] },
  stateName: string,
  chamberNames: Partial<Record<Side, string>>,
  districtNames?: Partial<Record<string, string | null>>,
): string {
  const lower = choice.districts.find((d) => d.kind === "lower")?.code;
  const upper = choice.districts.find((d) => d.kind === "upper")?.code;
  const named = (kind: string, code: string) => districtDisplayName(districtNames?.[`${kind}:${code}`], code);
  if (lower && upper && lower === upper && !isAtLarge(lower)) return `${stateName} Legislative District ${named("lower", lower)}`;
  const parts = [
    upper ? seatHeading(chamberNames.upper ?? MIXED_UPPER, named("upper", upper)) : null,
    lower ? seatHeading(chamberNames.lower ?? MIXED_LOWER, named("lower", lower)) : null,
  ].filter(Boolean);
  return parts.length ? `${stateName} ${parts.join(", ")}` : stateName;
}
