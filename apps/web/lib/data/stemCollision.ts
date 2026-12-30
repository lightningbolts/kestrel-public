// K-1040 (decision 0910): words whose English stem collides with another common word. Postgres
// stems both "housing" and "house" to `hous`, so a search for "housing" also finds bills that
// only say "house" (for example the subject "SPEAKER OF THE HOUSE"). The rule applies when the
// query contains the word `housing` and not `house`, `houses`, or `housed`; quotes, `or` and `-`
// no longer turn it off.
export const STEM_COLLISIONS = ["housing"] as const;

const BLOCKERS = ["house", "houses", "housed"] as const;

function hasWord(text: string, word: string): boolean {
  return new RegExp(`(?<![\\p{L}\\p{N}])${word}(?![\\p{L}\\p{N}])`, "iu").test(text);
}

/** True when the housing/house stem-collision check applies to the search query `q`. */
export function collides(q: string): boolean {
  const s = q.trim().slice(0, 200);
  if (!s) return false;
  return hasWord(s, "housing") && !BLOCKERS.some((w) => hasWord(s, w));
}

/** The fixed suffix in a stored topic key whose words collide with another stem (K-1045). */
export const TOPIC_COLLISION_MARKER = " [housing is not house]";

/**
 * The key stored in ml.bill_topic_counts.query for a topic's words (K-1045, decision 0916): the
 * words themselves, plus a fixed marker when the words collide, so a row counted before the
 * collision rule is not mistaken for a current count. The job's topic_key uses the same marker.
 */
export function topicKey(query: string): string {
  return collides(query) ? `${query}${TOPIC_COLLISION_MARKER}` : query;
}

/**
 * The extra condition for bill alias `alias` matching the tsquery expression `query` when
 * `collides(q)` is true: a bill that says house, houses or housed in its title, description or
 * subjects must still match the rewritten text with those words replaced. It stays inside a
 * `case` so Postgres can walk the list's index and estimate instead of reading every stem match
 * (decision 0910).
 */
export function stemCollisionCondition(alias: string, query: string): string {
  const text = `concat_ws(' ', ${alias}.title, ${alias}.description, core.subjects_text(${alias}.subjects))`;
  const all = `concat_ws(' ', ${alias}.identifier, ${alias}.title, ${alias}.description, core.subjects_text(${alias}.subjects))`;
  return `(case when ${text} ~* '\\mhouse[sd]?\\M'
          then to_tsvector('english', regexp_replace(${all}, '\\mhouse[sd]?\\M', 'xhousex', 'gi')) @@ ${query}
          else true end)`;
}

/**
 * Whether bill `alias`'s short title matches the search `q`, whose tsquery expression is `query`.
 * bills.search leaves the short title out, so when the rule applies the short title is tested on its
 * own words: the official title may say "Speaker of the House" while the short title says housing.
 */
export function shortTitleMatch(alias: string, q: string, query: string): string {
  const text = `coalesce(${alias}.short_title, '')`;
  const own = collides(q) ? `regexp_replace(${text}, '\\mhouse[sd]?\\M', 'xhousex', 'gi')` : text;
  return `to_tsvector('english', ${own}) @@ ${query}`;
}
