// Bill text for reading and editing, with the printer's line-end hyphens taken out (K-452).
//
// The worker stores a version's text as `pdf_lines.extract` builds it: wrapped printed lines are
// already joined with a space, an indented line starts a paragraph ("\n"), and the margin numbers
// are not in the text. What it keeps is the hyphen of a word the printer broke at the end of a
// line: "foreign assist-" / "ance" is stored as "assist-ance" (and, in text read before
// 2026-11-21, as "assist- ance"). A text area or a redline then shows "assist-ance", and the
// browser wraps it at the hyphen. The stored text never changes (AGENTS.md rule 3); this cleans
// it on read, and only where the line table says a printed line ended in a hyphen.
//
// Whether such a hyphen is the printer's or the word's own cannot always be told. Washington, for
// one, never breaks a word at a line end, and its line-end hyphens are real compounds
// ("trade-" / "exposed", "low-" / "income"), while Congress and New York break words by syllable
// ("Representa-" / "tives", "gover-" / "nor"). The rule is conservative: the hyphen goes only on
// evidence, and stays when in doubt. For a line-end "X-Y", where X and Y are the letters on
// either side, in this order:
//
// 1. It stays when either side is not letters (a digit, "1-" / "2", or a dash after a space),
//    when another hyphen or a digit touches the word ("best-in-" / "class"), when Y starts with
//    a capital ("Puget-" / "Sound", or a heading in capitals).
// 2. It stays when "X-Y" appears in the section away from a line end: the word is written that way.
// 3. It goes when "XY" appears in the section as a word ("section", "Consolidated").
// 4. It stays when X is a prefix that takes a hyphen ("self-", "half-") or Y is a word often set
//    after one ("-based", "-owned", "-term").
// 5. It goes when Y is a suffix that is not a word by itself ("-tion", "-ance", "-ing").
// 6. It stays when X and Y each appear in the section as words of their own: a compound.
// 7. It goes when the same section shows the printer breaking words (some hyphen went by rule 3
//    or 5), and stays otherwise.
//
// In the older text, a hyphen that stays loses the space after it ("low- income" reads
// "low-income"). Text read line by line keeps a newline after every printed line ("ac-" / "tivities"
// is stored "ac-\ntivities"): there the same rules apply to the newline, and a hyphen with no word
// on one side keeps its newline, which may end a paragraph (K-458).
//
// The evidence is the section's own body, so the same section always cleans the same way: on the
// drafting page, in a save, and in the Word export. Cleaning only deletes characters, so a
// cleaned offset maps back to a printed line by counting the characters removed before it, and
// the printed line table is moved into the cleaned text's offsets the same way. Cleaning twice
// gives the same text as cleaning once.

/** One rewrite of a section's text: `from` as stored, `to` with the line-end break taken out. */
export type Join = { from: string; to: string };

export type LineSpan = { charStart: number; charEnd: number };

// Prefixes Washington and Congress write with a hyphen, and words often set after a hyphen. A
// line-end hyphen next to one of them stays unless the section shows the joined word.
const PREFIXES = new Set(
  "self ex all half quasi well cross vice great full part long short high low large small one two three four five six seven eight nine ten first second third".split(
    " ",
  ),
);
const COMPOUND_TAILS = new Set(
  "in out up on off down over based owned operated related funded fired generated term time year month day level like free specific scale sized wide side making".split(
    " ",
  ),
);
// Word endings that are not words by themselves, so a line-end hyphen before one broke a word.
const SUFFIXES = new Set(
  "tion tions sion sions ment ments ance ances ence ences ency ancy ing ings ity ities ness ship ships ous ious eous ive ives ative atives able ible ably ibly ure ures eth teen tieth ized ization izations ism isms ist ists ated ating ial ially ical ically ary ory ery ly".split(
    " ",
  ),
);

const NOT_WORD = "(?<![\\p{L}\\p{N}_-])";
const NOT_WORD_AFTER = "(?![\\p{L}\\p{N}_-])";

const isLetter = (c: string | undefined): boolean => c !== undefined && /\p{L}/u.test(c);
const touches = (c: string | undefined): boolean => c !== undefined && /[\p{L}\p{N}_-]/u.test(c);

// `wx` and `wy` are x and y grown over any letters, digits, and hyphens touching them: the whole
// word a kept hyphen's rewrite must match, since a rewrite never starts or ends inside a word.
type Candidate = { x: string; y: string; wx: string; wy: string; sep: Sep; verdict: "keep" | "join" | null };
// What follows a line-end hyphen: nothing (the worker joined the lines), a space (older text), or a
// newline (text read line by line, such as many Congress and Montana versions; K-458).
type Sep = "-" | "- " | "-\n";

/**
 * The rewrites for one section: `body` starts at `bodyStart` in the version's text, the space
 * `lines` (the version's printed lines, in any order) use.
 */
export function sectionJoins(body: string, bodyStart: number, lines: LineSpan[]): Join[] {
  const ends = new Set(lines.map((l) => l.charEnd));
  const starts = new Set(lines.map((l) => l.charStart));
  // Body offsets of hyphens that end a printed line, and what follows (see Sep).
  const breakAt = (h: number): Sep | null => {
    const g = bodyStart + h;
    if (body[h] !== "-" || !ends.has(g + 1)) return null;
    if (starts.has(g + 1)) return "-";
    if (body[h + 1] === " " && starts.has(g + 2)) return "- ";
    if (body[h + 1] === "\n" && starts.has(g + 2)) return "-\n";
    return null;
  };

  const found: Candidate[] = [];
  for (let h = body.indexOf("-"); h >= 0; h = body.indexOf("-", h + 1)) {
    const sep = breakAt(h);
    if (!sep) continue;
    let a = h;
    while (isLetter(body[a - 1])) a--;
    let b = h + sep.length;
    while (isLetter(body[b])) b++;
    const x = body.slice(a, h);
    const y = body.slice(h + sep.length, b);
    // A newline after a hyphen with no word on both sides may be a paragraph break: leave it.
    if (sep === "-\n" && (x === "" || y === "")) continue;
    // Rule 1: only letters on both sides, nothing else touching the word, no capital after.
    const plain =
      x !== "" &&
      y !== "" &&
      !touches(body[a - 1]) &&
      !touches(body[b]) &&
      !/^\p{Lu}/u.test(y);
    let wa = a;
    while (touches(body[wa - 1])) wa--;
    let wb = b;
    while (touches(body[wb])) wb++;
    found.push({ x, y, wx: body.slice(wa, h), wy: body.slice(h + sep.length, wb), sep, verdict: plain ? null : "keep" });
  }
  if (found.length === 0) return [];

  // Rule 2 needs "X-Y" away from a line end, so collect the inline hyphens first.
  const inline = new Set<string>();
  for (const m of body.matchAll(/(?<![\p{L}\p{N}_-])(\p{L}+)-(\p{L}+)(?![\p{L}\p{N}_-])/gu)) {
    if (!breakAt(m.index + m[1]!.length)) inline.add(`${m[1]}-${m[2]}`.toLowerCase());
  }
  // The section's words that stand alone (no letter, digit, or hyphen touching), in lower case.
  const words = new Set<string>();
  for (const m of body.matchAll(/(?<![\p{L}\p{N}_-])\p{L}+(?![\p{L}\p{N}_-])/gu)) words.add(m[0].toLowerCase());
  for (const c of found) {
    if (c.verdict) continue;
    const lx = c.x.toLowerCase();
    const ly = c.y.toLowerCase();
    if (inline.has(`${lx}-${ly}`)) c.verdict = "keep";
    else if (words.has(lx + ly)) c.verdict = "join";
    else if (PREFIXES.has(lx) || COMPOUND_TAILS.has(ly)) c.verdict = "keep";
    else if (SUFFIXES.has(ly)) c.verdict = "join";
    else if (words.has(lx) && words.has(ly)) c.verdict = "keep";
  }
  const breaksWords = found.some((c) => c.verdict === "join");

  const joins = new Map<string, string>();
  for (const c of found) {
    const join = c.verdict === "join" || (c.verdict === null && breaksWords);
    // A joined word is plain, so wx and wy are x and y; a kept one ("bed-and-" / "breakfast")
    // rewrites its whole word, so the space or newline after its hyphen goes too (K-459).
    const from = c.wx + c.sep + c.wy;
    const to = join ? c.wx + c.wy : c.wx + "-" + c.wy;
    if (from !== to) joins.set(from, to);
  }
  // A rewrite never yields another's `from`, so cleaning twice changes nothing more.
  return [...joins].filter(([, to]) => !joins.has(to)).map(([from, to]) => ({ from, to }));
}

// A `from` is a word (letters, maybe digits and hyphens), a hyphen, and maybe a space or a newline;
// this escapes anything else all the same.
const escape = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** `text` with the rewrites applied, and the offsets in `text` of every character removed. */
export function rejoinWithMap(text: string, joins: Join[] | undefined): { text: string; removed: number[] } {
  if (!joins || joins.length === 0) return { text, removed: [] };
  const to = new Map(joins.map((j) => [j.from, j.to]));
  const alt = [...to.keys()]
    .sort((a, b) => b.length - a.length)
    .map(escape)
    .join("|");
  const re = new RegExp(`${NOT_WORD}(?:${alt})${NOT_WORD_AFTER}`, "gu");
  const removed: number[] = [];
  const out = text.replace(re, (m: string, at: number) => {
    const into = to.get(m)!;
    // `into` is `m` with a run of characters deleted right after their common start.
    let p = 0;
    while (p < into.length && m[p] === into[p]) p++;
    for (let k = 0; k < m.length - into.length; k++) removed.push(at + p + k);
    return into;
  });
  return { text: out, removed };
}

/** `text` with a section's line-end breaks taken out. Safe on text already cleaned. */
export function rejoin(text: string, joins: Join[] | undefined): string {
  return rejoinWithMap(text, joins).text;
}

/** Maps an offset in the stored text to the cleaned text, given the sorted removed offsets. */
export function shift(removed: number[], offset: number): number {
  let lo = 0;
  let hi = removed.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (removed[mid]! < offset) lo = mid + 1;
    else hi = mid;
  }
  return offset - lo;
}

/**
 * A version's sections and printed lines, cleaned: each body without its line-end breaks and
 * carrying its rewrites (to clean an edited text of it the same way), and each printed line and
 * section start moved into the cleaned text's offsets, so a cleaned offset still finds its
 * printed page and line.
 */
export function reflowBase<S extends { body: string; charStart: number }, L extends LineSpan>(
  sections: S[],
  lines: L[],
): { sections: (S & { joins: Join[] })[]; lines: L[] } {
  const removed: number[] = [];
  const out = sections.map((s) => {
    const joins = sectionJoins(s.body, s.charStart, lines);
    const r = rejoinWithMap(s.body, joins);
    for (const i of r.removed) removed.push(s.charStart + i);
    return { s, joins, body: r.text };
  });
  removed.sort((a, b) => a - b);
  return {
    sections: out.map(({ s, joins, body }) => ({
      ...s,
      body,
      charStart: shift(removed, s.charStart),
      joins,
    })),
    lines: lines.map((l) => ({ ...l, charStart: shift(removed, l.charStart), charEnd: shift(removed, l.charEnd) })),
  };
}
