// Plain-words definitions for the short forms a first-time reader meets on a bill page (K-940,
// decision 0841): Washington's version prefixes (ESSB 5001, E2SHB 1234) and the stage names. They
// become <abbr title="..."> in components/Define.tsx, so touch, keyboard, and screen-reader users
// get the same words a mouse's tooltip would give. Pure, so a server page and a test read the same.

const TYPES: Record<string, string> = {
  HB: "House Bill",
  SB: "Senate Bill",
  HJM: "House Joint Memorial",
  SJM: "Senate Joint Memorial",
  HJR: "House Joint Resolution",
  SJR: "Senate Joint Resolution",
  HCR: "House Concurrent Resolution",
  SCR: "Senate Concurrent Resolution",
  HR: "House Resolution",
  SR: "Senate Resolution",
};

const NUMBER_WORD: Record<string, string> = { "2": "Second", "3": "Third", "4": "Fourth", "5": "Fifth", "6": "Sixth", "7": "Seventh", "8": "Eighth", "9": "Ninth" };

// The prefix grammar of lib/identifiers.ts: an optional Engrossed mark, an optional Substitute mark
// (with its ordinal), then the bill type.
const PREFIXED = new RegExp(`^((?:([2-9]?)E)?(?:([2-9]?)S)?)(${Object.keys(TYPES).join("|")})$`);

export type VersionPrefix = { prefix: string; type: string; meaning: string };

/**
 * What a Washington version prefix means, for the bill number's first word ("ESSB" of "ESSB 5001"):
 * "Engrossed Substitute Senate Bill". Null for a number with no prefix ("HB"), and for any word
 * this does not recognize. A prefix names a version of the bill; the bill is the same (rule 6).
 */
export function describePrefix(word: string): VersionPrefix | null {
  const m = PREFIXED.exec(word.trim().toUpperCase());
  if (!m || !m[1]) return null;
  const [, prefix, engrossedOrdinal, substituteOrdinal, type] = m;
  const parts: string[] = [];
  if (prefix!.includes("E")) parts.push(engrossedOrdinal ? `${NUMBER_WORD[engrossedOrdinal]} engrossed` : "Engrossed");
  if (prefix!.endsWith("S")) parts.push(substituteOrdinal ? `${NUMBER_WORD[substituteOrdinal]} substitute` : "Substitute");
  const lead = parts.join(" ");
  return { prefix: prefix!, type: type!, meaning: `${lead} ${TYPES[type!]}` };
}

/** "ESSB 5001" split into its first word and the rest, when the first word is a version prefix. */
export function splitPrefixed(label: string): { word: string; rest: string; meaning: string } | null {
  const m = /^([A-Za-z0-9]+)(\s.*)?$/.exec(label.trim());
  if (!m) return null;
  const d = describePrefix(m[1]!);
  return d ? { word: m[1]!, rest: m[2] ?? "", meaning: `${d.meaning}: a version of the bill, not a different bill.` } : null;
}
