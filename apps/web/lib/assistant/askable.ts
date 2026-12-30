// K-765 (decision 0729): whether the text in the search bar reads like a question or a request, so
// the dialog can offer one plain "Ask Kestrel: ..." row under its results. This is a pure rule: it
// never calls a model, never fetches, and adds nothing to the first load beyond itself. A bill
// number is always a search, even when it ends in a question mark; the bill-number parser is the
// site's own (`billKeys` in lib/search.ts), so "HB 1000", "SB5001", "ESSB 5001", and "hb1000" all
// stay searches.
import { billKeys } from "@/lib/search";

/** The words that open a question or a request: "who voted", "list the bills", "count them". */
const QUESTION_WORDS = new Set([
  "who",
  "what",
  "when",
  "where",
  "which",
  "why",
  "how",
  "is",
  "are",
  "does",
  "do",
  "did",
  "can",
  "should",
  "will",
  "list",
  "show",
  "find",
  "compare",
  "count",
]);

/** The first word with the punctuation a reader might put around it removed. */
function firstWord(text: string): string {
  return text
    .split(/\s+/, 1)[0]!
    .toLowerCase()
    .replace(/^[^\p{L}]+|[^\p{L}]+$/gu, "");
}

/**
 * True when the dialog should offer the Ask row: the text has a question word at the start, a
 * question mark, or more than four words, and it is not a bill number. A single plain word and a
 * two-word name are searches, not questions.
 */
export function isAskable(raw: string): boolean {
  const text = raw.trim();
  if (!text) return false;
  // "HB 1000?" is still the bill, not a question about it.
  if (billKeys(text.replace(/[?!.,;:]+$/u, "").trim()).length > 0) return false;
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length === 1 && !text.includes("?")) return false;
  if (text.includes("?")) return true;
  if (words.length > 4) return true;
  return QUESTION_WORDS.has(firstWord(text));
}
