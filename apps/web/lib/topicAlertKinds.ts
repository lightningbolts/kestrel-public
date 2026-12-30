// Topic alerts written in plain words (K-634, decision 0653). A member writes a sentence such as
// "Tell me when a bill about short-term rentals gets a hearing in Washington or Oregon", and this
// module reads it, in the browser and on the server alike, into the fields of one alert: the topic
// words, whether to search bill text, the states, the kinds of activity, and the channels. The
// reading is plain rules, no language model: it is instant, costs nothing, gives the same answer
// every time, and the member sees and can change every field before saving. The dispatcher
// (services/ingest alerts/match.py) matches the stored scope {"filter": {...}}.
import { BILL_EVENT_TYPES, PAID_BILL_EVENTS } from "@/lib/billAlertKinds";
import { STATE_NAMES } from "@/lib/fips";
import { type FollowChannel } from "@/lib/followAlertKinds";
import { TOPIC_COPY } from "@/lib/topicAlertCopy";

/** The activity a topic alert offers: a new bill first, then every bill alert choice. */
export const TOPIC_EVENT_TYPES: { value: string; label: string; default: boolean }[] = [
  { value: "bill.introduced", label: TOPIC_COPY.newBillLabel, default: true },
  ...BILL_EVENT_TYPES.map((e) => ({
    ...e,
    // A topic matches many bills, so only the milestones are on unless the sentence asks for more.
    default: ["stage.changed", "hearing.scheduled", "vote.recorded", "bill.enacted", "bill.vetoed"].includes(e.value),
  })),
];
export const TOPIC_EVENT_KEYS = TOPIC_EVENT_TYPES.map((e) => e.value);
export const DEFAULT_TOPIC_EVENTS = TOPIC_EVENT_TYPES.filter((e) => e.default).map((e) => e.value);

/** Where a topic alert can look: every state, D.C., Puerto Rico, and Congress ("us"). */
export const TOPIC_PLACES: Record<string, string> = { us: "Congress", ...STATE_NAMES };
export const TOPIC_PLACE_KEYS = Object.keys(TOPIC_PLACES).sort((a, b) =>
  a === "us" ? -1 : b === "us" ? 1 : TOPIC_PLACES[a]!.localeCompare(TOPIC_PLACES[b]!),
);

/** A member may keep this many topic alerts in one workspace. */
export const TOPIC_ALERT_LIMIT = 25;
export const TOPIC_SAID_MAX = 300;
export const TOPIC_Q_MAX = 200;

export type TopicDraft = {
  /** The sentence as written, kept so the list shows the member's own words. */
  said: string;
  /** The topic as a web-search query: all words required, "phrases", `or`, and `-word`. */
  q: string;
  /** Also search the newest text of each bill, not only its title, summary, and subjects. */
  text: boolean;
  /** Lower-case jurisdiction abbreviations; empty means everywhere. */
  places: string[];
  types: string[];
  channels: FollowChannel[];
};

export function isTopicPlace(x: unknown): x is string {
  return typeof x === "string" && Object.hasOwn(TOPIC_PLACES, x);
}

export function isTopicEvent(x: unknown): x is string {
  return typeof x === "string" && TOPIC_EVENT_KEYS.includes(x);
}

export function topicEventAllowed(type: string, plan: string): boolean {
  return plan !== "public" || !PAID_BILL_EVENTS.includes(type);
}

// Words that say what kind of activity, each to its event types. Longer phrases are tried first,
// and each match is taken out of the sentence so it never becomes a topic word.
const EVENT_WORDS: [RegExp, string[]][] = [
  [/\b(any|all|every)(thing)? ?(activity|action|movement|change|update)s?\b|\banything (happens|changes)\b/g, ["*"]],
  [/\bsigned into law\b|\bbecomes? (a )?law\b|\bsigned\b(?! in\b)|\benacted\b|\bpass(es|ed)? into law\b/g, ["bill.enacted"]],
  [/\bveto(es|ed)?\b/g, ["bill.vetoed"]],
  [/\b(takes?|taking) effect\b|\beffective dates?\b/g, ["law.effective"]],
  [/\bexpires?\b|\bsunsets?\b/g, ["law.expires"]],
  [/\bfiscal notes?\b/g, ["fiscal_note.added"]],
  [/\blobbying( reports?| registrations?)?\b/g, ["lobbying.reported"]],
  [/\bcommittee sign[- ]?ins?\b|\bsign[- ]?ins?\b|\bsigned in\b|\btestimony\b|\bwitness(es)?\b/g, ["testimony.added"]],
  [/\broll ?calls?\b|\bvot(e|es|ed|ing)\b/g, ["vote.recorded"]],
  [/\bhearings?\b|\b(is|gets?|getting) heard\b|\bheard\b|\bscheduled\b/g, ["hearing.scheduled", "hearing.changed"]],
  [/\bamend(ed|ments?)?\b|\bnew (text|versions?)\b|\b(substitutes?|engrossed)\b/g, ["version.added"]],
  [/\b(newly )?introduc(ed|es|tion)\b|\bfiled\b|\bnew bills?\b|\bdropped\b/g, ["bill.introduced"]],
  [/\b(pass|passes|passed|moves?|moving|advances?|advancing|progress(es)?|clears?|stages?)\b/g, ["stage.changed"]],
  [/\bevery (new )?actions?\b|\ball actions?\b/g, ["action.added"]],
];

// Places: names first (longest first, so "West Virginia" wins over "Virginia"), then Congress.
export const PLACE_NAMES: [RegExp, string][] = [
  [/\bwashington,? d\.? ?c\.?|\bdistrict of columbia\b|\bd\.c\.?/g, "dc"],
  [/\b(u\.s\.|us) congress\b|\bcongress(ional)?\b|\bfederal(ly)?\b|\bu\.s\.(a\.)?|\bunited states\b|\bnationally\b/g, "us"],
  ...Object.entries(STATE_NAMES)
    .filter(([code]) => code !== "dc")
    .sort((a, b) => b[1].length - a[1].length)
    .map(([code, name]) => [new RegExp(`\\b${name.toLowerCase().replace(/ /g, "\\s+")}\\b`, "g"), code] as [RegExp, string]),
];

// "Signed in" is a person at a hearing (K-1041), except when it says where or when a bill was signed:
// "is signed in Oregon", "signed in March", "gets signed in 2027". Those read as "signed" alone.
const SIGNED_WHERE = new RegExp(
  `\\bsigned in(?= (?:the (?:state|spring|summer|fall|next)|\\d{4}\\b|(?:january|february|march|april|may|june|july|august|september|october|november|december)\\b|${PLACE_NAMES.map(([re]) => re.source).join("|")}))`,
  "gi",
);
export function signedWords(text: string): string {
  return text
    .replace(/\s+/g, " ")
    .replace(/\b(is|are|was|were|be|been|being|gets?|got|getting|bills?) signed in\b/gi, "$1 signed")
    .replace(/\bsigned in (?=[A-Z]{2}\b)/g, "signed ")
    .replace(SIGNED_WHERE, "signed");
}

// Two-letter codes count only when written in capitals ("WA", "OR"), and a few that read as
// ordinary capitalized words never do.
export const CODE_WORDS = new Set(["IN", "OR", "ME", "OK", "HI", "ID", "US", "AS"]);

// Words that carry no topic: the request around it ("tell me when a bill about"), connectives
// already implied by the query syntax, and words about bills in general.
const FILLER = new Set(
  (
    "a an the any some every each all this that these those it its which who whom whose what " +
    "alert alerts notify notification tell let know send ping email e-mail inbox message me us my our i we you " +
    "please want would like hear heard keep posted watch track follow flag show give get gets got getting " +
    "when whenever if once as soon after before while until where there here then " +
    "bill bills legislation legislative measure measures resolution resolutions proposal proposals act acts law laws " +
    "about on regarding re concerning related relating relates relate to toward towards around involving dealing deals deal with " +
    "of in into for from by at is are was were be been being has have had do does did will shall can could should may might " +
    "and also either both just only new any state states legislature legislatures statehouse " +
    "kestrel bell full text texts mention mentions mentioning mentioned anywhere wording word words body"
  ).split(" "),
);

/** Read a sentence into a draft alert. Nothing here throws; an unreadable sentence gives a draft
 * with an empty topic, which the form asks the member to fill in. */
export function readTopicSentence(sentence: string): TopicDraft {
  const said = sentence.replace(/\s+/g, " ").trim().slice(0, TOPIC_SAID_MAX);
  let rest = signedWords(` ${said} `);
  const phrases: string[] = [];
  rest = rest.replace(/["“”]([^"“”]{1,80})["“”]/g, (_, p: string) => {
    const clean = p.replace(/[^\p{L}\p{N}\s'-]/gu, " ").replace(/\s+/g, " ").trim().toLowerCase();
    if (clean) phrases.push(`"${clean}"`);
    return " ";
  });

  // Capitalized two-letter codes, read from the original casing.
  const places = new Set<string>();
  rest = rest.replace(/\b([A-Z]{2})\b/g, (m, code: string) => {
    const lower = code.toLowerCase();
    if (!CODE_WORDS.has(code) && Object.hasOwn(STATE_NAMES, lower)) {
      places.add(lower);
      return " ";
    }
    return m;
  });

  let low = rest.toLowerCase();
  const channels: FollowChannel[] = ["in_app"];
  if (/\b(e-?mail(ed|s)?|inbox)\b/.test(low)) channels.push("email");
  const text = /\b(full text|bill text|the text|text of|in the text|mentions?|mentioning|mentioned|anywhere in|wording)\b/.test(low);
  if (/\b(every|all|any) states?\b|\bnationwide\b|\beverywhere\b/.test(low)) {
    low = low.replace(/\b(every|all|any) states?\b|\bnationwide\b|\beverywhere\b/g, " ");
  }

  for (const [re, code] of PLACE_NAMES) {
    low = low.replace(re, () => {
      places.add(code);
      return " ";
    });
  }

  const types = new Set<string>();
  for (const [re, found] of EVENT_WORDS) {
    low = low.replace(re, () => {
      for (const t of found) types.add(t);
      return " ";
    });
  }
  const chosen = types.has("*") ? TOPIC_EVENT_KEYS : types.size > 0 ? TOPIC_EVENT_KEYS.filter((t) => types.has(t)) : DEFAULT_TOPIC_EVENTS;

  // "not", "without", "except", and "but not" exclude the word after them.
  low = low.replace(/\b(?:but not|not|without|except|excluding|other than)\s+([\p{L}\p{N}'-]+)/gu, (_, w: string) => ` -${w} `);

  const words: string[] = [];
  for (const raw of low.split(/[^\p{L}\p{N}'-]+/u)) {
    const w = raw.replace(/^'+|'+$/g, "");
    if (!w || w === "-") continue;
    if (w === "or") {
      if (words.length > 0 && words[words.length - 1] !== "or") words.push("or");
      continue;
    }
    const bare = w.replace(/^-/, "");
    if (FILLER.has(bare) || /^\d{1,2}$/.test(bare)) continue;
    if (w.startsWith("-") && words.includes(w)) continue;
    if (!w.startsWith("-") && words.includes(w)) continue;
    words.push(w);
  }
  while (words[0] === "or") words.shift();
  while (words[words.length - 1] === "or") words.pop();
  const q = [...words, ...phrases].join(" ").slice(0, TOPIC_Q_MAX).trim();

  return {
    said,
    q,
    text,
    places: TOPIC_PLACE_KEYS.filter((p) => places.has(p)),
    types: chosen,
    channels,
  };
}

/** Whether the member's sentence still says what the saved alert does. Reading it again must give
 * the same keywords, text search and places. Activity counts only when the sentence names some ("gets
 * a hearing"), and email only when it says "email me": a sentence silent on them stays true whatever
 * the member ticks. After an edit that contradicts the sentence, the list names the alert by its
 * keywords instead (K-638). */
export function saidStillFits(d: TopicDraft): boolean {
  if (!d.said) return false;
  const r = readTopicSentence(d.said);
  const same = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((x) => b.includes(x));
  if (r.q !== d.q || r.text !== d.text || !same(r.places, d.places)) return false;
  if (!same(r.types, DEFAULT_TOPIC_EVENTS) && !same(r.types, d.types)) return false;
  if (r.channels.includes("email") && !d.channels.includes("email")) return false;
  return true;
}

/** The name the list shows for an alert: the member's sentence while it fits, else the keywords, else
 * the places. */
export function topicHeadline(d: TopicDraft): string {
  if (saidStillFits(d)) return d.said;
  if (d.q) return d.q;
  return placesPhrase(d.places).replace(/^./, (x) => x.toUpperCase());
}

/** "Washington, Oregon, and Congress", or "every state and Congress" when none is named. */
export function placesPhrase(places: string[]): string {
  const names = places.filter(isTopicPlace).map((p) => TOPIC_PLACES[p]!);
  if (names.length === 0) return TOPIC_COPY.whereAll.replace(/^./, (x) => x.toLowerCase());
  if (names.length <= 2) return names.join(" and ");
  return `${names.slice(0, -1).join(", ")}, and ${names[names.length - 1]}`;
}

/** The stored scope for a draft; `key` groups one alert's rows across channels. */
export function topicScope(key: string, d: TopicDraft): { filter: Record<string, unknown> } {
  return {
    filter: {
      key,
      said: d.said,
      q: d.q,
      ...(d.text ? { text: true } : {}),
      ...(d.places.length > 0 ? { jurisdictions: d.places } : {}),
    },
  };
}

/** The draft a stored filter describes, for the list and for editing. */
export function draftOfScope(filter: Record<string, unknown>, types: string[], channels: FollowChannel[]): TopicDraft {
  const places = Array.isArray(filter.jurisdictions) ? filter.jurisdictions.filter(isTopicPlace) : [];
  return {
    said: typeof filter.said === "string" ? filter.said : "",
    q: typeof filter.q === "string" ? filter.q : "",
    text: filter.text === true,
    places: TOPIC_PLACE_KEYS.filter((p) => places.includes(p)),
    types: TOPIC_EVENT_KEYS.filter((t) => types.includes(t)),
    channels,
  };
}
