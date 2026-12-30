// A stored comparison (K-1082) in the shape the page already draws (lib/topics/policies.ts), so a topic
// a reader's model read looks and works the same as abortion, on the public page and in a workspace.
import { formatDate } from "@/lib/format";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { SEVERAL, type Answer, type OtherRule, type Policy, type PolicyTopic, type Reading, type Shade } from "../policies";
import { agreed, billQuery, isGeneral, saysNoLaw, type Gap, type GapInfo, type Gaps, type LawPlan, type LawReading, type PlanAnswer, type PlanOverall, type PlanPolicy } from "./plan";
import { standing, todayIso } from "./scope";

export type StateLaw = { abbr: string; readings: LawReading[]; /** Why each question without a reading has none; absent before K-1185. */ gaps?: Gaps | null; sections: number; readOn: string; /** Read so long ago that it may be read again (K-1205). */ stale?: boolean; model: string };
export type StoredLaw = {
  key: string;
  /** Stored prompt version, when known (K-1221): distinguishes verified l11 from pre-verification older versions. */
  version?: string;
  plan: LawPlan;
  /** The states read so far. */
  states: StateLaw[];
  /** The states whose code Kestrel holds. */
  held: string[];
  /** Set on a comparison in the older format (K-1184): the states a newer one, not ready yet, has read. */
  again?: { read: string[] };
};

/** The states a reader need not have read again. */
export const freshIn = (law: StoredLaw | null): string[] => law?.states.filter((s) => !s.stale).map((s) => s.abbr) ?? [];

/**
 * Which comparison a page shows (K-1184): the newer once it has read every state the older one did and
 * Kestrel still holds, and the older until then, so comparing again never leaves a page with less.
 */
export function shownLaw(newer: StoredLaw | null, older: StoredLaw | null): StoredLaw | null {
  if (!older || older.states.length === 0) return newer;
  const read = newer?.states.map((s) => s.abbr) ?? [];
  const ready = older.states.every((s) => read.includes(s.abbr) || !older.held.includes(s.abbr));
  return newer && read.length > 0 && ready ? newer : { ...older, again: { read: freshIn(newer) } };
}

const SHADES: Record<number, readonly Shade[]> = {
  2: ["s1", "s4"],
  3: ["s1", "s2", "s4"],
  4: ["s1", "s2", "s3", "s4"],
  5: ["none", "s1", "s2", "s3", "s4"],
};

/** The key of the view that puts every policy together, for a topic one scale fits. */
export const OVERALL = "overall";

/** Shades for answers that are kinds, not steps: none is more than another. */
const KINDS: readonly Shade[] = ["k1", "k2", "k3", "k4", "k5"];

/** The view a plan stored before K-1183 was read for: how strict each state is. */
const strictView = (name: string, means: string): PlanOverall => ({
  question: `How strict is each state on ${name}?`,
  help: `Stricter means ${means}.`,
  answers: [
    { key: "least", label: "Least strict", short: "are among the least strict" },
    { key: "less", label: "Less strict", short: "are less strict than most" },
    { key: "middle", label: "In the middle", short: "are in the middle" },
    { key: "stricter", label: "Stricter", short: "are stricter than most" },
    { key: "most", label: "Strictest", short: "are among the strictest" },
  ],
});

/** The one question put to the whole topic, or null when its questions measure unlike things. */
const wholeOf = (plan: LawPlan): PlanOverall | null => plan.overall ?? (plan.strict ? strictView(plan.name, plan.strict) : null);

/** 0 for the first answer to a policy, 1 for the last; null where the answers have no order. */
function place(plan: LawPlan, r: LawReading): number | null {
  const policy = plan.policies.find((p) => p.key === r.policy);
  if (policy?.kinds) return null;
  const answers = policy?.answers ?? [];
  const i = answers.findIndex((a) => a.key === r.answer);
  return i < 0 ? null : i / (answers.length - 1);
}

/** The questions the overall one averages: those it names, else every one with an order (K-1209). */
const averaged = (plan: LawPlan): string[] => plan.policies.filter((p) => !p.kinds && (plan.overall?.from?.includes(p.key) ?? true)).map((p) => p.key);

/** The place a state takes, of those given, over the policies its law answers; null under half of them, or under two. */
export function overallBand(plan: LawPlan, places: readonly PlanAnswer[], readings: readonly LawReading[]): { place: PlanAnswer; answered: number } | null {
  const of = averaged(plan);
  // A question counts once, though its law gives several answers for several cases (K-1212).
  const scores = of.flatMap((key) => {
    const own = readings.filter((r) => r.policy === key).map((r) => place(plan, r)).filter((n): n is number => n !== null);
    return own.length === 0 ? [] : [own.reduce((a, b) => a + b, 0) / own.length];
  });
  if (scores.length < Math.max(2, of.length / 2)) return null;
  const mean = scores.reduce((a, b) => a + b, 0) / scores.length;
  return { place: places[Math.min(places.length - 1, Math.floor(mean * places.length))]!, answered: scores.length };
}

/**
 * A comparison without the answers that a state has no rule (K-1195). Those stored before were all
 * wrong where they were checked, so such a state is shown as not confirmed, with the section to read.
 */
function withoutNoLaw(law: StoredLaw): StoredLaw {
  const gone = new Set(law.plan.policies.flatMap((p) => p.answers.filter(saysNoLaw).map((a) => `${p.key} ${a.key}`)));
  const { overall } = law.plan;
  const places = overall?.answers.filter((a) => !saysNoLaw(a)) ?? [];
  if (gone.size === 0 && places.length === (overall?.answers.length ?? 0)) return law;
  const policies = law.plan.policies.flatMap((p) => {
    const answers = p.answers.filter((a) => !gone.has(`${p.key} ${a.key}`));
    return answers.length === 0 ? [] : [{ ...p, answers, ...(answers.length === 1 ? { kinds: true as const } : {}) }];
  });
  const states = law.states.map((s) => {
    const out = s.readings.filter((r) => gone.has(`${r.policy} ${r.answer}`));
    if (out.length === 0) return s;
    return { ...s, readings: s.readings.filter((r) => !out.includes(r)), gaps: { ...s.gaps, ...Object.fromEntries(out.map((r) => [r.policy, { why: "unsettled" as const, cite: r.cite, quote: r.quote }])) } };
  });
  const plan: LawPlan = { ...law.plan, policies };
  if (overall && places.length >= 2) plan.overall = { ...overall, answers: places };
  else delete plan.overall;
  return { ...law, plan, states };
}

const ADJUSTS = "The law adjusts this amount by a formula, so today's may differ.";

/** A rule that does not speak for the state today, with what holds it back said before it. */
function otherRule(policy: PlanPolicy, r: LawReading, today: string): OtherRule {
  const at = standing(r.dates, today);
  const time = "from" in at ? `from ${formatDate(at.from)}` : "until" in at ? `until ${formatDate(at.until)}` : "";
  const whom = r.scope === "some" ? `for ${r.who}` : r.scope === "unsure" ? `may cover only ${r.who ?? "some"}` : "";
  const start = !time && r.adjusts ? "before the law adjusts it by a formula" : "";
  const lead = [whom, time, start].filter(Boolean).join(", ");
  return { lead: lead.charAt(0).toUpperCase() + lead.slice(1), answer: r.answer, label: policy.answers.find((a) => a.key === r.answer)?.label ?? r.value, value: r.value, cite: r.cite, quote: r.quote, ...(r.limit ? { limit: r.limit } : {}) };
}

/** Why a state whose rules all hold back has no answer: the nearest to one says it. */
const heldBack = (own: readonly LawReading[]): Gap => (own.some((r) => r.scope === "unsure") ? "doubtful" : own.some((r) => r.scope !== "some") ? "dated" : "narrow");

const ALL_STATES = Object.keys(TOPIC_PLACES).filter((abbr) => abbr !== "us" && abbr !== "pr");

/** `today`: the day it is shown, since a rule stored with its dates starts and ends by itself (K-1221). */
export function asPolicyTopic(stored: StoredLaw, today: string = todayIso()): PolicyTopic {
  const law = withoutNoLaw(stored);
  const { plan } = law;
  const unloaded = law.held.length > 0 ? ALL_STATES.filter((abbr) => !law.held.includes(abbr)) : [];
  const apart = new Map<string, LawReading[]>();
  // Only general rules in force are drawn, counted and scored. One stored before K-1221 says nothing else, and stays as it was.
  const states = law.states.map((s) => {
    const of = (r: LawReading) => plan.policies.find((p) => p.key === r.policy);
    const out = s.readings.filter((r) => { const p = of(r); return p && !isGeneral(p, r, today); });
    if (out.length > 0) for (const p of plan.policies) apart.set(`${s.abbr} ${p.key}`, out.filter((r) => r.policy === p.key));
    if (!s.readings.some((r) => r.dates)) return out.length > 0 ? { ...s, readings: s.readings.filter((r) => !out.includes(r)) } : s;
    // A rule that has started since may meet the one it follows.
    return { ...s, readings: plan.policies.flatMap((p) => agreed(p, s.readings.filter((r) => r.policy === p.key && !out.includes(r)), today)) };
  });
  const all = wholeOf(plan);
  const ranked = averaged(plan).length;
  const read = states.map((s) => s.abbr);
  const policies: Policy[] = plan.policies.map((p) => {
    const readings: Reading[] = states.flatMap((s): Reading[] => {
      const [r, ...rest] = s.readings.filter((x) => x.policy === p.key);
      // Different things a law may do (K-1208), or its numbers for different cases (K-1212).
      if (r && rest.length > 0) {
        const each = [r, ...rest].map((x) => ({ answer: x.answer, label: p.answers.find((a) => a.key === x.answer)?.label ?? x.value, value: x.value, cite: x.cite, quote: x.quote, ...(x.adjusts ? { note: ADJUSTS } : {}) }));
        return [{ abbr: s.abbr, answer: SEVERAL, value: each.map((e) => e.label).join("; "), cite: r.cite, from: "code" as const, quote: r.quote, each }];
      }
      return r ? [{ abbr: s.abbr, answer: r.answer, value: r.value, cite: r.cite, from: "code" as const, quote: r.quote, ...(r.note || r.adjusts ? { note: r.note ?? ADJUSTS } : {}) }] : [];
    });
    const others = Object.fromEntries(states.flatMap((s) => { const own = apart.get(`${s.abbr} ${p.key}`) ?? []; return own.length > 0 ? [[s.abbr, own.map((r) => otherRule(p, r, today))]] : []; }));
    /** Why a state is blank here. Rules that hold back say more than that nothing was found, and less than that something is not confirmed. */
    const whyOf = (s: StateLaw): GapInfo | null => {
      const own = apart.get(`${s.abbr} ${p.key}`) ?? [];
      const gap = s.gaps?.[p.key] ?? null;
      return own.length === 0 || gap?.why === "unsettled" ? gap : readings.some((r) => r.abbr === s.abbr) ? null : { why: heldBack(own) };
    };
    return {
      key: p.key,
      label: p.label,
      question: p.question,
      help: /^(?:one|a) plain sentence\b/i.test(p.help) ? "" : p.help,
      answers: [
        ...p.answers.map((a, i): Answer => ({ ...a, shade: p.kinds ? KINDS[i]! : SHADES[p.answers.length]![i]! })),
        ...(readings.some((r) => r.answer === SEVERAL) ? [!p.kinds ? { key: SEVERAL, label: "Depends on the case", short: "set more than one, by the case", shade: "k5" as const } : p.answers.length === 2 ? { key: SEVERAL, label: "Both of these", short: "do both", shade: "s4" as const } : { key: SEVERAL, label: "More than one of these", short: "do more than one of these", shade: "s4" as const }] : []),
      ],
      ...(p.kinds ? { kinds: true as const } : {}),
      ...(p.standing ? { standing: p.standing } : {}),
      ...(billQuery(p.bills) ? { bills: billQuery(p.bills) } : {}),
      readings,
      notFound: read.filter((abbr) => !readings.some((r) => r.abbr === abbr)),
      ...(unloaded.length > 0 ? { unloaded } : {}),
      why: Object.fromEntries(states.flatMap((s) => { const why = whyOf(s); return why ? [[s.abbr, why]] : []; })),
      ...(Object.keys(others).length > 0 ? { others } : {}),
    };
  });
  const overall: Reading[] = !all ? [] : states.flatMap((s) => {
    const band = overallBand(plan, all.answers, s.readings);
    return band ? [{ abbr: s.abbr, answer: band.place.key, value: band.place.label, cite: `From ${band.answered} of ${ranked} questions`, from: "average" as const }] : [];
  });
  // A ranking of a few states says nothing about the rest, so it needs half of those read (K-1185).
  const ranks = all !== null && overall.length > 0 && overall.length * 2 >= states.length;
  return {
    concept: law.key,
    name: plan.name,
    readOn: states.map((s) => s.readOn).sort().at(-1) ?? "",
    generated: { models: [...new Set(states.map((s) => s.model))].sort(), read: read.length, held: law.held.length, ...(law.again ? (law.version === "l13" || law.version === "l12" || law.version === "l11" ? { older: true as const } : { unchecked: true as const }) : {}) },
    policies: [
      // One score for the whole topic only where its questions measure one thing (K-1182, K-1183).
      ...(all && ranks ? [{
        key: OVERALL,
        label: "Overall",
        question: all.question,
        help: `${all.help.replace(/[.\s]*$/, "")}. This averages a state's answers to ${plan.overall?.from ? `${ranked} questions (${plan.policies.filter((p) => averaged(plan).includes(p.key)).map((p) => p.label).join(", ")})` : `the ${ranked} questions beside it${ranked < plan.policies.length ? " that run from less to more" : ""}`}, each counting the same. A state whose law answers fewer than half of them is left out.`,
        answers: all.answers.map((a, i) => ({ ...a, shade: SHADES[all.answers.length]![i]! })),
        readings: overall,
        notFound: read.filter((abbr) => !overall.some((r) => r.abbr === abbr)),
        ...(unloaded.length > 0 ? { unloaded } : {}),
      }] : []),
      ...policies,
    ],
  };
}
