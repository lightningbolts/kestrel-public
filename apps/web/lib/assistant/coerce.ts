// K-804: small models (Chrome's on-device model above all) pass arguments the way people say them:
// chamber "House", state "Washington", limit "5", an empty filter. A strict tool refuses those, and a
// small model then repeats the refusal as its answer ("chamber must be lower or upper"). Before a
// tool runs, each argument is read against the tool's own schema: a common spelling becomes the
// value the tool takes, and an optional filter that still cannot be read is dropped and named, so
// the call runs with what it could use instead of failing.
import { STATE_NAMES } from "@/lib/fips";

type Prop = { type?: string | string[]; enum?: readonly unknown[]; description?: string };
type Schema = { properties?: Record<string, Prop>; required?: readonly string[] };

const CHAMBER: Record<string, string> = {
  house: "lower", assembly: "lower", "house of representatives": "lower", "house of delegates": "lower",
  "lower chamber": "lower", "lower house": "lower", representatives: "lower", h: "lower",
  senate: "upper", "upper chamber": "upper", "upper house": "upper", s: "upper",
};

const STATE_BY_NAME: Record<string, string> = Object.fromEntries(
  Object.entries(STATE_NAMES).map(([code, name]) => [name.toLowerCase(), code]),
);
const FEDERAL = new Set(["us", "u.s.", "usa", "united states", "congress", "federal", "u.s. congress", "us congress"]);
const STATE_FIELDS = new Set(["state", "scope", "jurisdiction"]);

/** A state, Congress, or null when the text names neither. */
export function stateCode(text: string): string | null {
  const s = text.trim().toLowerCase().replace(/\s+/g, " ").replace(/^state of /, "");
  if (FEDERAL.has(s)) return "us";
  if (/^[a-z]{2}$/.test(s)) return s;
  return STATE_BY_NAME[s] ?? null;
}

// K-815: "What changed on my bills this week?" sent since "week", and the tool refused it ("since
// must be a date"). A date argument said in words becomes the date it means, counted back from today.
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const UNIT_DAYS: Record<string, number> = { day: 1, week: 7, month: 30, year: 365 };

/** A date said in words ("week", "3 days", "yesterday", "Dec 5, 2026") as YYYY-MM-DD, or null. */
export function wordDate(text: string, now = new Date()): string | null {
  const s = text.trim().toLowerCase().replace(/\s+/g, " ");
  if (ISO_DATE.test(s)) return s;
  if (/^\d{4}-\d{2}-\d{2}t/.test(s)) return s.slice(0, 10);
  const back = (days: number) => new Date(now.getTime() - days * 86_400_000).toISOString().slice(0, 10);
  if (s === "today" || s === "now") return back(0);
  if (s === "yesterday") return back(1);
  const unit = /^(?:this|past|last|the past|the last)? ?(day|week|month|year)$/.exec(s);
  if (unit) return back(UNIT_DAYS[unit[1]!]!);
  const counted = /^(?:the )?(?:past |last )?(\d{1,3}) (day|week|month|year)s?(?: ago)?$/.exec(s);
  if (counted) return back(Number(counted[1]) * UNIT_DAYS[counted[2]!]!);
  if (/[a-z]{3}/.test(s) && /\d{4}/.test(s)) {
    const parsed = Date.parse(text);
    if (Number.isFinite(parsed)) return new Date(parsed).toISOString().slice(0, 10);
  }
  return null;
}

/** Every date argument's description says it is a date ("A date, YYYY-MM-DD."). */
function isDateProp(prop: Prop): boolean {
  return /^A date\b/.test(prop.description ?? "");
}

function types(p: Prop): string[] {
  return Array.isArray(p.type) ? p.type : p.type ? [p.type] : [];
}

export type Coerced = { args: Record<string, unknown>; ignored: string[] };

/** Read each argument against the schema; drop what an optional filter cannot use. */
const STAGES = new Set([
  "introduced", "in_committee", "passed_committee", "passed_one_chamber", "passed_origin",
  "in_second_chamber", "passed_both", "to_executive", "enacted", "vetoed", "dead",
]);
const STAGE_WORDS: Record<string, string> = {
  passed: "passed_both", passed_legislature: "passed_both", passed_both_chambers: "passed_both",
  passed_house: "passed_one_chamber", passed_senate: "passed_one_chamber", passed_one: "passed_one_chamber",
  signed: "enacted", signed_into_law: "enacted", law: "enacted", became_law: "enacted", chaptered: "enacted",
  veto: "vetoed", failed: "dead", died: "dead", committee: "in_committee",
  sent_to_governor: "to_executive", to_governor: "to_executive", to_the_governor: "to_executive",
};
const UUID_SHAPE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** An optional argument whose description says it takes a record's id (K-818). */
export function isOptionalIdProp(prop: Prop, required: boolean): boolean {
  return !required && typeof prop.description === "string" && /^An? (?:second )?(?:[a-z]+_id|session id)\b/.test(prop.description);
}

/** The optional id arguments a call holds, by its schema (K-818). */
export function optionalIdKeys(schema: Schema | undefined, args: Record<string, unknown>): string[] {
  const required = new Set(schema?.required ?? []);
  return Object.entries(schema?.properties ?? {})
    .filter(([k, prop]) => args[k] !== undefined && args[k] !== null && args[k] !== "" && isOptionalIdProp(prop, required.has(k)))
    .map(([k]) => k);
}

export function coerceArgs(schema: Schema | undefined, input: Record<string, unknown>): Coerced {
  const properties = schema?.properties ?? {};
  const required = new Set(schema?.required ?? []);
  const args: Record<string, unknown> = {};
  const ignored: string[] = [];
  for (const [key, raw] of Object.entries(input)) {
    const prop = properties[key];
    // Unknown names are left for the tool's own check, which says which names it takes.
    if (!prop) { args[key] = raw; continue; }
    const drop = () => { if (required.has(key)) args[key] = raw; else ignored.push(`${key}=${JSON.stringify(raw)}`); };
    if (raw === null || raw === undefined || (typeof raw === "string" && !raw.trim() && !required.has(key))) continue;
    // K-818: an optional argument that names a record by id ("A session id ...", "A version_id
    // from get_bill") and holds no id is a value the model made up ("2024-2025", "current"). It is
    // dropped and noted, so the call runs without it instead of failing.
    if (isOptionalIdProp(prop, required.has(key)) && typeof raw === "string" && !UUID_SHAPE.test(raw.trim())) { drop(); continue; }
    // K-819: "Who is lobbying on Washington HB 1960?" sent client "Washington", which is the
    // state, not a client; it narrowed the bill's filings to clients with the word in their name.
    if (key === "client" && typeof raw === "string" && /client's published name/.test(prop.description ?? "") && stateCode(raw)) { drop(); continue; }
    // K-819: "How many bills has New York passed?" sent stage "passed". A stage in plain words
    // becomes its code; an optional stage that is none of them is dropped.
    if (key === "stage" && typeof raw === "string" && /\bintroduced, in_committee\b/.test(prop.description ?? "")) {
      const s = raw.trim().toLowerCase().replace(/[\s-]+/g, "_");
      const code = STAGES.has(s) || s === "passed_1_chamber" ? s : STAGE_WORDS[s];
      if (code) args[key] = code;
      else drop();
      continue;
    }
    const t = types(prop);
    let value: unknown = raw;
    if (typeof value === "string") value = value.trim();
    if (prop.enum) {
      const options = prop.enum.map(String);
      const s = String(value).toLowerCase();
      const hit = options.find((o) => o.toLowerCase() === s)
        ?? (key === "chamber" ? options.find((o) => o === CHAMBER[s]) : undefined)
        ?? options.find((o) => o.toLowerCase().replace(/[_-]/g, " ") === s.replace(/[_-]/g, " "));
      if (hit === undefined) { drop(); continue; }
      args[key] = hit;
      continue;
    }
    if (key === "chamber" && typeof value === "string") {
      const s = value.toLowerCase();
      const c = s === "lower" || s === "upper" ? s : CHAMBER[s];
      if (!c) { drop(); continue; }
      args[key] = c;
      continue;
    }
    if (STATE_FIELDS.has(key) && typeof value === "string") {
      const c = stateCode(value);
      if (!c) { drop(); continue; }
      args[key] = c;
      continue;
    }
    if (t.includes("string") && typeof value === "string" && isDateProp(prop) && !ISO_DATE.test(value)) {
      const d = wordDate(value);
      if (!d) { drop(); continue; }
      args[key] = d;
      continue;
    }
    if ((t.includes("integer") || t.includes("number")) && typeof value === "string") {
      const n = Number(value.replace(/,/g, ""));
      if (!Number.isFinite(n)) { drop(); continue; }
      args[key] = t.includes("integer") ? Math.round(n) : n;
      continue;
    }
    if (t.includes("boolean") && typeof value === "string") {
      const s = value.toLowerCase();
      if (["true", "yes", "1"].includes(s)) args[key] = true;
      else if (["false", "no", "0"].includes(s)) args[key] = false;
      else drop();
      continue;
    }
    args[key] = value;
  }
  return { args, ignored };
}

/**
 * Argument names a model gets nearly right, renamed to the one the tool takes (K-807): `state`
 * where the tool takes a `states` list ("How many bills has New York enacted?" sent state "NY" to
 * count_bills), and a single `states` value as a one-item list.
 */
export function renameArgs(schema: Schema | undefined, input: Record<string, unknown>): Record<string, unknown> {
  const properties = schema?.properties ?? {};
  const args = { ...input };
  if (properties.states && !properties.state && args.state !== undefined && args.states === undefined) {
    args.states = args.state;
    delete args.state;
  }
  if (properties.states && typeof args.states === "string") {
    args.states = args.states.split(/\s*(?:,|\band\b)\s*/i).filter(Boolean);
  }
  if (properties.states && Array.isArray(args.states)) {
    args.states = args.states.map((v) => (typeof v === "string" ? stateCode(v) ?? v : v));
  }
  return args;
}
