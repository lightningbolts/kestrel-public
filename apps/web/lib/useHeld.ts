// The sections' side of lib/heldHeights.ts (K-1029, decision 0900): each section that loads after
// mount notes its drawn height for the next reloaded Back, and lets go of a held height once drawn.
import { useCallback, useLayoutEffect, useRef } from "react";
import { HELD_ATTR, HELD_KEY, HELD_MAX_PAGES, HELD_STYLE_ID, type HeldStore } from "@/lib/heldHeights";

function read(): HeldStore {
  try {
    const v: unknown = JSON.parse(sessionStorage.getItem(HELD_KEY) ?? "{}");
    return v && typeof v === "object" ? (v as HeldStore) : {};
  } catch {
    return {};
  }
}

/** Notes a section's drawn height for this address and width. */
export function noteHeight(key: string, height: number): void {
  try {
    const all = read();
    const here = window.location.pathname + window.location.search;
    const w = window.innerWidth;
    const e = all[here]?.w === w ? all[here]! : { w, b: {} };
    if (e.b[key] === height && all[here] === e) return;
    e.b[key] = height;
    delete all[here];
    all[here] = e;
    const keys = Object.keys(all);
    for (const k of keys.slice(0, Math.max(0, keys.length - HELD_MAX_PAGES))) delete all[k];
    sessionStorage.setItem(HELD_KEY, JSON.stringify(all));
  } catch {
    // Storage blocked: a full-load return is not held.
  }
}

/** Lets go of a section's held height. */
export function releaseHeld(key: string): void {
  const sheet = (document.getElementById(HELD_STYLE_ID) as HTMLStyleElement | null)?.sheet;
  if (!sheet) return;
  for (let i = sheet.cssRules.length - 1; i >= 0; i--) {
    if ((sheet.cssRules[i] as CSSStyleRule).selectorText === `[${HELD_ATTR}="${key}"]`) sheet.deleteRule(i);
  }
}

/**
 * The ref for a section's element (its skeleton while it loads, then its rows: one box), which
 * carries `data-held={key}`. A section with nothing draws no element and adds no box. Once `settled`
 * (its rows are drawn, or it has none), the held height goes before the frame is painted, and the
 * drawn height (0 for none) is noted for the next return.
 */
export function useHeld(key: string, settled: boolean) {
  const el = useRef<HTMLElement | null>(null);
  const ref = useCallback((node: HTMLElement | null) => {
    el.current = node;
  }, []);
  useLayoutEffect(() => {
    if (!settled) return;
    releaseHeld(key);
    const node = el.current;
    const save = () => {
      const live = node && node.isConnected;
      // Unrounded: the browser lays out in 64ths of a pixel, and a box rounded to the hundredth could come
      // back one 64th short, which moved the restored page by a pixel (K-1029).
      noteHeight(key, live ? node.getBoundingClientRect().height : 0);
    };
    save();
    if (!node || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(save);
    ro.observe(node);
    return () => ro.disconnect();
  }, [key, settled]);
  return ref;
}
