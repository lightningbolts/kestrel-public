// K-476, decision 0528: every skeleton-to-content swap on the site fades instead of cutting. One
// shared mechanism does it (lib/reveal.ts, run from the root layout's <head>, and
// app/styles/reveal.css): a skeleton that was on screen cross-fades out while the content that
// replaced it fades in. Nothing else fades: a page that arrives before its skeleton would show
// keeps showing at once, and an in-place update (a pager, a filter, a live refresh) never had a
// skeleton to replace. These tests run without a DOM; the browser check is in the pull request.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/bills", useRouter: () => ({ push() {}, refresh() {} }) }));

import { PageSkeleton, RouteSkeleton, TabBodySkeleton } from "@/components/PageSkeleton";
import { BellBody } from "@/components/AlertBell";
import { REVEAL_SCRIPT, REVEAL_MS, REVEAL_EASE, REVEAL_CLASS_IN, REVEAL_CLASS_OUT } from "@/lib/reveal";
import { SKELETON_FRAMES, SKELETON_ROUTES, routeSkeleton, skeletonTarget, type SkeletonRoute } from "@/lib/page-loading";
import { pageWidth } from "@/lib/page-widths";

const WEB = join(__dirname, "..");
const read = (p: string) => readFileSync(join(WEB, p), "utf8");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    if (name === "node_modules" || name.startsWith(".")) return [];
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

/** Every source file the site renders from: the app, its components, and lib. */
const sources = ["app", "components", "lib"]
  .flatMap((d) => walk(join(WEB, d)))
  .filter((f) => /\.tsx?$/.test(f))
  .map((f) => ({ path: relative(WEB, f), text: readFileSync(f, "utf8") }));

const css = read("app/styles/reveal.css");

describe("the shared reveal", () => {
  it("runs from the root layout's <head>, before any skeleton is parsed", () => {
    const layout = read("app/layout.tsx");
    expect(layout).toContain('import { REVEAL_SCRIPT } from "@/lib/reveal";');
    expect(layout).toMatch(/<head>[\s\S]*<script dangerouslySetInnerHTML=\{\{ __html: REVEAL_SCRIPT \}\} \/>[\s\S]*<\/head>/);
    expect(layout).toContain('import "./styles/reveal.css";');
  });

  it("is valid script that installs one arm function and watches the streamed page", () => {
    expect(() => new Function(REVEAL_SCRIPT)).not.toThrow();
    expect(REVEAL_SCRIPT).toContain("W.__kReveal=arm;");
    // A skeleton streamed by a loading.tsx is armed as the parser adds it, before React hydrates.
    expect(REVEAL_SCRIPT).toContain('hasAttribute("data-skeleton")');
    expect(REVEAL_SCRIPT).toContain("DOMContentLoaded");
    expect(REVEAL_SCRIPT).toContain("MutationObserver");
  });

  it("fades only after the skeleton was painted, and never under reduced motion", () => {
    // Two animation frames: the first runs before the skeleton's first paint.
    expect(REVEAL_SCRIPT).toMatch(/frames\s*>=\s*2/);
    expect(REVEAL_SCRIPT).toContain("prefers-reduced-motion: reduce");
    // A skeleton replaced by another skeleton (PageLoading's, then a loading.tsx's) does not fade.
    expect(REVEAL_SCRIPT).toContain('querySelector("[data-skeleton]")');
    // Only what replaced it in the same parent, and only elements that draw a box: Next.js adds a
    // hidden metadata <div> to <body> in the same commit, which must not fade.
    expect(REVEAL_SCRIPT).toContain("n.parentNode===st.parent");
    expect(REVEAL_SCRIPT).toContain("n.getClientRects().length");
  });

  it("names its classes once, and only lib/reveal.ts adds them", () => {
    expect(REVEAL_SCRIPT).toContain(REVEAL_CLASS_IN);
    expect(REVEAL_SCRIPT).toContain(REVEAL_CLASS_OUT);
    const users = sources.filter((s) => s.text.includes(REVEAL_CLASS_IN) || s.text.includes(REVEAL_CLASS_OUT)).map((s) => s.path);
    expect(users).toEqual(["lib/reveal.ts"]);
  });
});

describe("the reveal CSS", () => {
  const rule = (sel: string) => {
    const i = css.indexOf(`${sel} {`);
    expect(i, sel).toBeGreaterThanOrEqual(0);
    return css.slice(i, css.indexOf("}", i) + 1);
  };

  it("fades in on the shared easing curve, 150 to 250 ms, with at most 4 px of travel", () => {
    expect(REVEAL_EASE).toBe("cubic-bezier(0.32, 0.72, 0, 1)");
    expect(REVEAL_MS).toBeGreaterThanOrEqual(150);
    expect(REVEAL_MS).toBeLessThanOrEqual(250);
    expect(rule(`.${REVEAL_CLASS_IN}`)).toContain(`animation: k-reveal-in ${REVEAL_MS}ms ${REVEAL_EASE} backwards;`);
    const keys = css.slice(css.indexOf("@keyframes k-reveal-in"), css.indexOf("}", css.indexOf("@keyframes k-reveal-in") + 30) + 1);
    expect(keys).toContain("opacity: 0;");
    const travel = /translate:\s*0\s+(\d+)px/.exec(keys);
    expect(travel).not.toBeNull();
    expect(Number(travel![1])).toBeLessThanOrEqual(4);
  });

  it("fades the leaving skeleton out over the same time, without catching clicks", () => {
    const out = rule(`.${REVEAL_CLASS_OUT}`);
    expect(out).toContain(`animation: k-reveal-out ${REVEAL_MS}ms ${REVEAL_EASE} forwards;`);
    expect(out).toContain("pointer-events: none;");
    expect(out).toContain("position: absolute;");
    expect(css).toMatch(/@keyframes k-reveal-out \{ to \{ opacity: 0; \} \}/);
  });

  it("turns both off under prefers-reduced-motion", () => {
    expect(css).toContain(
      `@media (prefers-reduced-motion: reduce) { .${REVEAL_CLASS_IN} { animation: none; } .${REVEAL_CLASS_OUT} { display: none; } }`,
    );
  });

  it("uses no literal color", () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(/i);
  });
});

describe("every loading boundary uses the shared reveal", () => {
  it("every page skeleton arms it: the root carries data-skeleton and the reveal ref", () => {
    const skeleton = read("components/PageSkeleton.tsx");
    expect(skeleton).toContain('import { SkeletonBody, SkeletonRoot } from "@/components/Reveal";');
    expect(skeleton).toMatch(/<SkeletonRoot className=\{main\}>/);
    const reveal = read("components/Reveal.tsx");
    expect(reveal).toContain('"use client";');
    expect(reveal).toMatch(/<main id="main" ref=\{ref\} className=\{className\} aria-busy="true" data-skeleton="">/);
    // A tab body's skeleton under a shared frame (K-627, decision 0651) is armed the same way.
    expect(reveal).toMatch(/<div ref=\{ref\} className=\{className\} aria-busy="true" data-skeleton="">/);
    expect(renderToStaticMarkup(<TabBodySkeleton />)).toMatch(/^<div[^>]* aria-busy="true" data-skeleton="">/);
  });

  it("every route's skeleton renders through it", () => {
    for (const route of Object.keys(SKELETON_ROUTES) as SkeletonRoute[]) {
      const html = renderToStaticMarkup(<RouteSkeleton route={route} />);
      expect(html, route).toMatch(/^<main id="main" aria-busy="true" data-skeleton="">/);
    }
  });

  it("every loading.tsx is a RouteSkeleton and nothing else", () => {
    const loaders = sources.filter((s) => /(^|\/)loading\.tsx$/.test(s.path));
    expect(loaders.length).toBeGreaterThan(0);
    for (const l of loaders) {
      // Under a shared frame (SKELETON_FRAMES, K-627) only the tab body is a skeleton; the frame stays.
      const framed = SKELETON_FRAMES.some((f) => l.path === `app${f}/loading.tsx`);
      expect(l.text, l.path).toMatch(framed ? /return <TabBodySkeleton \/>;/ : /return <RouteSkeleton route="[^"]+" \/>;/);
      expect(l.text, l.path).not.toMatch(/<(div|main|section|p)\b/);
    }
  });

  it("every Suspense boundary either draws a skeleton or wraps a watcher that draws nothing", () => {
    const boundaries = sources.flatMap((s) =>
      [...s.text.matchAll(/<Suspense\b([^>]*)>\s*<(\w+)/g)].map((m) => ({ path: s.path, attrs: m[1] ?? "", child: m[2] ?? "", text: s.text })),
    );
    expect(boundaries.length).toBeGreaterThan(0);
    for (const b of boundaries) {
      const where = `${b.path} <${b.child}>`;
      if (/fallback=\{null\}/.test(b.attrs)) {
        // Nothing shows before or after: the child is a watcher whose render returns null.
        const fn = new RegExp(`function ${b.child}\\([^)]*\\)[^{]*\\{[\\s\\S]*?\\n\\}`).exec(b.text)?.[0] ?? "";
        expect(fn, where).toMatch(/return null;\n\}$/);
      } else {
        expect(b.attrs, where).toMatch(/fallback=\{<(RouteSkeleton|PageSkeleton)\b/);
      }
    }
  });

  it("uses no next/dynamic loader, whose placeholder would bypass it", () => {
    expect(sources.filter((s) => s.text.includes('from "next/dynamic"')).map((s) => s.path)).toEqual([]);
  });

  it("every in-page placeholder is armed too: the side panel and the alert bell", () => {
    const marked = sources.filter((s) => /data-skeleton=""/.test(s.text) && s.path !== "components/Reveal.tsx");
    expect(marked.map((s) => s.path).sort()).toEqual(["components/AlertBell.tsx", "components/SidePanel.tsx"]);
    for (const s of marked) {
      expect(s.text, s.path).toContain('import { useRevealRef } from "@/components/Reveal";');
      // Each placeholder element carries both the mark and the ref.
      for (const m of s.text.matchAll(/<\w+[^>]*data-skeleton=""[^>]*>/g)) expect(m[0], s.path).toContain("ref={reveal}");
    }
    const bell = renderToStaticMarkup(<BellBody entry={null} failed={false} onRetry={() => {}} onFollow={() => {}} />);
    expect(bell).toMatch(/<p class="note" role="status" data-skeleton="">Loading alerts\.\.\.<\/p>/);
  });
});

describe("instant and in-place changes do not fade", () => {
  it("PageLoading waits a moment before its skeleton, so a prefetched page swaps in at once", () => {
    const source = read("components/PageLoading.tsx");
    const delay = /const SHOW_DELAY_MS = (\d+);/.exec(source);
    expect(delay).not.toBeNull();
    // Past an ordinary 120 to 240 ms tab change, so it never flashes a skeleton (K-922, decision 0823).
    expect(Number(delay![1])).toBeGreaterThan(240);
    expect(Number(delay![1])).toBeLessThanOrEqual(300);
    // The wait ends without a skeleton when the router has already committed the new address,
    // and Back or Forward cancels it.
    expect(source).toContain("if (window.location.pathname !== start) return;");
    expect(source).toMatch(/const onPop = \(\) => \{\s*window\.clearTimeout\(timer\.current\);\s*setFrom\(null\);/);
  });

  it("a pager, a filter, or a sort on the same page shows no skeleton, so it has nothing to fade from", () => {
    const o = "https://kestrel.test";
    expect(skeletonTarget(`${o}/bills?page=2`, o, "/bills")).toBeNull();
    expect(skeletonTarget(`${o}/bills?state=wa`, o, "/bills")).toBeNull();
    expect(skeletonTarget(`${o}/w/acme/lists/1?sort=next`, o, "/w/acme/lists/1", "workspace")).toBeNull();
    expect(skeletonTarget(`${o}/people?page=3`, o, "/people")).toBeNull();
  });

  it("nothing outside lib/reveal.ts starts a reveal: a live refresh has no path to it", () => {
    const callers = sources.filter((s) => s.text.includes("__kReveal")).map((s) => s.path).sort();
    expect(callers).toEqual(["components/Reveal.tsx", "lib/reveal.ts"]);
  });
});

describe("skeletons keep their page's size, so nothing jumps when content arrives", () => {
  it("each route's skeleton draws at its page's width class", () => {
    for (const route of Object.keys(SKELETON_ROUTES) as SkeletonRoute[]) {
      const sk = routeSkeleton(route);
      expect(sk.width, route).toBe(pageWidth(route));
      const html = renderToStaticMarkup(<RouteSkeleton route={route} />);
      const frame = sk.shape === "home" ? "home" : sk.width === "wide" ? "page" : `page page-${sk.width}`;
      expect(html, route).toContain(`<div class="sk-pin ${frame}">`);
    }
  });

  it("the leaving skeleton is drawn over the page, not in its flow, so it adds no height", () => {
    // reveal.css draws it absolute; the script places it where the skeleton last painted.
    expect(REVEAL_SCRIPT).toContain("getBoundingClientRect");
    // The ghost is the slice of the skeleton that was in the window, clipped to it, so it shows
    // what the reader saw and cannot lengthen the page for a moment.
    expect(REVEAL_SCRIPT).toContain("Math.min(r.bottom,innerHeight)-top");
    expect(REVEAL_SCRIPT).toContain("sk.scrollTop=top-r.top");
    const html = renderToStaticMarkup(<PageSkeleton shape="bills" width="wide" />);
    expect(html).toMatch(/^<main id="main" aria-busy="true" data-skeleton=""><div class="sk-pin page">/);
  });
});
