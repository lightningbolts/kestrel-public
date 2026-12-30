// The law explorer's views (K-562): addresses, the squarified tree map, the icicle's x ranges,
// the shaded legend's bins, and the web view's node limit. Everything here is pure, so the server
// draws the map and the icicle and a test can check them without a browser.
import { statutePath, type ChildNode, type Level, type SubTreeNode } from "@/lib/data/statutes";
import { ruleLevelWord, rulePath } from "@/lib/data/rulesKinds";
import { formatCount, plural } from "@/lib/format";

/**
 * What the views draw: a code of statutes, counted by the bills that change it this session, or a
 * code of rules, counted by the register filings on file that change it (K-1233, decision 1001). A
 * node's `bills` holds the count of whichever it is.
 */
export type LawSubject = "statutes" | "rules";

/** What the outline says beside a rule the source repealed. Statutes carry none, so their kept entries hold no such field. */
export type PartNote = { note?: string };

/** The page of one part, and the list there of what changes it. */
export function partPath(subject: LawSubject, abbr: string, cite: string): string {
  return subject === "rules" ? rulePath(abbr, cite) : statutePath(abbr, cite);
}
export function partChangesPath(subject: LawSubject, abbr: string, cite: string): string {
  return `${partPath(subject, abbr, cite)}${subject === "rules" ? "#rule-filings" : "#bills"}`;
}
export function partCount(subject: LawSubject, n: number): string {
  return plural(n, subject === "rules" ? "filing" : "bill");
}

/** A rule part's address in a view; the outline is the view a rule page opens in. */
export function ruleViewHref(abbr: string, cite: string | null, view: StatuteView): string {
  const path = cite ? rulePath(abbr, cite) : `/rules/${abbr}`;
  return view === "outline" ? path : `${path}?view=${view}`;
}

export function partViewHref(
  subject: LawSubject,
  abbr: string,
  cite: string | null,
  view: StatuteView,
  mine = false,
  session: string | null = null,
): string {
  return subject === "rules" ? ruleViewHref(abbr, cite, view) : lawViewHref(abbr, cite, view, mine, session);
}

export const STATUTE_VIEWS = ["treemap", "icicle", "outline", "web"] as const;
export type StatuteView = (typeof STATUTE_VIEWS)[number];

export const VIEW_LABELS: Record<StatuteView, string> = {
  treemap: "Tree map",
  icicle: "Icicle",
  outline: "Outline",
  web: "Web",
};

/** A `?view=` value, or the default tree map for anything else. */
export function parseStatuteView(value: unknown): StatuteView {
  return typeof value === "string" && (STATUTE_VIEWS as readonly string[]).includes(value)
    ? (value as StatuteView)
    : "treemap";
}

/**
 * The address of a node in a view, keeping "My bills" when it is on and the chosen session.
 * The session identifier goes in `?session=`, so a view or overlay switch never changes it.
 */
export function lawViewHref(
  abbr: string,
  cite: string | null,
  view: StatuteView,
  mine = false,
  session: string | null = null,
): string {
  const path = cite ? statutePath(abbr, cite) : `/law/${abbr}`;
  const query = new URLSearchParams({ view });
  if (mine) query.set("mine", "1");
  if (session) query.set("session", session);
  return `${path}?${query.toString()}`;
}

/** The same address with "My bills" flipped, keeping the chosen session. */
export function lawMineHref(
  abbr: string,
  cite: string | null,
  view: StatuteView,
  mine: boolean,
  session: string | null = null,
): string {
  const path = cite ? statutePath(abbr, cite) : `/law/${abbr}`;
  const query = new URLSearchParams({ view });
  if (!mine) query.set("mine", "1");
  if (session) query.set("session", session);
  return `${path}?${query.toString()}`;
}

/** The session the code's pages read now, and whether it has activity rows. */
export type StatuteSessionChoice = {
  id: string;
  identifier: string;
  name: string;
  startDate: string | null;
  /** The code has rows in core.statute_activity for this session. */
  activity: boolean;
  /** The jurisdiction's newest session, even when it has no activity yet. */
  newest: boolean;
};

/**
 * The session a page shows: the requested one when the code lists it, else the newest session
 * that has activity, else the jurisdiction's newest session. December's prefiled biennium has no
 * activity yet, so the page keeps showing the last session that does.
 */
export function pickStatuteSession(
  sessions: StatuteSessionChoice[],
  requested: string | null | undefined,
): StatuteSessionChoice | null {
  if (requested) {
    const asked = sessions.find((session) => session.identifier === requested);
    if (asked) return asked;
  }
  return sessions.find((session) => session.activity) ?? sessions.find((session) => session.newest) ?? sessions[0] ?? null;
}

export type SizedItem = { key: string; value: number };
export type TreemapRect = SizedItem & { x: number; y: number; width: number; height: number };

type Placed = { rects: TreemapRect[]; x: number; y: number; width: number; height: number };

function total(items: SizedItem[]): number {
  return items.reduce((sum, item) => sum + item.value, 0);
}

/** The squarify heuristic: the worst aspect ratio a row would have along `side`. */
function worst(row: SizedItem[], side: number): number {
  const sum = total(row);
  const max = Math.max(...row.map((r) => r.value));
  const min = Math.min(...row.map((r) => r.value));
  if (sum <= 0 || min <= 0) return Number.POSITIVE_INFINITY;
  return Math.max((side * side * max) / (sum * sum), (sum * sum) / (side * side * min));
}

/** Lay one row along the shorter side of the free rectangle, leaving the rest for the next rows. */
function placeRow(row: SizedItem[], x: number, y: number, width: number, height: number): Placed {
  const sum = total(row);
  if (sum <= 0 || width <= 0 || height <= 0) return { rects: [], x, y, width, height };
  const alongWidth = width <= height;
  const thickness = alongWidth ? sum / width : sum / height;
  const rects: TreemapRect[] = [];
  let offset = 0;
  for (const item of row) {
    const length = thickness > 0 ? item.value / thickness : 0;
    rects.push(
      alongWidth
        ? { key: item.key, value: item.value, x: x + offset, y, width: length, height: thickness }
        : { key: item.key, value: item.value, x, y: y + offset, width: thickness, height: length },
    );
    offset += length;
  }
  return alongWidth
    ? { rects, x, y: y + thickness, width, height: Math.max(0, height - thickness) }
    : { rects, x: x + thickness, y, width: Math.max(0, width - thickness), height };
}

/**
 * A squarified tree map of positive values, in the order given, filling `width` x `height`.
 * Every rect keeps its input key, and the rects come back in the input's order, so the same tree
 * draws the same way each time. Callers give a zero-area node a value of at least 1.
 */
export function squarify(items: SizedItem[], width: number, height: number): TreemapRect[] {
  const live = [...items.filter((item) => item.value > 0)].sort((a, b) => b.value - a.value);
  if (live.length === 0 || width <= 0 || height <= 0) return [];
  const scale = (width * height) / total(live);
  const scaled = live.map((item) => ({ ...item, value: item.value * scale }));
  const rects: TreemapRect[] = [];
  let x = 0;
  let y = 0;
  let w = width;
  let h = height;
  let row: SizedItem[] = [];
  let rest = scaled;
  while (rest.length > 0) {
    const next = rest[0]!;
    const side = Math.min(w, h);
    if (row.length === 0 || worst(row.concat(next), side) <= worst(row, side)) {
      row.push(next);
      rest = rest.slice(1);
      continue;
    }
    const placed = placeRow(row, x, y, w, h);
    rects.push(...placed.rects);
    ({ x, y, width: w, height: h } = placed);
    row = [];
  }
  if (row.length > 0) rects.push(...placeRow(row, x, y, w, h).rects);
  return rects;
}

/**
 * A block's area: sections under it, and one for a section itself; 1 when a count is missing.
 * While a code's section counts are still 0 everywhere, `byChildren` sizes a structural block by
 * the number of children instead. Nothing is ever 0, so the layout never divides by zero.
 */
export function blockValue(
  node: { level: Level; sectionCount: number; children?: number },
  byChildren = false,
): number {
  if (node.level === "section") return 1;
  if (byChildren) return Math.max(1, node.children ?? 1);
  return Math.max(1, node.sectionCount);
}

export type BandRect = { key: string; depth: number; x0: number; x1: number; value: number };
export type BandItem = { key: string; parent: string | null; value: number };

/**
 * The x ranges of an icicle: each node's width is its share of the root's value, and its children
 * sit beneath it in the same order. `depth` is the distance from the current node's children (0).
 */
export function icicleBands(roots: BandItem[], width = 1000, maxDepth = 2, startParent: string | null = null): BandRect[] {
  const children = new Map<string | null, BandItem[]>();
  for (const root of roots) {
    const list = children.get(root.parent) ?? [];
    list.push(root);
    children.set(root.parent, list);
  }
  const out: BandRect[] = [];
  const sum = total(children.get(startParent) ?? roots);
  if (sum <= 0 || width <= 0) return out;
  const walk = (parent: string | null, x0: number, span: number, depth: number) => {
    const kids = children.get(parent) ?? [];
    if (kids.length === 0 || span <= 0) return;
    const localSum = kids.reduce((acc, n) => acc + Math.max(1, n.value), 0);
    if (localSum <= 0) return;
    let cursor = x0;
    for (const node of kids) {
      const part = (Math.max(1, node.value) / localSum) * span;
      const next = Math.min(x0 + span, cursor + part);
      out.push({ key: node.key, depth, x0: cursor, x1: next, value: node.value });
      if (depth + 1 < maxDepth) walk(node.key, cursor, next - cursor, depth + 1);
      cursor = next;
    }
  };
  walk(startParent, 0, width, 0);
  return out;
}

/** The narrowest band the icicle's second row draws, on its 1,000-wide drawing. */
export const ICICLE_MIN_BAND = 7;

export type BandRun = { parent: string; keys: string[]; x0: number; x1: number };

/**
 * The icicle's second row (K-1234). A title can hold thousands of sections, each thinner than the line
 * between two bands, so the row looked empty. Neighbours under one parent join until their band is
 * `min` wide, and a parent narrower than that is one band. A parent named in `whole`, whose parts
 * were not read, is one band with no keys.
 */
export function icicleRuns(bands: BandRect[], parentOf: (key: string) => string | null, whole: ReadonlySet<string>, min = ICICLE_MIN_BAND): BandRun[] {
  const below = new Map<string, BandRect[]>();
  for (const band of bands) {
    if (band.depth !== 1) continue;
    const parent = parentOf(band.key) ?? "";
    const list = below.get(parent);
    if (list) list.push(band);
    else below.set(parent, [band]);
  }
  const out: BandRun[] = [];
  for (const top of bands) {
    if (top.depth !== 0) continue;
    if (whole.has(top.key)) {
      out.push({ parent: top.key, keys: [], x0: top.x0, x1: top.x1 });
      continue;
    }
    let run: BandRun | null = null;
    for (const band of below.get(top.key) ?? []) {
      // A band too narrow for the rest of its parent takes what is left, so no sliver ends the row.
      if (run && (run.x1 - run.x0 < min || top.x1 - run.x1 < min)) {
        run.keys.push(band.key);
        run.x1 = band.x1;
      } else {
        run = { parent: top.key, keys: [band.key], x0: band.x0, x1: band.x1 };
        out.push(run);
      }
    }
  }
  return out;
}

export const SHADE_BINS = [
  { min: 0, max: 0, shade: 0, label: "None" },
  { min: 1, max: 1, shade: 1, label: "1 bill" },
  { min: 2, max: 3, shade: 2, label: "2 to 3 bills" },
  { min: 4, max: 7, shade: 3, label: "4 to 7 bills" },
  { min: 8, max: Number.POSITIVE_INFINITY, shade: 4, label: "8 or more bills" },
] as const;

/**
 * The steps for register filings. They cover years, not one session, so a title holds about a
 * hundred and a section one or two: the bill steps would paint every title the darkest shade.
 */
export const FILING_BINS = [
  { min: 0, max: 0, shade: 0, label: "None" },
  { min: 1, max: 4, shade: 1, label: "1 to 4 filings" },
  { min: 5, max: 19, shade: 2, label: "5 to 19 filings" },
  { min: 20, max: 99, shade: 3, label: "20 to 99 filings" },
  { min: 100, max: Number.POSITIVE_INFINITY, shade: 4, label: "100 or more filings" },
] as const;

export function shadeBins(subject: LawSubject): readonly { min: number; max: number; shade: 0 | 1 | 2 | 3 | 4; label: string }[] {
  return subject === "rules" ? FILING_BINS : SHADE_BINS;
}

/** The shade step (0 to 4) for a count of bills, or of filings. */
export function shadeBin(bills: number, subject: LawSubject = "statutes"): 0 | 1 | 2 | 3 | 4 {
  const n = Number.isFinite(bills) ? Math.max(0, Math.floor(bills)) : 0;
  for (const bin of shadeBins(subject)) if (n >= bin.min && n <= bin.max) return bin.shade;
  return 4;
}

/** The number the legend and the under-20 rule count: every session bill behind a shading. */
export function shadeTotal(children: { bills: number }[]): number {
  return children.reduce((sum, child) => sum + Math.max(0, child.bills), 0);
}

/** A chart with fewer than this many bills behind it shows a table instead (AGENTS.md section 8). */
export const SHADE_MIN_BILLS = 20;

export type OverlaySide = "support" | "oppose" | "none";

export type WebNode = {
  cite: string;
  level: Level;
  parent: string | null;
  heading: string | null;
  sectionCount: number;
  bills: number;
  href: string;
  /** What the source calls this part, when its level does not say ("subpart"). */
  word?: string;
  /** The direct children the source lists, when the read counted them; unknown otherwise (K-616). */
  children?: number;
};

/** Whether a web node can open into children: any structural part the source does not list as empty (K-616). */
export function webExpandable(node: WebNode): boolean {
  return node.level !== "section" && (node.children ?? 1) > 0;
}

/** A child row read for the web, as a web node (K-616). */
export function webNode(abbr: string, n: ChildNode | SubTreeNode, subject: LawSubject = "statutes"): WebNode {
  return {
    cite: n.cite,
    level: n.level,
    parent: n.parentCite,
    heading: n.heading,
    sectionCount: n.sectionCount,
    bills: n.bills,
    href: partPath(subject, abbr, n.cite),
    ...(subject === "rules" ? { word: ruleLevelWord(n).toLowerCase() } : {}),
    ...("children" in n ? { children: n.children } : {}),
  };
}

/** The direct children and their children, as web nodes, from the page's two reads. */
export function webTree(
  abbr: string,
  roots: ChildNode[],
  subtree: SubTreeNode[],
  subject: LawSubject = "statutes",
): { roots: WebNode[]; children: Record<string, WebNode[]>; total: number } {
  const node = (n: ChildNode | SubTreeNode): WebNode => webNode(abbr, n, subject);
  // Roots last, so a root read with its child count wins over its subtree copy, which has none:
  // Expand all needs the count to see a title the subtree's row limit cut short (K-895).
  const all = [...subtree.map(node), ...roots.map(node)];
  const byCite = new Map(all.map((n) => [n.cite, n]));
  const childMap: Record<string, WebNode[]> = {};
  // A root is repeated in the subtree only when a caller passes both; keep one copy of each cite.
  const unique = [...byCite.values()];
  const rootList = roots.map((r) => byCite.get(r.cite)!).filter(Boolean);
  for (const n of unique) {
    if (!n.parent) continue;
    (childMap[n.parent] ??= []).push(n);
  }
  return { roots: rootList, children: childMap, total: unique.length };
}

/**
 * The rows of one law outline level or of the "List every …" table (K-755). A code with
 * thousands of parts sends one page of rows and a link to the next, so the page stays small
 * and every part stays reachable without scripts.
 */
export const LAW_LIST_ROWS = 200;

/**
 * The most blocks the tree map or icicle draws at one level (K-755). A level with more parts
 * draws the largest by section count and one "N more parts" block that links to the outline.
 */
export const LAW_TREEMAP_BLOCKS = 200;

export type ListedPage<T> = {
  rows: T[];
  /** The row number of the first row on this page, 1-based, for the pager's summary. */
  start: number;
  more: boolean;
  /** The last row shown, the cursor of the next page. */
  last: T | null;
};

/**
 * One page of listed parts, keyset style: the rows after the cite `after`, `size` at a time.
 * A missing or stale cursor starts at the first row, so an old link never shows an empty page.
 */
export function listedPage<T extends { cite: string }>(
  rows: readonly T[],
  after: string | null,
  size = LAW_LIST_ROWS,
): ListedPage<T> {
  const at = after ? rows.findIndex((row) => row.cite === after) : -1;
  const from = at >= 0 ? at + 1 : 0;
  const page = rows.slice(from, from + size);
  return {
    rows: page,
    start: page.length ? from + 1 : 0,
    more: from + size < rows.length,
    last: page[page.length - 1] ?? null,
  };
}

/** The largest structural items by section count (or by children while those are unfilled). */
export function largestBySize<T extends { cite: string; level: Level; sectionCount: number; children?: number }>(
  items: readonly T[],
  size: number,
  byChildren = false,
): T[] {
  return [...items]
    .sort(
      (a, b) =>
        blockValue(b, byChildren) - blockValue(a, byChildren) ||
        a.cite.localeCompare(b.cite),
    )
    .slice(0, Math.max(0, size));
}

/** The most nodes the web view draws at once. */
export const WEB_NODE_CAP = 300;

/** The most bills the web and tree draw at once; the page sends this many, newest action first. */
export const WEB_BILL_CAP = 80;

/**
 * The web's Bills toggle: the count of every bill that changes this part of the code this session,
 * never the length of the list the page sent (K-642). It said "Bills (51)" for 9,028 U.S. Code bills.
 */
export function webBillsLabel(total: number): string {
  return total > 0 ? `Bills (${formatCount(total)})` : "Bills";
}

/** What the web says while bills are drawn and it holds fewer than all of them (K-642). */
export function webBillsNote(drawn: number, total: number): string | null {
  if (total <= 0 || drawn >= total) return null;
  return `The web draws ${formatCount(drawn)} of the ${plural(total, "bill")}: the newest that change a part shown.`;
}

/** The same for register filings (K-1233). */
export function webFilingsNote(drawn: number, total: number): string | null {
  if (total <= 0 || drawn >= total) return null;
  return `The web draws ${formatCount(drawn)} of the ${plural(total, "filing")}: the newest that change a part shown.`;
}

/**
 * The line every view of a code shows above its drawing: how many bills change this part of the
 * code this session (K-642). The tree map, icicle, and outline shade or count each part; this is
 * the total behind all of them.
 */
export function statuteBillTotalText(total: number, scope: string, sessionName: string | null): string {
  const when = sessionName ? ` in ${sessionName}` : " this session";
  return total > 0
    ? `${plural(total, "bill")} ${total === 1 ? "changes" : "change"} ${scope}${when}.`
    : `No bill on file changes ${scope}${when}.`;
}

/**
 * The nodes drawn with this expansion set, depth first in code order, stopped at `cap`. The second
 * return value is true when at least one more node was left out, so the view can say so.
 */
export function capWebTree(
  roots: WebNode[],
  children: Record<string, WebNode[]>,
  expanded: Iterable<string>,
  cap = WEB_NODE_CAP,
): { nodes: WebNode[]; capped: boolean } {
  const open = new Set(expanded);
  const nodes: WebNode[] = [];
  let capped = false;
  const walk = (list: WebNode[]) => {
    for (const node of list) {
      if (nodes.length >= cap) {
        capped = true;
        return;
      }
      nodes.push(node);
      if (open.has(node.cite)) walk(children[node.cite] ?? []);
    }
  };
  walk(roots);
  return { nodes, capped };
}

/** The support, oppose, or no-position colours of the workspace overlay (design spec section 3). */
export function overlaySide(support: number, oppose: number): OverlaySide {
  if (support > oppose) return "support";
  if (oppose > support) return "oppose";
  return "none";
}
