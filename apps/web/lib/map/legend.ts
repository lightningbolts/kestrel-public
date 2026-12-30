// The map legend's step labels (design spec "Geographic map"). A value on a step's upper edge
// falls in that step (binOf in modes.ts), so on a continuous scale, where a step starts at the
// last one's upper edge, every step after the first leaves its lower edge out and says so: "0 to
// 8", "Over 8 to 16" (UI test 2026-11-25, D-05). Whole counts start the next step one higher
// ("0 to 25", "26 to 50") and need no word. The words are Neon's (Gemini), applied verbatim.
import type { Bin } from "./modes";

export const LEGEND_WORDS = {
  first: "{lo} to {hi}",
  later: "Over {lo} to {hi}",
  same: "{hi}",
} as const;

/** Each bin with its legend label, written with `f`. */
export function binLabels(bins: Bin[], f: (v: number) => string): { bin: Bin; label: string }[] {
  return bins.map((bin, i) => {
    const lo = f(bin.lo);
    const hi = f(bin.hi);
    // The lower edge is shared with the step before, so a value there belongs to that step.
    const open = i > 0 && bins[i - 1]!.hi === bin.lo;
    const pattern = lo === hi ? LEGEND_WORDS.same : open ? LEGEND_WORDS.later : LEGEND_WORDS.first;
    return { bin, label: pattern.replace("{lo}", lo).replace("{hi}", hi) };
  });
}
