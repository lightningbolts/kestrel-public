// A workspace folder's views and menus (design spec section 7): the view switch (Activity, Table,
// Board, Timeline) and the chamber and sort menus under the toolbar. Every folder (all tracked
// bills, a list, a client) reads the same query values, so a link keeps them across views.
import type { BillFilter, BillRow } from "@/lib/data/bills";
import { pipsFilled } from "@/lib/stages";
import type { MenuOption } from "@/components/MenuSelect";

export const FOLDER_VIEWS = ["activity", "table", "board", "timeline"] as const;
export type FolderView = (typeof FOLDER_VIEWS)[number];
export const VIEW_LABELS: Record<FolderView, string> = {
  activity: "Activity",
  table: "Table",
  board: "Board",
  timeline: "Timeline",
};

export const SORTS = ["latest", "number", "stage"] as const;
export type FolderSort = (typeof SORTS)[number];
// Copy from Gemini Neon (K-87).
export const SORT_OPTIONS: MenuOption[] = [
  { value: "latest", label: "Latest action" },
  { value: "number", label: "Bill number" },
  { value: "stage", label: "Furthest stage" },
];
export const ALL_CHAMBERS = "All chambers";
export const NO_BILLS_IN_CHAMBER = "No bills in this chamber. Choose All chambers to see all bills.";

/** How tight the board's cards and the Gantt's rows sit (K-98, decision 0142). */
export const DENSITIES = ["comfortable", "compact"] as const;
export type FolderDensity = (typeof DENSITIES)[number];
export const DENSITY_LABELS: Record<FolderDensity, string> = { comfortable: "Comfortable", compact: "Compact" };
/** With no density chosen, a folder of this many bills or more starts compact. */
export const COMPACT_FROM = 30;

export type FolderQuery = {
  view: FolderView;
  chamber: string | null;
  sort: FolderSort;
  /** Unset until the reader picks one; see `densityOf`. The Gantt's zoom is not in the address:
   * the chart keeps it per list for the session (K-467, decision 0520). */
  density?: FolderDensity;
} & FolderFilters;

/**
 * The folder filters (K-916, decision 0817): words or a bill number, a position group, an owner,
 * positions due for review, and a client. Each lives in the address, so a link, a reload, the view
 * switch, a pager link, and an action's return keep them; the SQL applies them before paging.
 */
export type FolderFilters = {
  q?: string;
  pos?: PositionFilter;
  /** "me", "unassigned", or a member's user id. */
  assignee?: string;
  review?: "due";
  client?: string;
};

/** The Position filter's groups; lib/data/bills.ts holds the SQL for each. */
export const POSITION_FILTERS = ["support", "oppose", "conditional", "neutral", "unset"] as const;
export type PositionFilter = (typeof POSITION_FILTERS)[number];

export const FILTER_KEYS = ["q", "pos", "assignee", "review", "client"] as const;
/** The longest search the filter takes; longer text is cut, as the public bill search does. */
export const MAX_FOLDER_SEARCH = 100;

export const POSITION_FILTER_OPTIONS: MenuOption[] = [
  { value: "", label: "Any position" },
  { value: "support", label: "Support" },
  { value: "oppose", label: "Oppose" },
  { value: "conditional", label: "Conditional" },
  { value: "neutral", label: "Neutral, concerns, monitor" },
  { value: "unset", label: "No position set" },
];
export const REVIEW_FILTER_OPTIONS: MenuOption[] = [
  { value: "", label: "Any" },
  { value: "due", label: "Review due" },
];
export const NO_BILLS_MATCH = "No bills match these filters.";
export const NO_ACTIVITY_MATCH = "No activity on bills that match these filters.";

const FILTER_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The filters from untrusted fields (a query string or a form): anything malformed is dropped. */
export function parseFilters(fields: Record<string, string | string[] | null | undefined>): FolderFilters {
  const out: FolderFilters = {};
  const get = (k: string) => {
    const v = fields[k];
    return (Array.isArray(v) ? v[0] : v) ?? undefined;
  };
  const q = get("q")?.replace(/\s+/g, " ").trim().slice(0, MAX_FOLDER_SEARCH);
  if (q) out.q = q;
  const pos = get("pos");
  if (pos && (POSITION_FILTERS as readonly string[]).includes(pos)) out.pos = pos as PositionFilter;
  const assignee = get("assignee");
  if (assignee === "me" || assignee === "unassigned") out.assignee = assignee;
  else if (assignee && FILTER_UUID.test(assignee)) out.assignee = assignee.toLowerCase();
  if (get("review") === "due") out.review = "due";
  const client = get("client");
  if (client && FILTER_UUID.test(client)) out.client = client.toLowerCase();
  return out;
}

/** The filters as query values, for links, hidden fields, and an action's return address. */
export function filterParams(q: FolderFilters): Record<string, string> {
  const out: Record<string, string> = {};
  for (const k of FILTER_KEYS) {
    const v = q[k];
    if (v) out[k] = v;
  }
  return out;
}

/** True when any filter is set. */
export function isFiltered(q: FolderFilters): boolean {
  return FILTER_KEYS.some((k) => Boolean(q[k]));
}

/** What the SQL applies (lib/data/bills.ts): the filters and the chamber menu. */
export function billFilter(q: FolderQuery): BillFilter {
  return { chamber: q.chamber, ...filterParams(q) } as BillFilter;
}

/** The Owner menu: anyone, my bills, unassigned, then each member who can own a bill. */
export function ownerOptions(people: { userId: string; name: string | null; email: string }[]): MenuOption[] {
  return [
    { value: "", label: "Anyone" },
    { value: "me", label: "My bills" },
    { value: "unassigned", label: "Unassigned" },
    ...people.map((p) => ({ value: p.userId, label: p.name?.trim() || p.email })),
  ];
}

/** The density in force: the reader's choice, else compact for a long folder. */
export function densityOf(q: FolderQuery, count: number): FolderDensity {
  return q.density ?? (count >= COMPACT_FROM ? "compact" : "comfortable");
}

function first(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

/** The folder's view and menus from the query string; anything unknown falls back to the default. */
export function folderQuery(query: Record<string, string | string[] | undefined>, defaultView: FolderView): FolderQuery {
  const view = first(query.view);
  const sort = first(query.sort);
  const chamber = first(query.chamber);
  const density = first(query.density);
  const q: FolderQuery = {
    view: (FOLDER_VIEWS as readonly string[]).includes(view ?? "") ? (view as FolderView) : defaultView,
    sort: (SORTS as readonly string[]).includes(sort ?? "") ? (sort as FolderSort) : "latest",
    chamber: chamber && /^[a-z]{1,20}$/.test(chamber) ? chamber : null,
  };
  if ((DENSITIES as readonly string[]).includes(density ?? "")) q.density = density as FolderDensity;
  return { ...q, ...parseFilters(query) };
}

/** The query values that differ from the defaults, for links and hidden form fields. */
export function folderParams(q: FolderQuery, defaultView: FolderView): Record<string, string | undefined> {
  return {
    view: q.view === defaultView ? undefined : q.view,
    chamber: q.chamber ?? undefined,
    sort: q.sort === "latest" ? undefined : q.sort,
    density: q.density,
    ...filterParams(q),
  };
}

/** A session cutoff as the Timeline view sees it: whose legislature it belongs to (W4). */
export type CutoffLike = { legislature: string; legislatureName?: string | null };

/** The cutoffs that belong to one legislature, so a cutoff never draws on another's rows (W4). */
export function cutoffsForLegislature<C extends CutoffLike>(cutoffs: readonly C[], legislature: string): C[] {
  return cutoffs.filter((c) => c.legislature === legislature);
}

/** The cutoffs grouped under each legislature's own name, in a stable order (W4). */
export function groupCutoffs<C extends CutoffLike>(
  cutoffs: readonly C[],
): { legislature: string; name: string; cutoffs: C[] }[] {
  const groups = new Map<string, { legislature: string; name: string; cutoffs: C[] }>();
  for (const c of cutoffs) {
    let g = groups.get(c.legislature);
    if (!g) {
      g = { legislature: c.legislature, name: c.legislatureName || c.legislature.toUpperCase(), cutoffs: [] };
      groups.set(c.legislature, g);
    }
    g.cutoffs.push(c);
  }
  return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name));
}

// ---- The Gantt axis (W11) ----

export type AxisTick = { day: number; label: string; year?: string };

const TICK_CHAR_PX = 7.4;
const TICK_PAD_PX = 8;
const TICK_GAP_PX = 6;

function tickWidth(t: AxisTick): number {
  return Math.max(t.label.length, t.year?.length ?? 0) * TICK_CHAR_PX + TICK_PAD_PX;
}

/**
 * Drop any tick whose label would touch the tick before it at this zoom (W11). The width is
 * measured from the printed characters, the year line included, and the chart's own pixels per
 * day. Ticks arrive in day order.
 */
export function pickTicks<T extends AxisTick>(ticks: readonly T[], ppd: number): T[] {
  const out: T[] = [];
  let last: T | null = null;
  for (const tick of ticks) {
    if (last && (tick.day - last.day) * ppd < Math.max(tickWidth(last), tickWidth(tick)) + TICK_GAP_PX) continue;
    out.push(tick);
    last = tick;
  }
  return out;
}

/** One menu entry per chamber kind among the rows, named by the chambers' own names. */
export function chamberOptions(rows: readonly { chamberKind: string | null; chamberName: string | null }[]): MenuOption[] {
  const names = new Map<string, Set<string>>();
  for (const r of rows) {
    if (!r.chamberKind || !r.chamberName) continue;
    names.set(r.chamberKind, (names.get(r.chamberKind) ?? new Set()).add(r.chamberName));
  }
  const order = ["lower", "upper", "unicameral", "joint"];
  return [
    { value: "", label: ALL_CHAMBERS },
    ...[...names]
      .sort(([a], [b]) => order.indexOf(a) - order.indexOf(b))
      .map(([kind, set]) => ({ value: kind, label: [...set].sort().join(" / ") })),
  ];
}

// A vetoed bill ranks at the executive and a dead one at the stage it died in, as on the stage bar.
const stageRank = (r: BillRow) => pipsFilled(r.stage, r.lastLive);

/** The rows in the chosen chamber, in the chosen order. */
export function shapeRows(rows: BillRow[], q: FolderQuery): BillRow[] {
  const kept = q.chamber ? rows.filter((r) => r.chamberKind === q.chamber) : rows;
  if (q.sort === "latest") return kept;
  const byNumber = (a: BillRow, b: BillRow) =>
    a.abbr.localeCompare(b.abbr) || a.identifier.localeCompare(b.identifier, "en", { numeric: true });
  const sorted = [...kept];
  if (q.sort === "number") sorted.sort(byNumber);
  else sorted.sort((a, b) => stageRank(b) - stageRank(a) || byNumber(a, b));
  return sorted;
}
