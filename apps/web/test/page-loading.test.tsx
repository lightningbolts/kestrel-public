// Decision 0068: public pages render whole on the server, so a reader with scripts off sees the
// page and not a skeleton only a script could replace. Scripted readers get the skeleton from
// PageLoading on a client navigation. Decision 0201: every public page and every workspace page
// has one, at its page's width from lib/page-widths.ts and in its page's rough shape.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/bills" }));

import { PageLoading } from "@/components/PageLoading";
import { PageSkeleton } from "@/components/PageSkeleton";
import {
  SKELETON_FRAMES,
  SKELETON_ROUTES,
  routeSkeleton,
  skeletonFor,
  skeletonTarget,
  skeletonVariant,
  DISTRICTS_FLAG_COOKIE,
  widthOfClass,
  type SkeletonRoute,
} from "@/lib/page-loading";
import { PAGE_WIDTHS, pageWidth } from "@/lib/page-widths";
import { siteCss } from "./k377-css";

const PUBLIC = join(__dirname, "..", "app", "(public)");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const files = walk(PUBLIC);

/** The URL path a page.tsx serves: route groups such as (index) add nothing. */
function routeOf(page: string): string {
  const parts = relative(PUBLIC, join(page, "..")).split(sep).filter((p) => p && !/^\(.*\)$/.test(p));
  return `/${parts.join("/")}`;
}

const pages = new Map(files.filter((f) => /[/\\]page\.tsx$/.test(f)).map((f) => [routeOf(f), f]));

describe("public pages without scripts", () => {
  it("have no loading.tsx, so the server sends each page whole", () => {
    expect(files.filter((f) => /[/\\]loading\.tsx$/.test(f)).map((f) => relative(PUBLIC, f))).toEqual([]);
  });

  it("wrap their pages in PageLoading", () => {
    expect(readFileSync(join(PUBLIC, "layout.tsx"), "utf8")).toContain("<PageLoading>{children}</PageLoading>");
  });

  it("keep the old page's height while the skeleton shows, so Back restores the scroll", () => {
    // No DOM in these tests; the browser check is in decision 0068. The router records the old
    // page's scroll position only when the new page commits, so a shorter skeleton would clamp it.
    const source = readFileSync(join(__dirname, "..", "components", "PageLoading.tsx"), "utf8");
    expect(source).toContain("document.documentElement.style.setProperty(HOLD_HEIGHT, `${Math.ceil(height)}px`);");
    expect(source).toContain("document.documentElement.style.removeProperty(HOLD_HEIGHT);");
    const css = siteCss();
    expect(css).toContain('html[data-page-loading] main[aria-busy="true"] { min-height: var(--sk-hold, 0px); }');
    // The pin sticks under the sticky header (K-406, K-408; decisions 0464, 0466).
    expect(css).toContain('html[data-page-loading] main[aria-busy="true"] > .sk-pin { position: sticky; top: var(--sticky-top); }');
  });

  it("hold the height on the skeleton itself, so the footer never rises under it (K-179)", () => {
    // Holding the body's height let the footer rise to just under the short skeleton, and the
    // sticky skeleton then slid over it. The footer must stay below the held <main>.
    const source = readFileSync(join(__dirname, "..", "components", "PageLoading.tsx"), "utf8");
    expect(source).not.toContain("document.body.style.minHeight");
    expect(source).not.toContain("column.style.minHeight");
    const css = siteCss();
    expect(css).not.toContain('html[data-page-loading] main[aria-busy="true"] { position: sticky');
    // The page's frame classes sit on the pin, so the page's `.page > .head + ...` rules reach the
    // skeleton's head and blocks (K-406, decision 0464); <main> only holds the height.
    const html = renderToStaticMarkup(<PageSkeleton shape="hearings" />);
    expect(html).toMatch(/^<main id="main" aria-busy="true" data-skeleton=""><div class="sk-pin page">/);
  });

  it("server-render the page, not the skeleton", () => {
    const html = renderToStaticMarkup(
      <PageLoading>
        <main id="main">Washington bills</main>
      </PageLoading>,
    );
    expect(html).toBe('<main id="main">Washington bills</main>');
  });
});

describe("the client-side skeleton", () => {
  const origin = "https://kestrel.test";

  it("shows for a link that leaves for a page in the table", () => {
    expect(skeletonTarget("/people", origin, "/hearings")).toBe("/people");
    expect(skeletonTarget(`${origin}/bills?state=wa`, origin, "/")).toBe("/bills");
    expect(skeletonTarget("/#votes", origin, "/people")).toBe("/");
  });

  it("shows for detail pages too (decision 0201)", () => {
    expect(skeletonTarget("/bills/wa/2025-2026/hb-1000", origin, "/bills")).toBe("/bills/wa/2025-2026/hb-1000");
    expect(skeletonTarget("/votes/123", origin, "/votes")).toBe("/votes/123");
    expect(skeletonTarget("/people/00000000-0000-7000-8000-000000000115", origin, "/people")).toBe(
      "/people/00000000-0000-7000-8000-000000000115",
    );
  });

  it("stays away from a change to the same page, which redraws only its panel", () => {
    expect(skeletonTarget("/bills?state=wa", origin, "/bills")).toBeNull();
    expect(skeletonTarget("/people?chamber=upper#makeup", origin, "/people")).toBeNull();
  });

  it("stays inside its own layout, and away from other sites", () => {
    expect(skeletonTarget("/w/acme", origin, "/")).toBeNull();
    expect(skeletonTarget("/w/acme/insights", origin, "/w/acme", "workspace")).toBe("/w/acme/insights");
    expect(skeletonTarget("/bills", origin, "/w/acme", "workspace")).toBeNull();
    expect(skeletonTarget("/w", origin, "/w/acme", "workspace")).toBeNull();
    expect(skeletonTarget("https://example.com/bills", origin, "/")).toBeNull();
    expect(skeletonTarget("/sign-in", origin, "/")).toBeNull();
    expect(skeletonTarget("http://[bad", origin, "/")).toBeNull();
  });

  it("leaves a click the side panel takes to the panel", () => {
    const source = readFileSync(join(__dirname, "..", "components", "PageLoading.tsx"), "utf8");
    expect(source).toContain('const panel = a.closest("[data-no-panel]") ? null : panelPath(a.href, window.location.origin);');
    expect(source).toContain("if (panel && opensInPanel(panel, currentBillOpen())) return;");
  });

  it("clears when the router commits, even on a redirect back to the same path", () => {
    const source = readFileSync(join(__dirname, "..", "components", "PageLoading.tsx"), "utf8");
    expect(source).toContain("const loading = from !== null && from === pathname && held === children;");
  });

  it("prefers a literal segment to a dynamic one", () => {
    expect(skeletonFor("/w/acme/drafts")).toMatchObject({ route: "/w/[ws]/drafts", shape: "ws-list", area: "ws-area ws-drafts" });
    expect(skeletonFor("/w/acme/drafts/9")).toMatchObject({ route: "/w/[ws]/drafts/[id]", shape: "ws-detail", area: "ws-area ws-draft" });
    expect(skeletonFor("/w/acme/insights/bills")).toMatchObject({ route: "/w/[ws]/insights/bills" });
    expect(skeletonFor("/bills/wa/2025-2026/hb-1000/text")).toMatchObject({ shape: "text" });
    expect(skeletonFor("/hearings/")).toMatchObject({ route: "/hearings" });
  });
});

const APP = join(__dirname, "..", "app");
/** Every page in the app as a route in Next.js's spelling, with its file. */
const allPages = new Map<string, string>(
  walk(APP)
    .filter((f) => /[/\\]page\.tsx$/.test(f))
    .map((f) => {
      const parts = relative(APP, join(f, "..")).split(sep).filter((p) => p && !/^\(.*\)$/.test(p));
      return [`/${parts.join("/")}`, f];
    }),
);

describe("skeleton coverage and widths (decision 0201)", () => {
  it.each(Object.keys(SKELETON_ROUTES))("%s is a real page", (route) => {
    expect(allPages.has(route), route).toBe(true);
  });

  it("covers every public page and every page inside a workspace", () => {
    const missing = [...allPages.keys()].filter(
      // A catch-all only answers not found (K-441's /w/[ws]/[...missing]): there is no page to shape.
      (r) => (pages.has(r) || r.startsWith("/w/[ws]")) && !(r in SKELETON_ROUTES) && !r.includes("[..."),
    );
    expect(missing).toEqual([]);
  });

  it("names widths only for real pages", () => {
    for (const route of Object.keys(PAGE_WIDTHS)) expect(allPages.has(route), route).toBe(true);
  });

  it("gives each skeleton the width its page reads from lib/page-widths.ts", () => {
    for (const route of Object.keys(SKELETON_ROUTES) as SkeletonRoute[]) {
      const src = readFileSync(allPages.get(route)!, "utf8");
      const named = src.match(/width=\{PAGE_WIDTHS\["([^"]+)"\]\}/)?.[1];
      expect(routeSkeleton(route).width, route).toBe(named ? pageWidth(named) : "wide");
      if (named) expect(named, route).toBe(route);
    }
    // /w is outside any workspace, so it has no skeleton; it is wide, as the footer is (K-212).
    expect(readFileSync(allPages.get("/w")!, "utf8")).not.toContain("width={");
  });

  it("keeps widths out of the pages, so there is one table", () => {
    const literal = [...allPages.values()].filter((f) => /<PageShell[^>]*\swidth="/.test(readFileSync(f, "utf8")));
    expect(literal.map((f) => relative(APP, f))).toEqual([]);
  });

  it("draws the skeleton at that width", () => {
    expect(renderToStaticMarkup(<PageSkeleton shape="form" width="reading" />)).toContain('class="sk-pin page page-reading"');
    expect(renderToStaticMarkup(<PageSkeleton shape="bill" />)).toContain('class="sk-pin page"');
    expect(renderToStaticMarkup(<PageSkeleton shape="bill" />)).toContain('class="aside-layout bill-cols"');
    // The home page has no page column (K-378): its skeleton takes the page's own frame class.
    expect(renderToStaticMarkup(<PageSkeleton shape="home" />)).toContain('class="sk-pin home"');
  });

  it("reads a rendered page's width back from its class", () => {
    expect(widthOfClass("page page-reading")).toBe("reading");
    expect(widthOfClass("page page-form")).toBe("form");
    expect(widthOfClass("page home")).toBe("wide");
  });

  it("wraps each workspace's pages, and its loading.tsx files name their own route", () => {
    expect(readFileSync(join(APP, "w", "[ws]", "layout.tsx"), "utf8")).toContain(
      '<PageLoading scope="workspace">{children}</PageLoading>',
    );
    for (const f of walk(join(APP, "w")).filter((x) => /[/\\]loading\.tsx$/.test(x))) {
      const parts = relative(APP, join(f, "..")).split(sep).filter((p) => p && !/^\(.*\)$/.test(p));
      const route = `/${parts.join("/")}`;
      // A frame's loading.tsx sits inside the frame's layout and draws only the body (K-627,
      // decision 0651); every other one draws its own route's page skeleton.
      const want = (SKELETON_FRAMES as readonly string[]).includes(route) ? "<TabBodySkeleton />" : `<RouteSkeleton route="${route}" />`;
      expect(readFileSync(f, "utf8"), f).toContain(want);
    }
  });

  it("shimmers slowly, and not under reduced motion", () => {
    const css = siteCss();
    expect(css).toContain("animation: sk-shimmer 2.4s ease-in-out infinite;");
    expect(css).toContain(
      "@media (prefers-reduced-motion: reduce) { .sk, .sk.photo { animation: none; background: var(--sunk); } }",
    );
    expect(css).not.toContain("no shimmer");
  });
});

describe("Your legislators' skeleton (K-181, decision 0269)", () => {
  it("draws the legislators at full width once the reader has districts", () => {
    expect(skeletonVariant("/reps", `a=b; ${DISTRICTS_FLAG_COOKIE}=1`)).toEqual({ shape: "reps", width: "wide" });
    expect(skeletonVariant("/reps/", `${DISTRICTS_FLAG_COOKIE}=1; c=d`)).toEqual({ shape: "reps", width: "wide" });
  });

  it("keeps the narrow address form without districts, and touches no other page", () => {
    expect(skeletonVariant("/reps", "")).toBeNull();
    expect(skeletonVariant("/reps", `${DISTRICTS_FLAG_COOKIE}=0`)).toBeNull();
    expect(skeletonVariant("/reps", `x${DISTRICTS_FLAG_COOKIE}=1`)).toBeNull();
    expect(routeSkeleton("/reps")).toMatchObject({ shape: "form", width: "reading" });
    expect(skeletonVariant("/people", `${DISTRICTS_FLAG_COOKIE}=1`)).toBeNull();
    expect(skeletonVariant("/reps/00000000-0000-7000-8000-000000000115", `${DISTRICTS_FLAG_COOKIE}=1`)).toBeNull();
  });

  it("puts the reader's state ahead of the width the tab saw last", () => {
    const source = readFileSync(join(__dirname, "..", "components", "PageLoading.tsx"), "utf8");
    expect(source).toContain("width={variant?.width ?? ((target && seen.get(target)) || sk?.width || \"wide\")}");
  });

  it("draws three legislator boxes, then the vote table, at the page's width", () => {
    const html = renderToStaticMarkup(<PageSkeleton shape="reps" width="wide" />);
    expect(html).toContain('class="sk-pin page"');
    expect(html.match(/class="rep-card"/g)).toHaveLength(3);
    expect(html).toContain('<section class="pp-sec pp-band" aria-hidden="true">');
    // A person's page stacks its own bands (K-609); the skeleton follows it.
    expect(renderToStaticMarkup(<PageSkeleton shape="person" />)).toContain('<div class="bands" aria-hidden="true">');
  });

  it("sets and clears the flag with the district cookie", () => {
    const finder = readFileSync(join(__dirname, "..", "lib", "actions", "finder.ts"), "utf8");
    expect(finder).toContain('(await cookies()).set(DISTRICTS_FLAG_COOKIE, "1"');
    expect(finder).toContain("(await cookies()).delete(DISTRICTS_FLAG_COOKIE);");
    const page = readFileSync(join(__dirname, "..", "app", "(public)", "reps", "(index)", "page.tsx"), "utf8");
    expect(page).toContain("<DistrictsFlag on={false} />");
    expect(page).toContain("<DistrictsFlag on />");
  });

  it("gives each legislator its own box", () => {
    const css = siteCss();
    expect(css).toContain(".rep-card { background: var(--surface); border: 1px solid var(--line); padding: 16px 20px; }");
  });
});
