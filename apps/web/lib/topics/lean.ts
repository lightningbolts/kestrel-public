// Which party a topic's bills come from in each legislature (K-1080, decision 0938), from the first
// sponsor's party. Pure: no database, no React. It says who sponsors the bills, never which way a bill
// goes, so no word here says for, against, left or right.
import type { PartyRow } from "@/lib/data/topicPeople";

export type LeanKey = "dem" | "dem-some" | "even" | "rep-some" | "rep" | "few";
export type Lean = { key: LeanKey; label: string; shade: string; swatch: string };

/** Fewer bills than this with a Democratic or Republican first sponsor say nothing about a legislature. */
export const LEAN_MIN = 5;

/** From most Democratic to most Republican, then the ones with too few bills. */
export const LEANS: readonly Lean[] = [
  { key: "dem", label: "Mostly Democratic", shade: "dem", swatch: "party-dem" },
  { key: "dem-some", label: "More Democratic", shade: "dem-pale", swatch: "party-dem-pale" },
  { key: "even", label: "Close to even", shade: "even", swatch: "party-even" },
  { key: "rep-some", label: "More Republican", shade: "rep-pale", swatch: "party-rep-pale" },
  { key: "rep", label: "Mostly Republican", shade: "rep", swatch: "party-rep" },
  { key: "few", label: "Too few bills", shade: "none", swatch: "topic-unread" },
];

/** Mostly is three in four or more; close to even is 45 to 55 in 100. */
export function leanOf(r: Pick<PartyRow, "dem" | "rep">): Lean {
  const known = r.dem + r.rep;
  const share = known ? r.dem / known : 0;
  const key: LeanKey =
    known < LEAN_MIN ? "few" : share >= 0.75 ? "dem" : share > 0.55 ? "dem-some" : share >= 0.45 ? "even" : share > 0.25 ? "rep-some" : "rep";
  return LEANS.find((l) => l.key === key)!;
}

export type LeanGroup = { lean: Lean; rows: PartyRow[] };

/** The legislatures alike in lean, in the order of LEANS; a group's rows are by name. */
export function leanGroups(rows: readonly PartyRow[]): LeanGroup[] {
  return LEANS.map((lean) => ({
    lean,
    rows: rows.filter((r) => leanOf(r).key === lean.key).sort((a, b) => a.name.localeCompare(b.name)),
  })).filter((g) => g.rows.length > 0);
}
