// Filters and sort for the public bill list (K-31, docs/decisions/0044-bill-filters.md; K-49,
// docs/decisions/0059-more-bill-filters.md). Everything here is pure and safe in the browser: the
// page parses the query string, checks each value against what the database offers, and only then
// builds a cache key, so a raw string from the address bar never names a shared cache entry.
//
// Legislature, type, stage, topic, subject, and sponsor take several values. The address writes
// them as one parameter each, comma-separated (`state=wa,or&stage=passed_origin,enacted`), and a
// form with scripts off may repeat a parameter instead; one value is the old single-value link, so
// old links keep working. Subjects are free text from the sources and may hold a comma ("Taxation,
// property"), so several subjects are separated by a vertical bar instead (`subject=A|B`): an old
// link to one subject with a comma still names that one subject. Several values within one filter
// match any of them; different filters must all match.
import { formatCount, formatDate } from "@/lib/format";
import { many, manyParam, MAX_FILTER_VALUES } from "@/lib/filter-values";
import { withQuery, type BillOrder } from "@/lib/paging";
import { PIP_STAGES, stageLabel, type Stage } from "@/lib/stages";

type Params = Record<string, string | string[] | undefined>;

const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

/** The separator between several subjects in the address, since a subject may hold a comma. */
export const SUBJECT_SEPARATOR = "|";

export const BILL_SORTS = [
  { value: "latest", label: "Latest action" },
  // Only with search words (K-967, decision 0866): `sortOptions` and `parseBillFilters` drop it
  // from a list with none.
  { value: "best", label: "Best match" },
  { value: "earliest", label: "Earliest action" },
  { value: "introduced", label: "Newest introduced" },
  { value: "oldest", label: "Oldest introduced" },
  { value: "number", label: "Bill number" },
  { value: "title", label: "Title, A to Z" },
  { value: "title-desc", label: "Title, Z to A" },
] as const satisfies readonly { value: BillOrder | "best"; label: string }[];
/** The orders that serve any bill list, with or without search words. */
export type BillSort = Exclude<(typeof BILL_SORTS)[number]["value"], "best">;
/** Every order a filtered list may carry, including Best match for a search. */
export type BillListSort = (typeof BILL_SORTS)[number]["value"];

/** The Sort by menu's items: "Best match" only when the list has search words. */
export function sortOptions(q: string): { value: BillListSort; label: string }[] {
  return BILL_SORTS.filter((s) => s.value !== "best" || q.trim() !== "").map((s) => ({ value: s.value, label: s.label }));
}

/** The origin chamber, by kind, so one value works in every legislature. */
export const CHAMBER_KINDS = ["lower", "upper"] as const;
export type ChamberKind = (typeof CHAMBER_KINDS)[number];

/**
 * The bill types the filter offers: Open Civic Data classifications, as `core.bills.classification`
 * holds them. The address carries the slug ("joint-resolution"). A bill matches when its
 * classification includes the type, so an appropriation bill is also a bill.
 */
export const BILL_TYPES = [
  { value: "bill", label: "Bill", plural: "bills" },
  { value: "resolution", label: "Resolution", plural: "resolutions" },
  {
    value: "joint resolution",
    label: "Joint resolution",
    plural: "joint resolutions",
  },
  {
    value: "concurrent resolution",
    label: "Concurrent resolution",
    plural: "concurrent resolutions",
  },
  { value: "memorial", label: "Memorial", plural: "memorials" },
  {
    value: "joint memorial",
    label: "Joint memorial",
    plural: "joint memorials",
  },
  {
    value: "concurrent memorial",
    label: "Concurrent memorial",
    plural: "concurrent memorials",
  },
  {
    value: "constitutional amendment",
    label: "Constitutional amendment",
    plural: "constitutional amendments",
  },
  {
    value: "appropriation",
    label: "Appropriation",
    plural: "appropriation bills",
  },
  { value: "appointment", label: "Appointment", plural: "appointments" },
  { value: "nomination", label: "Nomination", plural: "nominations" },
  { value: "proclamation", label: "Proclamation", plural: "proclamations" },
  { value: "commemoration", label: "Commemoration", plural: "commemorations" },
  { value: "petition", label: "Petition", plural: "petitions" },
  { value: "contract", label: "Contract", plural: "contracts" },
  { value: "claim", label: "Claim", plural: "claims" },
] as const;
export type BillType = (typeof BILL_TYPES)[number]["value"];

/** "joint resolution" to "joint-resolution" for the address, and back. */
export const billTypeSlug = (t: string) => t.replace(/ /g, "-");
const typeFromSlug = (slug: string): BillType | null =>
  BILL_TYPES.find((t) => billTypeSlug(t.value) === slug.toLowerCase())?.value ?? null;

/**
 * Topics (decision 0066): one fixed list for every legislature, so a reader can ask for "housing
 * bills" in a state whose source has no subject tags. A bill matches a topic when its search
 * text (identifier, title, description, and subjects) matches the topic's words. Each query is a
 * constant written here, never the reader's text, and Postgres stems its words. Stemming joins
 * some words a topic must not match: "housing" and "house" share a stem, so Housing needs a
 * second housing word with it.
 */
export const BILL_TOPICS = [
  { value: "agriculture", label: "Agriculture", query: "agriculture | agricultural | farm | farmer | livestock | crop | ranch | pesticide | dairy" },
  { value: "behavioral-health", label: "Behavioral health", query: "mental | behavioral | substance | addiction | opioid | suicide" },
  { value: "budget", label: "Budget and spending", query: "appropriation | budget | fiscal | supplemental" },
  { value: "business", label: "Business and consumers", query: "business | commerce | corporation | consumer | merchant | franchise" },
  { value: "children", label: "Children and families", query: "child | children | family | parent | foster | adoption | juvenile | custody | childcare" },
  { value: "civil-rights", label: "Civil rights", query: "discrimination | civil <-> right | harassment | equity | disability" },
  { value: "crime", label: "Crime and courts", query: "crime | criminal | court | sentence | prison | police | felony | offender | prosecutor | jail | judge" },
  { value: "education", label: "Education", query: "school | education | student | teacher | university | college | tuition | classroom" },
  { value: "elections", label: "Elections", query: "election | voter | ballot | voting | campaign | candidate | redistricting" },
  { value: "energy", label: "Energy and utilities", query: "energy | electricity | electric | utility | solar | renewable | nuclear | pipeline" },
  { value: "environment", label: "Environment", query: "environment | environmental | pollution | climate | emission | wildlife | conservation | recycling | waste" },
  { value: "firearms", label: "Firearms", query: "firearm | gun | weapon | ammunition" },
  { value: "health", label: "Health care", query: "health | medical | hospital | medicaid | medicare | physician | pharmacy | nurse | patient | disease" },
  { value: "housing", label: "Housing", query: "rent | rental | landlord | tenant | homeless | homelessness | mortgage | zoning | dwelling | multifamily | (housing & (affordable | shortage | development | unit | authority | middle | social | public | supply))" },
  { value: "immigration", label: "Immigration", query: "immigration | immigrant | citizenship | visa | refugee | asylum" },
  { value: "insurance", label: "Insurance", query: "insurance | insurer" },
  { value: "labor", label: "Labor and jobs", query: "employment | employee | employer | wage | worker | labor | union | unemployment | workplace" },
  { value: "taxes", label: "Taxes", query: "tax | taxes | taxation | levy" },
  { value: "technology", label: "Technology and privacy", query: "privacy | data <-> privacy | personal <-> data | data <-> broker | internet | broadband | cybersecurity | artificial <-> intelligence | technology | online | software" },
  { value: "transportation", label: "Transportation", query: "transportation | highway | road | vehicle | traffic | transit | driver | motor | rail | airport" },
  { value: "tribal", label: "Tribal affairs", query: "tribal | tribe" },
  { value: "veterans", label: "Veterans and military", query: "veteran | military | armed <-> force | national <-> guard" },
] as const;
export type BillTopic = (typeof BILL_TOPICS)[number]["value"];

/** The text search query for a topic, or null for a value not on the list. */
export const topicQuery = (t: string | null | undefined): string | null =>
  BILL_TOPICS.find((x) => x.value === t)?.query ?? null;

/** The topic menu's items, in A to Z order; the menu adds "Any topic" first. */
export function topicOptions(): { value: string; label: string }[] {
  return BILL_TOPICS.map((t) => ({ value: t.value, label: t.label }));
}

/**
 * Which sponsorships the sponsor filter counts: prime sponsor only, prime sponsor or cosponsor, or
 * cosponsor only, the bills behind a member's cosponsored count on /people (Neon N-05).
 */
export const SPONSOR_ROLES = ["primary", "any", "cosponsor"] as const;
export type SponsorRole = (typeof SPONSOR_ROLES)[number];

export type PipStage = (typeof PIP_STAGES)[number];

/** The longest search the list accepts. */
export const MAX_SEARCH = 200;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/**
 * A session identifier as sources write them: "2025-2026", "119", "2024rs", "57th-1st-regular", or
 * one with words ("20252026 Special Session 1"), the same shape a bill address accepts
 * (billRoute.ts). With spaces refused, the session menu's own choice for a California special
 * session was dropped and the list showed the regular session instead (K-329).
 */
const SESSION = /^[\p{L}\p{N}][\p{L}\p{N} ._()'-]{0,79}$/u;
/** The longest subject the address may name. */
const MAX_SUBJECT = 120;

/**
 * The list's filters. A list filter holds the chosen values (none means any); `checkFilters` puts
 * each in one fixed order, so one set of choices gives one address and one cache key.
 */
export type BillFilters = {
  /** Legislature codes, such as "wa". */
  abbrs: string[];
  /** A session identifier, such as "2025-2026": only with exactly one legislature. */
  session: string | null;
  chamber: ChamberKind | null;
  billTypes: BillType[];
  stages: PipStage[];
  /** Values of BILL_TOPICS. */
  topics: BillTopic[];
  subjects: string[];
  /** Person ids. */
  sponsors: string[];
  sponsorRole: SponsorRole;
  /**
   * Only bills whose matched sponsors and cosponsors include both a Democrat and a Republican, the
   * dashboard's bipartisan rule (decision 0407). The address writes it `bipartisan=1`.
   */
  bipartisan: boolean;
  /** Last action on or after this day (YYYY-MM-DD). */
  from: string | null;
  /** Last action on or before this day (YYYY-MM-DD). */
  to: string | null;
  q: string;
  sort: BillListSort;
};

export const NO_FILTERS: BillFilters = {
  abbrs: [],
  session: null,
  chamber: null,
  billTypes: [],
  stages: [],
  topics: [],
  subjects: [],
  sponsors: [],
  sponsorRole: "primary",
  bipartisan: false,
  from: null,
  to: null,
  q: "",
  sort: "latest",
};

/** The one legislature chosen, or null for none or several. */
export const oneAbbr = (f: Pick<BillFilters, "abbrs">): string | null => (f.abbrs.length === 1 ? f.abbrs[0]! : null);

/**
 * A calendar date typed by a reader: 2026-03-05 or 3/5/2026. Returns the ISO form, or null when
 * the text is not a real day between 1900 and 2100 (February 30 is not).
 */
export function parseDay(text: string | null | undefined): string | null {
  const t = (text ?? "").trim();
  let y: number, m: number, d: number;
  let match = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t);
  if (match) {
    [y, m, d] = [Number(match[1]), Number(match[2]), Number(match[3])];
  } else if ((match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(t))) {
    [m, d, y] = [Number(match[1]), Number(match[2]), Number(match[3])];
  } else {
    return null;
  }
  if (y < 1900 || y > 2100 || m < 1 || m > 12 || d < 1) return null;
  const day = new Date(Date.UTC(y, m - 1, d));
  if (day.getUTCMonth() !== m - 1 || day.getUTCDate() !== d) return null;
  return day.toISOString().slice(0, 10);
}

export type ParsedFilters = {
  filters: BillFilters;
  /** What the reader typed in the date fields, kept so a bad date stays in its field. */
  typed: { from: string; to: string };
  /** Problems to show, each naming the exact value (design spec section 10). */
  errors: string[];
};

/** Keep the values of `order` that `values` holds, in the order of `order`. */
function inOrder<T>(order: readonly T[], values: readonly unknown[]): T[] {
  return order.filter((v) => values.includes(v));
}

/**
 * Several subjects from the address: separated by a vertical bar (a subject may hold a comma), or
 * repeated by a form with scripts off. Case is kept; at most MAX_FILTER_VALUES are kept.
 */
export function parseSubjects(v: string | string[] | undefined): string[] {
  const parts = (Array.isArray(v) ? v : v === undefined ? [] : [v]).flatMap((s) => s.split(SUBJECT_SEPARATOR));
  const out: string[] = [];
  for (const raw of parts) {
    const s = raw.trim();
    if (s && s.length <= MAX_SUBJECT && !out.includes(s)) out.push(s);
    if (out.length === MAX_FILTER_VALUES) break;
  }
  return out;
}

/**
 * Read the query string. Values with a closed set (sort, chamber, bill type, stage, topic, sponsor
 * role) keep only known values, legislatures only two-letter codes, the session only a plain
 * identifier, sponsors only well-formed ids, and dates only a real day. The legislatures, session,
 * bill types, and subjects are checked against the database by `checkFilters`.
 */
export function parseBillFilters(sp: Params): ParsedFilters {
  const text = (k: string, max = 120) => (one(sp[k]) ?? "").trim().slice(0, max);
  const errors: string[] = [];
  const q = (one(sp.q) ?? "").trim().slice(0, MAX_SEARCH);
  // Best match ranks by the search words, so a list without them keeps the default order.
  const named: BillListSort = BILL_SORTS.find((s) => s.value === text("sort"))?.value ?? "latest";
  const sort = named === "best" && !q ? "latest" : named;
  const chamber = CHAMBER_KINDS.find((c) => c === text("chamber")) ?? null;
  const session = text("session", 81);
  const typed = { from: text("from", 40), to: text("to", 40) };
  let from = typed.from ? parseDay(typed.from) : null;
  let to = typed.to ? parseDay(typed.to) : null;
  if (typed.from && !from) errors.push(`Check this date: ${typed.from}.`);
  if (typed.to && !to) errors.push(`Check this date: ${typed.to}.`);
  if (from && to && from > to) {
    errors.push("The From date is after the To date.");
    from = to = null;
  }
  const types = many(sp.type).map(typeFromSlug);
  return {
    filters: {
      abbrs: many(sp.state, (s) => /^[a-z]{2}$/.test(s)),
      session: SESSION.test(session) ? session : null,
      chamber,
      billTypes: inOrder(
        BILL_TYPES.map((t) => t.value),
        types,
      ),
      stages: inOrder(PIP_STAGES, many(sp.stage)),
      topics: inOrder(
        BILL_TOPICS.map((t) => t.value),
        many(sp.topic),
      ),
      subjects: parseSubjects(sp.subject),
      sponsors: many(sp.sponsor, (s) => UUID.test(s)),
      sponsorRole: SPONSOR_ROLES.find((r) => r === text("role")) ?? "primary",
      bipartisan: text("bipartisan") === "1",
      from,
      to,
      q: (one(sp.q) ?? "").trim().slice(0, MAX_SEARCH),
      sort,
    },
    typed,
    errors,
  };
}

/** What the database offers for the filters, from shared reads keyed only by checked values. */
export type FilterChoices = {
  /** Legislatures that have bills, in menu order. */
  abbrs: readonly string[];
  /** Bill types that have bills: in the chosen legislatures, or anywhere with none chosen. */
  billTypes?: readonly string[];
  /** For the chosen legislatures: the chamber kinds the filter offers. */
  chambers?: readonly string[];
  /** For the chosen legislatures: the subjects offered in the menu, in menu order. */
  subjects?: readonly string[];
  /** For one chosen legislature: the identifiers of its sessions that have bills. */
  sessions?: readonly string[];
};

/**
 * Keep only values the database offers, in menu order. A legislature with no bills, a session,
 * subject, or bill type the chosen legislatures do not have, or a chamber they do not have is
 * dropped, as if it were not in the address. A session needs exactly one legislature, and a
 * subject at least one. The bipartisan filter needs a legislature or a sponsor: it reads each
 * bill's sponsors, too slow across every legislature's bills at once (decision 0407).
 */
export function checkFilters(f: BillFilters, choices: FilterChoices): BillFilters {
  const abbrs = inOrder(choices.abbrs, f.abbrs);
  return {
    ...f,
    abbrs,
    session: abbrs.length === 1 && f.session && (choices.sessions ?? []).includes(f.session) ? f.session : null,
    chamber: f.chamber && (abbrs.length === 0 || (choices.chambers ?? []).includes(f.chamber)) ? f.chamber : null,
    billTypes: f.billTypes.filter((t) => (choices.billTypes ?? []).includes(t)),
    subjects: abbrs.length ? inOrder(choices.subjects ?? [], f.subjects) : [],
    sponsors: [...f.sponsors].sort(),
    bipartisan: f.bipartisan && (abbrs.length > 0 || f.sponsors.length > 0),
  };
}

/** "Washington", "Washington and Oregon", "Washington, Oregon, and Idaho". */
export function andList(items: readonly string[], word = "and"): string {
  if (items.length <= 2) return items.join(` ${word} `);
  return `${items.slice(0, -1).join(", ")}, ${word} ${items[items.length - 1]}`;
}

/**
 * The messages for a session or bill type that the address named but `checkFilters` dropped, so
 * the reader knows why the list is wider than the link said. Each names the value. `legislatures`
 * names the chosen legislatures.
 */
export function droppedMessages(parsed: BillFilters, checked: BillFilters, legislatures: readonly string[]): string[] {
  const out: string[] = [];
  const where = checked.abbrs.length && legislatures.length ? ` in ${andList(legislatures, "or")}` : "";
  if (parsed.session && !checked.session) {
    out.push(
      checked.abbrs.length === 1
        ? `${legislatures[0] ?? "This legislature"} has no bills in a session called ${parsed.session}.`
        : checked.abbrs.length > 1
          ? `Choose one legislature to see session ${parsed.session}.`
          : `Choose a legislature to see session ${parsed.session}.`,
    );
  }
  const dropped = parsed.billTypes.filter((t) => !checked.billTypes.includes(t));
  if (dropped.length) {
    const labels = dropped.map((t) => BILL_TYPES.find((x) => x.value === t)?.plural ?? t);
    out.push(`Kestrel has no ${andList(labels, "or")}${where}.`);
  }
  return out;
}

/** The query values for links: defaults left out, so equal filters give equal addresses. */
export function filterQuery(f: BillFilters): Record<string, string | undefined> {
  return {
    q: f.q || undefined,
    state: manyParam(f.abbrs) ?? undefined,
    session: f.session ?? undefined,
    chamber: f.chamber ?? undefined,
    type: manyParam(f.billTypes.map(billTypeSlug)) ?? undefined,
    stage: manyParam(f.stages) ?? undefined,
    topic: manyParam(f.topics) ?? undefined,
    subject: f.subjects.length ? f.subjects.join(SUBJECT_SEPARATOR) : undefined,
    sponsor: manyParam(f.sponsors) ?? undefined,
    role: f.sponsorRole === "primary" ? undefined : f.sponsorRole,
    bipartisan: f.bipartisan ? "1" : undefined,
    from: f.from ?? undefined,
    to: f.to ?? undefined,
    sort: f.sort === "latest" || (f.sort === "best" && !f.q) ? undefined : f.sort,
  };
}

/** A change to one filter: a list for a multi-value filter, a string, or null to clear it. */
export type FilterChange = string | readonly string[] | null;

/** "/bills?state=wa%2Cor" to "/bills?state=wa,or": a comma is safe in a query and easier to read. */
const readable = (href: string) => href.replace(/%2C/gi, ",");

/** The list's address for `f` as it stands, with its defaults left out. */
export function billsHref(f: BillFilters, extra: Record<string, string | null> = {}): string {
  return readable(withQuery("/bills", filterQuery(f), extra));
}

/**
 * The list's address with some filters changed. A change of filter starts again at the first
 * page. A change of legislatures drops the session, which belongs to one; it keeps the subjects
 * and sponsors only when every legislature chosen before is still chosen, since they belong to
 * those.
 */
export function filterHref(f: BillFilters, changes: Record<string, FilterChange>): string {
  const next: Record<string, string | null> = {};
  for (const [k, v] of Object.entries(changes)) {
    if (v === null || typeof v === "string") next[k] = v;
    else if (k === "subject") next[k] = v.length ? v.join(SUBJECT_SEPARATOR) : null;
    else next[k] = manyParam(k === "type" ? v.map(billTypeSlug) : v);
  }
  if ("state" in next) {
    const abbrs = many(next.state ?? undefined);
    const same = abbrs.length === f.abbrs.length && abbrs.every((a) => f.abbrs.includes(a));
    if (!same) {
      next.session = null;
      if (!f.abbrs.every((a) => abbrs.includes(a)) || abbrs.length === 0) {
        next.subject = null;
        next.sponsor = null;
      }
    }
  }
  if (next.sort === "latest") next.sort = null;
  // Clearing the search words also clears Best match, which needs them.
  const nextQ = "q" in next ? next.q : f.q;
  if (!nextQ && (next.sort === "best" || (!("sort" in next) && f.sort === "best"))) next.sort = null;
  if (next.role === "primary") next.role = null;
  if (typeof changes.type === "string") next.type = billTypeSlug(changes.type);
  return billsHref(f, next);
}

/** True when anything other than the sort narrows the list. */
export function hasFilters(f: BillFilters): boolean {
  return Boolean(
    f.q ||
      f.abbrs.length ||
      f.session ||
      f.chamber ||
      f.billTypes.length ||
      f.stages.length ||
      f.topics.length ||
      f.subjects.length ||
      f.sponsors.length ||
      f.bipartisan ||
      f.from ||
      f.to,
  );
}

/** A cache key part for a list of checked values that hold no comma, or null for none. */
const keyPart = (values: readonly string[]) => (values.length ? values.join(",") : null);

/**
 * The shared-cache key for one page of the list, or null when the list must go to the database
 * (a search: its words rarely repeat, and they are the reader's own text). Every part is a checked
 * value in a fixed order: call this only with the result of `checkFilters`. Subjects may hold a
 * comma, so they go in as JSON. The sponsor role only counts with a sponsor, so it adds no entries
 * for a list that has none.
 */
export function listCacheKey(f: BillFilters, after: string | null): (string | null)[] | null {
  if (f.q) return null;
  return [
    // Versioned for K-967's added marks and order, so a pre-deploy entry is never read.
    "bills-v2",
    f.sort,
    keyPart(f.abbrs),
    f.session,
    f.chamber,
    keyPart(f.billTypes),
    keyPart(f.stages),
    keyPart(f.topics),
    f.subjects.length ? JSON.stringify(f.subjects) : null,
    keyPart(f.sponsors),
    f.sponsors.length ? f.sponsorRole : null,
    f.from,
    f.to,
    // Only when set, so every other list keeps the key it had before the filter (decision 0407).
    ...(f.bipartisan ? ["bipartisan"] : []),
    after,
  ];
}

/** The shared-cache key of a list's total: the list's filters without its order or page, so
 * paging and reordering reuse one count. Null for a search, which carries no total. */
export function totalCacheKey(f: BillFilters): (string | null)[] | null {
  const key = listCacheKey({ ...f, sort: "latest" }, null);
  return key ? ["bills-total", ...key.slice(2, -1)] : null;
}

const STAGE_PHRASES: Record<PipStage, string> = {
  introduced: "just introduced",
  in_committee: "in committee",
  passed_committee: "that passed committee",
  passed_origin: "that passed their first chamber",
  in_second_chamber: "in the second chamber",
  passed_both: "that passed both chambers",
  to_executive: "sent to the governor",
  enacted: "enacted into law",
};

const SORT_PHRASES: Record<BillListSort, string> = {
  latest: "latest action first",
  best: "best match first",
  earliest: "earliest last action first",
  introduced: "newest introduced first",
  oldest: "oldest introduced first",
  number: "in bill number order",
  title: "by title from A to Z",
  "title-desc": "by title from Z to A",
};

/** Two values by name ("A or B"), more as a count ("3 stages"), so the sentence stays short. */
function fewOrCount(items: readonly string[], noun: string, word = "or"): string {
  return items.length <= 2 ? items.join(` ${word} `) : `${items.length} ${noun}`;
}

/**
 * One plain sentence for the list: "Washington bills in committee, latest action first. 312
 * bills." or "Bills in Washington and Oregon about housing, latest action first." `names` gives the
 * words for values the sentence shows by name: `legislatures` in the order of `f.abbrs`, and
 * `sponsors` in the order of `f.sponsors`.
 */
export function filterSentence(
  f: BillFilters,
  names: {
    legislatures?: readonly string[];
    session?: string | null;
    chamber?: string | null;
    sponsors?: readonly (string | null)[];
    /** The one chamber's name when the one legislature chosen has one ("Legislature"). */
    sole?: string | null;
  },
  total: number | null,
): string {
  const sole = f.abbrs.length === 1 ? (names.sole ?? null) : null;
  const legislatures = names.legislatures ?? [];
  const single = f.abbrs.length === 1 ? (legislatures[0] ?? null) : null;
  const chamber = f.chamber ? (names.chamber ?? (f.chamber === "lower" ? "House" : "Senate")) : null;
  const plurals = f.billTypes.map((t) => BILL_TYPES.find((x) => x.value === t)?.plural ?? t);
  const noun = plurals.length === 0 ? "bills" : plurals.length <= 2 ? plurals.join(" and ") : `bills of ${plurals.length} types`;
  const who = [single, chamber].filter(Boolean).join(" ");
  let s = who ? `${who} ${noun}` : noun.charAt(0).toUpperCase() + noun.slice(1);
  if (f.abbrs.length > 1) {
    s += ` in ${f.abbrs.length === 2 && legislatures.length === 2 ? andList(legislatures) : `${f.abbrs.length} legislatures`}`;
  }
  if (f.session) s += ` of the ${names.session ?? f.session}`;
  if (f.stages.length) {
    // Congress and D.C. send bills to the President and the Mayor; in a one-chamber legislature
    // passage there is final (decision 0406), so the stage names its one chamber.
    const phrases = f.stages.map((st) =>
      st === "to_executive" && oneAbbr(f) === "us"
        ? "sent to the President"
        : st === "to_executive" && oneAbbr(f) === "dc"
          ? "sent to the Mayor"
          : st === "passed_both" && sole
            ? `that passed the ${sole}`
            : STAGE_PHRASES[st],
    );
    s += f.stages.length <= 2 ? ` ${phrases.join(" or ")}` : ` at ${f.stages.length} stages`;
  }
  const topics = f.topics.map((t) => BILL_TOPICS.find((x) => x.value === t)!.label.toLowerCase());
  if (topics.length) s += ` about ${fewOrCount(topics, "topics")}`;
  if (f.subjects.length) {
    const subjects = f.subjects.length <= 2 ? f.subjects.join(" or ") : `any of ${f.subjects.length} subjects`;
    s += `${topics.length ? " and" : " about"} ${subjects}`;
  }
  const parts: string[] = [];
  if (f.sponsors.length) {
    const verb =
      f.sponsorRole === "any" ? "sponsored or cosponsored by" : f.sponsorRole === "cosponsor" ? "cosponsored by" : "sponsored by";
    const who =
      f.sponsors.length <= 2
        ? f.sponsors.map((_, i) => names.sponsors?.[i] ?? "a legislator Kestrel does not know").join(" or ")
        : `any of ${f.sponsors.length} legislators`;
    parts.push(`${verb} ${who}`);
  }
  if (f.bipartisan) parts.push("with Democratic and Republican sponsors");
  if (f.from && f.to) parts.push(`with a last action from ${formatDate(f.from)} to ${formatDate(f.to)}`);
  else if (f.from) parts.push(`with a last action on or after ${formatDate(f.from)}`);
  else if (f.to) parts.push(`with a last action on or before ${formatDate(f.to)}`);
  if (f.q) parts.push(`matching "${f.q}"`);
  parts.push(SORT_PHRASES[f.sort]);
  s += `, ${parts.join(", ")}.`;
  if (total != null) {
    // Without a chosen session the list holds every stored session's bills (K-344).
    const scope = f.session ? "" : " across all stored sessions";
    s += total === 0 ? " No bills." : ` ${formatCount(total)} ${total === 1 ? "bill" : "bills"}${scope}.`;
  }
  return s;
}

/** The stage menu's items: the eight stages of the stage bar in order. The menu adds "Any stage". */
export function stageOptions(abbr: string | null): { value: string; label: string }[] {
  return PIP_STAGES.map((s) => ({
    value: s,
    label: stageLabel(s as Stage, abbr ?? undefined),
  }));
}

/** The bill type menu's items: the types that have bills, in the order of BILL_TYPES. */
export function billTypeOptions(present: readonly string[]): { value: string; label: string }[] {
  return BILL_TYPES.filter((t) => present.includes(t.value)).map((t) => ({
    value: billTypeSlug(t.value),
    label: t.label,
  }));
}
