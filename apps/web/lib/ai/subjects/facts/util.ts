// Shared pieces of the subject facts builders (K-726). A fact is one line the model may use and
// the panel may link to its page (plan 3.2); the text is the same lines as a compact block. Small
// on purpose: the block is at most about 6,000 characters, so a prompt stays cheap and a long
// bill list never crowds out the rest.
import { PARTY_GROUPS, partyKey } from "@/lib/party";
import type { SubjectFact } from "../presets";

/** The most characters a facts block carries, well under presets.ts FACTS_CAP (plan 3.1). */
export const FACTS_TEXT_MAX = 6_000;

/** One fact line, with an optional link to the Kestrel page behind it. */
export function fact(kind: string, text: string, href?: string): SubjectFact {
  return href ? { kind, text, href } : { kind, text };
}

/**
 * The block's text and the fact list it was written from. Facts are added until the text reaches
 * `max`, so the list the panel links always matches the text the model saw.
 */
export function assemble(
  header: string,
  facts: readonly SubjectFact[],
  max = FACTS_TEXT_MAX,
): { text: string; facts: SubjectFact[] } {
  const kept: SubjectFact[] = [];
  let text = header.slice(0, max);
  for (const f of facts) {
    const line = `\n- ${f.text}`;
    if (text.length + line.length > max) break;
    text += line;
    kept.push(f);
  }
  return { text, facts: kept };
}

/** The newest of the given dates as an ISO instant, or null when none is given. */
export function newestIso(...dates: (Date | string | null | undefined)[]): string | null {
  let best: number | null = null;
  let out: string | null = null;
  for (const value of dates) {
    if (value === null || value === undefined || value === "") continue;
    const date = value instanceof Date ? value : new Date(value);
    const time = date.getTime();
    if (Number.isNaN(time)) continue;
    if (best === null || time > best) {
      best = time;
      out = date.toISOString();
    }
  }
  return out;
}

/** A stored date (YYYY-MM-DD) as an ISO instant at midnight UTC, or null. */
export function dayIso(day: string | null | undefined): string | null {
  return day ? newestIso(`${day.slice(0, 10)}T00:00:00.000Z`) : null;
}

/** Aye and Nay (rule 9), with the other stored positions as words. */
export function positionWord(position: string): string {
  if (position === "aye") return "Aye";
  if (position === "nay") return "Nay";
  return position.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** A committee role as the page writes it. */
const ROLE_WORDS: Record<string, string> = {
  chair: "Chair",
  vice_chair: "Vice chair",
  ranking: "Ranking member",
  assistant_ranking: "Assistant ranking member",
  member: "Member",
};

export function roleWord(role: string): string {
  return ROLE_WORDS[role] ?? role;
}

/** Parties in the page's order, each with how many people it has. */
export function partyCounts(people: readonly { party: string | null }[]): { key: string; name: string; n: number }[] {
  const counts = new Map<string, number>();
  for (const p of people) {
    const key = p.party ? partyKey(p.party) : "none";
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const order = ["dem", "rep", "ind", "none"];
  return [...counts]
    .map(([key, n]) => ({
      key,
      name: key === "none" ? "No party" : (PARTY_GROUPS.find((g) => g.key === key)?.name ?? "Independents"),
      n,
    }))
    .sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
}

/** "Democrats: 5, Republicans: 4" for a party count. */
export function partyCountList(people: readonly { party: string | null }[]): string {
  const counts = partyCounts(people);
  if (counts.length === 0) return "none recorded";
  return counts.map((c) => `${c.name}: ${c.n}`).join(", ");
}

/** A number with thousands separators. */
export function countText(n: number): string {
  return Math.round(n).toLocaleString("en-US");
}

/** The most characters of one quoted title, description, or name a facts line keeps. */
export const CLEAN_MAX = 160;

/**
 * A single-sentence quote of untrusted text with whitespace collapsed, for a facts line, cut at
 * `max` characters with an ellipsis. A long federal bill title or agenda description cannot crowd
 * the rest of the block out (K-726 review).
 */
export function clean(text: string | null | undefined, max = CLEAN_MAX): string {
  const s = (text ?? "").replace(/\s+/g, " ").trim();
  if (s.length <= max) return s;
  return `${s.slice(0, Math.max(0, max - 1)).trimEnd()}…`;
}
