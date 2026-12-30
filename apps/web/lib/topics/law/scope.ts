// Whom a rule covers, when it applies, and whether its amount is where its answer says (K-1221,
// decision 0990). Pure, and general to any topic: a model says who and when, and what a machine can
// check is checked here against the law's own words.

/** A stretch in which the words quoted hold: `until` is the first day they no longer do. ISO dates. */
export type Span = { from?: string; until?: string };
/**
 * Whom a reading covers. `scope`: "all" the question asks about, "some" (then `who`, and the law's own words
 * for that limit), or "unsure" where the looks differ or no words show the limit. Absent: nobody said.
 */
export type Covers = { scope?: "all" | "some" | "unsure"; who?: string; limit?: string };
export type Applies = { /** The dates its words give. */ dates?: Span[]; /** The law changes the amount by a formula, so the one quoted is only its start. */ adjusts?: true };

/** Today in US Eastern time (YYYY-MM-DD), so US state effective dates do not flip early on UTC. Tests pass their own. */
export const todayIso = (now: Date = new Date()): string =>
  new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);

const flat = (s: string) => s.normalize("NFKC").replace(/[‐‑‒–—―−]/g, "-").replace(/\s+/g, " ").trim();
const words = (s: string): string[] => s.normalize("NFKC").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
/** Words too common to show that a rule is limited to anyone. */
const COMMON = new Set("a an the any all each every such this that these those of to in on for by or and if is be are as at with from under may shall must not no person persons people individual individuals who whom which it its their his her state law section subsection chapter title".split(" "));
/** Generic regulated-actor nouns that by themselves ("An operator", "An applicant", "Any purchaser") do not narrow a rule to a subset. */
const GENERIC_ACTORS = new Set(
  "operator operators provider providers entity entities agent agents user users applicant applicants purchaser purchasers".split(" "),
);
/** Statutory catch-all phrases ("any person, corporation, or other entity") that cover everyone. */
const CATCH_ALL_ACTOR = /^(?:(?:any|every|no|a|an)\s+)?person(?:,\s*(?:firm|partnership|corporation|association|company|organization))*\s*,?\s*(?:or|and)\s+(?:(?:any|every)\s+)?(?:other\s+)?(?:legal\s+)?(?:person|entity|corporation|organization)$/i;
/** Digits or restricting words that may qualify an entire coordinated phrase ("health plans and carriers with over 500 enrollees"). */
const QUALIFIER = /\d|\b(?:under|over|below|above|with|without|having|within|during|except|excluding|only|in|at|on|of|for|by|from|between|that|who|whom|whose|which|where|when|unless|until|after|before)\b/i;

/** Whether a word tells one group from another: a number does, as in "under 18". */
const tells = (w: string): boolean => /^\d+$/.test(w) || (w.length > 2 && !COMMON.has(w));

/** Whether a few words stand side by side in one of the texts, and say more than "any person". */
export function standsIn(few: string, texts: readonly (string | null | undefined)[]): boolean {
  const want = words(few);
  if (want.length === 0 || !want.some(tells)) return false;
  return texts.some((t) => ` ${words(t ?? "").join(" ")} `.includes(` ${want.join(" ")} `));
}

/** Stemmed words that only join a group to what it does. */
const JOINS = new Set("provid us hav receiv wear do be engag cover subject".split(" "));

/** Stems of meaningful words, stripping common English inflectional endings without truncating distinct words together. */
const stemWord = (w: string): string => {
  if (/^\d+$/.test(w) || w.length <= 3) return w;
  return w.replace(/(?:ies|ied)$/, "y").replace(/(?:ing|ers?|ors?|ed|es|s)$/, (m, offset: number) => (offset >= 3 ? "" : m));
};
const roots = (s: string): string[] => [...new Set(words(s).filter(tells).map(stemWord))];

/**
 * Words that already tell a reader whom an answer covers (K-1224): the answer's own label, the
 * question's subject (`about`), plus affirmative words from `question` that do not belong to any
 * *other* answer's label (excluding `help`, which may describe what the question leaves out).
 */
export function subjectTold(question: string, answerLabel: string, otherLabels: readonly string[], about: readonly string[] = []): string[] {
  const other = new Set(roots(otherLabels.join(" ")));
  const own = new Set(roots(answerLabel));
  const affirmative = question.replace(/\b(?:except|excluding|other than|not including|without)\b.*$/i, "");
  const shared = words(affirmative).filter((w) => {
    const r = stemWord(w);
    return tells(w) && (!other.has(r) || own.has(r));
  });
  return [answerLabel, ...about, shared.join(" ")].filter(Boolean);
}

/**
 * What one look says of a rule's reach, held against the law: a limit no words show is no proven limit.
 * `told`: the answer and the names of what is asked about. A rule for the very group they name claims no more than it says.
 */
export function coversOf(r: Record<string, unknown>, texts: readonly (string | null | undefined)[], told: readonly string[] = []): Covers {
  const text = (v: unknown, max: number) => { const s = typeof v === "string" ? flat(v.replace(/[<>\u0000-\u001f]/g, " ")) : ""; return s.length <= max ? s : ""; };
  const said = text(r.covers, 40).toLowerCase();
  if (/^all\b/.test(said)) return { scope: "all" };
  if (!/^some\b/.test(said)) return {};
  const who = text(r.who, 80).replace(/^(?:only\s+)?(?:for|to|by|on)\s+/i, "").replace(/^only\s+/i, "").replace(/(?:\s+only)?[\s.;:,]*$/i, "");
  const limit = text(r.limit, 300).replace(/^\[|\]$/g, "");
  // A date says when a rule holds, which is judged by itself, and not whom it reaches.
  if (spansIn(limit).length > 0 && roots(limit.replace(ANY_DATE, "").replace(WHEN, "")).length === 0) return {};
  const group = roots(who);
  const named = new Set(roots(told.join(" ")));
  const actorStems = new Set([...GENERIC_ACTORS].map(stemWord));
  const allowed = (w: string) => named.has(w) || JOINS.has(w) || actorStems.has(w);
  // Strip neutral "account holder(s)" only when checking if a subject already named in the question is covered (e.g. "minor account holders").
  const clauseFits = (part: string): boolean => {
    const g = roots(part.replace(/\baccount\s+holders?\b/gi, ""));
    return g.length > 0 && g.every(allowed) && g.some((w) => named.has(w));
  };
  if (clauseFits(who)) return { scope: "all" };
  const parts = who.split(/\s*(?:,\s*(?:and|or)\s+|,\s*|\s+(?:and|or)\s+)\s*/i).map((p) => p.trim()).filter(Boolean);
  if (parts.length >= 2 && !QUALIFIER.test(limit)) {
    const matched = parts.filter(clauseFits);
    const rest = parts.filter((p) => !matched.includes(p));
    // A single-word clause ("health" in "health and disability insurers") can be a shared modifier on the next clause; require either a multi-word subject match or single-word peer clauses.
    const fullSubject = matched.some((p) => roots(p).length >= 2) || rest.every((p) => roots(p).length === 1);
    if (matched.length > 0 && fullSubject && rest.every((p) => !QUALIFIER.test(p))) return { scope: "all" };
  }
  // A limit consisting solely of generic actor words ("An operator") or a statutory catch-all ("any person, corporation, or other entity") does not narrow the rule.
  const limitWords = words(limit);
  if ((limitWords.length > 0 && limitWords.every((w) => COMMON.has(w) || GENERIC_ACTORS.has(w))) || CATCH_ALL_ACTOR.test(limit)) return { scope: "all" };
  // A name for everyone is no limit, whatever words stand beside it.
  if (group.length === 0 || !standsIn(limit, texts)) return { scope: "unsure" };
  const reads = inSentence(who, texts);
  if (roots(limit).some((w) => group.includes(w))) return { scope: "some", who: reads, limit };
  // The words are there and speak of something else: the group itself must be in the law, by half of its words.
  const law = new Set(roots(texts.join(" ")));
  return group.filter((w) => law.has(w)).length * 2 >= group.length ? { scope: "some", who: reads } : { scope: "unsure" };
}

/** Whether some words name a group: by half of the words that tell it from what the question and answer already say. */
export function namesGroup(text: string, who: string, told: readonly string[] = []): boolean {
  const known = new Set(roots(told.join(" ")));
  const group = roots(who).filter((w) => !known.has(w) && !JOINS.has(w));
  const said = new Set(roots(text));
  return group.length > 0 && group.filter((w) => said.has(w)).length * 2 >= group.length;
}

/** A group as it reads after "For": in small letters where the law prints its first word so, or with a capital only where a sentence starts. Else as given, since it may be a name. */
function inSentence(who: string, texts: readonly (string | null | undefined)[]): string {
  const first = /^\p{Lu}\p{Ll}+/u.exec(who)?.[0];
  const root = first && roots(first)[0];
  if (!first) return who;
  // "Persons under 18": an everyday word is no name.
  if (!root) return who.charAt(0).toLowerCase() + who.slice(1);
  const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const prints = (before: string, word: string) => texts.some((t) => new RegExp(`${before}${esc(word)}`, "u").test(t ?? ""));
  const capital = root.charAt(0).toUpperCase() + root.slice(1);
  const plain = prints("(?<!\\p{L})", root) || (prints("(?<!\\p{L})", capital) && !prints("[\\p{Ll},] ", capital));
  return plain ? who.charAt(0).toLowerCase() + who.slice(1) : who;
}

/**
 * What several looks at one rule come to. Each side needs two looks; a limit also needs words that show
 * it. Looks that differ, and a limit only one look saw, are "unsure": never quietly general.
 */
export function together(looks: readonly (Covers | null | undefined)[]): Covers {
  const said = looks.flatMap((l) => (l?.scope ? [l] : []));
  const all = said.filter((l) => l.scope === "all").length;
  const some = said.length - all;
  const proven = said.find((l) => l.scope === "some");
  if (some === 0) return all >= 2 ? { scope: "all" } : {};
  if (some >= 2 && some > all && proven) return proven;
  if (all >= 2 && all > some) return { scope: "all" };
  return { ...(proven ?? {}), scope: "unsure" };
}

const MONTHS = "january february march april may june july august september october november december".split(" ");
const MONTH_NAME = MONTHS.join("|");
const NAMED_DAY = `\\b(${MONTH_NAME})\\s+(\\d{1,2})(?:st|nd|rd|th)?,?\\s+(\\d{4})\\b`;
const ISO_DAY = `\\b(\\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\\d|3[01])\\b`;
const SLASH_DAY = `\\b(0?[1-9]|1[0-2])/(0?[1-9]|[12]\\d|3[01])/(\\d{4})\\b`;
const MONTH_YEAR = `\\b(${MONTH_NAME}),?\\s+(\\d{4})\\b`;
const ANY_DATE = new RegExp(`${NAMED_DAY}|${ISO_DAY}|${SLASH_DAY}|${MONTH_YEAR}`, "gi");

/** Words before a date from which a rule holds, and those before one on which it ends. A deadline ("no later than") is neither. */
const FROM = /\b(?:from|from and after|on and after|on or after|after|beginning|beginning on|beginning in|starting|starting on|starting in|commencing|commencing on|effective|effective on|as of)\s*$/i;
const UNTIL = /\b(?:until|through|expires|expires on|ending|ending on|ends on)\s*$/i;
/** The words that stand around dates. */
const WHEN = /\b(?:from|after|before|beginning|starting|commencing|effective|until|through|expires|ending|each|following|january|february|march|april|may|june|july|august|september|october|november|december|1st)\b/gi;
const nextDay = (iso: string) => { const d = new Date(`${iso}T00:00:00Z`); d.setUTCDate(d.getUTCDate() + 1); return d.toISOString().slice(0, 10); };
const nextMonth = (year: number, monthIndex: number) => {
  const d = new Date(Date.UTC(year, monthIndex + 1, 1));
  return d.toISOString().slice(0, 10);
};

/** Strictly "after <date>" (not "on and after", "on or after", or "from and after"). */
const STRICT_AFTER = /(?<!\b(?:on\s+and|on\s+or|from\s+and)\s)\bafter\s*$/i;

/** The stretches of time some words of law give, in their order. */
export function spansIn(text: string): Span[] {
  const s = flat(text);
  const out: Span[] = [];
  for (const m of s.matchAll(ANY_DATE)) {
    let day = "";
    let monthOnly: { year: number; monthIndex: number } | null = null;
    if (m[1]) {
      const mi = MONTHS.indexOf(m[1].toLowerCase());
      day = `${m[3]}-${String(mi + 1).padStart(2, "0")}-${m[2]!.padStart(2, "0")}`;
    } else if (m[4]) {
      day = `${m[4]}-${m[5]}-${m[6]}`;
    } else if (m[7]) {
      day = `${m[9]}-${m[7].padStart(2, "0")}-${m[8]!.padStart(2, "0")}`;
    } else if (m[10]) {
      const mi = MONTHS.indexOf(m[10].toLowerCase());
      const year = Number(m[11]);
      monthOnly = { year, monthIndex: mi };
      day = `${m[11]}-${String(mi + 1).padStart(2, "0")}-01`;
    }
    if (!day || Number.isNaN(Date.parse(day))) continue;
    const before = s.slice(Math.max(0, m.index - 40), m.index);
    const last = out.at(-1);
    if (UNTIL.test(before)) {
      const through = /through\s*$/i.test(before);
      const until = through ? (monthOnly ? nextMonth(monthOnly.year, monthOnly.monthIndex) : nextDay(day)) : day;
      if (last && !last.until && (!last.from || last.from < until)) last.until = until;
      else out.push({ until });
    } else if (FROM.test(before)) {
      const from = STRICT_AFTER.test(before) ? (monthOnly ? nextMonth(monthOnly.year, monthOnly.monthIndex) : nextDay(day)) : day;
      out.push({ from });
    }
  }
  return out;
}

const CHANGES = /\b(?:adjust\w*|index\w*|increas\w*|recalculat\w*)\b/i;
const BY_FORMULA = /\b(?:annual\w*|yearly|(?:each|every)\s+(?:\w+\s+){0,2}(?:year|january|february|march|april|may|june|july|august|september|october|november|december)|index\w*|inflation|cost of living|consumer price\w*)\b/i;

/** Combines spans from multiple quotes or a verified `when` clause so a separate start and expiration bound one span instead of two permanent ones. */
function mergeSpans(lists: readonly (readonly Span[])[]): Span[] {
  const out: Span[] = [];
  for (const list of lists) {
    for (const span of list) {
      if (span.until && !span.from) {
        const open = out.find((s) => s.from && !s.until && s.from < span.until!);
        if (open) { open.until = span.until; continue; }
      }
      if (span.from && !span.until) {
        const open = out.find((s) => !s.from && s.until && span.from! < s.until);
        if (open) { open.from = span.from; continue; }
      }
      if (!out.some((s) => s.from === span.from && s.until === span.until)) out.push({ ...span });
    }
  }
  return out;
}

/** When a rule applies, by the words quoted and those a model points to after. `amount`: the answer is an amount, which a formula can change. */
export function appliesOf(quotes: readonly string[], when: string | null, amount: boolean): Applies {
  const dates = mergeSpans([...quotes.map(spansIn), ...(when ? [spansIn(when)] : [])]);
  const changes = amount && [...quotes, ...(when ? [when] : [])].some((t) => CHANGES.test(t) && BY_FORMULA.test(t));
  return { ...(dates.length > 0 ? { dates } : {}), ...(changes ? { adjusts: true as const } : {}) };
}

/** Whether the rule holds today, starts later, or has ended; a rule without dates holds. */
export function standing(dates: readonly Span[] | undefined, today: string): { now: true } | { from: string } | { until: string } {
  if (!dates || dates.length === 0 || dates.some((d) => (d.from ?? "") <= today && (d.until ?? "9999") > today)) return { now: true };
  const later = dates.flatMap((d) => (d.from && d.from > today ? [d.from] : [])).sort()[0];
  return later ? { from: later } : { until: dates.flatMap((d) => d.until ?? []).sort().at(-1)! };
}

const ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(" ");
const TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split(" ");
const small = (w: string): number | null => {
  const [a, b] = w.toLowerCase().split(/[- ]/);
  const tens = TENS.indexOf(a!);
  const ones = ONES.indexOf(b ?? (tens < 0 ? a! : ""));
  return tens >= 0 ? (tens + 2) * 10 + Math.max(0, ones) : ones >= 0 && !b ? ones : null;
};
/** Parses a spelled-out non-negative integer up to 999,999 (e.g. "two hundred fifty", "one thousand five hundred"). */
function spelledNumber(phrase: string): number | null {
  const tokens = phrase.toLowerCase().replace(/-/g, " ").split(/\s+/).filter((t) => t && t !== "and");
  if (tokens.length === 0) return null;
  let total = 0;
  let current = 0;
  for (const tok of tokens) {
    const o = ONES.indexOf(tok);
    if (o >= 0) { current += o; continue; }
    const t = TENS.indexOf(tok);
    if (t >= 0) { current += (t + 2) * 10; continue; }
    if (tok === "hundred") { current = (current || 1) * 100; continue; }
    if (tok === "thousand") { total += (current || 1) * 1000; current = 0; continue; }
    return null;
  }
  return total + current;
}

const NUM_WORD = `(?:${TENS.join("|")}|${ONES.join("|")}|hundred|thousand)`;
const SPELLED_NUM = `${NUM_WORD}(?:(?:[- ]|\\s+and\\s+)${NUM_WORD})*`;
const SMALL_NUM = `(?:${TENS.join("|")})(?:[- ](?:${ONES.slice(1, 10).join("|")}))?|${ONES.join("|")}`;
type Unit = "$" | "%" | "hour" | "day";
type Amount = { n: number; at: number; to: number };

/** The amounts of one unit a text names, in figures or words. */
export function amountsIn(text: string, unit: Unit): Amount[] {
  const s = flat(text).replace(/(\d),(?=\d{3}\b)/g, "$1");
  if (unit === "hour" || unit === "day") {
    return [...s.matchAll(new RegExp(`(?<![\\d$.-])(\\d+(?:\\.\\d+)?|\\b(?:${SPELLED_NUM}))[- ](?:\\w+ )?${unit}s?\\b`, "gi"))].flatMap((m) => {
      const n = /\d/.test(m[1]!) ? Number(m[1]) : spelledNumber(m[1]!);
      return n === null ? [] : [{ n, at: m.index, to: m.index + m[0].length }];
    });
  }
  const found = [
    ...(unit === "$" ? s.matchAll(/\$\s?(\d+(?:\.\d+)?)(?!\d)/g) : s.matchAll(/(\d+(?:\.\d+)?)\s?(?:%|per\s?cent\b)/gi)),
    ...(unit === "$" ? s.matchAll(/(?<![\d$.])(\d+(?:\.\d+)?) dollars\b/gi) : []),
  ].map((m) => ({ n: Number(m[1]), at: m.index, to: m.index + m[0].length }));
  // Spelled-out amounts, including compound phrases like "two hundred fifty dollars" and "six dollars and fifteen cents".
  const spelled = new RegExp(`\\b(${SPELLED_NUM})${unit === "$" ? "\\s+dollars?\\b(?:\\s+(?:and\\s+)?(" + SMALL_NUM + ")\\s+cents\\b)?" : "\\s?per\\s?cent\\b"}`, "gi");
  for (const m of s.matchAll(spelled)) {
    const n = spelledNumber(m[1]!);
    if (n === null) continue;
    const cents = m[2] ? small(m[2]) : 0;
    if (cents === null) continue;
    found.push({ n: n + cents / 100, at: m.index, to: m.index + m[0].length });
  }
  return found.sort((a, b) => a.at - b.at);
}

type Range = { unit: Unit; low: number; high: number; /** Whether the ends themselves are in it. */ inLow: boolean; inHigh: boolean; per: string };
/** The amounts of time a text gives for each year, month or week: the last one named before the period, so that "one hour for each 30 worked" is none. */
function timesIn(text: string, unit: "hour" | "day", period: string): Amount[] {
  const s = flat(text).replace(/(\d),(?=\d{3}\b)/g, "$1").replace(/\b(?:12|twelve)[- ]months?(?: period)?\b/gi, "year");
  const all = amountsIn(s, unit).filter((a) => !/\b(?:every|each|per)\s$/i.test(s.slice(0, a.at)) && !/^\s\w*\s?worked\b/i.test(s.slice(a.to)));
  return [...s.matchAll(new RegExp(`\\b(?:per|an?|any|one|each|every)\\s+(?:\\w+\\s){0,2}?${period}\\b`, "gi"))].flatMap((m) => {
    const last = all.filter((a) => a.to <= m.index).at(-1);
    return last && m.index - last.to <= 60 && !/[.;]/.test(s.slice(last.to, m.index)) ? [last] : [];
  });
}
const per = (s: string): string => /\b(?:per|an?|each|every)\s+(hour|day|week|month|year|person|violation|offense)\b/i.exec(s)?.[1]?.toLowerCase() ?? "";

/** The range a label states in dollars, percent, hours or days: "$5 to $9.99", "Under 10%", "Up to 24 hours per year"; null for one that states none for certain. */
export function rangeOf(label: string): Range | null {
  const s = flat(label).replace(/(\d),(?=\d{3}\b)/g, "$1");
  for (const unit of ["$", "%", "hour", "day"] as const) {
    const at = amountsIn(s, unit);
    // Time without a period may be a deadline or an age as well as an amount.
    if ((unit === "hour" || unit === "day") && !per(s)) continue;
    const range = (low: number, high: number, inLow = true, inHigh = true): Range => ({ unit, low, high, inLow, inHigh, per: per(s) });
    if (at.length === 2 && /^\s?(?:to|through|-)\s?$/i.test(s.slice(at[0]!.to, at[1]!.at)) && at[0]!.n < at[1]!.n) return range(at[0]!.n, at[1]!.n);
    // "5 to 10%" gives its unit once.
    const once = unit !== "$" && at.length === 1 ? /(\d+(?:\.\d+)?)\s?(?:to|-)\s?$/i.exec(s.slice(0, at[0]!.at)) : null;
    if (once && Number(once[1]) < at[0]!.n) return range(Number(once[1]), at[0]!.n);
    if (at.length !== 1) continue;
    const { n } = at[0]!;
    const before = s.slice(0, at[0]!.at).toLowerCase();
    const after = s.slice(at[0]!.to).toLowerCase();
    if (/^\s?(?:per \w+\s|an? \w+\s)?or (?:more|higher|over|above|greater)\b/.test(after) || /\b(?:at least|no less than|not less than)\s$/.test(before)) return range(n, Infinity);
    if (/^\s?(?:per \w+\s|an? \w+\s)?or (?:less|lower|under|below|fewer)\b/.test(after) || /\b(?:up to|at most|no more than|not more than)\s$/.test(before)) return range(-Infinity, n);
    if (/\b(?:over|above|more than|greater than|exceeding)\s$/.test(before)) return range(n, Infinity, false);
    if (/\b(?:under|below|less than|lower than)\s$/.test(before)) return range(-Infinity, n, true, false);
  }
  return null;
}

/** Whether a label names an amount at all. */
export const namesAmount = (label: string): boolean => amountsIn(label, "$").length + amountsIn(label, "%").length > 0;

/** Words that make an amount the most there may be: one above the range may then still allow what is in it. */
const CAPS = /\b(?:not more|no more|at most|exceed\w*|up to|maximum|under|less than|below)\b/i;

/**
 * What is wrong with an amount for the answer it was given (K-1221), or null. "range": the detail's one
 * amount, or every amount the quote names, lies on one side of what the label states. "says": the label states
 * a range of amounts and the words quoted name none, so they cannot show it. Anything less than certain passes.
 */
export function offRange(label: string, value: string, quotes: readonly string[]): "range" | "says" | null {
  const range = rangeOf(label);
  if (!range) return null;
  const quote = quotes.join(" ; ");
  const time = range.unit === "hour" || range.unit === "day" ? range.unit : null;
  // Time counts only by the period the label states: a deadline, a shift or a rate of earning is another thing.
  const amounts = (text: string): Amount[] => (time ? timesIn(text, time, range.per) : amountsIn(text, range.unit));
  const named = amounts(quote);
  // A rate of earning by hours worked, with no word of the period, shows no amount for it.
  if (time && named.length === 0) return /\b(?:every|each|per)\s(?:[\w-]+\s){1,2}hours?\s(?:\w+\s)?worked\b/i.test(flat(quote)) && !new RegExp(`\\b(?:${range.per}|month)`, "i").test(quote) ? "says" : null;
  if (named.length === 0) {
    // A sum written some other way may still be there; a date, a cite or the number of a paragraph is no sum.
    const rest = quote.replace(ANY_DATE, "").replace(/\((?:\d{1,2}|[a-z]{1,4})\)|(?:§+|\b(?:sections?|paragraphs?|subsections?|chapters?)\b)\s*[\w.:-]+/gi, "");
    return (range.unit === "$" ? /\$|\bdollars?\b|\w+ cents\b|\d/i : /%|per\s?cent|\d/i).test(rest) ? null : "says";
  }
  const off = (text: string): boolean => {
    const all = [...new Set(amounts(text).map((a) => a.n))];
    const each = per(text);
    if (all.length === 0 || (!time && each && range.per && each !== range.per)) return false;
    const under = all.every((n) => (range.inLow ? n < range.low : n <= range.low));
    const over = all.every((n) => (range.inHigh ? n > range.high : n >= range.high));
    // A label that is itself a cap cannot stand for a higher cap.
    return under || (over && (range.low === -Infinity || !CAPS.test(text)));
  };
  const detail = value !== label && new Set(amounts(value).map((a) => a.n)).size === 1;
  return (detail && off(value)) || off(quote) ? "range" : null;
}

/** Whether a rise by formula keeps the amount in the answer: only a range with no top does. */
export const risesWithin = (label: string): boolean => rangeOf(label)?.high === Infinity;
