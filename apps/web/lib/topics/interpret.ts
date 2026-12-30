// Plain-words topic interpreter for the topic comparison (K-951). Pure: no database, no React.
// It reads a reader's sentence into parts (AND between parts, OR inside one) and the two query
// strings the bill and statute searches use.
import { STATE_NAMES } from "@/lib/fips";
import { PLACE_NAMES, TOPIC_PLACE_KEYS } from "@/lib/topicAlertKinds";
import { CONCEPTS, type Concept } from "./concepts";

export type TopicPart = {
  key: string;
  label: string;
  terms: string[];
  headings: string[];
  local: boolean;
  curated: boolean;
  /** The reader's own unquoted words: all must appear, in any order ("declawing of cats"). */
  loose?: boolean;
  /** Bill terms used beside another part, when they differ (see Concept.combined). */
  combined?: string[];
};

export type Topic = {
  /** Cleaned input, at most 200 characters. */
  raw: string;
  /** AND between parts, OR inside one. */
  parts: TopicPart[];
  /** Legislatures named in the sentence ("in Texas and Ohio"). */
  abbrs: string[];
  /** websearch_to_tsquery string for all parts, at most 200 characters, "" when nothing is left. */
  bills: string;
  /** to_tsquery('simple') string for all parts, "" when nothing is left. */
  headings: string;
};

const MAX_RAW = 200;
const MAX_BILLS_QUERY = 200;
const MAX_PARTS = 4;
const BLANK = "\u0001";

function cleanRaw(raw: string): string {
  return (raw ?? "")
    .normalize("NFKC")
    .replace(/[\u0000-\u001f\u007f\u200b-\u200d\ufeff]/g, " ")
    .replace(/[“”]/g, '"')
    .replace(/[‘’]/g, "'")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, MAX_RAW)
    .trim();
}

function escapeRegex(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function lower(s: string): string {
  return s.toLowerCase();
}

function unique(values: readonly string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const value of values) {
    const key = value.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(value);
  }
  return out;
}

/** One token of an ask phrase as a regex, tolerant of a plural s and an apostrophe. */
function askWordRegex(token: string): string {
  let t = token.replace(/’/g, "'");
  let trailingApos = "";
  if (t.endsWith("'")) {
    t = t.slice(0, -1);
    trailingApos = "['’]?";
  }
  t = t.replace(/^[^\p{L}\p{N}]+/u, "").replace(/[^\p{L}\p{N}]+$/u, "");
  if (!t) return "";
  if (t.includes(".")) {
    const parts = t.split(".").filter(Boolean);
    if (parts.length === 0) return "";
    return parts.map((p) => `${escapeRegex(p)}(?:s|es)?`).join("\\.?") + "\\.?" + trailingApos;
  }
  let base = t;
  if (base.length > 3 && base.endsWith("ies")) {
    base = base.slice(0, -3);
    return `${escapeRegex(base)}(?:y|ies)${trailingApos}`;
  }
  if (base.length > 3 && /(?:ses|xes|zes|ches|shes)$/.test(base)) {
    base = base.slice(0, -2);
  } else if (
    base.length > 2 &&
    base.endsWith("s") &&
    !base.endsWith("ss") &&
    !base.endsWith("us") &&
    !base.endsWith("is")
  ) {
    base = base.slice(0, -1);
  }
  if (base.length > 1 && base.endsWith("y") && !/[aeiou]y$/.test(base)) {
    return `${escapeRegex(base.slice(0, -1))}(?:y|ies)${trailingApos}`;
  }
  return `${escapeRegex(base)}(?:s|es)?${trailingApos}`;
}

function askRegex(ask: string): RegExp | null {
  const tokens = lower(ask).split(/[\s-]+/).filter(Boolean);
  const body = tokens.map(askWordRegex).filter(Boolean).join("[\\s-]+");
  if (!body) return null;
  return new RegExp(`(?<![\\p{L}\\p{N}])${body}(?![\\p{L}\\p{N}])`, "gu");
}

/** Words a reader uses to ask a question, not to name a topic. */
const FILLER = new Set(
  (
    "how do does did different various variety state states each every across compare comparison " +
    "handle handles handled handling treat treats treated treating regulate regulates regulated regulating " +
    "regulation regulations law laws rule rules policy policies bill bills legislation statutes statute " +
    "about on the a an of for what which is are was were have has had legal illegal versus vs vs. " +
    "show tell me please shop shops store stores business businesses permit permits license licenses " +
    "give list find see all any some many much more most other others explain describe look looking " +
    "that this these those in at to by from with without into onto over under between among " +
    "i we you my our your it its their they them there here then than as so such " +
    "can could should would will may might must shall"
  ).split(" "),
);

/** Pure function words: an input made only of these has no topic. */
const STOPWORDS = new Set(
  (
    "a an the of for on in at to by from with about as is are was were be been being am " +
    "do does did have has had what which who whom whose when where why how " +
    "that this these those it its i we you they he she and or but if so than then there here " +
    "not no yes vs versus please show tell me can could should would will may might must"
  ).split(" "),
);

const BLOCKED_CODES = new Set(["OR", "IN", "ME", "OK", "HI", "LA", "AI"]);

function blank(text: string, start: number, end: number): string {
  return text.slice(0, start) + BLANK.repeat(Math.max(0, end - start)) + text.slice(end);
}

function sanitizeTerm(raw: string): string {
  return raw
    .normalize("NFKC")
    .replace(/["“”]/g, " ")
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/[^\p{L}\p{N}\s'-]+/gu, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^-+/, "")
    .replace(/-+$/, "")
    .trim();
}

function phraseKey(words: string): string {
  return `phrase:${words}`;
}

type BuiltPart = { part: TopicPart; pos: number; end: number };

function freePart(terms: string[], pos: number, end: number, loose = true): BuiltPart {
  const clean = unique(terms.map(sanitizeTerm).filter(Boolean));
  const first = clean[0] ?? "";
  const key = clean.length > 1 ? `or:${clean.join("|")}` : clean.length === 1 && /\s/.test(first) ? phraseKey(first) : `word:${first}`;
  const part: TopicPart = {
    key,
    label: clean.join(" or "),
    terms: clean,
    headings: clean,
    local: false,
    curated: false,
    loose,
  };
  return { part, pos, end };
}

function curatedPart(concept: Concept, pos = 0, end = 0): BuiltPart {
  const terms = unique(concept.terms);
  const part: TopicPart = {
    key: concept.key,
    label: concept.label,
    terms,
    headings: unique(concept.headings ?? terms),
    local: concept.local === true,
    curated: true,
    ...(concept.combined ? { combined: concept.combined } : {}),
  };
  return { part, pos, end };
}

function mergeOrParts(a: BuiltPart, b: BuiltPart): BuiltPart {
  const terms = unique([...a.part.terms, ...b.part.terms]);
  const headings = unique([...a.part.headings, ...b.part.headings]);
  const part: TopicPart = {
    key: `or:${a.part.key}|${b.part.key}`,
    label: `${a.part.label} or ${b.part.label}`,
    terms,
    headings,
    local: a.part.local || b.part.local,
    curated: a.part.curated && b.part.curated,
    loose: a.part.loose === true && b.part.loose === true,
  };
  return { part, pos: Math.min(a.pos, b.pos), end: Math.max(a.end, b.end) };
}

type Connector = { pos: number; kind: "or" | "and" | "other" };

type WordToken = { text: string; pos: number; end: number };

/** Split the leftover text into words and connectors in reading order. */
function scanLeftover(text: string): { tokens: (WordToken | Connector)[]; connectors: Connector[] } {
  const tokens: (WordToken | Connector)[] = [];
  const connectors: Connector[] = [];
  const re = /[\p{L}\p{N}]+(?:['’\-][\p{L}\p{N}]+)*|[&,]|\b(?:or|and)\b/giu;
  for (const m of text.matchAll(re)) {
    const raw = m[0];
    const pos = m.index ?? 0;
    const end = pos + raw.length;
    const low = lower(raw);
    if (low === "or" || low === "and" || raw === "&" || raw === ",") {
      const c: Connector = { pos, kind: low === "or" ? "or" : low === "and" ? "and" : "other" };
      tokens.push(c);
      connectors.push(c);
    } else {
      tokens.push({ text: raw, pos, end });
    }
  }
  return { tokens, connectors };
}

function sideParts(side: WordToken[]): BuiltPart[] {
  if (side.length === 0) return [];
  if (side.length <= 3) {
    const texts = side.map((w) => lower(w.text));
    if (side.length === 1) {
      return [freePart(texts, side[0]!.pos, side[0]!.end)];
    }
    return [freePart([texts.join(" ")], side[0]!.pos, side[side.length - 1]!.end)];
  }
  return side.map((w) => freePart([lower(w.text)], w.pos, w.end));
}

function leftoverParts(text: string, keepIfEmpty: boolean): { parts: BuiltPart[]; connectors: Connector[] } {
  const { tokens, connectors } = scanLeftover(text);
  const words = tokens.filter((t): t is WordToken => "text" in t);
  if (words.length === 0) return { parts: [], connectors };
  const allStop = words.every((w) => STOPWORDS.has(lower(w.text)));
  // Group words into sides at and/or/&/comma, dropping filler words inside each side.
  const sides: WordToken[][] = [];
  const ops: ("or" | "and" | "other")[] = [];
  let current: WordToken[] = [];
  let pendingOp: "or" | "and" | "other" | null = null;
  for (const token of tokens) {
    if ("text" in token) {
      const last = current[current.length - 1];
      const dropped = FILLER.has(lower(token.text));
      // Words with something taken out between them ("cell phones in schools") are two topics.
      if (last && (dropped || text.slice(last.end, token.pos).includes(BLANK))) {
        if (sides.length > 0) ops.push(pendingOp ?? "other");
        sides.push(current);
        current = [];
        pendingOp = null;
      }
      if (!dropped) current.push(token);
      continue;
    }
    if (current.length > 0) {
      if (sides.length > 0) ops.push(pendingOp ?? "other");
      sides.push(current);
      current = [];
      pendingOp = token.kind;
    } else if (sides.length > 0) {
      // Consecutive connectors: the last one reads as the one before the next side.
      pendingOp = token.kind;
    } else {
      pendingOp = token.kind;
    }
  }
  if (current.length > 0) {
    if (sides.length > 0) ops.push(pendingOp ?? "other");
    sides.push(current);
  }

  if (sides.length === 0) {
    if (!keepIfEmpty || allStop) return { parts: [], connectors };
    // Keep the words when taking filler out left nothing, except pure function words.
    const kept = words.filter((w) => !STOPWORDS.has(lower(w.text)));
    if (kept.length === 0) return { parts: [], connectors };
    return { parts: sideParts(kept), connectors };
  }

  const parts: BuiltPart[] = [];
  for (let i = 0; i < sides.length; i++) {
    const ps = sideParts(sides[i]!);
    if (ps.length === 0) continue;
    if (i > 0 && ops[i - 1] === "or" && parts.length > 0) {
      parts[parts.length - 1] = mergeOrParts(parts[parts.length - 1]!, ps[0]!);
      parts.push(...ps.slice(1));
    } else {
      parts.push(...ps);
    }
  }
  return { parts, connectors };
}

function webTerm(raw: string, loose = false): string {
  const t = sanitizeTerm(raw);
  if (!t) return "";
  if (loose) return t.split(" ").filter((w) => lower(w) !== "or").map((w) => w.replace(/^-+/, "")).join(" ");
  if (/\s/.test(t) || t.startsWith("-") || lower(t) === "or") return `"${t}"`;
  return t;
}

function expandLength(parts: string[][], counts: number[]): number {
  let combos = 1;
  for (let i = 0; i < parts.length; i++) combos *= counts[i]!;
  let len = 0;
  for (let i = 0; i < parts.length; i++) {
    const terms = parts[i]!.slice(0, counts[i]!);
    const sum = terms.reduce((n, t) => n + t.length, 0);
    len += (combos / counts[i]!) * sum;
  }
  len += (parts.length - 1) * combos;
  if (combos > 1) len += 4 * (combos - 1);
  return len;
}

function expandQuery(parts: string[][], counts: number[]): string {
  const combos: string[] = [];
  const acc: string[] = [];
  const walk = (i: number) => {
    if (i === parts.length) {
      combos.push(acc.join(" "));
      return;
    }
    for (const t of parts[i]!.slice(0, counts[i]!)) {
      acc.push(t);
      walk(i + 1);
      acc.pop();
    }
  };
  walk(0);
  return combos.join(" or ");
}

export function billsQuery(parts: TopicPart[]): string {
  const cleaned: string[][] = [];
  for (const part of parts) {
    const terms = unique((parts.length > 1 ? (part.combined ?? part.terms) : part.terms).map((t) => webTerm(t, part.loose)).filter(Boolean));
    if (terms.length > 0) cleaned.push(terms);
  }
  if (cleaned.length === 0) return "";
  const counts = cleaned.map((terms) => terms.length);
  if (expandLength(cleaned, counts) > MAX_BILLS_QUERY) {
    while (counts.some((n) => n > 1) && expandLength(cleaned, counts) > MAX_BILLS_QUERY) {
      for (let i = 0; i < counts.length; i++) {
        if (counts[i]! > 1 && expandLength(cleaned, counts) > MAX_BILLS_QUERY) counts[i]!--;
      }
    }
  }
  const out = expandQuery(cleaned, counts);
  return out.length <= MAX_BILLS_QUERY ? out : out.slice(0, MAX_BILLS_QUERY);
}

function headingVariants(word: string): string[] {
  const w = word.toLowerCase().replace(/[^a-z0-9]/g, "");
  if (!w) return [];
  const out = new Set<string>([w]);
  if (w.length > 1 && w.endsWith("y")) {
    out.add(`${w.slice(0, -1)}ies`);
  } else if (w.length > 3 && w.endsWith("ies")) {
    out.add(`${w.slice(0, -3)}y`);
  } else {
    out.add(`${w}s`);
    out.add(`${w}es`);
    if (w.length > 2 && w.endsWith("s") && !w.endsWith("ss")) {
      out.add(w.slice(0, -1));
      if (w.endsWith("es") && w.length > 3) out.add(w.slice(0, -2));
    }
  }
  return [...out].filter((x) => /^[a-z0-9]+$/.test(x));
}

function headingTerm(term: string, loose = false): string {
  const words = term.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  if (words.length === 0) return "";
  const pieces = words.map((w) => {
    const variants = headingVariants(w);
    if (variants.length === 0) return "";
    return variants.length === 1 ? variants[0]! : `(${variants.join(" | ")})`;
  });
  const real = pieces.filter(Boolean);
  if (real.length === 0) return "";
  if (real.length === 1) return real[0]!;
  return `(${real.join(loose ? " & " : " <-> ")})`;
}

export function headingsQuery(parts: TopicPart[]): string {
  const partExprs: string[] = [];
  for (const part of parts) {
    const source = part.headings && part.headings.length > 0 ? part.headings : part.terms;
    const exprs = unique((source ?? []).map((t) => t.toLowerCase()))
      .map((t) => headingTerm(t, part.loose))
      .filter(Boolean);
    if (exprs.length === 0) continue;
    partExprs.push(exprs.length === 1 ? exprs[0]! : `(${exprs.join(" | ")})`);
  }
  if (partExprs.length === 0) return "";
  return partExprs.length === 1 ? partExprs[0]! : partExprs.map((p) => `(${p})`).join(" & ");
}

export function interpretTopic(rawInput: string): Topic {
  const raw = cleanRaw(rawInput);
  if (!raw) return { raw, parts: [], abbrs: [], bills: "", headings: "" };
  let working = raw;

  // Quoted phrases are taken out first: nothing inside them is a place, filler, or concept.
  const quoted: BuiltPart[] = [];
  const quoteRe = /"([^"]*)"/g;
  for (const m of raw.matchAll(quoteRe)) {
    const start = m.index ?? 0;
    const end = start + m[0].length;
    const content = sanitizeTerm(m[1] ?? "");
    if (content) {
      const words = content.split(/\s+/).filter(Boolean).join(" ");
      if (words) quoted.push(freePart([words], start, end, false));
    }
  }
  working = working.replace(/"([^"]*)"/g, (m) => BLANK.repeat(m.length));

  // Places outside quotes. Capitalized two-letter codes first, then names.
  const abbrs = new Set<string>();
  working = working.replace(/\b([A-Z]{2})\b/g, (m, code: string) => {
    const low = code.toLowerCase();
    if (!BLOCKED_CODES.has(code) && Object.hasOwn(STATE_NAMES, low)) {
      abbrs.add(low);
      return BLANK.repeat(m.length);
    }
    return m;
  });
  for (const [placeRe, code] of PLACE_NAMES) {
    const flags = placeRe.flags.includes("g") ? placeRe.flags : `${placeRe.flags}g`;
    const rx = new RegExp(placeRe.source, flags);
    const lowerWorking = lower(working);
    working = lowerWorking.replace(rx, (m) => {
      abbrs.add(code);
      return BLANK.repeat(m.length);
    });
  }

  // Concepts, longest ask first, on word boundaries, tolerant of a plural s and hyphen versus space.
  const asks: { concept: Concept; ask: string; order: number }[] = [];
  CONCEPTS.forEach((concept, ci) => {
    // The label counts as an ask, so a link that carries a topic's label reads back as that topic.
    unique([...concept.ask, lower(concept.label)]).forEach((ask, ai) => {
      asks.push({ concept, ask, order: ci * 100 + ai });
    });
  });
  asks.sort((a, b) => b.ask.length - a.ask.length || a.order - b.order);
  const matches = new Map<string, { concept: Concept; pos: number; end: number }>();
  for (const { concept, ask } of asks) {
    const rx = askRegex(ask);
    if (!rx) continue;
    const hits: { start: number; end: number }[] = [];
    rx.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = rx.exec(working)) !== null) {
      if (m[0].length === 0) {
        rx.lastIndex++;
        continue;
      }
      hits.push({ start: m.index, end: m.index + m[0].length });
    }
    if (hits.length === 0) continue;
    for (const h of hits) {
      const existing = matches.get(concept.key);
      if (!existing || h.start < existing.pos) {
        matches.set(concept.key, { concept, pos: h.start, end: h.end });
      }
      working = blank(working, h.start, h.end);
    }
  }
  const curated: BuiltPart[] = [...matches.values()].map(({ concept, pos, end }) => curatedPart(concept, pos, end));

  // What is left after concepts and quoted phrases: filler, then the leftover runs.
  const hasParts = curated.length > 0 || quoted.length > 0;
  const leftover = leftoverParts(working, !hasParts);
  if (!hasParts && leftover.parts.length === 0) {
    return { raw, parts: [], abbrs: TOPIC_PLACE_KEYS.filter((k) => abbrs.has(k)), bills: "", headings: "" };
  }

  // "or" between any two topics joins them into one OR part; and, &, and comma keep them apart.
  let all: BuiltPart[] = [...curated, ...quoted, ...leftover.parts].sort((a, b) => a.pos - b.pos || a.end - b.end);
  const connectors = leftover.connectors;
  if (all.length > 1 && connectors.length > 0) {
    const merged: BuiltPart[] = [];
    for (const part of all) {
      const prev = merged[merged.length - 1];
      if (prev) {
        const between = connectors.filter((c) => c.pos >= prev.end && c.pos < part.pos);
        if (between.length > 0 && between[between.length - 1]!.kind === "or") {
          merged[merged.length - 1] = mergeOrParts(prev, part);
          continue;
        }
      }
      merged.push(part);
    }
    all = merged;
  }

  const parts = all.slice(0, MAX_PARTS).map((x) => x.part);
  return {
    raw,
    parts,
    abbrs: TOPIC_PLACE_KEYS.filter((k) => abbrs.has(k)),
    bills: billsQuery(parts),
    headings: headingsQuery(parts),
  };
}

const MAX_WIDER = 6;

/**
 * Wider topics to offer when a topic matches little: each part alone (when there are several), then
 * the concepts that contain a part. They are never counted as matches of the topic itself.
 */
export function widerTopics(parts: readonly TopicPart[]): TopicPart[] {
  const own = new Set(parts.map((p) => p.key));
  const keys = unique(parts.flatMap((p) => CONCEPTS.find((c) => c.key === p.key)?.wider ?? [])).filter((k) => !own.has(k));
  const containing = CONCEPTS.filter((c) => keys.includes(c.key)).map((c) => curatedPart(c).part);
  return [...(parts.length > 1 ? parts : []), ...containing].slice(0, MAX_WIDER);
}
