"use client";
// The sliding highlight in menus and the workspace folder tree (K-463, decision 0516). It is the
// segmented control's thumb (components/SegThumb.tsx, decision 0463) for lists: one shade that
// moves and resizes from row to row instead of jumping, on the same easing curve.
//
// The highlight is the host's ::before (globals.css, styles/workspace.css), placed by four custom
// properties: --glide-x, --glide-y, --glide-w and --glide-h. It lives inside the host, so it scrolls
// with a long menu's options and adds no element to the list. `data-glide` on the host says whether
// it shows ("on") or has faded out ("off"); while it is set, the rows' own hover shade steps aside.
//
// - The first place, and a place after the highlight faded out, is set at once: the highlight
//   fades in on its row instead of flying in from the last one.
// - Under prefers-reduced-motion the CSS drops the transition, so every move is instant.
import { useEffect, useLayoutEffect, type RefObject } from "react";

export type GlideBox = { x: number; y: number; w: number; h: number };

/** An item's box within the host's padding box, counting the host's scroll, or null if hidden. */
export function boxWithin(host: HTMLElement, item: Element): GlideBox | null {
  const b = item.getBoundingClientRect();
  if (b.width === 0 && b.height === 0) return null;
  const t = host.getBoundingClientRect();
  return {
    x: b.left - t.left - host.clientLeft + host.scrollLeft,
    y: b.top - t.top - host.clientTop + host.scrollTop,
    w: b.width,
    h: b.height,
  };
}

/** Put the highlight on an item: sliding when `slide` and it already shows, else at once. */
export function glideTo(host: HTMLElement, item: Element | null | undefined, slide: boolean): void {
  const box = item ? boxWithin(host, item) : null;
  if (!box) {
    glideOff(host);
    return;
  }
  glideToBox(host, box, slide);
}

/**
 * Put the highlight on a box given in the host's own coordinates, for rows that are not one
 * element each, such as a Gantt row across its label and its plot (K-473).
 */
export function glideToBox(host: HTMLElement, box: GlideBox, slide: boolean): void {
  const still = !slide || host.dataset.glide !== "on";
  if (still) host.dataset.glideStill = "";
  host.style.setProperty("--glide-x", `${box.x}px`);
  host.style.setProperty("--glide-y", `${box.y}px`);
  host.style.setProperty("--glide-w", `${box.w}px`);
  host.style.setProperty("--glide-h", `${box.h}px`);
  host.dataset.glide = "on";
  if (still) {
    // Commit the new place without a slide, then let the next move slide.
    void host.offsetWidth;
    delete host.dataset.glideStill;
  }
}

/** Fade the highlight out where it is. */
export function glideOff(host: HTMLElement): void {
  if (host.dataset.glide === "on") host.dataset.glide = "off";
}

/**
 * A listbox menu (MenuSelect, MultiMenuSelect, PositionSelect): the highlight sits on the active
 * option, which the pointer and the arrow keys both set. Call it after the menu's placeMenu effect.
 */
export function useListGlide(list: RefObject<HTMLElement | null>, open: boolean, active: number): void {
  useLayoutEffect(() => {
    const ul = list.current;
    if (open && ul) glideTo(ul, ul.children[active], true);
  }, [list, open, active]);
}

/**
 * A list whose chosen row is marked in the DOM (`aria-selected`), such as the search dialog's
 * results and the address suggestions (K-473): the highlight follows that row whenever `key`
 * changes, and fades when no row is marked or the list is hidden.
 */
export function useMarkedGlide(host: RefObject<HTMLElement | null>, marked: string, key: unknown): void {
  useLayoutEffect(() => {
    const h = host.current;
    if (h) glideTo(h, h.querySelector(marked), true);
  }, [host, marked, key]);
}

/** How long the pointer may sit between two rows before the highlight fades. */
const LEAVE_MS = 80;

/**
 * Rows that shade on hover (the Track menu, the folder tree, the workspace menu): the highlight
 * follows a mouse or pen over the rows and a keyboard's focus ring, and fades when neither is on a
 * row. Touch draws nothing, so a tap never leaves a shade behind. Events are heard on `root`; the
 * highlight lives in `host`, which is `root` itself or the element `host` names inside it, found
 * when it is needed, so a menu that mounts on open needs nothing more.
 */
export function useHoverGlide(root: RefObject<HTMLElement | null>, items: string, host?: string, clip?: string): void {
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    // K-1027: a row inside a scrolling part of the host (`clip`) is shaded only where it shows, so
    // one shade can move between rows above a scroller and the rows inside it.
    const glideTo = (h: HTMLElement, row: Element, slide: boolean) => {
      const box = boxWithin(h, row);
      const scroller = clip ? row.closest(clip) : null;
      if (box && scroller && h.contains(scroller)) {
        const s = boxWithin(h, scroller);
        if (s) {
          const top = Math.max(box.y, s.y + scroller.clientTop);
          const bottom = Math.min(box.y + box.h, s.y + scroller.clientTop + scroller.clientHeight);
          if (bottom - top < 1) return glideOff(h);
          box.h = bottom - top;
          box.y = top;
        }
      }
      if (box) glideToBox(h, box, slide);
      else glideOff(h);
    };
    const hostOf = () => (host ? el.querySelector<HTMLElement>(host) : el);
    const rowOf = (target: EventTarget | null, h: HTMLElement) => {
      const row = target instanceof Element ? target.closest(items) : null;
      return row && h.contains(row) && row !== h ? row : null;
    };
    let on: Element | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const keyed = () => {
      const h = hostOf();
      const f = document.activeElement;
      return h && f && rowOf(f, h) && f.matches(":focus-visible") ? f : null;
    };
    const leave = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const h = hostOf();
        if (!h) return;
        const f = keyed();
        on = f;
        if (f) glideTo(h, f, true);
        else glideOff(h);
      }, LEAVE_MS);
    };
    const go = (row: Element, h: HTMLElement) => {
      clearTimeout(timer);
      on = row;
      glideTo(h, row, true);
    };
    const over = (e: PointerEvent) => {
      if (e.pointerType === "touch") return;
      const h = hostOf();
      const row = h ? rowOf(e.target, h) : null;
      if (h && row) go(row, h);
      else leave();
    };
    const focus = (e: FocusEvent) => {
      const h = hostOf();
      const row = h ? rowOf(e.target, h) : null;
      if (h && row && row.matches(":focus-visible")) go(row, h);
    };
    el.addEventListener("pointerover", over);
    el.addEventListener("pointerleave", leave);
    el.addEventListener("focusin", focus);
    el.addEventListener("focusout", leave);
    // Rows that move (a new list, a count that wraps, a resize) take the highlight with them.
    const follow = () => {
      const h = hostOf();
      if (!h) return;
      if (on && h.contains(on)) glideTo(h, on, false);
      else {
        on = null;
        glideOff(h);
      }
    };
    const moves = new MutationObserver(follow);
    moves.observe(el, { subtree: true, childList: true });
    const sizes = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(follow);
    sizes?.observe(el);
    // A scroll inside the clipped part moves its rows; the shade goes with them.
    if (clip) el.addEventListener("scroll", follow, true);
    return () => {
      if (clip) el.removeEventListener("scroll", follow, true);
      clearTimeout(timer);
      el.removeEventListener("pointerover", over);
      el.removeEventListener("pointerleave", leave);
      el.removeEventListener("focusin", focus);
      el.removeEventListener("focusout", leave);
      moves.disconnect();
      sizes?.disconnect();
    };
  }, [root, items, host, clip]);
}
