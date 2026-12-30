// Which sections of a state's code are sent to the reader's model (K-1082, K-1185). Pure: the words to
// search by, and the order of what was found. Each question first gets the sections whose own text
// holds its phrases, best first; sections under a heading on the topic fill what room is left.
import type { LawPlan } from "./plan";

export const MAX_SECTIONS = 24;
/** Sections each question gets before any is chosen by heading. */
const EACH = 5;
/** And when a state's law is read: after those, each question's next finds, up to so many sections (K-1216). */
const SEND_EACH = 12;
export const SEND_MOST = 36;
/** Each question's first two finds get this many times the room of the others. */
export const FIRST_WEIGHT = 3;

/** to_tsquery('simple') for the plan's phrases: each phrase in order, its last word by prefix. */
export function headingQuery(terms: readonly string[]): string {
  return terms
    .map((t) => (t.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).map((w, i, all) => (i === all.length - 1 && w.length > 3 ? `${w.replace(/(?:ies|s|y)$/, "")}:*` : w)).join(" <-> "))
    .filter(Boolean)
    .map((p) => `(${p})`)
    .join(" | ");
}

export type FoundSection = { cite: string; heading: string | null; /** Its own heading holds one of the phrases. */ named: boolean; /** A chapter or title above it does. */ under: boolean };

const GONE = /^\W*(?:repealed|reserved|expired|renumbered)\b|\brepealed\b\.?\W*$/i;

/** Sections, over all states, past which words find too much to tell one law from another (K-1187). */
export const BROAD = 8_000;
/** What a plan's words find: a question's lists together (`side` null), or one word beside the other list. */
export type WordCount = { q: number; side: "about" | "says" | "bare" | null; text: string | null; places: number; n: number; /** The jurisdictions where a question's lists together find any; only when `side` is null. */ where?: string[] | null };

const PREFIX = /\b(anti|co|cyber|micro|multi|non|post|pre|self|semi)-?(\p{L}{4,})/giu;

/**
 * The other ways a code may spell a word: "non compete" for "noncompete", which also finds the
 * "non-compete" of a text, and "noncompete" for "non-compete" (K-1216). D.C. writes only the second.
 */
export function spellings(term: string): string[] {
  const apart = term.replace(PREFIX, "$1 $2").replace(/(\p{L})-(?=\p{L})/gu, "$1 ");
  const joined = term.replace(PREFIX, "$1$2");
  return [...new Set([apart, joined])].filter((t) => t !== term);
}

/** How much more than a question's names one bare word of theirs may find and still mean the same thing. */
const HARDLY_MORE = 1.25;

/** The words most of a question's names share, each alone: "solar" of "solar panel", "solar access" and "solar collector" (K-1208). */
export function bareWords(about: readonly string[] = []): string[] {
  const names = about.map((t) => new Set(t.toLowerCase().match(/\p{L}{4,}/gu) ?? []));
  return [...new Set(names.flatMap((n) => [...n]))].filter((w) => !STOP.has(w) && !about.includes(w) && names.filter((n) => n.has(w)).length >= Math.max(2, about.length / 2)).slice(0, 2);
}

/**
 * The plan with such a word added where, beside the question's rule words, it finds hardly more than the
 * names do: then it means the subject, and finds the law that calls it by a name nobody listed. Where it
 * finds much more, as "covenant" or "electric" do, it means other things too and stays out.
 */
export function withBare(plan: LawPlan, counts: readonly WordCount[]): LawPlan {
  return { ...plan, policies: plan.policies.map((p, q) => {
    const all = counts.find((c) => c.q === q && c.side === null)?.n ?? 0;
    const add = all > BROAD ? [] : counts.filter((c) => c.q === q && c.side === "bare" && c.text !== null && c.n > 0 && c.n <= all * HARDLY_MORE && !p.about?.includes(c.text)).map((c) => c.text!);
    return add.length > 0 ? { ...p, about: [...(p.about ?? []), ...add] } : p;
  }) };
}

/** The plan without the words that find nothing or far too much; a list never loses its last word. */
export function withoutIdle(plan: LawPlan, counts: readonly WordCount[]): LawPlan {
  const kept = (q: number, side: "about" | "says", words: string[] | undefined) => {
    const of = (t: string) => counts.find((c) => c.q === q && c.side === side && c.text === t);
    const good = (words ?? []).filter((t) => { const c = of(t); return !c || (c.n > 0 && c.n <= BROAD); });
    return good.length > 0 ? good : words;
  };
  return { ...plan, policies: plan.policies.map((p, q) => ({ ...p, ...(p.about ? { about: kept(q, "about", p.about) } : {}), ...(p.says ? { says: kept(q, "says", p.says) } : {}) })) };
}

/** A name state codes print in their headings, and how many states print it. */
export type LawName = { name: string; places: number };

/** The first words of the plan's names for its subjects: what the codes' own names are looked up by. */
export const leadWords = (plan: LawPlan): string[] =>
  [...new Set(plan.policies.flatMap((p) => p.about ?? []).map((t) => /^\p{L}{3,}/u.exec(t.toLowerCase())?.[0] ?? "").filter((w) => w && !STOP.has(w)))].slice(0, 12);

/** Sections found by a question's own words, best first: `q` is the question's place in the plan. */
export type AskedSection = { q: number; cite: string; heading: string | null; /** Its text also holds one of the topic's own names. */ topic?: boolean };

/** A part of a real section, shown to the call that settles a plan (K-1205). */
export type LawPassage = { place: string; cite: string; heading: string | null; text: string; /** Keys of the questions whose search found it (K-1209). */ for?: readonly string[] };
/** Codes read for passages, and the sections shown of each: every question's best, then second best, each once (K-1209). */
export const SAMPLE_STATES = 10;
export const SAMPLE_SECTIONS = 8;
export const SAMPLE_EACH = 2;

/** A number for a text, the same every time: spreads the sample without favoring any state or topic. */
const spread = (t: string): number => [...t].reduce((h, c) => Math.imul(h ^ c.codePointAt(0)!, 16_777_619) >>> 0, 2_166_136_261);

/**
 * The codes to read for passages: each question picks in turn among those its words find something
 * in, the question with fewest first, so a rule few states have is still seen.
 */
export function sampleStates(counts: readonly WordCount[], held: readonly string[], seed: string, most = SAMPLE_STATES): string[] {
  const order = [...held].sort((a, b) => spread(seed + a) - spread(seed + b));
  // The words could not be counted in time: any codes serve to look in.
  if (!counts.some((c) => c.side === null)) return order.slice(0, most);
  const lists = counts.filter((c) => c.side === null).map((c) => order.filter((id) => c.where?.includes(id))).sort((a, b) => a.length - b.length);
  // Most are taken as they come among the states with any of this law, so that how many answer a question
  // tells how many states do. The rest go to the questions few states' laws hold, which could else find none.
  const out = new Set<string>(order.filter((id) => lists.some((l) => l.includes(id))).slice(0, Math.ceil(most * 0.7)));
  for (let turn = 0; out.size < most && lists.some((l) => turn < l.length); turn += 1) for (const l of lists) if (l[turn] && out.size < most) out.add(l[turn]!);
  return [...out];
}

/** One question's finds in the order they are read, without what was repealed. */
export const bestFinds = (asked: readonly AskedSection[], q: number): AskedSection[] => inTurn(asked.filter((s) => s.q === q && !GONE.test(s.heading ?? "")));

/** `asked`: the questions whose search chose it, so a long one is cut around their phrases first (K-1186). */
export type ChosenSection = { cite: string; heading: string | null; asked: number[] };

/**
 * One question's finds, those that name the topic taking turns with the rest (K-1195). A question on
 * AI in campaigns is looked up by "candidate" too, which every election law holds: without the turns
 * the one law on the topic came after them all. A topic every section names is left in its order.
 */
function inTurn(found: readonly AskedSection[]): AskedSection[] {
  const named = found.filter((s) => s.topic);
  return [...new Set(found.flatMap((s, i) => [named[i], s]).filter((s) => s !== undefined))];
}

/** The sections to send: every question's best in turn, then the likeliest by heading. */
export function chooseSections(asked: readonly AskedSection[], byHeading: readonly FoundSection[], plan: LawPlan, each = EACH, most = MAX_SECTIONS): ChosenSection[] {
  const out = new Map<string, ChosenSection>();
  const ranks = plan.policies.map((_, q) => bestFinds(asked, q));
  for (let turn = 0; turn < each; turn += 1) {
    for (const [q, r] of ranks.entries()) {
      const s = r[turn];
      if (!s) continue;
      if (out.has(s.cite)) out.get(s.cite)!.asked.push(q);
      else if (out.size < most) out.set(s.cite, { cite: s.cite, heading: s.heading, asked: [q] });
    }
  }
  for (const s of pickSections(byHeading, plan)) if (out.size < most && !out.has(s.cite)) out.set(s.cite, { cite: s.cite, heading: s.heading, asked: [] });
  return [...out.values()];
}

/** The sections to read for an answer: those chosen above, then each question's next finds in turn. A law known by cite stood sixth or seventh, and one was found by its heading alone. */
export function sectionsToRead(asked: readonly AskedSection[], byHeading: readonly FoundSection[], plan: LawPlan): ChosenSection[] {
  const all = chooseSections(asked, [], plan, SEND_EACH, Infinity);
  const first = chooseSections(asked, byHeading, plan).map((s) => all.find((x) => x.cite === s.cite) ?? s);
  return [...first, ...all.filter((s) => !first.includes(s))].slice(0, SEND_MOST);
}

const STOP = new Set("a an and any are as at be by do does for from how in is it law may must no not of on or per required requires require state states than that the their there to under what when which who with without".split(" "));
const stem = (w: string) => w.replace(/(?:ing|ed|es|s)$/, "");
const words = (s: string) => (s.toLowerCase().match(/\p{L}{3,}/gu) ?? []).filter((w) => !STOP.has(w)).map(stem);

/**
 * The sections most likely to answer the plan's questions, at most MAX_SECTIONS. A section under a
 * matching chapter counts most when its own heading shares words with a question; a definitions
 * section there comes too, because it is where a code says what the topic is. Every question gets a
 * turn before any gets a second, so one with many sections does not crowd out the rest.
 */
export function pickSections<T extends FoundSection>(found: readonly T[], plan: LawPlan): T[] {
  const live = found.filter((s) => !GONE.test(s.heading ?? ""));
  const questions = plan.policies.map((p) => new Set(words([p.label, p.question, p.help, ...p.answers.map((a) => a.label)].join(" "))));
  const base = (s: T) => (s.named ? 2 : 0) + (s.under ? 2 : 0) + (s.under && /\bdefin/i.test(s.heading ?? "") ? 2 : 0);
  const scored = live.map((s, i) => {
    const own = [...new Set(words(s.heading ?? ""))];
    return { s, i, base: base(s), fit: questions.map((q) => own.filter((w) => q.has(w)).length) };
  });
  const out: T[] = [];
  const take = (x: (typeof scored)[number] | undefined) => {
    if (x && !out.includes(x.s)) out.push(x.s);
  };
  const ranks = questions.map((_, q) => scored.filter((x) => x.fit[q]! > 0).sort((a, b) => b.fit[q]! + b.base - (a.fit[q]! + a.base) || a.i - b.i));
  for (let turn = 0; turn < 3; turn += 1) for (const r of ranks) if (out.length < MAX_SECTIONS) take(r[turn]);
  for (const x of [...scored].sort((a, b) => b.base - a.base || a.i - b.i)) {
    if (out.length >= MAX_SECTIONS) break;
    take(x);
  }
  return out;
}
