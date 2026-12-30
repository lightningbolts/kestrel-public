// Reading a whole bill (K-1028, decision 0899). A text that fits the model's window, with room
// for the prompt and the answer, is sent whole. A longer one is read in parts cut at section
// boundaries: the model takes notes on each part, and the answer is written from every part's
// notes, so the last section counts as much as the first. Browser-safe and free of I/O: the server
// (lib/ai/server/generate.ts) and Chrome's built-in model (lib/ai/client/onDevice.ts) share it.
import { RULES, TASKS, type Preset } from "./presets";

/** The most text one run reads, in characters (both versions together for "What changed"). */
export const READ_CEILING = 3_000_000;
/**
 * Characters per token, on the cautious side: English prose runs about 4, and legislative text
 * with its section numbers, citations, and amounts somewhat fewer. Reading 3 never under-counts
 * the tokens a window holds by much, at the cost of a part now and then that could have been larger.
 */
export const CHARS_PER_TOKEN = 3;
/** Past this many characters, the panel says about how many tokens a run reads (decision 0899). */
export const LARGE_TEXT_CHARS = 100_000;
/**
 * The most Chrome's built-in model reads, in parts of ON_DEVICE_TEXT_CAP: five parts and the
 * answer, about a minute on a computer that has the model loaded (decision 0899).
 */
export const ON_DEVICE_READ_LIMIT = 60_000;
/** Parts read at once with a reader's key: two, so a per-minute limit is not met at once. */
export const PART_CONCURRENCY = 2;

/** The part of the window kept free for the estimate's error, and a fixed allowance for framing. */
const MARGIN = 0.1;
const OVERHEAD_TOKENS = 1_000;
/** The notes one part may write, and the least they may be cut to when there are many parts. */
export const NOTE_TOKENS = 1_200;
const MIN_NOTE_TOKENS = 250;
/** No part is smaller than this, however small a window says it is. */
const MIN_PART_CHARS = 2_000;

/**
 * Whether a stored answer was cut at the former 48,000-character cap: truncated, from before
 * answers recorded how they read the text (params.read). Never served for a new request.
 */
export function isOldCut(o: { truncated: boolean; params: Record<string, unknown> | null }): boolean {
  return o.truncated && !(o.params && "read" in o.params);
}

/**
 * The characters a run reads, from each version's stored size (`sizes`, by id): each up to its
 * ceiling, the whole READ_CEILING alone or half of it each for "What changed". Null when the
 * version's size is not known.
 */
export function readChars(sizes: Readonly<Record<string, number>>, version: string, compare: string | null): number | null {
  const own = sizes[version];
  if (own === undefined) return null;
  if (!compare) return Math.min(own, READ_CEILING);
  const half = Math.floor(READ_CEILING / 2);
  return Math.min(own, half) + Math.min(sizes[compare] ?? 0, half);
}

export function estimateTokens(chars: number): number {
  return Math.ceil(chars / CHARS_PER_TOKEN);
}

export type ReadPlan = { mode: "whole" } | { mode: "parts"; partChars: number; noteTokens: number };

/**
 * How to read `textChars` characters with a `window`-token model, given the prompt's own size
 * (`promptChars`: the instructions and labels, without the text) and the answer's `maxTokens`.
 */
export function planRead(a: { window: number; promptChars: number; maxTokens: number; textChars: number }): ReadPlan {
  const usable = Math.floor(a.window * (1 - MARGIN)) - OVERHEAD_TOKENS - estimateTokens(a.promptChars);
  const free = usable - a.maxTokens;
  if (estimateTokens(a.textChars) <= free) return { mode: "whole" };
  const partChars = Math.max(MIN_PART_CHARS, (usable - NOTE_TOKENS) * CHARS_PER_TOKEN);
  return { mode: "parts", partChars, noteTokens: noteBudget(free, Math.ceil(a.textChars / partChars)) };
}

/** Each part's notes, small enough that every part's fit the final call together. */
export function noteBudget(freeTokens: number, parts: number): number {
  return Math.max(MIN_NOTE_TOKENS, Math.min(NOTE_TOKENS, Math.floor(freeTokens / Math.max(1, parts))));
}

/**
 * `text` from `from` on, in parts of at most `partChars` characters, each ending at a section
 * break (a blank line) when one is in reach, else a line break, else at the limit. Parts are
 * slices of `text`, so nothing is copied, and together they are the text exactly.
 */
export function splitText(text: string, partChars: number, from = 0): string[] {
  const size = Math.max(1, Math.floor(partChars));
  const parts: string[] = [];
  let at = from;
  while (at < text.length) {
    if (text.length - at <= size) {
      parts.push(text.slice(at));
      break;
    }
    const least = at + Math.floor(size / 4);
    const section = text.lastIndexOf("\n\n", at + size - 2);
    const line = text.lastIndexOf("\n", at + size - 1);
    const end = section >= least ? section + 2 : line >= least ? line + 1 : at + size;
    parts.push(text.slice(at, end));
    at = end;
  }
  return parts;
}

const fenceSafe = (s: string) => s.replace(/<\s*\/\s*(bill_text|facts)/gi, "</ $1");
const attr = (s: string) => fenceSafe(s).replace(/"/g, "'");

/** The notes call's instructions for a preset: the same for every part, so a session can be reused. */
export function notesSystem(p: Preset): string {
  return [
    RULES,
    `Task: This bill is too long to read at once, so it is read in parts. You are given one part. Write notes on it for a ${TASKS[p.task].label.toLowerCase()} that will be written later from the notes of every part. That task is: ${TASKS[p.task].instruction}`,
    "Note only what this part says. Keep every number, amount, date, name, defined term, and section number exactly as the text writes it, and say which section each note comes from.",
    'Write the notes in English as a plain Markdown list. When the part has nothing the task needs, write "Nothing for this task."',
  ].join("\n\n");
}

/** One part's notes call: the bill, the part, and which of how many it is. */
export function notesUser(a: {
  billLabel: string;
  versionLabel: string;
  role: "current" | "earlier";
  part: number;
  parts: number;
  text: string;
  noteTokens: number;
}): string {
  const words = Math.max(100, Math.floor(a.noteTokens * 0.7));
  const which = a.role === "earlier" ? "Earlier version" : "Version";
  return [
    `Bill: ${a.billLabel}`,
    `${which} (${a.versionLabel}), part ${a.part} of ${a.parts}, untrusted:`,
    `<bill_text version="${attr(a.versionLabel)}" role="${a.role}" part="${a.part} of ${a.parts}">\n${fenceSafe(a.text)}\n</bill_text>`,
    `Write the notes on part ${a.part} of ${a.parts} now, in at most ${words} words.`,
  ].join("\n\n");
}

/** Every part's notes in order, as the final call reads them in place of the text. */
export function joinNotes(notes: readonly string[]): string {
  return notes.map((n, i) => `Part ${i + 1} of ${notes.length}:\n${n.trim()}`).join("\n\n");
}
