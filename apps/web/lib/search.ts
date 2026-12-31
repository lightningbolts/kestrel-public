// Global search (design spec section 4, Search; K-34, decision 0041). Pure helpers shared by the
// search route and the search dialog: query normalization, bill-number keys, the prefix text
// query, and match highlighting. Nothing here touches the database.
import { STATE_NAMES } from "@/lib/fips";
import type {
  OpenCoreFollowPlace as FollowPlace,
  OpenCoreFollowRef as FollowRef,
  OpenCoreTrackTarget as TrackWorkspace,
} from "@/lib/workspace-slots/server";
import { BILL_PREFIXES, parseIdentifier } from "@/lib/identifiers";

/** The longest query the route reads. Anything past it is dropped. */
export const MAX_QUERY = 100;
/** The shortest query that searches. One letter would match half the database. */
export const MIN_QUERY = 2;
/** At most this many words reach the text query. */
const MAX_WORDS = 8;

/** One line of search text: full-width forms folded, control and invisible characters dropped,
 * runs of space collapsed, and the length capped. */
export function normalizeQuery(raw: string | null | undefined): string {
  return String(raw ?? "")
    .slice(0, MAX_QUERY * 4)
    .normalize("NFKC")
    .replace(/\s+/g, " ")
    .replace(/[\p{Cc}\p{Cf}]/gu, "")
    .trim()
    .slice(0, MAX_QUERY)
    .trim();
}

/**
 * A bill key a query could name. `wa: true` is Washington's rule (version labels such as E, S,
 * and 2S dropped, AGENTS.md rule 6), `wa: false` is the plain type and number for every other
 * legislature, and `wa: null` with no type is a bare number, which matches any bill with it.
 */
export type BillKey = { abbr?: string; wa: boolean | null; billType: string | null; baseNumber: number };

// A bill number is one short word (letters, digits for a "2S" label, dots for "H.B.") and the
// number, so a phrase that ends in a year is not read as one.
const NUMBER_SHAPE = /^[A-Za-z0-9.]{1,8}[\s-]?\d{1,5}$/;

const qualifiedPrefixes = new Set([...BILL_PREFIXES, "H", "A", "LD"]);
const jurisdictions = new Map<string, string>();
for (const [abbr, name] of Object.entries({ ...STATE_NAMES, us: "Congress" })) {
  jurisdictions.set(abbr, abbr);
  jurisdictions.set(name.toLowerCase(), abbr);
}

export function billKeys(q: string): BillKey[] {
  const text = q.trim().replace(/\s+/g, " ");
  for (const split of text.matchAll(/ /g)) {
    const left = text.slice(0, split.index);
    const right = text.slice(split.index + 1);
    const prefix = jurisdictions.get(left.toLowerCase());
    const abbr = prefix ?? jurisdictions.get(right.toLowerCase());
    if (abbr) {
      const number = (prefix ? right : left)
        .replace(/^assembly bill\s*/i, "AB")
        .replace(/^senate bill\s*/i, "SB");
      return numberKeys(number)
        .filter(k => abbr === "wa" ? k.wa : k.wa === false && qualifiedPrefixes.has(k.billType!))
        .map(k => ({ ...k, abbr }));
    }
  }
  return numberKeys(text);
}

function numberKeys(text: string): BillKey[] {
  if (/^\d{1,5}$/.test(text)) {
    const n = Number(text);
    return n > 0 ? [{ wa: null, billType: null, baseNumber: n }] : [];
  }
  if (!NUMBER_SHAPE.test(text) || !/[A-Za-z]/.test(text)) return [];
  const compact = text.replace(/-/g, "");
  const keys: BillKey[] = [];
  const wa = parseIdentifier(compact, "wa");
  if (wa) keys.push({ wa: true, billType: wa.billType, baseNumber: wa.baseNumber });
  // Long ordinary words followed by a year are prose. Keep versioned Washington forms.
  const other = wa || !/^[a-z]{7,} (?:19|20)\d{2}$/i.test(text) ? parseIdentifier(compact, "us") : null;
  if (other) keys.push({ wa: false, billType: other.billType, baseNumber: other.baseNumber });
  return keys;
}

function words(q: string): string[] {
  return q
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
}

/** "affordable hous" to "affordable:* & hous:*" for to_tsquery, so results come as you type.
 * Only letters and digits reach the query, so no input can change its syntax. */
export function prefixTsQuery(q: string): string | null {
  const w = words(q).slice(0, MAX_WORDS);
  return w.length ? w.map((x) => `${x}:*`).join(" & ") : null;
}

/**
 * prefixTsQuery for a large index (K-1026 review): a word of one or two letters is a whole word,
 * never a prefix, so "wa" cannot expand to every word that starts with it ("wa & wage:*").
 */
export function searchTsQuery(q: string): string | null {
  const w = words(q).slice(0, MAX_WORDS);
  return w.length ? w.map((x) => (x.length <= 2 ? x : `${x}:*`)).join(" & ") : null;
}

/** "%text%" for ILIKE, with the LIKE wildcards in the text escaped. */
export function likePattern(q: string): string {
  return `%${q.replace(/[\\%_]/g, "\\$&")}%`;
}

export type Segment = { text: string; match: boolean };

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Split `text` into the parts that match a query word and the parts that do not, for bold
 * matches in the results (never yellow: design spec section 1). A word matches at the start of a
 * word in the text. "hb1427" also matches "HB 1427".
 */
export function highlight(text: string, q: string): Segment[] {
  const terms = [...new Set(words(q))].sort((a, b) => b.length - a.length);
  if (!terms.length || !text) return [{ text, match: false }];
  const parts = terms.map((t) => {
    const m = /^(\p{L}+)(\p{N}+)$/u.exec(t);
    return m ? `${escapeRe(m[1]!)}[\\s.]*${escapeRe(m[2]!)}` : escapeRe(t);
  });
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(?:${parts.join("|")})`, "giu");
  const out: Segment[] = [];
  const push = (s: string, match: boolean) => {
    if (!s) return;
    const last = out[out.length - 1];
    if (last && last.match === match) last.text += s;
    else out.push({ text: s, match });
  };
  let at = 0;
  for (const m of text.matchAll(re)) {
    if (!m[0]) continue;
    push(text.slice(at, m.index), false);
    push(m[0], true);
    at = m.index! + m[0].length;
  }
  push(text.slice(at), false);
  return out.length ? out : [{ text, match: false }];
}

export type SearchKind = "bills" | "votes" | "legislators" | "committees" | "hearings" | "orders" | "statutes" | "rules" | "agencies" | "dashboards" | "lobbying" | "pages" | "workspace" | "chats";

export const GROUP_LABELS: Record<SearchKind, string> = {
  bills: "Bills",
  votes: "Votes",
  legislators: "Legislators",
  committees: "Committees",
  hearings: "Hearings",
  orders: "Executive orders",
  statutes: "Statutes & Codes",
  rules: "Rules",
  agencies: "Agencies",
  dashboards: "Dashboards",
  lobbying: "Lobbying",
  pages: "Pages",
  workspace: "Workspace",
  chats: "Your chats",
};

export type SearchItem = {
  kind: SearchKind;
  id: string;
  /** The public page. The workspace dialog swaps in its own bill and vote pages. */
  href: string;
  /** The bill number, in mono: the bill's own for a bill, the voted bill's for a vote. */
  number?: string | null;
  title: string;
  /** A legislator's party suffix, such as D-15. */
  suffix?: string;
  party?: "dem" | "rep" | "ind";
  /** The muted second line: state, session, stage, date. */
  context: string;
  /** True when a bill number in the query names this bill exactly. */
  exact?: boolean;
  /** What a Follow button on this row follows (K-1225); a bill has Track instead. */
  follow?: FollowRef;
  /** For a signed-in reader: where they track or follow it, with no workspace or list name. */
  tracks?: TrackWorkspace[];
  places?: FollowPlace[];
  /** A page's own version inside a workspace, after /w/<slug> (K-1026). */
  workspacePath?: string;
};

export type SearchGroup = {
  kind: SearchKind;
  label: string;
  items: SearchItem[];
  /** The full list that shows these matches again, when one can (K-1026 review): the rules list in
   * the first filing's jurisdiction, or the lobbying list in a matching place and period. */
  more?: string;
};

export type SearchResponse = { q: string; groups: SearchGroup[] };

/** The address of a result inside a workspace: its bill and vote pages, the shared pages else. */
export function resultHref(item: Pick<SearchItem, "kind" | "id" | "href" | "workspacePath">, workspace: string | null): string {
  if (!workspace) return item.href;
  if (item.kind === "bills") return `${workspace}/bills/${item.id}`;
  if (item.kind === "votes") return `${workspace}/votes/${item.id}`;
  if (item.kind === "pages" && item.workspacePath) return `${workspace}${item.workspacePath}`;
  return item.href;
}

/**
 * Kestrel's own pages, matched in code with no query (K-1026, decision 0897): the page's name or a
 * few plain words for it, where the typed text starts a word. `workspacePath` is the workspace's own
 * version of the page, where one exists.
 */
export const SITE_PAGES: readonly { id: string; title: string; href: string; context: string; words: readonly string[]; workspacePath?: string }[] = [
  { id: "connections", title: "Connections", href: "/connections", context: "Who is connected to a bill, legislator or organization", words: ["network", "relationships"] },
  { id: "lobbying", title: "Lobbying", href: "/lobbying", context: "Lobbying spending, organizations and issues", words: ["lobbyists", "lobby reports"] },
  { id: "rules", title: "Agency rules", href: "/rules", context: "Rulemaking, comment periods and administrative codes", words: ["rules", "regulations", "rulemaking"] },
  { id: "law", title: "Statutes and codes", href: "/statutes", context: "State codes and the U.S. Code", words: ["statutes", "codes", "laws"] },
  { id: "topics", title: "Topic comparison", href: "/dashboards/topics", workspacePath: "/insights/topics", context: "Compare a topic across Congress and the states", words: ["topics", "compare topics"] },
  { id: "hearings", title: "Hearings", href: "/hearings", context: "Committee hearings and agendas", words: ["committee hearings", "agendas"] },
  { id: "orders", title: "Executive orders", href: "/executive-orders", context: "Orders from governors and the President", words: ["orders", "governor orders"] },
  { id: "dashboards", title: "Dashboards", href: "/dashboards", context: "Each legislature at a glance", words: ["state dashboards"] },
  { id: "compare", title: "Compare", href: "/compare", context: "Compare bills side by side", words: ["compare bills", "side by side"] },
];

/** The pages a query names, the one it names exactly first; `exact` says whether one did. */
export function pageItems(q: string, limit = 3): { items: SearchItem[]; exact: boolean } {
  const key = q.trim().toLowerCase().replace(/\s+/g, " ");
  if (key.length < 3) return { items: [], exact: false };
  const atWordStart = (text: string) => ` ${text.toLowerCase()}`.includes(` ${key}`);
  const hits = SITE_PAGES.filter((p) => atWordStart(p.title) || p.words.some(atWordStart));
  const exact = hits.some((p) => p.title.toLowerCase() === key);
  hits.sort((a, b) => Number(b.title.toLowerCase() === key) - Number(a.title.toLowerCase() === key));
  return {
    exact,
    items: hits.slice(0, limit).map((p) => ({
      kind: "pages",
      id: p.id,
      href: p.href,
      title: p.title,
      context: p.context,
      ...(p.workspacePath ? { workspacePath: p.workspacePath } : {}),
    })),
  };
}
