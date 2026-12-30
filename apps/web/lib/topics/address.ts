// The topic comparison page's address (K-951). Pure: no database, no React. Every value in the
// query string is read here, an unknown value falls back to its default, defaults stay out of the
// links this module builds, and a filter change drops the page.
import type { Group, StateSort } from "@/lib/data/topicCompare";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { policyTopic } from "@/lib/topics/policies";
import { interpretTopic, type Topic, type TopicPart } from "@/lib/topics/interpret";

export const TOPIC_PATH = "/dashboards/topics";

export type TopicChamber = "lower" | "upper";
export type TopicStatus = Group;
export type TopicSort = StateSort;
export type TopicShow = "bills" | "sections";

export const TOPIC_CHAMBERS: readonly TopicChamber[] = ["lower", "upper"];
export const TOPIC_STATUSES: readonly TopicStatus[] = ["enacted", "open", "ended"];
export const TOPIC_SORTS: readonly TopicSort[] = ["enacted", "open", "recent", "total", "name"];
export const TOPIC_SHOWS: readonly TopicShow[] = ["bills", "sections"];
export const DEFAULT_SORT: TopicSort = "total";
export const DEFAULT_SHOW: TopicShow = "bills";

type SP = Record<string, string | string[] | null | undefined>;
type Raw = string | string[] | undefined | null;

const first = (v: Raw): string => {
  const s = Array.isArray(v) ? v[0] : (v ?? "");
  return typeof s === "string" ? s : "";
};

export type TopicFilters = {
  window?: string;
  chamber?: TopicChamber;
  status?: TopicStatus;
};

export type TopicAddress = {
  /** The path this address builds links on: the public page or a workspace page. */
  base: string;
  /** The cleaned topic sentence, at most 200 characters. */
  q: string;
  /** Every part read from q. */
  topic: Topic;
  /** The topic whose parts are counted. */
  active: Topic;
  years: string | null;
  chamber: TopicChamber | null;
  status: TopicStatus | null;
  /** The count whose panel is open: filters the panel's bills, not the page. */
  group: TopicStatus | null;
  sort: TopicSort;
  /** A state named in the address, or null. */
  stateParam: string | null;
  /** `state=all` was written: show every legislature and no panel, even when q names places. */
  allStates: boolean;
  /** The state panel open: the address's state, or the one place q names. */
  state: string | null;
  /** True when the state panel opened from a place q names, not from the address. */
  stateAuto: boolean;
  /** When q names several places and the address names no state, the table lists only these. */
  limitedPlaces: string[];
  /** Two to four legislatures chosen for the side-by-side comparison. */
  states: string[];
  /** The policy whose answers are compared, by key, or null for the topic's first (K-1070). */
  policy: string | null;
  show: TopicShow;
  page: number;
};

/** The legislatures named in `states`, valid and unique, two to four. */
export function parseStates(raw: Raw): string[] {
  const text = first(raw).trim().toLowerCase();
  if (!text) return [];
  const out: string[] = [];
  for (const part of text.split(",")) {
    const abbr = part.trim();
    if (!abbr || !Object.hasOwn(TOPIC_PLACES, abbr) || out.includes(abbr)) continue;
    out.push(abbr);
    if (out.length === 4) break;
  }
  return out.length >= 2 ? out : [];
}

export function parseTopicAddress(sp: SP = {}, base: string = TOPIC_PATH): TopicAddress {
  const topic = interpretTopic(first(sp.q));
  const q = topic.raw;

  const active = topic;

  const yearsRaw = first(sp.years).trim();
  const years = /^\d{4}-\d{4}$/.test(yearsRaw) ? yearsRaw : null;

  const chamberRaw = first(sp.chamber).trim().toLowerCase();
  const chamber = (TOPIC_CHAMBERS as readonly string[]).includes(chamberRaw) ? (chamberRaw as TopicChamber) : null;

  const statusRaw = first(sp.status).trim().toLowerCase();
  const status = (TOPIC_STATUSES as readonly string[]).includes(statusRaw) ? (statusRaw as TopicStatus) : null;

  const groupRaw = first(sp.group).trim().toLowerCase();
  const group = (TOPIC_STATUSES as readonly string[]).includes(groupRaw) ? (groupRaw as TopicStatus) : null;

  const sortRaw = first(sp.sort).trim().toLowerCase();
  const sort = (TOPIC_SORTS as readonly string[]).includes(sortRaw) ? (sortRaw as TopicSort) : DEFAULT_SORT;

  const showRaw = first(sp.show).trim().toLowerCase();
  const show = (TOPIC_SHOWS as readonly string[]).includes(showRaw) ? (showRaw as TopicShow) : DEFAULT_SHOW;

  const stateRaw = first(sp.state).trim().toLowerCase();
  const allStates = stateRaw === "all";
  const stateParam = !allStates && Object.hasOwn(TOPIC_PLACES, stateRaw) ? stateRaw : null;
  const place = topic.abbrs.length === 1 ? topic.abbrs[0]! : null;
  const stateAuto = stateParam === null && !allStates && place !== null;
  const state = stateParam ?? (stateAuto ? place : null);
  const limitedPlaces =
    stateParam === null && !allStates && topic.abbrs.length > 1 ? [...topic.abbrs] : [];
  const states = parseStates(sp.states);

  const policyRaw = first(sp.policy).trim().toLowerCase();
  const policies = policyTopic(topic.parts)?.policies;
  // A topic a reader's model compared (K-1082) names its own policies, which only the stored law knows:
  // the page shows its first when it holds no such key.
  const policy = policies
    ? (policies.slice(1).find((p) => p.key === policyRaw)?.key ?? null)
    : /^[a-z0-9][a-z0-9-]{0,39}$/.test(policyRaw) && policyRaw !== "overall" ? policyRaw : null;

  const pageRaw = first(sp.page).trim();
  const n = /^\d{1,6}$/.test(pageRaw) ? Number(pageRaw) : 1;
  const page = n >= 1 ? n : 1;

  return {
    base,
    q,
    topic,
    active,
    years,
    chamber,
    status,
    group,
    sort,
    stateParam,
    allStates,
    state,
    stateAuto,
    limitedPlaces,
    states,
    policy,
    show,
    page,
  };
}

/** The filters an address puts on the counts and lists. */
export function filtersOf(addr: TopicAddress): TopicFilters {
  return {
    ...(addr.years ? { window: addr.years } : {}),
    ...(addr.chamber ? { chamber: addr.chamber } : {}),
    ...(addr.status ? { status: addr.status } : {}),
  };
}

export type TopicChanges = {
  q?: string | null;
  years?: string | null;
  chamber?: TopicChamber | null;
  status?: TopicStatus | null;
  group?: TopicStatus | null;
  sort?: TopicSort | null;
  /** A place abbreviation, "all" for every legislature and no panel, or null to omit. */
  state?: string | "all" | null;
  /** Two to four place abbreviations for the side-by-side comparison. */
  states?: readonly string[] | null;
  policy?: string | null;
  show?: TopicShow | null;
  page?: number | null;
};

const FILTER_KEYS = ["q", "years", "chamber", "status", "group", "sort", "state", "states", "show"] as const;

/** One query value for an address field, or null when it is the default (left out of links). */
function queryValue(addr: TopicAddress, changes: TopicChanges): URLSearchParams {
  const p = new URLSearchParams();
  const q = changes.q !== undefined ? (changes.q ?? "") : addr.q;
  if (q) p.set("q", q);

  const years = changes.years !== undefined ? changes.years : addr.years;
  if (years) p.set("years", years);

  const chamber = changes.chamber !== undefined ? changes.chamber : addr.chamber;
  if (chamber) p.set("chamber", chamber);

  const status = changes.status !== undefined ? changes.status : addr.status;
  if (status) p.set("status", status);

  const group = changes.group !== undefined ? changes.group : addr.group;
  if (group) p.set("group", group);

  const sort = changes.sort !== undefined ? (changes.sort ?? DEFAULT_SORT) : addr.sort;
  if (sort && sort !== DEFAULT_SORT) p.set("sort", sort);

  let state: string | null;
  if (changes.state !== undefined) {
    if (changes.state === "all") state = "all";
    else state = changes.state;
  } else {
    state = addr.allStates ? "all" : addr.stateParam;
  }
  if (state) p.set("state", state);

  const chosen =
    changes.states !== undefined
      ? parseStates((changes.states ?? []).join(","))
      : addr.states;
  if (chosen.length >= 2) p.set("states", chosen.join(","));

  const policy = changes.policy !== undefined ? changes.policy : addr.policy;
  if (policy) p.set("policy", policy);

  const show = changes.show !== undefined ? (changes.show ?? DEFAULT_SHOW) : addr.show;
  if (show && show !== DEFAULT_SHOW) p.set("show", show);

  const page = changes.page !== undefined ? changes.page : addr.page;
  if (page && page > 1) p.set("page", String(page));

  return p;
}

/** The query string of an address, for saved views and exports. */
export function topicQuery(addr: TopicAddress): URLSearchParams {
  return queryValue(addr, {});
}

/**
 * The address for `addr` with `changes` applied. Defaults are left out, and a change to any filter
 * or the search drops the page unless the change names one itself.
 */
export function topicHref(
  addr: TopicAddress,
  changes: TopicChanges = {},
  opts: { hash?: string } = {},
): string {
  const dropsPage = FILTER_KEYS.some((k) => changes[k] !== undefined) && changes.page === undefined;
  const effective: TopicChanges = dropsPage ? { ...changes, page: 1 } : changes;
  const p = queryValue(addr, effective);
  const s = p.toString();
  const hash = opts.hash ? (opts.hash.startsWith("#") ? opts.hash : `#${opts.hash}`) : "";
  return `${addr.base}${s ? `?${s}` : ""}${hash}`;
}

/** The address of a state panel opened from a tile or a count, with the state's filters. */
export function statePanelHref(
  addr: TopicAddress,
  abbr: string,
  changes: TopicChanges = {},
): string {
  // A tile or a legislature's name opens the whole panel; only a count names its group.
  return topicHref(addr, { group: null, ...changes, state: abbr, page: 1 }, { hash: "#state" });
}

/** The address that closes the state panel. With places named in q, `state=all` keeps it closed. */
export function closeStateHref(addr: TopicAddress): string {
  return topicHref(addr, {
    group: null,
    state: addr.topic.abbrs.length > 0 ? "all" : null,
    page: 1,
  });
}

/** The terms of one part, quoted, joined by "or"; parts joined with ", and ". */
export function termsInWords(parts: readonly TopicPart[]): string {
  const several = parts.length > 1;
  return parts
    .map((p) =>
      (several ? (p.combined ?? p.terms) : p.terms).map((t) => `"${t}"`).join(" or "),
    )
    .join(", and ");
}

/** The address of the bill list for the same query. */
export function billsListHref(q: string, base: string = "/bills"): string {
  const p = new URLSearchParams();
  if (q) p.set("q", q);
  const s = p.toString();
  return `${base}${s ? `?${s}` : ""}`;
}
