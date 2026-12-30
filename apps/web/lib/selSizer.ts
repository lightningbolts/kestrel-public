// The labels a select's hidden sizer renders (design spec section 10, "Stable layout"): the select
// reserves the width of its longest option so a choice never moves the page. Rendering every
// option to find that width sent hundreds of hidden spans on a long list (the committees filter);
// the few longest labels by length size it the same (K-325, decision 0398). More than one is kept
// because a label with more letters is not always wider in a proportional font.
export const SIZER_KEEP = 3;

/** Approximate proportional glyph width so wide-letter labels are not outranked by narrow ones. */
function approxWidth(s: string): number {
  let w = 0;
  for (const ch of s) {
    if ("WMmw".includes(ch)) w += 1.45;
    else if ("ABCDEFGHKNOPQRSTUVXYZ".includes(ch)) w += 1.15;
    else if ("iltfrjI1.,:;!'| ".includes(ch)) w += 0.55;
    else w += 1;
  }
  return w;
}

export function sizerLabels(labels: string[], keep = SIZER_KEEP): string[] {
  const unique = [...new Set(labels)];
  if (unique.length <= keep) return unique;
  const longest = new Set([...unique].sort((a, b) => approxWidth(b) - approxWidth(a) || b.length - a.length).slice(0, keep));
  return unique.filter((l) => longest.has(l));
}
