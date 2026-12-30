"use client";
// The sliding indicator behind a segmented control (K-405, decision 0463). One thumb sits behind
// the segments of its parent `.seg` and moves and resizes to the selected one: the segment marked
// aria-current="page" (a Segmented link) or aria-pressed="true" (a button group). Every segmented
// control in the app puts one <SegThumb /> first inside its `.seg`, so they all slide the same way.
//
// - First paint: the server's HTML draws the selected segment's own raised background, as it did
//   before (globals.css), so the page looks right with scripts off and before hydration. Before
//   the browser paints, the thumb takes that segment's place and `data-thumb` on the track hands
//   the raised look to it, so nothing moves on load.
// - A change the reader makes (a click or a key in this control) slides the thumb. Any other change
//   (Back, a choice read from a cookie after load, a resize, a font arriving) moves it at once.
// - Under prefers-reduced-motion the CSS drops the transition, so every change is instant.
import { useLayoutEffect, useRef } from "react";

/** A segment that is the current choice. */
export const SEG_SELECTED = ':scope > :is([aria-current="page"], [aria-pressed="true"])';
/** How long after a click or key in the control a change still counts as the reader's own. */
const INPUT_WINDOW_MS = 1000;

export function SegThumb() {
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const thumb = ref.current;
    const seg = thumb?.parentElement;
    if (!thumb || !seg) return;
    let lastInput = -Infinity;
    const place = (slide: boolean) => {
      const on = seg.querySelector<HTMLElement>(SEG_SELECTED);
      const box = on?.getBoundingClientRect();
      if (!on || !box || box.width === 0) {
        // Nothing chosen, or the control is hidden: the segments keep their own look.
        delete seg.dataset.thumb;
        return;
      }
      const track = seg.getBoundingClientRect();
      const x = box.left - track.left - seg.clientLeft;
      const y = box.top - track.top - seg.clientTop;
      const was = seg.dataset.thumb !== undefined;
      if (!slide || !was) thumb.style.transition = "none";
      thumb.style.width = `${box.width}px`;
      thumb.style.height = `${box.height}px`;
      thumb.style.transform = `translate(${x}px, ${y}px)`;
      seg.dataset.thumb = "";
      if (thumb.style.transition) {
        // Commit the new place without a transition, then let the next change slide.
        void thumb.offsetWidth;
        thumb.style.transition = "";
      }
    };
    const onInput = () => {
      lastInput = performance.now();
    };
    place(false);
    seg.addEventListener("click", onInput);
    seg.addEventListener("keydown", onInput);
    const sizes = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => place(false));
    const watchSizes = () => {
      if (!sizes) return;
      sizes.disconnect();
      sizes.observe(seg);
      for (const child of Array.from(seg.children)) if (child !== thumb) sizes.observe(child);
    };
    watchSizes();
    const picks = new MutationObserver((records) => {
      // New or removed segments: follow their sizes too, and move without a slide.
      if (records.some((r) => r.type === "childList" && r.target === seg)) {
        watchSizes();
        place(false);
        return;
      }
      place(performance.now() - lastInput < INPUT_WINDOW_MS);
    });
    picks.observe(seg, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["aria-current", "aria-pressed"],
    });
    let live = true;
    void document.fonts?.ready.then(() => live && place(false));
    return () => {
      live = false;
      seg.removeEventListener("click", onInput);
      seg.removeEventListener("keydown", onInput);
      picks.disconnect();
      sizes?.disconnect();
      delete seg.dataset.thumb;
    };
  }, []);
  return <span ref={ref} className="seg-thumb" aria-hidden="true" />;
}
