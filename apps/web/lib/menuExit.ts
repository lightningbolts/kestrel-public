"use client";
// A menu fades out as it closes (K-473, decision 0525), as it fades in on open (the `drop`
// animation). The menus are rendered only while open, so React removes the list at once; just
// before it does, React detaches the list's ref, and `ghostOut` leaves a copy in its place: hidden
// from assistive technology, inert, and playing `drop-out` (globals.css, `[data-closing]`), then
// gone. Nothing of React's is kept or moved: the copy is a plain node next to React's own.
//
// - A ref that is detached and attached again in the same commit (React's development double
//   call, or a new ref function) leaves the list in the page, so no copy is made.
// - Under prefers-reduced-motion no copy is made: the menu closes at once.
import { useCallback, type RefCallback, type RefObject } from "react";

/** The longest a copy may stay if its animation never ends (a hidden tab, a style that failed). */
const MAX_MS = 400;

/** Leave a fading copy of `el` where it is, once React has removed it. */
export function ghostOut(el: HTMLElement): void {
  if (typeof window === "undefined" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  const parent = el.parentNode;
  const next = el.nextSibling;
  if (!parent) return;
  // A menu that closes while it is still fading in leaves its copy at that opacity and offset, not at
  // full brightness, so a quick sweep over several menus does not flash (K-971, decision 0868).
  const now = window.getComputedStyle?.(el);
  const [opacity, transform] = [now?.opacity ?? "1", now?.transform ?? "none"];
  queueMicrotask(() => {
    if (el.isConnected || !parent.isConnected) return;
    const ghost = el.cloneNode(true) as HTMLElement;
    // Option ids stay unique: the copy names none (a listbox's aria-activedescendant points at them).
    ghost.removeAttribute("id");
    for (const n of ghost.querySelectorAll("[id]")) n.removeAttribute("id");
    ghost.setAttribute("aria-hidden", "true");
    ghost.setAttribute("inert", "");
    ghost.setAttribute("data-closing", "");
    if (opacity !== "1") ghost.style.opacity = opacity;
    if (transform !== "none") ghost.style.transform = transform;
    parent.insertBefore(ghost, next && next.parentNode === parent ? next : null);
    const done = () => ghost.remove();
    ghost.addEventListener("animationend", done);
    setTimeout(done, MAX_MS);
  });
}

/** A ref for a menu that is rendered only while open: it fills `ref` and fades the menu out on close. */
export function useExitRef<T extends HTMLElement>(ref: RefObject<T | null>): RefCallback<T> {
  return useCallback(
    (el: T | null) => {
      ref.current = el;
      if (!el) return;
      return () => {
        ref.current = null;
        ghostOut(el);
      };
    },
    [ref],
  );
}
