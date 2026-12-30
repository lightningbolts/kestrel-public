// Checks on a finished answer (K-700, decision 0681). They record what they find in
// app.ai_outputs.checks and never change the body. The number check is the idea of
// services/ingest/src/kestrel_ingest/text/cite.py: every number in the answer must appear in the
// source text, compared one way (thousands separators dropped, a decimal comma read as a point),
// so "$2,500" and "2.500 $" are one number. One regular expression pass per text: no heavy CPU.
import type { AiLength, AiTask } from "@kestrel/schema/ai";
import { LENGTHS, type Preset } from "./presets";

const NUMBER = /\d+(?:[.,]\d+)*/g;
const THOUSANDS = /[.,](?=\d{3}(?!\d))/g;

/** The numbers in `s`, written one way. */
export function numbersIn(s: string): Set<string> {
  return new Set((s.match(NUMBER) ?? []).map((n) => n.replace(THOUSANDS, "").replace(",", ".")));
}

/** Tasks whose every number must come from the text. */
const NUMBER_TASKS: readonly AiTask[] = ["summary", "money_dates"];

/** How far an answer may stray from its length's word range before the check flags it. */
const SLACK = { under: 0.5, over: 1.5 };

export type Checks = {
  ok: boolean;
  nonEmpty: boolean;
  words: number;
  lengthOk: boolean;
  /** Numbers in the answer that the source text does not have (at most 20 listed). */
  numbers?: { checked: number; missing: string[] };
  /** The answer says Yes or Yea for a vote where Kestrel says Aye (rule 9). */
  voteWords: boolean;
};

/** An answer's words, without Markdown's list and table marks. */
function wordCount(body: string): number {
  return body.replace(/[|#*_>`-]/g, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length;
}

/**
 * The text an answer's numbers are checked against: what the model was given. That is the bill's
 * label ("A 10030") and each version's label, which the prompt names, then the earlier version's
 * text for "What changed", then the version's own text. Without the labels a correct "A 10030"
 * in the answer was flagged as a made-up number.
 */
export function checkSource(parts: {
  billLabel: string;
  versionLabel: string;
  text: string;
  compare?: { versionLabel: string; text: string } | null;
}): string {
  const { billLabel, versionLabel, text, compare } = parts;
  return [billLabel, versionLabel, compare?.versionLabel, compare?.text, text].filter((s) => s).join("\n");
}

/**
 * What the checks find in `body`, written for `preset` from `source` (the version's text, and the
 * earlier version's for "What changed").
 */
export function checkOutput(body: string, preset: Preset, source: string): Checks {
  const words = wordCount(body);
  const range = LENGTHS[preset.length];
  const nonEmpty = body.trim().length > 0;
  const lengthOk = words >= Math.floor(range.minWords * SLACK.under) && words <= Math.ceil(range.maxWords * SLACK.over);
  const out: Checks = { ok: true, nonEmpty, words, lengthOk, voteWords: /\b(yea|yeas|yes vote|yes votes|no vote|no votes)\b/i.test(body) };
  if (NUMBER_TASKS.includes(preset.task)) {
    // A list's own numbering ("1.", "2)") is not a claim about the text.
    const claims = numbersIn(body.replace(/^\s*\d+[.)]\s/gm, " "));
    const known = numbersIn(source);
    const missing = [...claims].filter((n) => !known.has(n));
    out.numbers = { checked: claims.size, missing: missing.slice(0, 20) };
  }
  out.ok = nonEmpty && lengthOk && !out.voteWords && (out.numbers?.missing.length ?? 0) === 0;
  return out;
}

// ---- Answers about subjects other than bills (K-725, decision 0702) --------------------------

/**
 * Words that judge a person, party, or group rather than describe a record (plan 3.2). An answer
 * that uses one, where the facts do not, is flagged for a reader to weigh; the answer stays as the
 * model wrote it.
 */
export const NEUTRALITY_WORDS = [
  "extreme",
  "extremist",
  "radical",
  "corrupt",
  "far-left",
  "far-right",
  "fringe",
  "moderate",
  "dangerous",
  "reckless",
  "shameful",
] as const;

const NEUTRALITY = new RegExp(`\\b(${NEUTRALITY_WORDS.map((w) => w.replace("-", "[- ]")).join("|")})\\b`, "gi");

/** The neutrality-list words in `s`, in lower case, with any space written as a hyphen. */
function judgingWords(s: string): Set<string> {
  return new Set((s.match(NEUTRALITY) ?? []).map((w) => w.toLowerCase().replace(" ", "-")));
}

export type FactsChecks = Checks & {
  numbers: { checked: number; missing: string[] };
  /** Neutrality-list words in the answer that the facts do not use (at most 20 listed). */
  judging: string[];
};

/**
 * What the checks find in a subject answer written for `length` from `source` (the subject's label
 * and its facts, subjects/presets.ts subjectCheckSource). Every number must appear in the facts;
 * the word range and the Yes/Yea check are the bill checks'; and a neutrality-list word the facts
 * do not use is flagged. Checks flag only: the body is never changed.
 */
export function checkFactsOutput(body: string, length: AiLength, source: string): FactsChecks {
  const words = wordCount(body);
  const range = LENGTHS[length];
  const nonEmpty = body.trim().length > 0;
  const lengthOk = words >= Math.floor(range.minWords * SLACK.under) && words <= Math.ceil(range.maxWords * SLACK.over);
  const voteWords = /\b(yea|yeas|yes vote|yes votes|no vote|no votes)\b/i.test(body);
  const claims = numbersIn(body.replace(/^\s*\d+[.)]\s/gm, " "));
  const known = numbersIn(source);
  const missing = [...claims].filter((n) => !known.has(n));
  const inFacts = judgingWords(source);
  const judging = [...judgingWords(body)].filter((w) => !inFacts.has(w)).slice(0, 20);
  const numbers = { checked: claims.size, missing: missing.slice(0, 20) };
  return {
    ok: nonEmpty && lengthOk && !voteWords && numbers.missing.length === 0 && judging.length === 0,
    nonEmpty,
    words,
    lengthOk,
    numbers,
    voteWords,
    judging,
  };
}
