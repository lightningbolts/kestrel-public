// K-406 (decision 0464): every loading skeleton is built from its page's own layout classes, so the
// page never jumps when it arrives, and the two cannot drift apart again. For each route in the
// skeleton table this checks that the skeleton renders the layout classes lib/page-loading.ts
// names for it, and that the page (its page.tsx and the components it imports) still uses every
// one of them. It also checks that the skeleton's CSS uses only the redesign's colors and radii.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PageSkeleton, RouteSkeleton } from "@/components/PageSkeleton";
import { routeSkeleton, SKELETON_LAYOUT, SKELETON_ROUTES, skeletonLayout, type SkeletonRoute } from "@/lib/page-loading";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const APP = join(WEB, "app");
const ROUTES = Object.keys(SKELETON_ROUTES) as SkeletonRoute[];

/** Every class token in a rendered skeleton. */
function classesIn(html: string): Set<string> {
  const out = new Set<string>();
  for (const m of html.matchAll(/class="([^"]*)"/g)) for (const c of m[1]!.split(/\s+/)) if (c) out.add(c);
  return out;
}

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

/** Each page.tsx under app/, by its route in Next.js's spelling (route groups dropped). */
const PAGES = new Map<string, string>(
  walk(APP)
    .filter((f) => f.endsWith(`${sep}page.tsx`))
    .map((f) => {
      const parts = relative(APP, dirname(f)).split(sep).filter((p) => p && !/^\(.*\)$/.test(p));
      return [`/${parts.join("/")}`, f] as [string, string];
    }),
);

/** A route whose page only redirects reads its layout from the page it sends the reader to. */
const REDIRECTS: Partial<Record<SkeletonRoute, string>> = { "/reps/[id]": "/people/[id]" };

function resolve(spec: string, from: string): string | null {
  const base = spec.startsWith("@/") ? join(WEB, spec.slice(2)) : join(dirname(from), spec);
  for (const p of [base, `${base}.tsx`, `${base}.ts`, join(base, "index.tsx"), join(base, "index.ts")]) {
    if (existsSync(p) && statSync(p).isFile()) return p;
  }
  return null;
}

/** The source of a page and of every component and app file it imports, directly or not. */
function pageSource(file: string): string {
  const seen = new Set<string>();
  const queue = [file];
  let text = "";
  while (queue.length) {
    const f = queue.pop()!;
    if (seen.has(f)) continue;
    seen.add(f);
    // The skeleton itself is never evidence that the page uses a class.
    if (f.endsWith(`${sep}PageSkeleton.tsx`) || f.endsWith(`${sep}page-loading.ts`)) continue;
    const src = readFileSync(f, "utf8");
    text += src;
    for (const m of src.matchAll(/from\s+["'](@\/(?:components|app)\/[^"']+|\.{1,2}\/[^"']+)["']/g)) {
      const next = resolve(m[1]!, f);
      if (next) queue.push(next);
    }
  }
  return text;
}

/** The layout.tsx files in the page's own folders, below app/ itself (whose layout is the site's). */
function layoutsAbove(file: string): string[] {
  const out: string[] = [];
  for (let dir = dirname(file); dir.startsWith(APP) && dir !== APP; dir = dirname(dir)) {
    const l = join(dir, "layout.tsx");
    if (existsSync(l)) out.push(l);
  }
  return out;
}

/** Every whitespace-separated token inside a string or template literal of `source`. */
function literalTokens(source: string): Set<string> {
  const out = new Set<string>();
  for (const m of source.matchAll(/"([^"\n]*)"|'([^'\n]*)'|`([^`]*)`/g)) {
    const text = (m[1] ?? m[2] ?? m[3] ?? "").replace(/\$\{[^}]*\}/g, " ");
    for (const t of text.split(/\s+/)) if (t) out.add(t);
  }
  return out;
}

/** Whether `cls` is a whole class token in a string or template literal of `source`. */
function usesClass(source: string, cls: string): boolean {
  return literalTokens(source).has(cls);
}

describe("each skeleton shares its page's layout classes (K-406)", () => {
  it.each(ROUTES)("%s: the skeleton renders its layout classes", (route) => {
    const classes = classesIn(renderToStaticMarkup(<RouteSkeleton route={route} />));
    const missing = skeletonLayout(route).filter((c) => !classes.has(c));
    expect(missing, `${route} skeleton lacks`).toEqual([]);
  });

  it.each(ROUTES)("%s: the page still uses every one of them", (route) => {
    const page = PAGES.get(REDIRECTS[route] ?? route);
    expect(page, `${route} has a page`).toBeTruthy();
    // A page renders inside its folders' layouts: a settings tab's head and tab row are in the
    // settings layout (K-627, decision 0651).
    const source = layoutsAbove(page!).map(pageSource).join("") + pageSource(page!);
    const missing = skeletonLayout(route).filter((c) => !usesClass(source, c));
    expect(missing, `${route} page lacks`).toEqual([]);
  });

  it("tells a page that lacks a class from one that has it", () => {
    expect(usesClass(pageSource(PAGES.get("/bills")!), "bill-browse")).toBe(true);
    expect(usesClass(pageSource(PAGES.get("/people")!), "bill-browse")).toBe(false);
    expect(usesClass('<div className={`ws-area ${x}`}>', "ws-area")).toBe(true);
    expect(usesClass('<div className="k-home">', "home")).toBe(false);
  });

  it.each(ROUTES.filter((r) => SKELETON_ROUTES[r].shape !== "home"))("%s: the skeleton draws the page head inside the page frame", (route) => {
    const { width } = routeSkeleton(route);
    const html = renderToStaticMarkup(<RouteSkeleton route={route} />);
    const frame = width === "wide" ? "page" : `page page-${width}`;
    expect(html).toMatch(new RegExp(`^<main id="main" aria-busy="true" data-skeleton=""><div class="sk-pin ${frame}">`));
    // Back and the crumbs, then the head, right inside the frame as PageShell draws them, so the
    // page's own `.page > .head + ...` rules space the skeleton too.
    expect(html).toContain('<div class="crumbs-row" aria-hidden="true"><span class="sk sk-back"></span><p class="crumbs">');
    expect(html).toMatch(/<\/div><div class="head( top)?" aria-hidden="true">/);
    expect(html).toContain("<h1>");
  });

  it.each(["/", "/for-organizations"] as const)("%s: draws the dark opening in its own frame, with no page column", (route) => {
    const html = renderToStaticMarkup(<RouteSkeleton route={route} />);
    expect(html).toMatch(/^<main id="main" aria-busy="true" data-skeleton=""><div class="sk-pin home">/);
    expect(html).toContain('<section class="dark-band sk-opening" data-head="dark" aria-hidden="true">');
  });

  it("puts a workspace page's area right inside the frame, so the area's padding applies", () => {
    for (const route of ROUTES.filter((r) => r.startsWith("/w/"))) {
      const { area } = routeSkeleton(route);
      const html = renderToStaticMarkup(<RouteSkeleton route={route} />);
      expect(html, route).toContain(`<div class="${area}" aria-hidden="true">`);
    }
    expect(routeSkeleton("/w/[ws]/settings").area).toBe("ws-area ws-settings");
    expect(routeSkeleton("/w/[ws]/lists/[id]").area).toBe("ws-area");
  });

  it("lays the bill list out as the page does: the search row, the filter fold, the list beside it", () => {
    const html = renderToStaticMarkup(<RouteSkeleton route="/bills" />);
    expect(html).toMatch(
      /<div class="bill-area bill-browse" aria-hidden="true"><div class="bill-filter-form"><div class="row bill-search">[\s\S]*<div class="bill-fold" data-fold-on-phone="">[\s\S]*<\/div><\/div><section class="list-panel"><div class="list-head">/,
    );
  });

  it("gives every shape a route, and no layout class to a shape no route uses", () => {
    const used = new Set<string>(ROUTES.map((r) => SKELETON_ROUTES[r].shape));
    used.add("reps"); // Your legislators with districts (skeletonVariant).
    expect(Object.keys(SKELETON_LAYOUT).filter((s) => !used.has(s))).toEqual([]);
  });

  it("draws Your legislators with districts as the page does: cards, then a band", () => {
    const html = renderToStaticMarkup(<PageSkeleton shape="reps" width="wide" />);
    const classes = classesIn(html);
    for (const c of SKELETON_LAYOUT.reps) expect(classes.has(c), c).toBe(true);
    expect(html.match(/class="rep-card"/g)).toHaveLength(3);
    const source = pageSource(PAGES.get("/reps")!);
    for (const c of SKELETON_LAYOUT.reps) expect(usesClass(source, c), c).toBe(true);
  });

  it("hides the shimmer from screen readers, which hear one Loading", () => {
    for (const route of [...ROUTES]) {
      const html = renderToStaticMarkup(<RouteSkeleton route={route} />);
      expect(html.match(/role="status"/g), route).toHaveLength(1);
      expect(unhidden(html), route).toEqual([]);
    }
  });
});

/** The headings, tables, and lists in `html` outside every aria-hidden block. */
function unhidden(html: string): string[] {
  const stack: boolean[] = [];
  const out: string[] = [];
  for (const m of html.matchAll(/<(\/?)(\w+)([^>]*?)(\/?)>/g)) {
    const [, close, tag, attrs, self] = m;
    if (close) {
      stack.pop();
      continue;
    }
    const hidden = (stack.at(-1) ?? false) || attrs!.includes('aria-hidden="true"');
    if (!hidden && /^(h[1-6]|table|dl|ul|ol|nav)$/.test(tag!)) out.push(tag!);
    if (!self) stack.push(hidden);
  }
  return out;
}

describe("the skeleton's CSS (K-406)", () => {
  const css = siteCss();
  /** Every rule whose selector names a skeleton class. */
  const rules = [...css.matchAll(/([^{}]*\.sk(?:-[\w-]+)?\b[^{}]*)\{([^{}]*)\}/g)].map((m) => ({ sel: m[1]!.trim(), body: m[2]! }));

  it("finds the rules", () => {
    expect(rules.length).toBeGreaterThan(10);
  });

  it("uses no color but the theme's tokens", () => {
    for (const { sel, body } of rules) {
      expect(body, sel).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i);
    }
  });

  it("uses only the redesign's radii: pills, fields, cards, and small blocks", () => {
    const allowed = new Set(["999px", "26px", "22px", "14px", "4px"]);
    for (const { sel, body } of rules) {
      for (const m of body.matchAll(/border-radius:\s*([^;]+);/g)) {
        for (const v of m[1]!.trim().split(/\s+/)) expect(allowed.has(v), `${sel}: ${v}`).toBe(true);
      }
    }
  });

  it("sizes controls from the control tokens, so a skeleton pill is as tall as the real one", () => {
    expect(css).toContain(".sk-button { height: var(--control-h); border-radius: 999px; }");
    expect(css).toContain(".sk-small { height: var(--control-h-sm); border-radius: 999px; }");
    expect(css).toContain(".sk-field { width: var(--w, 100%); height: var(--control-h); border-radius: 22px; }");
    expect(css).toContain(".sk-back { display: block; width: 76px; height: var(--control-h-sm); border-radius: 999px; flex: none; }");
  });

  it("keeps the slow faint shimmer, and stops it under reduced motion", () => {
    expect(css).toContain("animation: sk-shimmer 2.4s ease-in-out infinite;");
    expect(css).toContain("@media (prefers-reduced-motion: reduce) { .sk, .sk.photo { animation: none; background: var(--sunk); } }");
  });

  it("pins the skeleton under the sticky header, not behind it", () => {
    // The header's height is --sticky-top (K-408, decision 0466): 57px on public pages.
    expect(css).toContain('html[data-page-loading] main[aria-busy="true"] > .sk-pin { position: sticky; top: var(--sticky-top); }');
    expect(css).toContain("html:has(.pub-nav) { --sticky-top: 57px; }");
  });
});
