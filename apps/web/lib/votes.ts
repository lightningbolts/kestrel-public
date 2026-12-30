// Vote arithmetic for the votes panel (spec section 15, "Derived values").
import type { Vote } from "@/lib/data/bills";
import { PARTY_GROUPS, partyKey, type PartyKey } from "@/lib/party";

export type Tally = { aye: number; nay: number; other: number; total: number; fromCasts: boolean };

const SIGNATURES = new Set(["do_pass", "do_not_pass", "without_recommendation", "refer"]);

/**
 * A cast, or a count of casts with one position and party (lib/data/bills CastCount, K-411): the
 * arithmetic below reads `n` as the number of casts the row stands for, one when it is absent.
 */
export type Counted = { position: string; party: string | null; n?: number };

/** How many casts the rows stand for, with `position` when given. */
export function castsIn(casts: readonly Counted[], position?: string): number {
  let sum = 0;
  for (const c of casts) if (position === undefined || c.position === position) sum += c.n ?? 1;
  return sum;
}

export function isReport(vote: Vote, casts: readonly Counted[]): boolean {
  return vote.recordKind === "committee_report" || casts.some((c) => SIGNATURES.has(c.position));
}

export function tally(vote: Vote, casts: readonly Counted[]): Tally {
  const total = castsIn(casts);
  if (total > 0) {
    const aye = castsIn(casts, "aye");
    const nay = castsIn(casts, "nay");
    return { aye, nay, other: total - aye - nay, total, fromCasts: true };
  }
  return reportedTally(vote.reportedCounts);
}

/** The official totals, for a roll call stored with counts but no named casts. */
export function reportedTally(counts: Record<string, unknown> | null | undefined): Tally {
  const r = (counts ?? {}) as Record<string, number | string | null>;
  const aye = Number(r["aye"] ?? r["yes"] ?? r["yea"] ?? 0);
  const nay = Number(r["nay"] ?? r["no"] ?? 0);
  const other = Object.entries(r)
    .filter(([k]) => !["aye", "yes", "yea", "nay", "no"].includes(k))
    .reduce((s, [, v]) => s + Number(v || 0), 0);
  return { aye, nay, other, total: aye + nay + other, fromCasts: false };
}

/**
 * The Aye and Nay a floor vote list shows and sorts by: the counted casts when any are stored, else
 * the chamber's printed totals. The same order as `tally`, for a row that carries only its counts.
 */
export function shownTally(v: { aye: number; nay: number; casts: number; reportedCounts: Record<string, unknown> | null }): { aye: number; nay: number } {
  if (v.casts > 0) return { aye: v.aye, nay: v.nay };
  const { aye, nay } = reportedTally(v.reportedCounts);
  return { aye, nay };
}

/** Ayes needed, and the sentence that explains it, or null when the rule is not known. */
export function needed(vote: Vote, t: Tally): { needed: number; why: string } | null {
  const voting = t.aye + t.nay;
  const seats = vote.chamberSeats;
  switch (vote.threshold) {
    case "majority_elected":
      return seats ? { needed: Math.floor(seats / 2) + 1, why: `a majority of the ${seats} members elected` } : null;
    case "majority_voting":
      return { needed: Math.floor(voting / 2) + 1, why: `a majority of the ${voting} members voting` };
    case "majority_committee":
      return t.total ? { needed: Math.floor(t.total / 2) + 1, why: `a majority of the ${t.total} committee members` } : null;
    case "two_thirds_elected":
      return seats ? { needed: Math.ceil((2 * seats) / 3), why: `two thirds of the ${seats} members elected` } : null;
    case "two_thirds_present":
      return t.total ? { needed: Math.ceil((2 * (t.aye + t.nay)) / 3), why: `two thirds of the members present and voting` } : null;
    case "three_fifths_elected":
      return seats ? { needed: Math.ceil((3 * seats) / 5), why: `three fifths of the ${seats} members elected` } : null;
    case "sixty_percent_voting":
      return { needed: Math.ceil(0.6 * voting), why: `60 percent of the ${voting} members voting` };
    default:
      return null;
  }
}

export type PartyRow = { key: PartyKey | "none"; name: string; aye: number; nay: number; other: number };

/** Votes by party. A cast with no party (no member matched it, or the member's party is not
 * stored) is counted as "Not matched", never as an independent (K-220, decision 0300). */
export function partyTable(casts: readonly Counted[]): PartyRow[] {
  const row = (key: PartyRow["key"], name: string, mine: readonly Counted[]): PartyRow => {
    const aye = castsIn(mine, "aye");
    const nay = castsIn(mine, "nay");
    return { key, name, aye, nay, other: castsIn(mine) - aye - nay };
  };
  const known = casts.filter((c) => c.party);
  return [
    ...PARTY_GROUPS.map((g) => row(g.key, g.name, known.filter((c) => partyKey(c.party) === g.key))),
    row("none", "Not matched", casts.filter((c) => !c.party)),
  ].filter((r) => r.aye + r.nay + r.other > 0);
}

/**
 * The sentence after "N ayes were needed": how far the ayes cleared or missed the line (design
 * spec section 5). 57 ayes over a line of 50 cleared it by 7 (decision 0078).
 */
export function marginSentence(margin: number | null): string {
  if (margin === null) return "";
  if (margin > 0) return `The motion cleared that line by ${margin}.`;
  if (margin === 0) return "The motion met that line exactly.";
  return `The motion fell short by ${-margin}.`;
}
