// Which navigations show a page skeleton, and which skeleton (decisions 0068 and 0201), kept free
// of React so the tests can check it directly. components/PageLoading.tsx applies it.
//
// The public pages render whole on the server, with no loading.tsx, so a reader with scripts off
// gets the page and not a skeleton that only a script can replace. With scripts on, a click that
// leaves for one of these pages shows its skeleton at once, at the page's own width and in the
// page's rough shape, while the page loads.
import { pageWidth, type PageWidth } from "@/lib/page-widths";

/**
 * The layout a skeleton draws (components/PageSkeleton.tsx), one per kind of redesigned page
 * (decision 0464). Every shape but home starts with the page head: Back and the crumbs, the
 * title, and the metadata line. Each lists the layout classes it shares with its pages; the
 * skeleton is built from them, and test/k406-skeletons checks that each page still uses them.
 */
export const SKELETON_LAYOUT = {
  /** The home page and For organizations: the dark opening, then sections (decision 0857). */
  home: ["home", "dark-band", "home-pad", "k-head"],
  /** The search across the top, the filters folded in a left column, the list (K-379). */
  bills: ["bill-area", "bill-browse", "bill-filter-form", "bill-search", "bill-fold", "filter-fields", "list-panel", "list-head", "bill-list"],
  /** A bill: the head with its lede and Track, the stage track, then bands (K-379, K-609). */
  bill: ["bill-area", "bill-page", "bill-lede", "stage-track", "bands", "bill-cols", "band-main", "aside"],
  /** A bill's text in the reading face (K-379). */
  text: ["bill-area", "text-page", "bill-body"],
  /** Bills side by side (K-379). */
  compare: ["bill-area", "compare-page"],
  /** A reading page of facts (the bot). */
  prose: ["ac-page", "ac-dl"],
  /** A long policy page: the contents list, then prose sections (Privacy policy, Terms of service; K-733). */
  legal: ["ac-page", "legal", "legal-toc"],
  /** Sections on alternating white bands (civic tools, K-380). */
  civic: ["pp-sec", "pp-band", "pp-p"],
  /** The makeup chart on a band, then the filters and the list (K-380). */
  people: ["pp-sec", "pp-band", "makeup-head", "makeup-pick", "people-filters", "pp-flat", "people-list"],
  /** A legislator: photo head, the bills beside the aside, the voting record on a band (K-380, K-609). */
  person: ["photo", "pp-contact", "bands", "pp-stats", "pp-cols", "pp-sub", "pp-flat", "band-main"],
  /** A committee: the members beside the aside, members in the chamber on a band (K-380, K-609). */
  committee: ["bands", "pp-cols", "pp-sub", "pp-flat", "band-main"],
  /** Your legislators before the reader picks districts: the address form. */
  form: ["finder"],
  /** Your legislators with districts: member cards, then the vote tables on bands (K-380). */
  reps: ["pp-sec", "pp-band", "reps3", "rep-card", "pp-flat"],
  /** The dashboards index: the map panel, then the legislatures (K-378). */
  dash: ["dash", "panel", "k-head"],
  /** A legislature's dashboard: panels on alternating bands (K-378). */
  "dash-bands": ["dash", "dash-bands", "panel", "k-head", "k-three"],
  /** A district map: the panel's map and seats table (K-378). */
  "dash-map": ["dash", "panel", "k-head"],
  /** A figure's bills in the dashboard look (K-378). */
  "dash-table": ["dash"],
  /** The executive orders: search across the top, filters folded in a left column, the list. */
  orders: ["dash", "bill-browse", "bill-search", "bill-fold", "filter-fields", "list-panel", "list-head", "order-list"],
  /** One executive order: its facts, then its text, on alternating bands (K-609). */
  order: ["dash", "bands", "facts", "bill-body"],
  /** Law state and law title pages: the summary, then the code or text, on bands (K-609). */
  law: ["dash", "bands"],
  /** /lobbying: the search across the top, the filters folded in a left column, the figures and the ruled table (K-972). */
  lobbying: ["bill-browse", "lobby-browse", "bill-filter-form", "bill-search", "bill-fold", "filter-fields", "list-panel", "list-head", "lobby-table"],
  /** An organization or a lobbyist: its facts, then ruled tables, on alternating bands (K-939, K-972). */
  lobby: ["dash", "bands", "facts", "section-head", "lobby-table"],
  /** Statutes: the search across the top, the filters folded in a left column, the codes (K-1232). */
  statutes: ["bill-browse", "rules-browse", "bill-filter-form", "bill-search", "bill-fold", "filter-fields", "list-panel", "list-head", "rules-table"],
  /** Hearings: each day's ruled list (K-381). */
  hearings: ["hearings-page", "hearing-day-row", "hearings"],
  /** Floor votes: the search across the top, the filters folded in a left column, the ruled list (K-858). */
  "floor-votes": ["bill-browse", "vote-browse", "bill-filter-form", "bill-search", "bill-fold", "filter-fields", "list-panel", "list-head", "floor-votes-page", "floor-votes"],
  /** A roll call: the result, the seat chart, and the roll call on alternating bands (K-381, K-609). */
  vote: ["vote-page", "bands", "vote-result", "tally", "party-votes", "seat-bar"],
  /** The workspace home, a list, a client: the toolbar over the table (K-382). */
  "ws-folder": ["ws-area", "folder-tools"],
  /** The workspace dashboard: its panels (K-383). */
  "ws-insights": ["ws-area", "panel", "k-head"],
  /** A workspace table page (K-383). */
  "ws-list": ["ws-area"],
  /** Settings: the tabs over titled sections (K-383). */
  "ws-tabs": ["ws-area", "settings-tabs"],
  /** Titled sections in the workspace (K-383). */
  "ws-sections": ["ws-area"],
  /** A workspace bill or draft: the main column beside the aside (K-382, K-383). */
  "ws-detail": ["ws-area", "aside-layout"],
  /** A roll call in the workspace (K-383). */
  "ws-vote": ["ws-area", "tally", "party-votes", "seat-bar"],
  /** A chamber in the workspace (K-383). */
  "ws-chamber": ["ws-area", "view-switch", "seat-controls"],
} as const satisfies Record<string, readonly string[]>;

export type SkeletonShape = keyof typeof SKELETON_LAYOUT;

/** A page's skeleton: its shape, and for a workspace page its area class beside .ws-area. */
export type SkeletonEntry = { shape: SkeletonShape; area?: string };

/**
 * Every page that shows a skeleton, as a route in Next.js's spelling (route groups dropped,
 * dynamic segments as [name]), with its shape. The width comes from lib/page-widths.ts.
 */
export const SKELETON_ROUTES = {
  // The public site.
  "/": { shape: "home" },
  "/bills": { shape: "bills" },
  "/bills/[state]/[session]/[id]": { shape: "bill" },
  "/bills/[state]/[session]/[id]/text": { shape: "text" },
  "/bot": { shape: "prose" },
  "/privacy": { shape: "legal" },
  "/terms": { shape: "legal" },
  "/civic": { shape: "civic" },
  "/committees/[id]": { shape: "committee" },
  "/compare": { shape: "compare" },
  "/connections": { shape: "dash-table" },
  "/dashboards": { shape: "dash" },
  "/dashboards/[scope]": { shape: "dash-bands" },
  "/dashboards/districts/[map]": { shape: "dash-map" },
  "/dashboards/figures/[id]": { shape: "dash-table" },
  "/dashboards/range/[abbr]": { shape: "dash-table" },
  "/dashboards/topics": { shape: "dash" },
  "/executive-orders": { shape: "orders" },
  "/executive-orders/[state]/[number]": { shape: "order" },
  "/law": { shape: "dash-table" },
  "/law/[state]": { shape: "law" },
  "/law/[state]/[cite]": { shape: "law" },
  "/statutes": { shape: "statutes" },
  // The rules pages (K-941): the code tree and a section are reading pages on bands like law.
  "/rules": { shape: "law" },
  "/rules/[state]": { shape: "law" },
  "/rules/[state]/[cite]": { shape: "law" },
  "/rules/agencies/[id]": { shape: "law" },
  "/rules/filings/[id]": { shape: "law" },
  "/lobbying": { shape: "lobbying" },
  "/lobbying/orgs/[id]": { shape: "lobby" },
  "/lobbying/lobbyists/[id]": { shape: "lobby" },
  "/for-organizations": { shape: "home" },
  "/hearings": { shape: "hearings" },
  "/people": { shape: "people" },
  "/people/[id]": { shape: "person" },
  "/reps": { shape: "form" },
  // Sends the reader to /people/[id] (decision 0009), so it loads with that page's shape.
  "/reps/[id]": { shape: "person" },
  "/votes": { shape: "floor-votes" },
  "/votes/[id]": { shape: "vote" },
  // The workspace (only inside one workspace: its layout holds the skeleton).
  "/w/[ws]": { shape: "ws-folder" },
  // The alert history (K-716) is a keyset-paged list like Recently viewed.
  "/w/[ws]/alerts": { shape: "ws-list", area: "ws-alert-history" },
  // The lists behind Your alerts' coverage figures (K-917).
  "/w/[ws]/alerts/coverage": { shape: "ws-list", area: "ws-alert-coverage" },
  // The full lists behind the home's caught-up line (K-917).
  "/w/[ws]/attention": { shape: "ws-list", area: "ws-attention" },
  "/w/[ws]/bills/[id]": { shape: "ws-detail", area: "ws-bill" },
  "/w/[ws]/chambers/[id]": { shape: "ws-chamber", area: "ws-chamber" },
  // A client is a folder like a list, so it loads with the list's shape (K-198).
  "/w/[ws]/clients/[id]": { shape: "ws-folder" },
  "/w/[ws]/conflicts": { shape: "ws-sections", area: "ws-conflicts" },
  "/w/[ws]/drafts": { shape: "ws-list", area: "ws-drafts" },
  "/w/[ws]/drafts/[id]": { shape: "ws-detail", area: "ws-draft" },
  "/w/[ws]/history": { shape: "ws-list", area: "ws-history" },
  "/w/[ws]/insights": { shape: "ws-insights", area: "ws-insights" },
  "/w/[ws]/insights/bills": { shape: "ws-list", area: "ws-insights" },
  "/w/[ws]/insights/fiscal": { shape: "ws-insights", area: "ws-insights" },
  "/w/[ws]/insights/fiscal/notes": { shape: "ws-list", area: "ws-insights" },
  "/w/[ws]/insights/topics": { shape: "ws-insights", area: "ws-insights" },
  "/w/[ws]/lists/[id]": { shape: "ws-folder" },
  "/w/[ws]/lobbying": { shape: "ws-sections", area: "ws-lobbying" },
  "/w/[ws]/lobbying/firm": { shape: "ws-list", area: "ws-lobbying" },
  "/w/[ws]/new": { shape: "ws-list", area: "ws-new" },
  "/w/[ws]/people": { shape: "ws-list", area: "ws-people" },
  "/w/[ws]/reports": { shape: "ws-sections", area: "ws-reports" },
  "/w/[ws]/reports/runs/[id]": { shape: "ws-sections" },
  "/w/[ws]/settings": { shape: "ws-tabs", area: "ws-settings" },
  "/w/[ws]/settings/alerts": { shape: "ws-tabs", area: "ws-settings" },
  "/w/[ws]/settings/slack": { shape: "ws-tabs", area: "ws-settings" },
  "/w/[ws]/settings/clients": { shape: "ws-tabs", area: "ws-settings" },
  "/w/[ws]/settings/billing": { shape: "ws-tabs", area: "ws-settings" },
  "/w/[ws]/votes/[id]": { shape: "ws-vote", area: "ws-vote" },
} as const satisfies Record<string, SkeletonEntry>;

export type SkeletonRoute = keyof typeof SKELETON_ROUTES;

/** `area` is the class list of a workspace page's area block (".ws-area ws-settings"). */
export type Skeleton = { route: string; shape: SkeletonShape; width: PageWidth; area: string };

/** The area classes of a workspace route: .ws-area and its own class. */
function areaOf(route: SkeletonRoute): string {
  const entry: SkeletonEntry = SKELETON_ROUTES[route];
  return entry.area ? `ws-area ${entry.area}` : "ws-area";
}

/** The layout classes a route's skeleton shares with its page: its shape's, and its area's. */
export function skeletonLayout(route: SkeletonRoute): string[] {
  const { shape } = SKELETON_ROUTES[route];
  const own: readonly string[] = SKELETON_LAYOUT[shape];
  return shape.startsWith("ws-") ? [...new Set([...own, ...areaOf(route).split(" ")])] : [...own];
}

const MATCHERS = (Object.keys(SKELETON_ROUTES) as SkeletonRoute[]).map((route) => ({
  route,
  re: new RegExp(`^${route.replace(/\[[^\]]+\]/g, "[^/]+")}$`),
}));

/** The skeleton for a URL path, or null when the path is not a page in the table above. */
export function skeletonFor(pathname: string): Skeleton | null {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  // A literal segment beats a dynamic one: /w/acme/drafts is the drafts list, not a page [id].
  const hits = MATCHERS.filter((m) => m.re.test(path));
  if (hits.length === 0) return null;
  const best = hits.reduce((a, b) => ((b.route.match(/\[/g)?.length ?? 0) < (a.route.match(/\[/g)?.length ?? 0) ? b : a));
  return routeSkeleton(best.route);
}

/**
 * Set beside the finder's district cookie, which is httpOnly, so a script can tell that the reader
 * has districts. It holds only "1", never a district (K-181, decision 0269).
 */
export const DISTRICTS_FLAG_COOKIE = "kestrel_has_districts";

/**
 * A page whose skeleton depends on the reader: Your legislators is a narrow address form until the
 * reader picks districts, and full width with their legislators after. `cookie` is
 * document.cookie. Null when the table's shape and width stand.
 */
export function skeletonVariant(pathname: string, cookie: string): Pick<Skeleton, "shape" | "width"> | null {
  if (skeletonFor(pathname)?.route !== "/reps") return null;
  const flagged = cookie.split(";").some((c) => c.trim() === `${DISTRICTS_FLAG_COOKIE}=1`);
  return flagged ? { shape: "reps", width: "wide" } : null;
}

/** Which layout holds a PageLoading: the public site's or a workspace's. */
export type SkeletonScope = "public" | "workspace";

/** The scope a route belongs to: a workspace's pages are under /w/[ws]. */
export function scopeOf(route: string): SkeletonScope {
  return route.startsWith("/w/") ? "workspace" : "public";
}

/** The skeleton for a route in the table, for a loading.tsx. */
export function routeSkeleton(route: SkeletonRoute): Skeleton {
  return { route, shape: SKELETON_ROUTES[route].shape, width: pageWidth(route), area: areaOf(route) };
}

/**
 * Pages that share a frame (decision 0651): a layout draws their head and their tab row, and its
 * own loading.tsx draws only the body while a page loads. Each is the frame's route prefix. Moving
 * between two pages under one frame (and one workspace) shows no page skeleton: the frame stays,
 * and only the body loads. A new tab row between sibling pages joins this list with its layout.
 */
export const SKELETON_FRAMES = ["/w/[ws]/settings"] as const;

const FRAME_MATCHERS = SKELETON_FRAMES.map((f) => new RegExp(`^${f.replace(/\[[^\]]+\]/g, "[^/]+")}(?=/|$)`));

/** The frame a path sits in, as the path's own prefix ("/w/acme/settings"), or null. */
export function frameOf(pathname: string): string | null {
  for (const re of FRAME_MATCHERS) {
    const m = re.exec(pathname);
    if (m) return m[0];
  }
  return null;
}

/** Whether two paths are pages of one frame, so only the body changes between them. */
export function sameFrame(a: string, b: string): boolean {
  const f = frameOf(a);
  return f !== null && f === frameOf(b);
}

/**
 * The path a navigation to `href` shows a skeleton for, or null. Only a same-site link to one of
 * the pages above qualifies, in the same layout (`scope`), and only when it leaves the current
 * page: a change to the same page's query (a filter, a pager, a sort) redraws only its panel
 * (design spec section 2), and a sibling page under the same frame loads only its body (decision
 * 0651). A link out of the layout loads a new frame, which the skeleton would misdraw, so it gets
 * none.
 */
export function skeletonTarget(
  href: string,
  origin: string,
  currentPath: string,
  scope: SkeletonScope = "public",
): string | null {
  let url: URL;
  try {
    url = new URL(href, origin);
  } catch {
    return null;
  }
  if (url.origin !== origin || url.pathname === currentPath) return null;
  // A sibling page under the same frame loads only its body, under the frame's loading.tsx.
  if (sameFrame(url.pathname, currentPath)) return null;
  const sk = skeletonFor(url.pathname);
  return sk && scopeOf(sk.route) === scope ? url.pathname : null;
}

/** The width class a rendered page carries on its <main>, read back so a revisit matches it. */
export function widthOfClass(className: string): PageWidth {
  if (/\bpage-reading\b/.test(className)) return "reading";
  if (/\bpage-form\b/.test(className)) return "form";
  return "wide";
}
