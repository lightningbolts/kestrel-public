// A topic compared by policy (K-1070, decision 0934): for each policy, the answers a state's law can
// give, from least to most restrictive, and one reading of each state's law with its source. Pure: no
// database, no React. A state with no reading is "not read" and never counts as having no rule.
import { ABORTION } from "./readings/abortion";
import type { Blank } from "./blank";
import type { GapInfo } from "./law/plan";

/** Steps of one scale, or k1 to k5 for answers that are kinds, none more than another (K-1183). */
export type Shade = "none" | "s1" | "s2" | "s3" | "s4" | "k1" | "k2" | "k3" | "k4" | "k5";

export type Answer = {
  key: string;
  /** The answer as a heading and a map key: "6 to 12 weeks". */
  label: string;
  /** The answer after a count of states: "ban it from 6 to 12 weeks". */
  short: string;
  shade: Shade;
  /** The value that says no more than the answer itself, left out where the answer is the heading. */
  plain?: string;
};

/** Where a reading comes from: a section Kestrel holds, the state's own site, a named report, a court, or a state's other answers. */
export type ReadFrom = "code" | "official" | "crs" | "kff" | "court" | "average";

export type Reading = {
  abbr: string;
  answer: string;
  /** The state's own detail within the answer: "12 weeks". */
  value: string;
  cite: string;
  from: ReadFrom;
  url?: string;
  /** Words of the law the reading rests on, checked against the source. */
  quote?: string;
  note?: string;
  /** Set where the law gives several of a question's answers: each with its own words (K-1208). */
  each?: readonly { answer: string; label: string; value: string; cite: string; quote: string; note?: string }[];
};

/** A rule shown beside a state's general answer, or in its place, because it covers only some, starts later or was replaced (K-1221). */
export type OtherRule = { lead: string; answer: string; label: string; value: string; cite: string; quote: string; limit?: string };

/** One other rule as a line of plain words: "For insurers: $50". */
export const otherText = (o: OtherRule): string => `${o.lead}: ${o.value}`;

/** The key of a state whose law gives several of the answers to one question (K-1208, K-1212). */
export const SEVERAL = "several";

export type Policy = {
  key: string;
  label: string;
  question: string;
  help: string;
  /** Least to most, unless `kinds`. */
  answers: readonly Answer[];
  /** The answers are different kinds of rule, with no order among them. */
  kinds?: true;
  readings: readonly Reading[];
  /** The search of bills on this question (K-1205); absent when only the whole topic's is known. */
  bills?: string;
  /** Whether most states sampled had law on it when it was chosen, or few did while many legislatures had bills (K-1205). */
  standing?: "settled" | "emerging";
  /** States whose abortion sections were read and hold no such rule. */
  noneFound?: readonly string[];
  /** States whose law was searched, with no section found that answers this (K-1082). Never "no rule". */
  notFound?: readonly string[];
  /** States whose code Kestrel does not yet hold (K-1230). */
  unloaded?: readonly string[];
  /** Of those, why each has no answer, where that was kept (K-1185). */
  why?: Readonly<Record<string, GapInfo>>;
  /** Rules for some, from a later date, or replaced: shown, never counted as the state's rule (K-1221). */
  others?: Readonly<Record<string, readonly OtherRule[]>>;
};

export type PolicyTopic = {
  /** The concept these policies belong to (lib/topics/concepts.ts). */
  concept: string;
  name: string;
  readOn: string;
  policies: readonly Policy[];
  /** Read by a reader's own model (K-1082), and by which; absent for readings kept in the repo. */
  generated?: { models: readonly string[]; read: number; held: number; /** Read before each answer was looked at twice (K-1185). */ unchecked?: true; /** Verified under an earlier format before scope/date checks (K-1221). */ older?: true };
};

/** The reports a reading may name when Kestrel has not read the section itself. */
export const REPORTS = {
  crs: { name: "Congressional Research Service, R47595", asOf: "2026-09-01", url: "https://www.congress.gov/crs-product/R47595" },
  kff: { name: "KFF", asOf: "2026-11-16", url: "https://www.kff.org/womens-health-policy/abortion-in-the-u-s-dashboard/" },
} as const;

export const POLICY_TOPICS: readonly PolicyTopic[] = [ABORTION];

/** The policies for a search that is one topic Kestrel has read the law on, or null. */
export function policyTopic(parts: readonly { key?: string | null }[]): PolicyTopic | null {
  if (parts.length !== 1) return null;
  return POLICY_TOPICS.find((t) => t.concept === parts[0]!.key) ?? null;
}

/** Why a state has no answer to a policy. */
export const blankOf = (policy: Policy, abbr: string): Blank =>
  policy.why?.[abbr]?.why ?? (policy.notFound?.includes(abbr) ? "searched" : policy.unloaded?.includes(abbr) ? "unloaded" : "unread");

/** One state's answer to one policy; `answer` is null when the state's law has not been read. */
export type StateAnswer = { abbr: string; answer: Answer | null; reading: Reading | null };

export function stateAnswer(policy: Policy, abbr: string): StateAnswer {
  const reading = policy.readings.find((r) => r.abbr === abbr) ?? null;
  const key = reading?.answer ?? (policy.noneFound?.includes(abbr) ? "none" : null);
  return { abbr, answer: policy.answers.find((a) => a.key === key) ?? null, reading };
}

/**
 * What a state's law may say where its readings differed (K-1212): "Bans and/or Limits, or none of these".
 * More than one may be right.
 * Always beside the word Unconfirmed; it is in no count, share or shade. "" with nothing to tell.
 */
export function possible(policy: Policy, abbr: string): string {
  const why = policy.why?.[abbr];
  if (why?.why !== "unsettled") return "";
  const labels = (why.maybe ?? []).flatMap((key) => policy.answers.find((a) => a.key === key)?.label ?? []);
  return labels.length === 0 ? "" : `${[labels.slice(0, -1).join(", "), labels.at(-1)].filter(Boolean).join(" and/or ")}${why.orNone ? `${labels.length > 1 ? "," : ""} or none of these` : ""}`;
}

export type AnswerGroup = { answer: Answer | null; states: string[]; /** Without an answer: why. */ blank?: Blank };

/** The answers in the order they are read: the most first, and last the group of states with more than one; kinds as given. */
export const inOrder = (policy: Policy): Answer[] =>
  policy.kinds ? [...policy.answers] : [...policy.answers.filter((a) => a.key !== SEVERAL).reverse(), ...policy.answers.filter((a) => a.key === SEVERAL)];

/** The states under each answer, the most first (kinds: as given), each group by name; the unread are last. */
export function groups(policy: Policy, states: readonly { abbr: string; name: string }[]): AnswerGroup[] {
  const sorted = [...states].sort((a, b) => a.name.localeCompare(b.name));
  const of = (key: string) => sorted.filter((s) => stateAnswer(policy, s.abbr).answer?.key === key).map((s) => s.abbr);
  const none = sorted.filter((s) => !stateAnswer(policy, s.abbr).answer).map((s) => s.abbr);
  return [
    ...inOrder(policy).map((answer) => ({ answer, states: of(answer.key) })),
    ...(["unsettled", "doubtful", "dated", "narrow", "none", "nothing", "searched", "unread", "unloaded"] as const).map((blank) => ({ answer: null, states: none.filter((abbr) => blankOf(policy, abbr) === blank), blank })),
  ].filter((g) => g.states.length > 0);
}

/** Every answer with all the states whose law gives it, alone or beside others, in the order of the groups (K-1208). */
export function counted(policy: Policy, by: readonly AnswerGroup[]): { answer: Answer; states: string[] }[] {
  const all = by.flatMap((g) => (g.answer ? g.states : []));
  return inOrder(policy).map((answer) => ({ answer, states: all.filter((abbr) => {
    const { answer: own, reading } = stateAnswer(policy, abbr);
    return own?.key === answer.key || (reading?.each?.some((e) => e.answer === answer.key) ?? false);
  }) })).filter((g) => g.states.length > 0);
}

/** The states that give the same answer as this one to every policy, where every one was read. */
export function sameOnAll(topic: PolicyTopic, abbr: string, states: readonly string[]): string[] {
  const keys = (a: string) => topic.policies.map((p) => { const { answer, reading } = stateAnswer(p, a); return reading?.each?.map((e) => e.answer).join(" ") ?? answer?.key ?? null; });
  const mine = keys(abbr);
  if (mine.includes(null)) return [];
  return states.filter((s) => s !== abbr && keys(s).every((k, i) => k === mine[i]));
}

const SENTENCE_LEAD = /^(?:Require|Requires|Ban|Bans|Prohibit|Prohibits|Allow|Allows|Permit|Permits|Limit|Limits|Restrict|Restricts|Mandate|Mandates|Cover|Covers|Include|Includes|Exempt|Exempts|Apply|Applies|Use|Uses|No|All|Any|Some|Only|Full|Partial)\b/;

/** Lowercases the lead of a sentence-case label after "1 state: ", keeping leading acronyms ("AI", "U.S.") and multi-word capitalized titles ("Attorney General") intact. */
export function lowerLead(label: string): string {
  if (!label) return label;
  if (/^(?:\p{Lu}{2,}|\p{Lu}\.\p{Lu})/u.test(label)) return label;
  if (!SENTENCE_LEAD.test(label) && /^\p{Lu}\p{Ll}+\s+\p{Lu}\p{Ll}/u.test(label)) return label;
  return label.charAt(0).toLowerCase() + label.slice(1);
}
