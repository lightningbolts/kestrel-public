// How a stored text-match score is labelled on related bills (finding W15, decision 0625).
/** Words too common to say whether two titles share a subject. */
const TITLE_STOP = new Set([
  "the", "and", "for", "with", "from", "that", "this", "into", "onto", "over", "under", "about",
  "certain", "require", "requiring", "relating", "concerning", "amend", "amending", "provide",
  "providing", "prohibit", "prohibiting", "allow", "allowing", "bill", "act", "code", "state",
]);

/** A title's content words, lowercased, with stop words and three-letter broad words ("tax") left out. */
function contentWords(title: string): Set<string> {
  return new Set(
    title
      .toLowerCase()
      .split(/[^a-z0-9]+/)
      .filter((w) => w.length > 3 && !TITLE_STOP.has(w)),
  );
}

/**
 * How a text-match score is labelled (finding W15). A stored score of 0.95 or more on two titles
 * that share no content word is "High overlap", never "100% shared text": the shared text is
 * boilerplate, not the same policy. A lower score keeps its percentage.
 */
export function overlapLabel(similarity: number, title: string, otherTitle: string): string {
  if (similarity >= 0.95 && title.trim() && otherTitle.trim()) {
    const a = contentWords(title);
    const b = contentWords(otherTitle);
    if (![...a].some((w) => b.has(w))) return "High overlap";
  }
  return `${Math.round(similarity * 100)}% shared text`;
}
