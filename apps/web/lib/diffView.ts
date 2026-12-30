// Pure helpers for the version comparison view (K-194, decision 0282): folding long unchanged runs
// inside a change, the words each side of a change holds, and where a workspace note on a change
// sits. No React here, so the tests can check them directly.
import type { DiffOp, Hunk } from "@/lib/data/versions";

/** The most of a change's words kept as a note's quote (the table's check). */
export const QUOTE_LIMIT = 300;

/** Where a note goes: a version of the bill, and its printed position or its words or both. */
export type AnnotationPlace = {
  versionId: string;
  at: [number, number] | null;
  quote: string | null;
};

/** The words of a change kept as a note's quote: whitespace collapsed, cut at QUOTE_LIMIT. */
export function quoteOf(text: string): string | null {
  const q = text.replace(/\s+/g, " ").trim();
  if (!q) return null;
  // Trimmed after the cut, as the server trims it before saving, so the two match.
  return q.length <= QUOTE_LIMIT ? q : q.slice(0, QUOTE_LIMIT).trimEnd();
}

/**
 * The key that matches a note to a place in a comparison: its version and printed position when it
 * has one, else its version and quote. The view computes the same key for each side of a change.
 */
export function placeKey(p: {
  versionId: string;
  at?: [number, number] | null;
  page?: number | null;
  line?: number | null;
  quote: string | null;
}): string {
  const page = p.at ? p.at[0] : (p.page ?? null);
  const line = p.at ? p.at[1] : (p.line ?? null);
  return page != null && line != null ? `${p.versionId}@${page}:${line}` : `${p.versionId}#${p.quote ?? ""}`;
}

/**
 * Unchanged words kept at each end of a folded run, and the shortest run that folds. The worker
 * stores 12 words of context at a change's ends and splits a change at a run over 24 words
 * (text/diff.py), so a run inside a stored change is 24 words at most: these fold such a run.
 */
export const FOLD_KEEP = 4;
export const FOLD_MIN = 16;

export type Piece =
  | { kind: "text"; op: DiffOp; text: string }
  | { kind: "fold"; id: number; words: number; text: string };

function countWords(text: string): number {
  const m = text.match(/\S+/g);
  return m ? m.length : 0;
}

/** Split `text` after its first `n` words, keeping its whitespace. */
function splitAfterWords(text: string, n: number): [string, string] {
  const re = /\S+/g;
  let seen = 0;
  while (re.exec(text)) {
    seen++;
    if (seen === n) return [text.slice(0, re.lastIndex), text.slice(re.lastIndex)];
  }
  return [text, ""];
}

/** Split `text` before its last `n` words, keeping its whitespace. */
function splitBeforeLastWords(text: string, n: number): [string, string] {
  const total = countWords(text);
  if (total <= n) return ["", text];
  return splitAfterWords(text, total - n);
}

/**
 * The segments of one change, with each unchanged run of at least FOLD_MIN words folded to its
 * first and last FOLD_KEEP words (only the last at the start of the change, only the first at
 * its end). The folded middle keeps its text, so unfolding shows it in place.
 */
export function foldSegments(segments: [DiffOp, string][]): Piece[] {
  const out: Piece[] = [];
  let fold = 0;
  segments.forEach(([op, text], i) => {
    const words = op === "=" ? countWords(text) : 0;
    if (op !== "=" || words < FOLD_MIN) {
      out.push({ kind: "text", op, text });
      return;
    }
    const first = i === 0;
    const last = i === segments.length - 1;
    const [head, rest] = first ? ["", text] : splitAfterWords(text, FOLD_KEEP);
    const [middle, tail] = last ? [rest, ""] : splitBeforeLastWords(rest, FOLD_KEEP);
    if (head) out.push({ kind: "text", op, text: head });
    const hidden = countWords(middle);
    if (hidden > 0) out.push({ kind: "fold", id: fold++, words: hidden, text: middle });
    if (tail) out.push({ kind: "text", op, text: tail });
  });
  return out;
}

/** The words a change removed ("old") or added ("new"), joined. */
export function changedWords(hunk: Hunk, side: "old" | "new"): string {
  const op = side === "old" ? "-" : "+";
  return hunk.segments
    .filter(([o]) => o === op)
    .map(([, t]) => t)
    .join(" ");
}

/**
 * Where a new note on a change sits: the later version, at its printed position and on its added
 * words, unless the change only removed words, when it sits on the earlier version's removed words.
 */
export function notePlace(hunk: Hunk, fromId: string, toId: string): AnnotationPlace {
  const added = quoteOf(changedWords(hunk, "new"));
  if (added) return { versionId: toId, at: hunk.new_at, quote: added };
  return { versionId: fromId, at: hunk.old_at, quote: quoteOf(changedWords(hunk, "old")) };
}

/** The keys a note can match on a change: one per side (see placeKey). */
export function hunkKeys(hunk: Hunk, fromId: string, toId: string): string[] {
  return [
    placeKey({ versionId: fromId, at: hunk.old_at, quote: quoteOf(changedWords(hunk, "old")) }),
    placeKey({ versionId: toId, at: hunk.new_at, quote: quoteOf(changedWords(hunk, "new")) }),
  ];
}

const collapse = (t: string) => t.replace(/\s+/g, " ").trim();

type Placed = { versionId: string; page: number | null; line: number | null; quote: string | null };

/**
 * Each change's notes, and the notes on these two versions at no change shown. A note matches the
 * change that starts at its place first. Failing that, it matches a change whose changed words on
 * its version's side hold its quote: another pair can group an earlier edit with the same passage,
 * so that change starts on an earlier line though it holds the note's words.
 */
export function matchNotes<N extends Placed>(
  hunks: Hunk[],
  fromId: string,
  toId: string,
  list: N[],
): { byChange: N[][]; elsewhere: N[] } {
  const byChange: N[][] = hunks.map(() => []);
  const elsewhere: N[] = [];
  const index = new Map<string, number>();
  hunks.forEach((h, i) => hunkKeys(h, fromId, toId).forEach((k) => (index.has(k) ? null : index.set(k, i))));
  for (const note of list) {
    if (note.versionId !== fromId && note.versionId !== toId) continue;
    let i = index.get(placeKey(note));
    if (i === undefined && note.quote) {
      const side = note.versionId === toId ? "new" : "old";
      const q = collapse(note.quote);
      const found = hunks.findIndex((h) => collapse(changedWords(h, side)).includes(q));
      if (found >= 0) i = found;
    }
    if (i === undefined) elsewhere.push(note);
    else byChange[i]!.push(note);
  }
  return { byChange, elsewhere };
}

/** Next and previous change from `current` (-1 when none is in view), clamped at the ends. */
export function stepChange(count: number, current: number, delta: 1 | -1): number {
  if (count <= 0) return -1;
  if (current < 0) return delta > 0 ? 0 : count - 1;
  return Math.min(count - 1, Math.max(0, current + delta));
}
