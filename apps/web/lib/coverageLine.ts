// The home page's count of the legislatures Kestrel covers (K-322, copy C-6 by Neon (Gemini),
// applied verbatim). D.C. and Puerto Rico are not states, so the full set names them.
import { formatCount } from "@/lib/format";

/** "53 legislatures (50 states, D.C., Puerto Rico, and Congress)" when all are loaded, else
 * "{n} state legislatures and Congress", singular for one and without Congress when it is not loaded. */
export function coverageLine(loaded: { abbr: string; kind: string }[]): string {
  const congress = loaded.some((l) => l.kind === "federal");
  const others = loaded.filter((l) => l.kind !== "federal");
  const states = others.filter((l) => l.kind === "state").length;
  const has = (abbr: string) => others.some((l) => l.abbr === abbr);
  if (congress && states === 50 && has("dc") && has("pr") && others.length === 52) {
    return `${formatCount(loaded.length)} legislatures (50 states, D.C., Puerto Rico, and Congress)`;
  }
  const n = others.length;
  return `${formatCount(n)} state ${n === 1 ? "legislature" : "legislatures"}${congress ? " and Congress" : ""}`;
}
