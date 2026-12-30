"use client";

// The skeleton a scripted reader sees while a page loads (decisions 0068 and 0201). On the public
// site it replaces the loading.tsx boundaries, which streamed a skeleton that only a script could
// swap for the page; in the workspace it covers the pages that cannot have a loading.tsx because
// they can 404.
//
// A plain click on a <Link> to one of lib/page-loading.ts's pages (never a view switch, K-673), or a
// call to showPageLoading() before router.push(), shows that page's <PageSkeleton/> in place of the
// page once the page has taken longer than SHOW_DELAY_MS to arrive (K-476; before, at once). A click
// the side panel takes (lib/panel.ts) leaves the page in place. The skeleton clears when the router
// commits the next page, in the same render that shows it, and on Back or Forward. The router's
// commit is seen as new `children`, which also covers a redirect back to the current path.
//
// The skeleton takes the width lib/page-widths.ts gives the page, or, for a page this tab has
// shown before, the width that page last had (Your legislators is narrow until the reader picks
// districts, and wide after).
//
// The skeleton is shorter than most pages, and the router records the old page's scroll position
// only when the new page commits. So until then the skeleton's own <main> keeps the old page's
// height (--sk-hold) and its blocks stick to the top of the window inside it, or the browser would
// clamp the position and Back would return the reader above where they left. Holding the height
// on <main>, not on the body or the workspace column, keeps the footer below the page: with the
// body held, the footer rose to just under the short skeleton and the pinned skeleton slid over
// it (K-179).
// (React's <Activity> could keep the old page mounted but hidden; the React that Next.js 15 bundles
// does not export it.)
import { useEffect, useRef, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { PageSkeleton } from "@/components/PageSkeleton";
import { skeletonFor, skeletonTarget, skeletonVariant, widthOfClass, type SkeletonScope } from "@/lib/page-loading";
import { currentBillOpen, opensInPanel } from "@/lib/billOpen";
import { panelPath } from "@/lib/panel";
import type { PageWidth } from "@/lib/page-widths";
import { VIEW_SWITCH_SELECTOR } from "@/lib/toggleGuard";

const SHOW = "kestrel:page-loading";
/** Set on <html> while the skeleton holds the old page's height; globals.css pins the skeleton. */
const HOLD = "data-page-loading";
/** The old page's <main> height, which the skeleton's <main> keeps (globals.css). */
const HOLD_HEIGHT = "--sk-hold";
/**
 * How long a navigation may take before its skeleton shows (K-476, decision 0528). Under it the
 * old page stays and the new one replaces it at once; over it, the skeleton shows and the page
 * cross-fades in over it when it arrives (lib/reveal.ts). An ordinary tab change takes 120 to 240 ms,
 * so a shorter wait flashed a skeleton on every click (K-922, decision 0823).
 */
const SHOW_DELAY_MS = 250;

/** The width each path last rendered at in this tab, so a revisit's skeleton matches it. */
const seen = new Map<string, PageWidth>();

function release() {
  if (!document.documentElement.hasAttribute(HOLD)) return;
  document.documentElement.removeAttribute(HOLD);
  document.documentElement.style.removeProperty(HOLD_HEIGHT);
}

/** Show the skeleton before a router.push() to `href`, when that page has one. */
export function showPageLoading(href: string) {
  window.dispatchEvent(new CustomEvent(SHOW, { detail: href }));
}

/** `scope` names the layout this wraps, so only its own pages show a skeleton inside it. */
export function PageLoading({ children, scope = "public" }: { children: ReactNode; scope?: SkeletonScope }) {
  const pathname = usePathname() ?? "/";
  // The page the reader was on when the navigation began; the skeleton shows while it is current.
  const [from, setFrom] = useState<string | null>(null);
  // The page being loaded, so the skeleton takes that page's width and shape.
  const [target, setTarget] = useState<string | null>(null);
  // The page on screen when the navigation began; the router's commit replaces it.
  const [held, setHeld] = useState<ReactNode>(null);
  const current = useRef<ReactNode>(children);
  // The wait before the skeleton shows (SHOW_DELAY_MS).
  const timer = useRef<number | undefined>(undefined);
  current.current = children;
  const loading = from !== null && from === pathname && held === children;

  useEffect(() => {
    const begin = (href: string) => {
      const start = window.location.pathname;
      const to = skeletonTarget(href, window.location.origin, start, scope);
      if (!to) return;
      // A prefetched or cached page commits within a frame or two; it swaps in at once, with no
      // skeleton and so no fade (K-476). Only a page still loading after SHOW_DELAY_MS gets one.
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        // The router changes the address when it commits the new page: it has already arrived.
        if (window.location.pathname !== start) return;
        setTarget(to);
        setHeld(current.current);
        const main = document.querySelector<HTMLElement>("main#main");
        const height = main ? main.getBoundingClientRect().height : 0;
        document.documentElement.style.setProperty(HOLD_HEIGHT, `${Math.ceil(height)}px`);
        document.documentElement.setAttribute(HOLD, "");
        setFrom(start);
      }, SHOW_DELAY_MS);
    };
    function onClick(e: MouseEvent) {
      // Bubble phase, after Next.js's <Link> handler: a prevented plain click is a client
      // navigation. An unprevented one loads a new document, which needs no skeleton of ours.
      if (!e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = e.target instanceof Element ? e.target.closest<HTMLAnchorElement>("a[href]") : null;
      if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
      // A view switch changes only the view, even when it opens a sibling page (the district map's
      // Chamber switch): the page stays on screen until the next one arrives, never a skeleton
      // (K-673, decision 0672).
      if (a.closest(VIEW_SWITCH_SELECTOR)) return;
      // The side panel prevented this click to open a summary; the page stays. A bill opens its
      // full page unless the reader chose the preview (decision 0222), so it gets the skeleton.
      const panel = a.closest("[data-no-panel]") ? null : panelPath(a.href, window.location.origin);
      if (panel && opensInPanel(panel, currentBillOpen())) return;
      begin(a.href);
    }
    const onShow = (e: Event) => begin(String((e as CustomEvent).detail));
    // Back and Forward restore pages from the router's cache, so they never wait on a skeleton.
    const onPop = () => {
      window.clearTimeout(timer.current);
      setFrom(null);
    };
    document.addEventListener("click", onClick);
    window.addEventListener(SHOW, onShow);
    window.addEventListener("popstate", onPop);
    return () => {
      document.removeEventListener("click", onClick);
      window.removeEventListener(SHOW, onShow);
      window.removeEventListener("popstate", onPop);
      window.clearTimeout(timer.current);
    };
  }, [scope]);

  // A new page clears the mark, so a later visit back to the old path starts fresh. This runs after
  // the router has recorded the old scroll position, so the held height can go.
  useEffect(() => {
    if (from !== null && !loading) setFrom(null);
    if (!loading) release();
  }, [from, loading]);

  // Note the width the page on screen drew at, for the next skeleton of the same path.
  useEffect(() => {
    if (loading) return;
    const main = document.querySelector<HTMLElement>("main#main:not([data-skeleton])");
    if (main) seen.set(window.location.pathname, widthOfClass(main.className));
  }, [loading, children, pathname]);

  if (!loading) return children;
  const sk = target ? skeletonFor(target) : null;
  // The reader's own state beats the width this tab saw last (Your legislators, K-181).
  const variant = target ? skeletonVariant(target, document.cookie) : null;
  return (
    <PageSkeleton
      shape={variant?.shape ?? sk?.shape ?? "bills"}
      width={variant?.width ?? ((target && seen.get(target)) || sk?.width || "wide")}
      area={sk?.area}
    />
  );
}
