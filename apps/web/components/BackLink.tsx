"use client";
// The Back link above every page's breadcrumbs (decision 0058). It returns to the page the reader
// came from when that page is a Kestrel page, keeping its filters and scroll; a reader who landed
// here from outside (a search result, a shared link) goes up one level instead, to the last
// breadcrumb link. Without JavaScript it is a plain link up one level.
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useLayoutEffect, type MouseEvent } from "react";

const KEY = "kestrel:trail";

/** The Kestrel addresses this tab has shown, oldest first, as far back as history can go. */
function readTrail(): string[] {
  try {
    const v: unknown = JSON.parse(sessionStorage.getItem(KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function writeTrail(trail: string[]) {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(trail.slice(-50)));
  } catch {
    // Storage blocked: Back goes up one level instead.
  }
}

/** The path of an address, without its query string. */
function pathOf(href: string): string {
  const q = href.indexOf("?");
  return q < 0 ? href : href.slice(0, q);
}

// The query keys of the bill text page's switches, which replace their history entry (Link
// replace). Any other query change (a list filter, a workspace bill tab) pushes an entry, so it
// stays a step of its own on the trail and the trail never holds fewer steps than history does.
const SWITCHES = new Set(["version", "from", "to"]);

/** Whether two addresses are one page differing only in the text page's switches. */
function onlySwitches(a: string, b: string): boolean {
  if (pathOf(a) !== pathOf(b)) return false;
  const qa = new URLSearchParams(a.slice(pathOf(a).length));
  const qb = new URLSearchParams(b.slice(pathOf(b).length));
  for (const k of new Set([...qa.keys(), ...qb.keys()])) {
    if (!SWITCHES.has(k) && qa.getAll(k).join("\u0000") !== qb.getAll(k).join("\u0000")) return false;
  }
  return true;
}

/**
 * Records one address in the trail. Returning to the address before the last one is a step back,
 * so it drops the last one. A change of only the text page's switches (a version, a comparison)
 * replaces the last address, as those links replace their history entry, so the page stays one
 * step however many versions or steps the reader picks (K-84, decision 0099). Anything else is a
 * step forward, a filter or a tab included. The first address of a tab starts a new trail, after
 * the referrer when the referrer is not the same page with other switches.
 */
export function step(trail: string[], here: string, referrer: string | null): string[] {
  if (trail.length === 0) return referrer && referrer !== here && !onlySwitches(referrer, here) ? [referrer, here] : [here];
  const last = trail[trail.length - 1]!;
  if (last === here) return trail;
  if (trail.length >= 2 && trail[trail.length - 2] === here) return trail.slice(0, -1);
  if (onlySwitches(last, here)) return [...trail.slice(0, -1), here];
  return [...trail, here];
}

function sameOriginReferrer(): string | null {
  try {
    if (!document.referrer) return null;
    const u = new URL(document.referrer);
    return u.origin === window.location.origin ? u.pathname + u.search : null;
  } catch {
    return null;
  }
}

// False until the first address of this page load is recorded.
let loaded = false;

function Watch() {
  const path = usePathname();
  const search = useSearchParams();
  useEffect(() => {
    const here = path + (search.size ? `?${search.toString()}` : "");
    const referrer = sameOriginReferrer();
    // A full load from outside Kestrel (a search result, a shared link) starts a new trail, so Back
    // never leaves the site. A reload keeps the trail.
    const reload = (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined)?.type === "reload";
    const fresh = !loaded && !referrer && !reload;
    loaded = true;
    writeTrail(step(fresh ? [] : readTrail(), here, referrer));
  }, [path, search]);
  return null;
}

// K-1029 (decision 0900): the reader's place on each history entry of this tab, for Back and
// Forward. The router restores a page from its cache in one commit; the browser restores the scroll
// position on its own, but against whatever height the page had at that moment. So the place is
// noted as the reader scrolls, read when Back or Forward starts (before anything can clamp it), and
// set once, in the commit that shows the page, before it is painted. It is never set after the
// reader has scrolled, tapped, or pressed a key, nor after RETURN_MS, and a full page load is left
// to the browser (lib/heldHeights.ts holds that page's height).
//
// Places are kept per history entry (the Navigation API's entry key), so one bill visited twice at
// two depths keeps both; a browser without that API keys by address. At most MAX_PLACES are kept.
const places = new Map<string, number>();
export const MAX_PLACES = 50;
let returning: { entry: string; here: string; y: number } | null = null;
let returnTimer: ReturnType<typeof setTimeout> | undefined;
/**
 * After a restore, the browser can still move the page itself: to the address's fragment (the
 * Lobbying pager's addresses end in #lobbying). Until the reader's own input, or GUARD_MS, a scroll
 * away from the restored place is put back in the scroll event, which runs before the frame is
 * painted, so the move is never seen.
 */
let guard: { y: number; until: number } | null = null;
const GUARD_MS = 1000;
/** The address of the page last committed: a Back to the same one changed only its fragment. */
let lastHere: string | null = null;
const hereNow = () => window.location.pathname + window.location.search;
/** How long after Back the place may still be set: the router's cache answers in one commit. */
const RETURN_MS = 5000;

/** This history entry's key: the Navigation API's, or the address where the browser has none. */
export function entryKey(): string {
  const nav = (window as Window & { navigation?: { currentEntry?: { key?: string } | null } }).navigation;
  return nav?.currentEntry?.key ? `e:${nav.currentEntry.key}` : `u:${hereNow()}`;
}

/** Notes a place, newest last; past MAX_PLACES the oldest goes. */
export function notePlace(map: Map<string, number>, key: string, y: number, max = MAX_PLACES): void {
  map.delete(key);
  map.set(key, y);
  while (map.size > max) map.delete(map.keys().next().value!);
}

function ScrollReturn() {
  const path = usePathname();
  const search = useSearchParams();
  useEffect(() => {
    const note = () => {
      if (guard) {
        if (Date.now() < guard.until) {
          if (Math.abs(window.scrollY - guard.y) > 1) window.scrollTo({ left: 0, top: guard.y, behavior: "instant" });
          return;
        }
        guard = null;
      }
      if (!returning) notePlace(places, entryKey(), window.scrollY);
    };
    const stop = () => {
      returning = null;
      guard = null;
      clearTimeout(returnTimer);
    };
    const restore = (y: number) => {
      if (Math.abs(window.scrollY - y) > 1) window.scrollTo({ left: 0, top: y, behavior: "instant" });
      guard = { y, until: Date.now() + GUARD_MS };
    };
    // A Back or Forward to another document state of this tab. `from` is the address left, where
    // the browser says it (the Navigation API), else the page last committed.
    const begin = (from: string | null) => {
      const here = hereNow();
      stop();
      // Only the fragment changed: the browser moves to it itself, and no page is restored.
      if (from !== null && from === here) return;
      const entry = entryKey();
      const y = places.get(entry);
      if (y === undefined) return;
      // The router can commit the page before this event (it did for an address with a fragment):
      // then the page is on screen, and the place is set now, before the next frame is painted.
      if (from !== null && lastHere === here) {
        restore(y);
        return;
      }
      returning = { entry, here, y };
      // Expires on its own, so a restore that never commits does not stop the noting.
      returnTimer = setTimeout(stop, RETURN_MS);
    };
    type Nav = EventTarget & { currentEntry?: { key?: string } | null };
    type EntryChange = Event & { navigationType?: string; from?: { url?: string | null } };
    const nav = (window as Window & { navigation?: Nav }).navigation;
    const onEntry = (e: Event) => {
      const ev = e as EntryChange;
      if (ev.navigationType !== "traverse") return;
      let from: string | null = null;
      try {
        const u = new URL(ev.from?.url ?? "", window.location.href);
        from = u.pathname + u.search;
      } catch {
        from = null;
      }
      begin(from);
    };
    // Without the Navigation API, popstate starts it; the page last committed stands for `from`,
    // so a commit before the event restores at once.
    const pop = () => {
      if (nav) return;
      const here = hereNow();
      if (lastHere === here) {
        const y = places.get(entryKey());
        if (y !== undefined) restore(y);
        return;
      }
      begin(null);
    };
    notePlace(places, entryKey(), window.scrollY);
    window.addEventListener("scroll", note, { passive: true });
    window.addEventListener("popstate", pop, true);
    nav?.addEventListener("currententrychange", onEntry);
    for (const n of ["wheel", "touchstart", "keydown", "mousedown"]) window.addEventListener(n, stop, { capture: true, passive: true });
    return () => {
      window.removeEventListener("scroll", note);
      window.removeEventListener("popstate", pop, true);
      nav?.removeEventListener("currententrychange", onEntry);
      for (const n of ["wheel", "touchstart", "keydown", "mousedown"]) window.removeEventListener(n, stop, true);
    };
  }, []);
  useLayoutEffect(() => {
    lastHere = hereNow();
    const r = returning;
    if (!r || r.here !== hereNow()) return;
    returning = null;
    clearTimeout(returnTimer);
    if (Math.abs(window.scrollY - r.y) > 1) window.scrollTo({ left: 0, top: r.y, behavior: "instant" });
    guard = { y: r.y, until: Date.now() + GUARD_MS };
  }, [path, search]);
  return null;
}

/** Mounted once in the root layout: notes every page the tab shows, and returns to its place on Back. */
export function NavWatch() {
  return (
    <Suspense fallback={null}>
      <Watch />
      <ScrollReturn />
    </Suspense>
  );
}

export function BackLink({ up }: { up: string }) {
  function onClick(e: MouseEvent<HTMLAnchorElement>) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    if (readTrail().length >= 2) {
      e.preventDefault();
      // The app router restores the earlier page from its own history on popstate, and the watch
      // above drops it from the trail.
      window.history.back();
    }
  }
  // data-no-panel: Back leaves the page. Without it a Back to a bill or a person opened that page
  // in the side panel, and history.back() then closed the panel again, so Back did nothing (K-84).
  return (
    <a className="back" href={up} onClick={onClick} data-no-panel>
      <span aria-hidden="true">←</span> Back
    </a>
  );
}
