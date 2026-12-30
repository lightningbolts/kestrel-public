// The draft diff (spec section 16, "Diff"): base section text against the edited text.
//
// 1. Both texts split into tokens: words, single punctuation marks, and runs of whitespace.
// 2. A longest common subsequence of tokens. Sections are short, so the O(n·m) table is fine;
//    above 2,000 tokens per side (after the common start and end are set aside) the Myers
//    O((n+m)·D) algorithm runs instead. Both give a shortest edit script. The spec names
//    diff-match-patch for the second case; this is the same algorithm without the dependency,
//    as the worker's diff did in decision 0010 (decision 0017).
// 3. Runs merge: whitespace between two changes joins them, and a change that starts or ends
//    inside a word widens to the whole word, because an amendment strikes whole words
//    ("(10)" becomes "(25)", never "1" becomes "2").
// 4. Each change is a base range [start, end) and the edited text that replaces it. A pure
//    insertion slides left over repeated words to where a person would have typed it.
//
// This runs in the browser on every keystroke and on the server, so it is plain TypeScript with
// no imports.

export type Op = "=" | "-" | "+";
export type Segment = [Op, string];

export type Change = {
  /** Character range in the base text. start === end for a pure insertion. */
  start: number;
  end: number;
  /** Base text struck and edited text inserted, trimmed of surrounding whitespace. */
  deleted: string;
  inserted: string;
};

const TOKEN = /[\p{L}\p{N}_]+|[^\p{L}\p{N}_\s]|\s+/gu;
const LCS_MAX_TOKENS = 2000;

export function tokens(text: string): string[] {
  return text.match(TOKEN) ?? [];
}

// Spacing never counts as a change, but a paragraph break is not a space: keeping the two apart
// puts an inserted sentence at the end of its paragraph, not at the start of the next one.
const key = (t: string): string => (/^\s/.test(t) ? (t.includes("\n") ? "\n" : " ") : t);

/** Pairs of matching token indexes (i in a, j in b), in order, from the LCS table. */
function lcsPairs(a: string[], b: string[]): [number, number][] {
  const n = a.length;
  const m = b.length;
  const w = m + 1;
  const table = new Uint32Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i * w + j] =
        a[i] === b[j]
          ? table[(i + 1) * w + j + 1]! + 1
          : Math.max(table[(i + 1) * w + j]!, table[i * w + j + 1]!);
    }
  }
  const pairs: [number, number][] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      pairs.push([i, j]);
      i++;
      j++;
    } else if (table[(i + 1) * w + j]! >= table[i * w + j + 1]!) i++;
    else j++;
  }
  return pairs;
}

/** Pairs of matching token indexes by Myers' greedy algorithm, with the trace kept for backtracking. */
function myersPairs(a: string[], b: string[]): [number, number][] {
  const n = a.length;
  const m = b.length;
  const max = n + m;
  const offset = max;
  let v: Int32Array = new Int32Array(2 * max + 2);
  const trace: Int32Array[] = [];
  let done = false;
  for (let d = 0; d <= max && !done; d++) {
    trace.push(v.slice());
    for (let k = -d; k <= d; k += 2) {
      let x =
        k === -d || (k !== d && v[offset + k - 1]! < v[offset + k + 1]!)
          ? v[offset + k + 1]!
          : v[offset + k - 1]! + 1;
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) {
        x++;
        y++;
      }
      v[offset + k] = x;
      if (x >= n && y >= m) {
        done = true;
        break;
      }
    }
  }
  trace.push(v);
  // Walk back from (n, m) through the saved frontiers.
  const pairs: [number, number][] = [];
  let x = n;
  let y = m;
  for (let d = trace.length - 2; d >= 0 && (x > 0 || y > 0); d--) {
    v = trace[d]!;
    const k = x - y;
    const prevK =
      k === -d || (k !== d && v[offset + k - 1]! < v[offset + k + 1]!) ? k + 1 : k - 1;
    const prevX = d === 0 ? 0 : v[offset + prevK]!;
    const prevY = prevX - prevK;
    while (x > prevX && y > prevY) {
      x--;
      y--;
      pairs.push([x, y]);
    }
    if (d > 0) {
      x = prevX;
      y = prevY;
    }
  }
  return pairs.reverse();
}

/** The word diff of `base` against `edited`, as segments. Whitespace never counts as a change. */
export function diff(base: string, edited: string): Segment[] {
  const a = tokens(base);
  const b = tokens(edited);
  const ka = a.map(key);
  const kb = b.map(key);
  let pre = 0;
  while (pre < ka.length && pre < kb.length && ka[pre] === kb[pre]) pre++;
  let suf = 0;
  while (
    suf < ka.length - pre &&
    suf < kb.length - pre &&
    ka[ka.length - 1 - suf] === kb[kb.length - 1 - suf]
  )
    suf++;
  const midA = ka.slice(pre, ka.length - suf);
  const midB = kb.slice(pre, kb.length - suf);
  const mid =
    midA.length <= LCS_MAX_TOKENS && midB.length <= LCS_MAX_TOKENS
      ? lcsPairs(midA, midB)
      : myersPairs(midA, midB);
  const pairs: [number, number][] = [];
  for (let i = 0; i < pre; i++) pairs.push([i, i]);
  for (const [i, j] of mid) pairs.push([i + pre, j + pre]);
  for (let s = suf; s > 0; s--) pairs.push([a.length - s, b.length - s]);

  const out: Segment[] = [];
  const push = (op: Op, text: string) => {
    if (!text) return;
    const last = out[out.length - 1];
    if (last && last[0] === op) last[1] += text;
    else out.push([op, text]);
  };
  let i = 0;
  let j = 0;
  for (const [pi, pj] of [...pairs, [a.length, b.length] as [number, number]]) {
    push("-", a.slice(i, pi).join(""));
    push("+", b.slice(j, pj).join(""));
    if (pi < a.length) push("=", b[pj]!); // the edited spacing, so the redline shows what was typed
    i = pi + 1;
    j = pj + 1;
  }
  return out;
}

const isSpace = (c: string | undefined): boolean => c === undefined || /\s/.test(c);
const isWord = (c: string | undefined): boolean => c !== undefined && /[\p{L}\p{N}_]/u.test(c);

/**
 * The changes from `base` to `edited`: merged, widened to whole words, and with whitespace-only
 * differences dropped. Offsets are into `base` and `edited`.
 */
export function changes(base: string, edited: string): Change[] {
  // Raw changes from the segments, with base and edited offsets. Equal segments carry the edited
  // spelling, which matches the base except in whitespace; track both lengths through tokens.
  const a = tokens(base);
  const segs = diff(base, edited);
  type Raw = { start: number; end: number; editStart: number; editEnd: number };
  const raw: Raw[] = [];
  let bi = 0; // base offset
  let ei = 0; // edited offset
  let ti = 0; // base token index
  let open: Raw | null = null;
  for (const [op, text] of segs) {
    if (op === "=") {
      if (open) raw.push(open);
      open = null;
      // Advance through the base tokens this equal run covers (same tokens, maybe other spacing).
      const n = tokens(text).length;
      for (let k = 0; k < n; k++) bi += a[ti++]!.length;
      ei += text.length;
      continue;
    }
    open ??= { start: bi, end: bi, editStart: ei, editEnd: ei };
    if (op === "-") {
      const n = tokens(text).length;
      for (let k = 0; k < n; k++) bi += a[ti++]!.length;
      open.end = bi;
    } else {
      ei += text.length;
      open.editEnd = ei;
    }
  }
  if (open) raw.push(open);

  // Widen to whole words: the start goes back to the start of its word and any punctuation
  // fixed to it, so an anchor is always whole words; the end goes on to the end of its word, and
  // past a closing bracket the struck text opened. A pure insertion widens only when it falls
  // between two letters or digits.
  const widened = raw.map((c) => {
    const r = { ...c };
    if (r.start === r.end && !(isWord(base[r.start - 1]) && isWord(base[r.start]))) return r;
    if (!isSpace(base[r.start])) {
      while (r.start > 0 && !isSpace(base[r.start - 1])) {
        r.start--;
        r.editStart--;
      }
    }
    if (isWord(base[r.end - 1])) {
      while (isWord(base[r.end])) {
        r.end++;
        r.editEnd++;
      }
    }
    let open = 0;
    for (const ch of base.slice(r.start, r.end)) open += ch === "(" ? 1 : ch === ")" ? -1 : 0;
    while (open > 0 && base[r.end] === ")") {
      r.end++;
      r.editEnd++;
      open--;
    }
    const quotes = (base.slice(r.start, r.end).match(/"/g) ?? []).length;
    if (quotes % 2 === 1 && base[r.end] === '"') {
      r.end++;
      r.editEnd++;
    }
    return r;
  });
  // Merge changes that overlap, touch, or sit across whitespace alone. Each edge keeps the edited
  // offset of the change it came from: a widened edge that ran through a neighbouring change is
  // only right in that neighbour's own numbers.
  const merged: Raw[] = [];
  for (const c of widened) {
    const last = merged[merged.length - 1];
    if (last && (c.start < last.end || /^\s*$/.test(base.slice(last.end, c.start)))) {
      if (c.end >= last.end) {
        last.end = c.end;
        last.editEnd = c.editEnd;
      }
    } else merged.push({ ...c });
  }

  const out: Change[] = [];
  const norm = (s: string) => s.replace(/\s+/g, " ").trim();
  for (const c of merged) {
    let deleted = base.slice(c.start, c.end);
    let inserted = edited.slice(c.editStart, c.editEnd);
    if (norm(deleted) === norm(inserted)) continue; // spacing only
    // Words both sides share at either end are not part of the change. The LCS can leave them in
    // when two alignments tie ("term;\n(" struck and "(" inserted).
    const pre = sharedWords(deleted, inserted, false);
    const suf = sharedWords(deleted.slice(pre), inserted.slice(pre), true);
    const from = c.start + pre;
    deleted = deleted.slice(pre, deleted.length - suf);
    inserted = inserted.slice(pre, inserted.length - suf);
    // Whitespace around the struck text is not part of it.
    const start = deleted.trim() ? from + (deleted.length - deleted.trimStart().length) : from;
    const end = deleted.trim() ? from + deleted.trimEnd().length : start;
    if (deleted.trim()) out.push({ start, end, deleted: deleted.trim(), inserted: inserted.trim() });
    else out.push(slideInsertion(base, start, inserted.trim()));
  }
  return out;
}

/**
 * Length of the longest run that `a` and `b` share at their start (or end, with `atEnd`), cut
 * where both have whitespace or end, so a shared run is always whole words.
 */
function sharedWords(a: string, b: string, atEnd: boolean): number {
  let n = 0;
  const max = Math.min(a.length, b.length);
  while (n < max && (atEnd ? a[a.length - 1 - n] === b[b.length - 1 - n] : a[n] === b[n])) n++;
  const cut = (s: string, k: number) => {
    const i = atEnd ? s.length - k - 1 : k;
    return k === s.length || /\s/.test(s[i]!);
  };
  while (n > 0 && !(cut(a, n) && cut(b, n))) n--;
  return n;
}

/**
 * Move a pure insertion left, a word at a time, while the inserted text ends with the word that
 * stands before it. Both places give the same text, and the earlier one reads as a person wrote
 * it: "(1) [The legislature intends to act. (2)] The legislature finds" rather than
 * "(1) The legislature [intends to act. (2) The legislature] finds".
 */
function slideInsertion(base: string, start: number, inserted: string): Change {
  let at = start;
  let text = inserted;
  for (;;) {
    const m = /(\s+)(\S+)$/.exec(text);
    if (!m) break;
    let e = at;
    while (e > 0 && /\s/.test(base[e - 1]!)) e--;
    let k = e;
    while (k > 0 && !/\s/.test(base[k - 1]!)) k--;
    if (k === e || base.slice(k, e) !== m[2]) break;
    const sep = base.slice(e, at) || " ";
    text = m[2] + sep + text.slice(0, m.index);
    at = k;
  }
  return { start: at, end: at, deleted: "", inserted: text };
}

/** Count of changes, for the section heading's live count. */
export function changeCount(base: string, edited: string): number {
  return base === edited ? 0 : changes(base, edited).length;
}
