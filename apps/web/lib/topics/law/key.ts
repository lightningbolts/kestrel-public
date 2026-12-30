// The name a topic's law is stored under (K-1082): what was searched for, whatever order the words
// came in, so "tax and housing" and "housing and tax" are one comparison. Null when it cannot be one.
export function lawKey(parts: readonly { label: string }[]): string | null {
  const labels = [...new Set(parts.map((p) => p.label.toLowerCase().replace(/\s+/g, " ").trim()).filter(Boolean))].sort();
  const key = labels.join(" + ");
  return key && key.length <= 200 ? key : null;
}

type Part = { label: string; terms: readonly string[]; headings: readonly string[]; curated: boolean };

/**
 * What a planning call needs beyond the reader's own words (K-1180). "AI" alone was refused by a small
 * model: it goes with the meaning the page already searched by, and with the words that find it in the
 * codes. The words join the plan's own only for one topic, since "AI in hiring" is not all of hiring.
 */
export function lawTopic(topic: { raw: string; abbrs: readonly string[]; parts: readonly Part[]; headings: string; bills: string }): { label: string; meaning?: string; headingsQuery: string; billsQuery: string; terms: string[] } {
  const known = topic.parts.filter((p) => p.curated);
  const meaning = known.map((p) => {
    const seen = new Set([p.label.toLowerCase()]);
    const also: string[] = [];
    for (const term of [...p.terms, ...p.headings]) {
      const k = term.toLowerCase();
      if (seen.has(k)) continue;
      seen.add(k);
      also.push(term);
    }
    return also.length ? `${p.label} (also: ${also.join(", ")})` : p.label;
  }).join("; ");
  return {
    label: lawLabel(topic),
    ...(meaning ? { meaning } : {}),
    headingsQuery: topic.headings,
    billsQuery: topic.bills,
    terms: topic.parts.length === 1 && known.length === 1 ? known[0]!.headings.map((t) => t.toLowerCase()) : [],
  };
}

/** The topic as the reader wrote it, for the model and the page; its parts when a place was named too. */
export function lawLabel(topic: { raw: string; abbrs: readonly string[]; parts: readonly { label: string }[] }): string {
  return topic.abbrs.length === 0 ? topic.raw : topic.parts.map((p) => p.label).join(" ");
}
