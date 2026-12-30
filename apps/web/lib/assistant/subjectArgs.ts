// The page subject's real id, seeded into the first read (K-797). A page renders its entity's UUID
// so the model has an id every tool accepts; this repairs the common first call where the model
// repeats the page's title or path id instead. Only a value that names this page is replaced, so
// another record's number still reaches the tool and its refusal tells the model to search.
import type { AssistantSubject } from "./rules";
import { STATE_NAMES, isStateCode } from "@/lib/fips";
import { isStage, stageLabel } from "@/lib/stages";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The argument a subject kind's record tool takes; a dashboard and a law have none. */
const ARG_FOR_TYPE: Record<string, string> = {
  bill: "bill_id",
  person: "person_id",
  committee: "committee_id",
  vote: "vote_id",
  list: "list_id",
};

/** The id arguments each tool accepts, so a repair never adds an argument a tool does not take. */
const TOOL_ARGS: Record<string, readonly string[]> = {
  get_bill: ["bill_id"],
  get_bill_text: ["bill_id"],
  find_lobbying: ["bill_id"],
  get_person: ["person_id"],
  get_person_votes: ["person_id"],
  compare_votes: ["person_id"],
  get_committee: ["committee_id"],
  get_hearings: ["committee_id"],
  get_vote: ["vote_id", "bill_id"],
  get_list: ["list_id"],
  recent_events: ["list_id"],
  propose_add_to_list: ["list_id"],
  propose_position: ["bill_id"],
  propose_note: ["bill_id"],
  propose_draft: ["bill_id"],
};

/** Case, spaces, and dashes do not distinguish "HB 1960" from "hb-1960". */
function sameName(value: string): string {
  return value.toLowerCase().replace(/[\s-]+/g, "");
}

function namesPage(value: string, subject: AssistantSubject): boolean {
  const asked = sameName(value.trim());
  if (asked === sameName(subject.title) || asked === sameName(subject.id)) return true;
  // A public bill's path id keeps the bill number in its last segment: wa/2025-26/HB-1960.
  // Compare letters and digits there, so H.R. 1520 also matches us/2025-2026/HR1520.
  const tidy = (text: string): string => text.toLowerCase().replace(/[^a-z0-9]/g, "");
  return asked.includes("/") && tidy(asked.slice(asked.lastIndexOf("/") + 1)) === tidy(subject.title);
}

/**
 * Seed the page subject's UUID into a tool call that named the page instead. The subject exists
 * only while the context chip is on, so a removed chip changes nothing.
 */
export function repairToolArgs(
  toolName: string,
  args: Record<string, unknown>,
  subject?: AssistantSubject | null,
): Record<string, unknown> {
  if (!subject || !UUID.test(subject.id)) return args;
  const arg = ARG_FOR_TYPE[subject.type];
  if (!arg || !TOOL_ARGS[toolName]?.includes(arg)) return args;
  if (toolName === "get_vote" && (arg === "bill_id" ? args.vote_id : args.bill_id)) return args;
  const given = args[arg];
  if (typeof given === "string" && UUID.test(given)) return args;
  const empty = given === undefined || given === null || (typeof given === "string" && !given.trim());
  if (!empty && (typeof given !== "string" || !namesPage(given, subject))) return args;
  return { ...args, [arg]: subject.id };
}

// K-805: a small model sometimes calls a bill tool with no bill at all ("bill_id is required"),
// when the question names one ("Who sponsored Washington HB 1960?"). The bill number, and the
// state when the question names one, are taken from the question; the server resolves them.
const BILL_NUMBER = /(?:^|[^A-Za-z.])((?:[A-Z]{1,5}|H\.\s?R(?:es)?\.|S\.(?:\s?Res\.)?|H\.\s?J\.\s?Res\.)\s?\d{1,5})\b/;
const HANDLE_KEYS = ["bill_id", "bill", "identifier", "bill_number", "number", "query"];

/** The bill number a question names, with its state when the question names one. */
export function billInQuestion(question: string): { bill_id: string; state?: string } | null {
  const m = BILL_NUMBER.exec(question);
  if (!m) return null;
  const number = m[1]!.trim();
  const before = question.slice(0, m.index + m[0].indexOf(m[1]!));
  const code = /\b([A-Z]{2})\s*$/.exec(before)?.[1]?.toLowerCase();
  const lower = question.toLowerCase();
  const named = Object.entries(STATE_NAMES)
    .filter(([, name]) => new RegExp(`\\b${name.toLowerCase()}\\b`).test(lower))
    .sort((a, b) => b[1].length - a[1].length)[0]?.[0];
  const congress = /\b(congress|u\.s\.|federal)\b/i.test(question) || /^(H\.|S\.)/.test(number) ? "us" : undefined;
  const state = (code && Object.hasOwn(STATE_NAMES, code) ? code : undefined) ?? named ?? congress;
  return state ? { bill_id: number, state } : { bill_id: number };
}

/** Fill a bill tool's missing bill from the question; any bill the model named stays. */
export function fillBillFromQuestion(toolName: string, args: Record<string, unknown>, question: string): Record<string, unknown> {
  if (!TOOL_ARGS[toolName]?.includes("bill_id") || toolName === "get_vote" && args.vote_id) return args;
  const givenKey = HANDLE_KEYS.find((k) => typeof args[k] === "string" && String(args[k]).trim());
  if (givenKey) {
    // K-814: the model named the question's bill but dropped its state ("HB 1960" for "Washington
    // HB 1960"), and the server took the newest HB 1960 anywhere, Hawaii's. The question's state is
    // added when the model's bill is the question's bill and carries no state or id of its own.
    const given = String(args[givenKey]).trim();
    const found = args.state === undefined && !UUID.test(given) ? billInQuestion(question) : null;
    const squash = (v: string) => v.toLowerCase().replace(/[^a-z0-9]/g, "");
    if (found?.state && squash(given) === squash(found.bill_id)) return { ...args, state: found.state };
    return args;
  }
  const found = billInQuestion(question);
  if (!found) return args;
  return { ...args, bill_id: found.bill_id, ...(found.state && args.state === undefined ? { state: found.state } : {}) };
}

// K-816: "How has Chris Corry voted recently?" reached get_person_votes with a made-up id
// ("a1b2c3d4e5f6"), and the turn ended on the refusal. The question names the person, and the
// server resolves a name to an id (K-803), so a person tool's id that is not real, and is not the
// question's person, becomes the name the question gives.
const PERSON_TOOLS = new Set(["get_person", "get_person_votes"]);
const NAME = /\b[A-Z][a-z]+(?:['’-][A-Z]?[a-z]+)?(?:\s+[A-Z]\.)?(?:\s+(?:Mc|Mac|O['’])?[A-Z][a-z]+(?:['’-][A-Z]?[a-z]+)?){1,2}\b/g;
const NOT_NAME = new Set([
  "How", "What", "Who", "Whom", "Has", "Have", "Had", "Did", "Does", "Do", "Is", "Was", "Are", "Compare", "Show", "Tell",
  "List", "Find", "When", "Where", "Why", "Which", "The", "Senator", "Sen", "Representative", "Rep", "Delegate",
  "Assemblymember", "Speaker", "Leader", "House", "Senate", "Assembly", "Congress",
]);
const STATE_WORDS = Object.values(STATE_NAMES).map((n) => n.toLowerCase());

/** The first person's name a question gives ("Chris Corry"), or null. */
export function personInQuestion(question: string): string | null {
  for (const m of question.matchAll(NAME)) {
    const words = m[0].split(/\s+/);
    while (words.length && NOT_NAME.has(words[0]!)) words.shift();
    if (words.length < 2) continue;
    const name = words.join(" ");
    const lower = name.toLowerCase();
    if (STATE_WORDS.some((s) => lower.includes(s))) continue;
    return name;
  }
  return null;
}

/** Put the question's person in place of a person tool's missing or made-up id. */
export function fillPersonFromQuestion(toolName: string, args: Record<string, unknown>, question: string): Record<string, unknown> {
  if (!PERSON_TOOLS.has(toolName)) return args;
  const given = typeof args.person_id === "string" ? args.person_id.trim() : "";
  if (UUID.test(given)) return args;
  const name = personInQuestion(question);
  if (!name) return args;
  const squash = (v: string) => v.toLowerCase().replace(/[^a-z]/g, "");
  const last = squash(name.split(/\s+/).at(-1)!);
  if (given && squash(given).includes(last)) return args;
  const alias = ["person", "name", "legislator", "query"].find((k) => typeof args[k] === "string" && squash(String(args[k])).includes(last));
  if (alias) return args;
  return { ...args, person_id: name };
}

// K-818: "What has the Washington House Finance committee heard recently?" reached get_hearings
// with committee_id "0000…". The question names the committee, so a committee tool with no real
// committee takes the name; the server looks it up with the state (K-807).
const COMMITTEE_TOOLS = new Set(["get_hearings", "get_committee"]);
const COMMITTEE_ON = /\b[Cc]ommittee on ((?:[A-Z][\w&'.-]*\s*){1,6})/;
const COMMITTEE_WORD = /((?:\b[A-Z][\w&'.-]*\s+){1,6})[Cc]ommittee\b/;

/** The committee a question names ("Washington House Finance"), or null. */
export function committeeInQuestion(question: string): string | null {
  const m = COMMITTEE_ON.exec(question) ?? COMMITTEE_WORD.exec(question);
  if (!m) return null;
  const words = (m[1] ?? "").trim().split(/\s+/).filter((w) => /^[A-Z]/.test(w));
  while (words.length && /^(What|Which|Who|When|Has|Did|Does|Is|The|Show|List|Tell)$/.test(words[0]!)) words.shift();
  return words.length ? words.join(" ") : null;
}

/** Put the question's committee in place of a committee tool's missing or placeholder id. */
export function fillCommitteeFromQuestion(toolName: string, args: Record<string, unknown>, question: string): Record<string, unknown> {
  if (!COMMITTEE_TOOLS.has(toolName)) return args;
  const given = typeof args.committee_id === "string" ? args.committee_id.trim() : "";
  if (UUID.test(given)) return args;
  if (["committee", "committee_name", "name", "query"].some((k) => typeof args[k] === "string" && String(args[k]).trim())) return args;
  const name = committeeInQuestion(question);
  if (!name) return args;
  // K-821: a name the model gave is kept when it shares a word with the question's committee;
  // "HB010001" does not, so it is replaced.
  const words = (v: string) => v.toLowerCase().split(/[^a-z]+/).filter((w) => w.length > 2);
  const asked = new Set(words(name));
  if (given && words(given).some((w) => asked.has(w))) return args;
  return { ...args, committee_id: name };
}

// K-821: the model also invents ids in the right shape ("e92b4a03-9bc2-…"), which the fills above
// keep. An id no tool returned this turn, and that is not the page's subject, was made up; it is
// dropped when the question names what it should be, so the matching fill puts the question's
// person, bill or committee in its place.
const UUID_ANY = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;

/** Every id in a tool result or subject, lower case. */
export function idsIn(value: unknown): string[] {
  let text = "";
  try { text = JSON.stringify(value) ?? ""; } catch { return []; }
  return (text.match(UUID_ANY) ?? []).map((id) => id.toLowerCase());
}

export function dropUnseenIds(toolName: string, args: Record<string, unknown>, seen: ReadonlySet<string>, question: string): Record<string, unknown> {
  const unseen = (key: string) => typeof args[key] === "string" && UUID.test(String(args[key]).trim()) && !seen.has(String(args[key]).trim().toLowerCase());
  const out = { ...args };
  if (PERSON_TOOLS.has(toolName) && unseen("person_id") && personInQuestion(question)) delete out.person_id;
  if (COMMITTEE_TOOLS.has(toolName) && unseen("committee_id") && committeeInQuestion(question)) delete out.committee_id;
  if ((TOOL_ARGS[toolName] ?? []).includes("bill_id") && unseen("bill_id") && billInQuestion(question)) delete out.bill_id;
  return out;
}

/**
 * K-830: "What bills has Chris Corry sponsored this session?" was searched with states ["pa"], a
 * state the question never named, and found nothing. A state filter is kept only when the
 * question or the page names that state (by code or by name); "us" and "federal" are kept.
 */
export function dropGuessedStates(args: Record<string, unknown>, context: string): Record<string, unknown> {
  const named = (code: string) => {
    const c = code.trim().toLowerCase();
    if (!isStateCode(c)) return true;
    return new RegExp(`\\b${c}\\b`, "i").test(context) || context.toLowerCase().includes(STATE_NAMES[c]!.toLowerCase());
  };
  const out = { ...args };
  if (typeof out.state === "string" && !named(out.state)) delete out.state;
  if (Array.isArray(out.states)) {
    const kept = out.states.filter((s) => typeof s !== "string" || named(s));
    if (kept.length) out.states = kept;
    else delete out.states;
  }
  return out;
}

const FILTER_WORD_STOP = new Set(["the", "and", "of", "in", "to", "bill", "bills"]);
const DATE_FILTERS = ["introduced_from", "introduced_to", "last_action_from", "last_action_to", "from", "to", "since", "period_from", "period_to"];
const DAY = 86_400_000;

/**
 * K-835: small models add filters the question never gave, and each one emptied or skewed a
 * read: "recently" became session "2023-2024", "sponsored this session" became stage
 * "introduced", and "this week" became dates in 2024. A session, stage, type, or committee
 * filter is kept only when the question or page names it; a date only when the question names
 * its year or the date falls within the last 400 days. Ids (UUIDs) are always kept.
 */
export function dropGuessedFilters(args: Record<string, unknown>, context: string, now = Date.now()): Record<string, unknown> {
  const text = context.toLowerCase();
  const words = (value: string) => value.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 2 && !FILTER_WORD_STOP.has(w));
  const named = (value: string) => {
    const ws = words(value);
    return ws.length > 0 && ws.every((w) => text.includes(w));
  };
  const out = { ...args };
  for (const key of ["session", "type", "committee", "stage"]) {
    const value = out[key];
    if (typeof value !== "string" || !value.trim() || UUID.test(value.trim())) continue;
    const label = key === "stage" && isStage(value) ? stageLabel(value) : "";
    const years = value.match(/\b(?:19|20)\d\d\b/g) ?? [];
    const grounded = key === "session"
      ? years.length > 0 && years.some((y) => text.includes(y))
      : named(value) || (label !== "" && named(label));
    if (!grounded) delete out[key];
  }
  if (Array.isArray(out.stages)) {
    const kept = out.stages.filter((v) => typeof v !== "string" || named(v) || (isStage(v) && named(stageLabel(v))));
    if (kept.length) out.stages = kept;
    else delete out.stages;
  }
  for (const key of DATE_FILTERS) {
    const value = out[key];
    if (typeof value !== "string" || !value.trim()) continue;
    const at = Date.parse(value);
    const year = /\b(?:19|20)\d\d\b/.exec(value)?.[0];
    const recent = Number.isFinite(at) && at > now - 400 * DAY && at < now + 30 * DAY;
    if (!recent && !(year && text.includes(year))) delete out[key];
  }
  return out;
}

const NEXT = /\b(next|upcoming|coming up|soon)\b/i;

/**
 * K-839: "What's on its next agenda?" found no upcoming hearing, then searched 2026-01-01 to
 * 2026-12-31 with limit 1 and called the year's first hearing "next" eleven months after it was
 * held. A question about the next hearing never reads dates before today. A find_bills query that
 * only repeats the sponsor's name ("Chris Corry" with sponsor Chris Corry) searched bill text for
 * the name and found nothing; it is dropped when a sponsor is set.
 */
export function dropContradictions(name: string, args: Record<string, unknown>, question: string, now = Date.now()): Record<string, unknown> {
  const out = { ...args };
  if (name === "get_hearings" && NEXT.test(question)) {
    const today = new Date(now).toISOString().slice(0, 10);
    if (typeof out.from === "string" && out.from < today) out.from = today;
    if (typeof out.to === "string" && out.to < today) delete out.to;
  }
  if ((name === "find_bills" || name === "count_bills") && typeof out.query === "string" && out.sponsor) {
    // A query made only of the sponsor's name, or of capitalized words in the question (a name),
    // is the sponsor again; topic words ("housing") are kept.
    const names = new Set([
      ...(typeof out.sponsor === "string" ? out.sponsor.toLowerCase().split(/\s+/) : []),
      ...(question.match(/\b[A-Z][a-z'’-]+\b/g) ?? []).map((w) => w.toLowerCase()),
    ]);
    const query = out.query.toLowerCase().split(/\s+/).filter(Boolean);
    const isName = query.length > 0 && query.every((w) => names.has(w));
    if (isName) delete out.query;
  }
  return out;
}
