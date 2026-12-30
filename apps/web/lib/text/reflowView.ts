// The public bill text without the printer's line-end hyphens (K-455, decision 0513): the pure
// parts the bill text page, the version comparison, and search passages share. lib/text/reflow.ts
// decides each section's rewrites; this moves offsets between the stored and the cleaned text, puts
// the rewrites of several sections together where text is not tied to one section (a comparison's
// change, a search passage), and cleans a comparison's changes so a hyphen alone is never a change.
// Cleaning only deletes characters, so every offset maps through the list of removed ones.
import type { DiffOp, Hunk } from "@/lib/data/versions";
import { rejoinWithMap, shift, type Join } from "@/lib/text/reflow";

/**
 * The stored-text offsets just after every hyphen in `sections` (in the version's offsets): the
 * only printed-line ends the cleaning looks at, so the page reads those lines and no others.
 */
export function hyphenEnds(sections: readonly { body: string; charStart: number }[]): number[] {
  const out: number[] = [];
  for (const s of sections) {
    for (let h = s.body.indexOf("-"); h >= 0; h = s.body.indexOf("-", h + 1)) out.push(s.charStart + h + 1);
  }
  return out;
}

/** The offset in the stored text of offset `cleaned` in the cleaned text (sorted `removed`). */
export function storedOffset(removed: readonly number[], cleaned: number): number {
  let o = cleaned;
  for (const r of removed) {
    if (r <= o) o++;
    else break;
  }
  return o;
}

const NOT_WORD = "(?<![\\p{L}\\p{N}_-])";
const NOT_WORD_AFTER = "(?![\\p{L}\\p{N}_-])";
const escape = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * The rewrites of several sections, for text that is not tied to one of them. A rewrite is kept
 * only when every section that holds its stored form rewrites it the same way: where one section
 * keeps "low-income" and another joins it, the hyphen stays (the conservative rule of reflow.ts).
 */
export function mergeJoins(sections: readonly { body: string; joins: readonly Join[] }[]): Join[] {
  const to = new Map<string, string>();
  const bad = new Set<string>();
  for (const s of sections) {
    for (const j of s.joins) {
      if (to.has(j.from) && to.get(j.from) !== j.to) bad.add(j.from);
      else to.set(j.from, j.to);
    }
  }
  if (to.size === 0) return [];
  const alt = [...to.keys()]
    .sort((a, b) => b.length - a.length)
    .map(escape)
    .join("|");
  const re = new RegExp(`${NOT_WORD}(?:${alt})${NOT_WORD_AFTER}`, "gu");
  for (const s of sections) {
    const own = new Set(s.joins.map((j) => j.from));
    for (const m of s.body.matchAll(re)) if (!own.has(m[0])) bad.add(m[0]);
  }
  for (const b of bad) to.delete(b);
  // As in sectionJoins, a rewrite never yields another's `from`, so cleaning twice changes nothing.
  return [...to].filter(([, t]) => !to.has(t)).map(([from, t]) => ({ from, to: t }));
}

/** The stored forms in `text` a rewrite could take: letters, a hyphen (and maybe a space or a newline), letters. */
export function hyphenWords(text: string): string[] {
  const out = new Set<string>();
  for (const m of text.matchAll(/(?<![\p{L}\p{N}_-])\p{L}+-[ \n]?\p{L}+(?![\p{L}\p{N}_-])/gu)) out.add(m[0]);
  return [...out];
}

/**
 * `text` cleaned, keeping the characters in `marks` (a search passage's start and stop of a match,
 * which no bill text holds) on the same characters: they are taken out, the text cleaned, and each
 * put back at its offset moved past the removed characters before it.
 */
export function cleanMarked(text: string, joins: readonly Join[], marks: string): string {
  if (joins.length === 0) return text;
  const at: [number, string][] = [];
  let plain = "";
  for (const ch of text) {
    if (marks.includes(ch)) at.push([plain.length, ch]);
    else plain += ch;
  }
  const r = rejoinWithMap(plain, [...joins]);
  if (r.removed.length === 0) return text;
  let out = "";
  let from = 0;
  for (const [p, ch] of at) {
    const q = shift(r.removed, p);
    out += r.text.slice(from, q) + ch;
    from = q;
  }
  return out + r.text.slice(from);
}

// The worker's diff tokens (kestrel_ingest.text.diff): words, single marks, and runs of whitespace,
// which compare equal to each other.
const TOKEN = /[\p{L}\p{N}_]+|[^\p{L}\p{N}_\s]|\s+/gu;
const key = (t: string) => (/^\s/.test(t) ? " " : t);
const countWords = (t: string) => (t.match(/[\p{L}\p{N}_]+/gu) ?? []).length;

/** `a` and `b` split into a common start, their own middles, and a common end, by tokens. */
function trimCommon(a: string, b: string): [string, string, string, string] {
  const ta = a.match(TOKEN) ?? [];
  const tb = b.match(TOKEN) ?? [];
  let p = 0;
  while (p < ta.length && p < tb.length && key(ta[p]!) === key(tb[p]!)) p++;
  let s = 0;
  while (s < ta.length - p && s < tb.length - p && key(ta[ta.length - 1 - s]!) === key(tb[tb.length - 1 - s]!)) s++;
  const pre = tb.slice(0, p).join("");
  const suf = tb.slice(tb.length - s).join("");
  return [pre, ta.slice(p, ta.length - s).join(""), tb.slice(p, tb.length - s).join(""), suf];
}

/** One side of a change ("old": unchanged and removed text; "new": unchanged and added), cleaned. */
function cleanSide(segments: [DiffOp, string][], side: "-" | "+", joins: readonly Join[]): (string | null)[] {
  const mine = segments.map(([op]) => op === "=" || op === side);
  const text = segments.map(([, t], i) => (mine[i] ? t : "")).join("");
  const r = rejoinWithMap(text, [...joins]);
  let at = 0;
  return segments.map(([, t], i) => {
    if (!mine[i]) return null;
    const out = r.text.slice(shift(r.removed, at), shift(r.removed, at + t.length));
    at += t.length;
    return out;
  });
}

/**
 * A comparison's changes with each version's text cleaned by its own rewrites, and the word
 * counts' change. Unchanged text is the later version's, as the worker stores it. Where cleaning
 * touched a change, its removed and added text lose their common start and end, so "assist-ance"
 * against "assistance" is no change, and a change left with nothing removed or added is dropped.
 */
export function cleanHunks(
  hunks: readonly Hunk[],
  oldJoins: readonly Join[],
  newJoins: readonly Join[],
): { hunks: Hunk[]; added: number; removed: number } {
  let added = 0;
  let removed = 0;
  const out: Hunk[] = [];
  for (const h of hunks) {
    const olds = cleanSide(h.segments, "-", oldJoins);
    const news = cleanSide(h.segments, "+", newJoins);
    const cleaned = h.segments.map(([op, t], i): [DiffOp, string, boolean] => {
      const c = (op === "-" ? olds[i] : news[i]) ?? t;
      return [op, c, c !== t];
    });
    if (!cleaned.some(([, , touched]) => touched)) {
      out.push(h);
      continue;
    }
    const segs: [DiffOp, string][] = [];
    const push = (op: DiffOp, t: string) => {
      if (!t) return;
      const last = segs[segs.length - 1];
      if (last && last[0] === op) last[1] += t;
      else segs.push([op, t]);
    };
    for (let i = 0; i < cleaned.length; ) {
      if (cleaned[i]![0] === "=") {
        push("=", cleaned[i]![1]);
        i++;
        continue;
      }
      let j = i;
      while (j < cleaned.length && cleaned[j]![0] !== "=") j++;
      const run = cleaned.slice(i, j);
      if (!run.some(([, , touched]) => touched)) {
        for (const [op, t] of run) push(op, t);
      } else {
        const a = run.filter(([op]) => op === "-").map(([, t]) => t).join("");
        const b = run.filter(([op]) => op === "+").map(([, t]) => t).join("");
        const [pre, x, y, suf] = trimCommon(a, b);
        push("=", pre);
        push("-", x);
        push("+", y);
        push("=", suf);
      }
      i = j;
    }
    for (const [op, t] of h.segments) {
      if (op === "+") added -= countWords(t);
      if (op === "-") removed -= countWords(t);
    }
    if (!segs.some(([op]) => op !== "=")) continue;
    for (const [op, t] of segs) {
      if (op === "+") added += countWords(t);
      if (op === "-") removed += countWords(t);
    }
    out.push({ ...h, segments: segs });
  }
  return { hunks: out, added, removed };
}
