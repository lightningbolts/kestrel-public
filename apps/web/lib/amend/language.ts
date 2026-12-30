// Amendment language from a draft's edits (spec section 16, "Amendment language").
//
// | Change            | Generated line                                                          |
// | Delete and insert | On page 1, line 11, after "fewer than" strike "10" and insert "25"      |
// | Delete only       | On page 1, line 11, after "fewer than" strike "10"                      |
// | Insert only       | On page 1, line 8, after "January 1, 2028." insert "No employer may …"  |
//
// The anchor is the two words before the change, within the same paragraph. The page and line
// are those of the anchor's last character, found through core.bill_version_lines, so a reader
// finds the anchor on the cited line and the change right after it. The rules the spec leaves
// open (decision 0017):
//
// - An anchor that already appears earlier on the cited line grows a word at a time (up to six)
//   until it is the first match on that line.
// - A change at the start of a paragraph has no anchor. A strike cites the line of its first
//   word ("On page 3, line 16, strike ..."), and an insertion goes before the next two words.
// - A strike longer than 12 words, or one that ends two or more lines below where it starts,
//   is written the long way: "beginning on line 11, after "x", strike all material through
//   "y z" on line 14".
// - Inserted text with a paragraph break is set out as "insert the following:" and the text.
// - The title is cited as "line 2 of the title", the Washington form.

import { changes, type Change } from "./diff";
import { rejoin, type Join } from "@/lib/text/reflow";

export type PrintedLine = { page: number; line: number; charStart: number; charEnd: number };

export type BaseSection = {
  id: string;
  ordinal: number;
  heading: string;
  body: string;
  /** Offset of the body in the version's clean text, the space the printed lines use. */
  charStart: number;
  /**
   * The rewrites that took the printer's line-end hyphens out of `body` (lib/text/reflow.ts, K-452),
   * when it was cleaned. An edited text is cleaned the same way before it is compared, so a draft
   * saved from the stored text reads the same as one saved from the cleaned text.
   */
  joins?: Join[];
};

export type AmendmentLine = {
  sectionId: string;
  heading: string;
  page: number;
  line: number;
  text: string;
  change: Change;
};

const LONG_STRIKE_WORDS = 12;
const MAX_ANCHOR_WORDS = 6;

/** The printed line holding `offset` (in clean-text space), or the next one after a gap. */
export function locate(lines: PrintedLine[], offset: number): PrintedLine | null {
  // Lines are sorted by charStart; binary search for the first line ending after the offset.
  let lo = 0;
  let hi = lines.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid]!.charEnd <= offset) lo = mid + 1;
    else hi = mid;
  }
  return lines[lo] ?? lines[lines.length - 1] ?? null;
}

const q = (s: string) => `"${s}"`;
const words = (s: string) => s.split(/\s+/).filter(Boolean);

/** Start offsets of the whitespace-separated chunks in `text`. */
function chunkStarts(text: string, from: number, to: number): number[] {
  const out: number[] = [];
  for (let i = from; i < to; i++) {
    if (!/\s/.test(text[i]!) && (i === from || /\s/.test(text[i - 1]!))) out.push(i);
  }
  return out;
}

function paragraphStart(body: string, offset: number): number {
  return body.lastIndexOf("\n", offset - 1) + 1;
}

function paragraphEnd(body: string, offset: number): number {
  const i = body.indexOf("\n", offset);
  return i < 0 ? body.length : i;
}

type Anchor = { text: string; end: number }; // `end` is a body offset just past the anchor

/** The two words before `offset` in its paragraph, grown until first on its printed line. */
function anchorBefore(
  section: BaseSection,
  lines: PrintedLine[],
  offset: number,
): Anchor | null {
  const body = section.body;
  let end = offset;
  while (end > 0 && /[ \t]/.test(body[end - 1]!)) end--;
  const p = paragraphStart(body, offset);
  if (end <= p) return null;
  const starts = chunkStarts(body, p, end);
  if (starts.length === 0) return null;
  const line = locate(lines, section.charStart + end - 1);
  for (let n = Math.min(2, starts.length); n <= Math.min(MAX_ANCHOR_WORDS, starts.length); n++) {
    const start = starts[starts.length - n]!;
    const text = body.slice(start, end);
    if (!line) return { text, end };
    const lineStart = Math.max(line.charStart - section.charStart, 0);
    const first = body.indexOf(text, Math.min(lineStart, start));
    if (first === start || n === Math.min(MAX_ANCHOR_WORDS, starts.length)) return { text, end };
  }
  return null;
}

function cite(section: BaseSection, at: PrintedLine): string {
  return `On page ${at.page}, line ${at.line}${section.ordinal === 0 ? " of the title" : ""}`;
}

function insertion(text: string): string {
  return text.includes("\n") ? `insert the following:\n${q(text)}` : `insert ${q(text)}`;
}

/** One amendment line for one change in one section. */
export function amendmentLine(
  section: BaseSection,
  lines: PrintedLine[],
  change: Change,
): AmendmentLine | null {
  const body = section.body;
  const g = section.charStart;
  const anchor = anchorBefore(section, lines, change.start);
  const result = (at: PrintedLine | null, text: string): AmendmentLine | null =>
    at && { sectionId: section.id, heading: section.heading, page: at.page, line: at.line, text, change };

  if (!change.deleted) {
    // Insert only.
    if (anchor) {
      const at = locate(lines, g + anchor.end - 1);
      return result(at, `${at ? cite(section, at) : ""}, after ${q(anchor.text)} ${insertion(change.inserted)}`);
    }
    const pe = paragraphEnd(body, change.start);
    const next = chunkStarts(body, change.start, pe).slice(0, 2);
    let stop = next[next.length - 1] ?? change.start;
    while (stop < pe && !/\s/.test(body[stop]!)) stop++;
    const beforeText = next.length ? body.slice(next[0], stop) : "";
    const at = locate(lines, g + (next[0] ?? change.start));
    return result(at, `${at ? cite(section, at) : ""}, before ${q(beforeText)} ${insertion(change.inserted)}`);
  }

  const first = locate(lines, g + change.start);
  const last = locate(lines, g + change.end - 1);
  const at = anchor ? locate(lines, g + anchor.end - 1) : first;
  if (!at || !first || !last) return null;
  const struck = words(change.deleted);
  const spanLines =
    last.page !== first.page ? Infinity : Math.abs(last.line - first.line);
  const long = struck.length > LONG_STRIKE_WORDS || spanLines >= 2;
  const and = change.inserted ? ` and ${insertion(change.inserted)}` : "";

  if (long) {
    const through = struck.slice(-2).join(" ");
    const where = last.page === at.page ? `on line ${last.line}` : `on page ${last.page}, line ${last.line}`;
    const title = section.ordinal === 0 ? " of the title" : "";
    const lead = anchor
      ? `On page ${at.page}, beginning on line ${at.line}${title}, after ${q(anchor.text)}, strike all material`
      : `On page ${at.page}, beginning on line ${at.line}${title} with ${q(struck.slice(0, 2).join(" "))}, strike all material`;
    return result(at, `${lead} through ${q(through)} ${where}${and}`);
  }
  const after = anchor ? `, after ${q(anchor.text)}` : "";
  return result(at, `${cite(section, at)}${after} strike ${q(change.deleted.replace(/\s+/g, " "))}${and}`);
}

/**
 * Every amendment line for a draft, in the order of the bill. `edited` maps a section id to its
 * edited text; sections not in it are unchanged.
 */
export function amendmentLines(
  sections: BaseSection[],
  lines: PrintedLine[],
  edited: Record<string, string>,
): AmendmentLine[] {
  const sorted = [...lines].sort((a, b) => a.charStart - b.charStart);
  const out: AmendmentLine[] = [];
  for (const s of [...sections].sort((a, b) => a.ordinal - b.ordinal)) {
    const saved = edited[s.id];
    if (saved === undefined) continue;
    const text = rejoin(saved, s.joins);
    if (text === s.body) continue;
    for (const c of changes(s.body, text)) {
      const line = amendmentLine(s, sorted, c);
      if (line) out.push(line);
    }
  }
  return out;
}
