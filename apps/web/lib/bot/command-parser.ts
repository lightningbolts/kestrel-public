// The bot's shared command parser (K-78, decision 0090; docs/decisions/0252-bot-tables-and-command-parser.md).
// The email bot (K-79), alert replies (K-80), and the Slack app (K-82) all read a command through
// here, so the grammar cannot drift between them. The regular expressions run first. Only a
// message they cannot read goes to the language model, and the executor (executor.ts) calls it
// only under the sender's daily limit (AGENTS.md rule 18). The model's answer is checked against
// the same closed sets as the regex result, so a model reply can never name an intent, position,
// or event type the regex parser could not.
//
// This module has no database code. Bill mentions come back unresolved: resolve.ts turns them
// into bills under rule 6, and asks the sender to choose when a state or session is missing and
// more than one bill fits.
import { BILL_PREFIXES } from "@/lib/identifiers";
import { DEFAULT_MODELS } from "@/lib/ai/providers/models";
import { gradeFromWords, parsePositionCommand, type PositionCommand } from "@kestrel/schema/positions";
import { BILL_EVENT_KEYS, DEFAULT_BILL_EVENTS } from "@/lib/billAlertKinds";
import { STATE_NAMES, isStateCode } from "@/lib/fips";
import { signedWords } from "@/lib/topicAlertKinds";

/** One bill named in a message, before it is matched to a stored bill. */
export type BillMention = {
  /** The bill as written, tidied: "ESSB 5001", "HB 1000", "HR 1". */
  identifier: string;
  /** Lower-case jurisdiction abbreviation ("wa", "us"), or null when the message names none. */
  state: string | null;
  /** A year ("2025") or a Congress ("119"), or null when the message names none. */
  session: string | null;
};

export const INTENT_KINDS = ["track", "brief", "note", "alert", "votes", "report"] as const;
export type IntentKind = (typeof INTENT_KINDS)[number];

export type Intent =
  | { kind: "track"; bills: BillMention[] }
  | { kind: "brief"; bills: BillMention[] }
  | { kind: "note"; bills: BillMention[]; body: string | null; position: PositionCommand | null }
  | { kind: "alert"; bills: BillMention[]; events: string[] }
  | { kind: "votes"; bills: BillMention[] }
  | { kind: "report"; days: 7 };

/** At most this many bills in one command; a longer list is cut, and the reply says so. */
export const MAX_BILLS = 10;
/** A note longer than this is cut (the web editor's own limit is the same). */
export const MAX_NOTE = 2000;

// --- Cleaning -------------------------------------------------------------------------------

/**
 * The command text of a message: a Slack mention or slash command at the start, an email
 * signature (a line of "-- "), and quoted reply lines ("> ...") are dropped, and runs of blank
 * lines close up. K-79 strips the quoted digest before this; this is the last guard.
 */
export function commandBody(text: string): string {
  const lines: string[] = [];
  for (const raw of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (/^--\s*$/.test(raw)) break;
    if (/^\s*>/.test(raw)) continue;
    lines.push(raw.trimEnd());
  }
  return lines
    .join("\n")
    .replace(/^\s*(?:<@[A-Z0-9]+(?:\|[^>]*)?>|@kestrel\b|\/kestrel\b)[\s,:]*/i, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

// --- Bill mentions --------------------------------------------------------------------------

// "H.R. 1", "h. con. res. 5", "S.B.5001": letters may carry dots and single spaces.
const spaced = (t: string) => t.split("").map((c) => `${c}\\.?`).join("\\s?");
const TYPE_RE = BILL_PREFIXES.map(spaced).join("|");
const BILL_SRC = `(?<![A-Za-z0-9'’])((?:[2-9]?E)?(?:[2-9]?S)?)(${TYPE_RE})\\s?(\\d{1,5})(?![0-9])`;
const BILL_RE = new RegExp(BILL_SRC, "gi");
const BILL_AT = new RegExp(BILL_SRC, "iy");

/** False for a lower-case lone "s" or "h" ("it s 5"): only "S 5" in capitals is a Senate bill. */
function plausible(m: RegExpMatchArray): boolean {
  return !(m[1] === "" && /^[sh]$/.test(m[2]!));
}

// Two-letter codes that are also everyday words. Written in lower case they never name a state;
// in capitals they do only right before a bill, after "in" or "for", or in parentheses.
const COMMON_WORDS = new Set(["in", "or", "me", "hi", "ok", "pa", "de", "la", "ma", "co", "id", "oh", "al", "us", "mo", "ms"]);

const NAMES: [string, string][] = [
  ...Object.entries(STATE_NAMES).map(([abbr, name]) => [name.toLowerCase(), abbr] as [string, string]),
  ["congress", "us"] as [string, string],
  ["federal", "us"] as [string, string],
  ["u.s.", "us"] as [string, string],
].sort((a, b) => b[0].length - a[0].length);

type Span = { start: number; end: number };

function overlaps(a: Span, spans: Span[]): boolean {
  return spans.some((s) => a.start < s.end && s.start < a.end);
}

/** A state code or name ending right before `at` (with "of", "'s", or nothing between). */
function stateBefore(text: string, at: number): string | null {
  const left = text.slice(Math.max(0, at - 32), at);
  const code = /(?:^|[^A-Za-z])([A-Za-z]{2})(?:['’]s)?\s*$/.exec(left);
  if (code) {
    const c = code[1]!;
    const lower = c.toLowerCase();
    if (lower === "us" && c === "US") return "us";
    if (isStateCode(lower) && (c === c.toUpperCase() || !COMMON_WORDS.has(lower))) return lower;
  }
  const l = left.toLowerCase();
  for (const [name, abbr] of NAMES) {
    if (new RegExp(`(?:^|[^a-z])${name.replace(/\./g, "\\.")}(?:['’]s)?\\s*$`).test(l)) return abbr;
  }
  return null;
}

/** Every state the message names in words ("in Oregon", "(WA)", "Washington's", "Congress"). */
function statesNamed(text: string, bills: Span[]): string[] {
  const found = new Set<string>();
  const l = text.toLowerCase();
  for (const [name, abbr] of NAMES) {
    const re = new RegExp(`(?<![a-z])${name.replace(/\./g, "\\.")}(?![a-z])`, "g");
    for (const m of l.matchAll(re)) {
      // "West Virginia" holds "Virginia": a longer name already found there wins.
      const span = { start: m.index, end: m.index + name.length };
      if (!overlaps(span, bills)) found.add(abbr);
    }
  }
  for (const m of text.matchAll(/(?:\b(?:in|for)\s+|\()([A-Z]{2})(?![A-Za-z])/g)) {
    const lower = m[1]!.toLowerCase();
    if (isStateCode(lower)) found.add(lower);
    if (m[1] === "US") found.add("us");
  }
  // "West Virginia" also matched "virginia" above; drop a state whose name sits inside another's.
  if (found.has("wv") && !/(?<!west )virginia/.test(l)) found.delete("va");
  return [...found];
}

/** A session the message names: a year ("2025", "2025-26") or a Congress ("119th Congress"). */
function sessionsNamed(text: string, bills: Span[]): string[] {
  const found = new Set<string>();
  for (const m of text.matchAll(/\b(1[01]\d)(?:st|nd|rd|th)\s+congress\b/gi)) found.add(m[1]!);
  for (const m of text.matchAll(/(?<![0-9])(20\d{2})(?:\s*[-–]\s*(?:20)?\d{2})?(?![0-9])/g)) {
    if (!overlaps({ start: m.index, end: m.index + m[0].length }, bills)) found.add(m[1]!);
  }
  return [...found];
}

/**
 * The bills a message names, in order and without repeats, each with its state and session.
 * A bill's own state ("WA HB 1000", "Oregon's SB 5") wins; otherwise the one state the message
 * names elsewhere applies to every bill, and two or more leave the state open for resolve.ts to
 * ask about. Sessions work the same way.
 */
export function billMentions(text: string): BillMention[] {
  const raw: (Span & { identifier: string; own: string | null })[] = [];
  for (const m of text.matchAll(BILL_RE)) {
    if (!plausible(m)) continue;
    const prefix = m[1]!.toUpperCase();
    const type = m[2]!.toUpperCase().replace(/[.\s]/g, "");
    const identifier = `${prefix}${type} ${Number(m[3])}`;
    raw.push({ start: m.index, end: m.index + m[0].length, identifier, own: stateBefore(text, m.index) });
  }
  const spans = raw.map(({ start, end }) => ({ start, end }));
  const states = statesNamed(text, spans);
  const sessions = sessionsNamed(text, spans);
  const out: BillMention[] = [];
  for (const r of raw) {
    const state = r.own ?? (states.length === 1 ? states[0]! : null);
    const session = sessions.length === 1 ? sessions[0]! : null;
    if (!out.some((b) => b.identifier === r.identifier && b.state === state)) out.push({ identifier: r.identifier, state, session });
  }
  return out.slice(0, MAX_BILLS);
}

/** The message with its bill numbers taken out, for the keyword checks and a note's body. */
function withoutBills(text: string): string {
  return text.replace(BILL_RE, (m, prefix: string, type: string) => (prefix === "" && /^[sh]$/.test(type) ? m : " "));
}

const CONNECTOR = /(?:on|for|to|about|and|&|in|the|re)\b|[,:;\-–]/iy;

/** Drops the bills, their states, and the small words between them from the start of a note. */
function dropLeadingBills(text: string): string {
  // `kept` moves only past a bill, so "on", "and", or "the" go only when a bill follows them.
  let s = text;
  let kept = text;
  for (;;) {
    s = s.replace(/^\s+/, "");
    CONNECTOR.lastIndex = 0;
    BILL_AT.lastIndex = 0;
    const c = CONNECTOR.exec(s);
    if (c) {
      s = s.slice(c[0].length);
      continue;
    }
    const b = BILL_AT.exec(s);
    if (b && plausible(b)) {
      s = kept = s.slice(b[0].length);
      continue;
    }
    const st = /^([A-Za-z]{2}|[A-Za-z .]{4,20}?)(?:['’]s)?\s+(?=\S)/.exec(s);
    if (st) {
      const rest = s.slice(st[0].length);
      BILL_AT.lastIndex = 0;
      if (BILL_AT.exec(rest) && stateBefore(st[0], st[0].length)) {
        s = rest;
        continue;
      }
    }
    return kept.replace(/^[\s,:;\-–]+/, "");
  }
}

// --- Intents --------------------------------------------------------------------------------

// The words each alert event type answers to. No word: the default event types.
const EVENT_WORDS: [RegExp, string[]][] = [
  [/\bhearings?\b|\bscheduled\b|\bagenda\b/i, ["hearing.scheduled", "hearing.changed"]],
  [/\bvotes?\b|\bvoted\b|\broll ?calls?\b|\bfloor\b/i, ["vote.recorded"]],
  [/\bnew (?:text|version)\b|\bversions?\b|\bamended\b|\bsubstitute\b/i, ["version.added"]],
  [/\bmoves?\b|\bstage\b|\bpass(?:es|ed)?\b|\badvances?\b|\bout of committee\b/i, ["stage.changed"]],
  [/\bsigned\b(?! in\b)|\benacted\b|\bbecomes? law\b|\blaw\b/i, ["bill.enacted"]],
  [/\bveto(?:ed|es)?\b/i, ["bill.vetoed"]],
  [/\bfiscal notes?\b/i, ["fiscal_note.added"]],
  // K-1041 (decision 0911): lobbying on the bill, and committee sign-ins (Arizona and Texas).
  [/\blobbying(?: reports?| registrations?)?\b/i, ["lobbying.reported"]],
  [/\bsign[- ]?ins?\b|\bsigned in\b|\btestimony\b|\bwitness(?:es)?\b/i, ["testimony.added"]],
  [/\bany(?:thing| action| activity)\b|\bevery(?:thing| action)\b|\ball activity\b/i, ["action.added"]],
];

function alertEvents(said: string): string[] {
  const text = signedWords(said); // "signed in" at a hearing is not "signed" into law
  const chosen = new Set<string>();
  for (const [re, types] of EVENT_WORDS) if (re.test(text)) for (const t of types) chosen.add(t);
  // A hearing alert says nothing of "the floor"; "floor vote" alone is still a vote.
  const list = BILL_EVENT_KEYS.filter((e) => chosen.has(e));
  return list.length > 0 ? list : [...DEFAULT_BILL_EVENTS];
}

const REPORT_RE = /\b(?:weekly|week'?s|this week|past (?:7|seven) days|last (?:7|seven) days|last week)\b.*\breport\b|\breport\b.*\b(?:week|7 days|seven days)\b|^\s*(?:send (?:me )?(?:a |the |my )?)?report\b|\bweekly (?:summary|recap)\b/i;
const NOTE_RE = /^\s*(?:add (?:a )?)?notes?\b\s*(?:on|for|to|about)?\s*:?/i;
const POSITION_INLINE = /(?:^|[\s.;,])(?:position|pos|stance)\s*:?\s+/i;
const ALERT_RE = /\b(?:alerts?|notify|tell me|let me know|ping me|email me|message me|watch for|heads up)\b/i;
const VOTES_RE = /\b(?:votes?|voted|roll ?calls?|tally|tallies|ayes?|nays?|how did .* vote)\b/i;
const TRACK_RE = /\b(?:track|tracking|add|watch|follow|start following|put .* on (?:my|our|the) (?:list|watchlist))\b/i;
const BRIEF_RE = /\b(?:brief|briefing|status|summary|summari[sz]e|update on|what'?s (?:happening|new|up)|where (?:is|does|do)|tell me about|info|details)\b/i;

/** The note body: the note line after its keyword and bills, then any further lines. */
function noteBody(text: string): { body: string | null; position: PositionCommand | null } {
  let position: PositionCommand | null = null;
  const kept: string[] = [];
  for (const line of text.split("\n")) {
    const own = parsePositionCommand(line);
    if (own) {
      position ??= own;
      continue;
    }
    // "note HB 1000 met with the sponsor position: oppose" (one Slack line).
    const inline = POSITION_INLINE.exec(line);
    if (inline) {
      const cmd = parsePositionCommand(line.slice(inline.index).replace(/^[\s.;,]+/, ""));
      if (cmd) {
        position ??= cmd;
        kept.push(line.slice(0, inline.index));
        continue;
      }
    }
    kept.push(line);
  }
  const joined = kept.join("\n").trim();
  // "Note on HB 1000: spoke with the chair": everything after the first colon of the note line.
  const head = /^\s*(?:add (?:a )?)?notes?\b[^:\n]*:\s*/i.exec(joined);
  const rest = head ? joined.slice(head[0].length) : dropLeadingBills(joined.replace(NOTE_RE, ""));
  const body = rest
    .replace(/[ \t]+/g, " ")
    .replace(/ *\n */g, "\n")
    .trim();
  return { body: body ? body.slice(0, MAX_NOTE) : null, position };
}

/**
 * One command from the regular expressions alone, or null when they cannot read it. The checks
 * run in a fixed order: a report needs no bill; a note or a position line wins over the other
 * words a note may hold; an alert ("tell me when it gets a vote") wins over votes and track.
 */
export function parseRegex(input: string): Intent | null {
  const text = commandBody(input);
  if (!text) return null;
  const bills = billMentions(text);
  const words = withoutBills(text);

  // A note may name no bill: a reply to an alert carries its bill in the reply token (K-80), and
  // the executor asks for a bill when there is none.
  const hasPosition = text.split("\n").some((l) => parsePositionCommand(l)) || hasInlinePosition(text);
  if (NOTE_RE.test(text) || hasPosition) {
    const { body, position } = noteBody(text);
    if (body || position) return { kind: "note", bills, body, position };
  }
  if (bills.length === 0) return REPORT_RE.test(words) ? { kind: "report", days: 7 } : null;
  if (ALERT_RE.test(words)) return { kind: "alert", bills, events: alertEvents(words) };
  if (VOTES_RE.test(words)) return { kind: "votes", bills };
  if (TRACK_RE.test(words)) return { kind: "track", bills };
  if (BRIEF_RE.test(words)) return { kind: "brief", bills };
  // Only bill numbers, perhaps with a state or "?": a brief.
  const rest = words
    .toLowerCase()
    .replace(/[^a-z ]+/g, " ")
    .split(/\s+/)
    .filter((w) => w && !["and", "in", "of", "the", "session", "please", "thanks", "on"].includes(w))
    .filter((w) => !isStateCode(w) && !NAMES.some(([n]) => n === w));
  return rest.length === 0 ? { kind: "brief", bills } : null;
}

function hasInlinePosition(text: string): boolean {
  for (const line of text.split("\n")) {
    const m = POSITION_INLINE.exec(line);
    if (m && parsePositionCommand(line.slice(m.index).replace(/^[\s.;,]+/, ""))) return true;
  }
  return false;
}

// --- The language model fallback --------------------------------------------------------------

/**
 * The JSON schema the model must answer in (Gemini's responseSchema, an OpenAPI subset). Every
 * field is required, and the closed sets are enums, so a well-formed answer maps to one Intent.
 */
export const INTENT_SCHEMA = {
  type: "object",
  properties: {
    intent: { type: "string", enum: [...INTENT_KINDS, "unknown"] },
    bills: {
      type: "array",
      items: {
        type: "object",
        properties: {
          identifier: { type: "string", description: "The bill number as written, such as ESSB 5001 or HR 1" },
          state: { type: "string", description: "Two-letter state code in lower case, us for Congress, or empty" },
          session: { type: "string", description: "A year such as 2025, a Congress number such as 119, or empty" },
        },
        required: ["identifier", "state", "session"],
      },
    },
    note: { type: "string", description: "The note text for a note, else empty" },
    position: { type: "string", description: "The position named for a note, such as support or oppose, else empty" },
    events: { type: "array", items: { type: "string", enum: BILL_EVENT_KEYS } },
  },
  required: ["intent", "bills", "note", "position", "events"],
} as const;

export const MODEL_PROMPT = `You read one message sent to Kestrel, a legislative tracking service, by a lobbyist.
Name the one command it asks for:
- track: add bills to the team's watchlist
- brief: a short status of bills
- note: save a note on bills, optionally with the team's position on them
- alert: send an alert when something happens to bills (events: the kinds of activity named)
- votes: the roll call votes on bills
- report: the activity of the past 7 days
- unknown: anything else, or when unsure
Copy bill numbers exactly as written. Leave state and session empty unless the message names them.
Do not guess. Answer only with the JSON object.`;

/** A model that reads one message into the JSON of INTENT_SCHEMA. Tests pass a fake. */
export interface ParseModel {
  readonly name: string;
  read(message: string): Promise<unknown>;
}

function str(v: unknown): string {
  return typeof v === "string" ? v.trim() : "";
}

/**
 * The model's answer as an Intent, or null when it is malformed, says unknown, or names a bill
 * the regex extractor would not read. Bill numbers are re-read with billMentions, so the model
 * cannot invent a form resolve.ts does not know; states must be known codes.
 */
export function intentFromModel(answer: unknown): Intent | null {
  if (!answer || typeof answer !== "object") return null;
  const a = answer as Record<string, unknown>;
  const kind = str(a.intent);
  if (!(INTENT_KINDS as readonly string[]).includes(kind)) return null;
  if (kind === "report") return { kind: "report", days: 7 };
  const bills: BillMention[] = [];
  for (const b of Array.isArray(a.bills) ? a.bills.slice(0, MAX_BILLS) : []) {
    if (!b || typeof b !== "object") return null;
    const r = b as Record<string, unknown>;
    const read = billMentions(str(r.identifier))[0];
    if (!read) return null;
    const state = str(r.state).toLowerCase();
    if (state && !isStateCode(state) && state !== "us") return null;
    const session = str(r.session);
    if (session && !/^(?:20\d{2}|1[01]\d)$/.test(session)) return null;
    if (!bills.some((x) => x.identifier === read.identifier)) {
      bills.push({ identifier: read.identifier, state: state || null, session: session || null });
    }
  }
  if (bills.length === 0 && kind !== "note") return null;
  switch (kind) {
    case "track":
    case "brief":
    case "votes":
      return { kind, bills };
    case "alert": {
      const events = (Array.isArray(a.events) ? a.events : []).filter((e): e is string => typeof e === "string" && BILL_EVENT_KEYS.includes(e));
      return { kind, bills, events: events.length ? BILL_EVENT_KEYS.filter((e) => events.includes(e)) : [...DEFAULT_BILL_EVENTS] };
    }
    case "note": {
      const body = str(a.note).slice(0, MAX_NOTE) || null;
      const words = str(a.position);
      const grade = words ? gradeFromWords(words) : null;
      if (words && !grade) return null;
      const position = grade ? { grade, client: null, reason: null } : null;
      return body || position ? { kind, bills, body, position } : null;
    }
  }
  return null;
}

/** Gemini's generateContent endpoint (spec section 14) with a strict JSON answer. */
export function geminiParseModel(apiKey: string, model: string, fetcher: typeof fetch = fetch): ParseModel {
  return {
    name: model,
    async read(message: string): Promise<unknown> {
      const res = await fetcher(
        `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`,
        {
          method: "POST",
          headers: { "content-type": "application/json", "x-goog-api-key": apiKey },
          body: JSON.stringify({
            systemInstruction: { parts: [{ text: MODEL_PROMPT }] },
            contents: [{ role: "user", parts: [{ text: message.slice(0, 4000) }] }],
            generationConfig: { temperature: 0, responseMimeType: "application/json", responseSchema: INTENT_SCHEMA },
          }),
          signal: AbortSignal.timeout(10_000),
        },
      );
      if (!res.ok) throw new Error(`model answered ${res.status}`);
      const body = (await res.json()) as { candidates?: { content?: { parts?: { text?: string }[] } }[] };
      const text = body.candidates?.[0]?.content?.parts?.[0]?.text;
      return text ? JSON.parse(text) : null;
    },
  };
}

/** The model from BOT_MODEL_API_KEY and BOT_MODEL, or null when no key is set (regex only). */
export function modelFromEnv(env: Record<string, string | undefined> = process.env): ParseModel | null {
  const key = env.BOT_MODEL_API_KEY?.trim();
  if (!key) return null;
  return geminiParseModel(key, env.BOT_MODEL?.trim() || DEFAULT_MODELS.gemini);
}
